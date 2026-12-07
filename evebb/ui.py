"""Live screen: status of each device with preview and animation."""

from __future__ import annotations

import logging
import math
import queue
import threading
import tkinter as tk
from tkinter import ttk

import cv2
from PIL import Image, ImageTk

from .config import Settings, Watch
from .engine import DeviceState, Engine, _base_size
from .overlay import Overlay
from .theme import ACCENT, BG, BORDER, ERROR, MUTED, PANEL, STATUS_COLOR, TEXT, hex_to_bgr

log = logging.getLogger(__name__)


class QueueLogHandler(logging.Handler):
    def __init__(self, sink: queue.Queue[str]) -> None:
        super().__init__()
        self.sink = sink

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.sink.put_nowait(self.format(record))
        except queue.Full:
            pass


class DeviceCard(tk.Frame):
    def __init__(
        self,
        parent: tk.Misc,
        state: DeviceState,
        watches: list[Watch],
        fb: tuple[int, int],
        base: tuple[int, int] | None = None,
    ):
        super().__init__(parent, bg=PANEL, highlightthickness=2, highlightbackground=BORDER)
        self.watches = watches
        self.fb = fb
        self.base = base or fb
        self._photo: ImageTk.PhotoImage | None = None
        self._last_captures = -1
        self._phase = 0.0
        header = tk.Frame(self, bg=PANEL)
        header.pack(fill="x", padx=10, pady=(8, 2))
        self.dot = tk.Label(header, text="●", fg=MUTED, bg=PANEL, font=("Consolas", 12))
        self.dot.pack(side="left")
        self.title = tk.Label(
            header, text=state.system or state.name, fg=TEXT, bg=PANEL, font=("Segoe UI", 10, "bold")
        )
        self.title.pack(side="left", padx=6)
        self.meta = tk.Label(header, text=state.serial, fg=MUTED, bg=PANEL, font=("Consolas", 8))
        self.meta.pack(side="left")
        self.status = tk.Label(header, text="starting", fg=MUTED, bg=PANEL, font=("Consolas", 9))
        self.status.pack(side="right")

        body = tk.Frame(self, bg=PANEL)
        body.pack(fill="x", padx=10, pady=(0, 8))

        self._placeholder = ImageTk.PhotoImage(Image.new("RGB", (260, 146), "#000000"))
        self.preview = tk.Label(body, bg="#000000", image=self._placeholder, width=260, height=146)
        self.preview.pack(side="left")

        info = tk.Frame(body, bg=PANEL)
        info.pack(side="left", fill="both", expand=True, padx=(12, 0))

        self.stats = tk.Label(info, text="", fg=MUTED, bg=PANEL, font=("Consolas", 8), justify="left", anchor="nw")
        self.stats.pack(fill="x", anchor="w")

        self.rows_label = tk.Label(
            info, text="", fg=TEXT, bg=PANEL, font=("Consolas", 8), justify="left", anchor="nw", wraplength=330
        )
        self.rows_label.pack(fill="both", expand=True, anchor="w", pady=(4, 0))

    def update_state(self, state: DeviceState, phase: float) -> None:
        colour = STATUS_COLOR.get(state.status, MUTED)
        self._phase = phase

        # the border pulses: brighter when there is a recent alert
        glow = int(60 + 195 * (0.5 + 0.5 * math.sin(phase * math.tau)))
        border = colour if state.status == "alert" else f"#{glow // 4:02x}{glow // 3:02x}{glow // 2:02x}"
        self.configure(highlightbackground=border)

        self.dot.configure(fg=colour)
        label = state.system or state.name
        if self.title.cget("text") != label:
            self.title.configure(text=label)
        self.status.configure(text=state.status, fg=colour)
        self.stats.configure(
            text=(
                f"captures   {state.captures}\n"
                f"fps        {state.fps:.2f}\n"
                f"errors     {state.errors}\n"
                f"alerts     {state.last_alert and 'recent' or '—'}"
            )
        )
        self.rows_label.configure(text="\n".join(state.rows[:9]) or "—")

        if state.preview is not None and state.captures != self._last_captures:
            self._last_captures = state.captures
            self._set_preview(state.preview, colour, state.frame_size)

    def _set_preview(self, frame, colour: str, frame_size: tuple[int, int]) -> None:
        image = frame.copy()
        # the saved zones are expressed in the calibration resolution; the
        # preview is a thumbnail of the captured frame, so scale from the base
        width, height = self.base if self.base[0] and self.base[1] else frame_size or self.fb
        scale_x = image.shape[1] / width
        scale_y = image.shape[0] / height
        bgr = hex_to_bgr(colour)
        for watch in self.watches:
            x1, x2 = watch.x
            y1 = watch.y
            y2 = int(round(watch.y + watch.pitch * watch.rows))
            cv2.rectangle(
                image,
                (int(x1 * scale_x), int(y1 * scale_y)),
                (int(x2 * scale_x), int(y2 * scale_y)),
                bgr,
                1,
            )
        rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        self._photo = ImageTk.PhotoImage(Image.fromarray(rgb))
        self.preview.configure(image=self._photo)


class LiveScreen(tk.Frame):
    """Active camera dashboard. `on_stop` stops the engine and returns to setup."""

    def __init__(
        self,
        parent: tk.Misc,
        settings: Settings,
        engine: Engine,
        stop: threading.Event,
        log_queue: queue.Queue[str],
        ocr,
        notifier,
        on_stop,
    ) -> None:
        super().__init__(parent, bg=BG)
        self.settings = settings
        self.engine = engine
        self.stop = stop
        self.log_queue = log_queue
        self.ocr = ocr
        self.notifier = notifier
        self.on_stop = on_stop
        self.phase = 0.0
        self._index = 0
        self._overlays: list[Overlay] = []
        self._overlay_tick = 0
        self._alive = True

        self._build_header()
        self._build_cards()
        self._build_log()

    # ------------------------------------------------------------------ UI

    def _build_header(self) -> None:
        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x", padx=12, pady=(10, 4))

        tk.Label(bar, text="EveBigBrother", fg=ACCENT, bg=BG, font=("Consolas", 13, "bold")).pack(side="left")
        tk.Label(bar, text="read-only · detection + alerts", fg=MUTED, bg=BG, font=("Segoe UI", 8)).pack(
            side="left", padx=10
        )

        self.overlay_var = tk.BooleanVar(value=self.settings.overlay)
        ttk.Checkbutton(bar, text="overlay", variable=self.overlay_var, command=self._toggle_overlay).pack(
            side="right"
        )

        self.stop_button = tk.Button(
            bar, text="Stop cameras", command=self.stop_all, bg=PANEL, fg=ERROR, relief="flat", padx=10
        )
        self.stop_button.pack(side="right", padx=6)

    def _build_cards(self) -> None:
        container = tk.Frame(self, bg=BG)
        container.pack(fill="both", expand=True, padx=12, pady=4)

        self.canvas = tk.Canvas(container, bg=BG, highlightthickness=0)
        scroll = ttk.Scrollbar(container, orient="vertical", command=self.canvas.yview)
        self.inner = tk.Frame(self.canvas, bg=BG)
        self.inner.bind("<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self._window = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._window, width=e.width))
        self.canvas.configure(yscrollcommand=scroll.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.canvas.bind_all("<MouseWheel>", lambda e: self.canvas.yview_scroll(int(-e.delta / 120), "units"))

        snapshot = self.engine.snapshot()
        self.cards: dict[str, DeviceCard] = {}
        for device in self.settings.devices:
            if not device.enabled:
                continue
            state = snapshot.get(device.name)
            if state is None:
                continue
            base = _base_size(device, self.settings.framebuffer) or (
                state.frame_size
                if state.frame_size and state.frame_size[0]
                else self.settings.framebuffer
            )
            card = DeviceCard(self.inner, state, device.watches, self.settings.framebuffer, base)
            card.pack(fill="x", pady=4)
            self.cards[device.name] = card

        if not self.cards:
            tk.Label(
                self.inner,
                text="No active devices.",
                fg=MUTED,
                bg=BG,
                font=("Segoe UI", 10),
            ).pack(pady=40)

    def _build_log(self) -> None:
        frame = tk.Frame(self, bg=BG)
        frame.pack(fill="x", padx=12, pady=(0, 10))
        tk.Label(frame, text="log", fg=MUTED, bg=BG, font=("Consolas", 8)).pack(anchor="w")
        self.log_widget = tk.Text(
            frame, height=8, bg="#010409", fg=MUTED, relief="flat", font=("Consolas", 8), wrap="none"
        )
        self.log_widget.pack(fill="x")
        self.log_widget.configure(state="disabled")

    # --------------------------------------------------------------- actions

    def _toggle_overlay(self) -> None:
        if not self.overlay_var.get():
            for overlay in self._overlays:
                overlay.destroy()
            self._overlays.clear()
            return

        snapshot = self.engine.snapshot()
        for device in self.settings.devices:
            if not device.enabled or not device.window_title:
                log.warning("overlay: '%s' has no window_title configured", device.name)
                continue
            state = snapshot.get(device.name)
            frame_size = (
                state.frame_size
                if state is not None and state.frame_size and state.frame_size[0]
                else None
            )
            base = _base_size(device, self.settings.framebuffer) or frame_size or self.settings.framebuffer
            self._overlays.append(Overlay(self, device, device.watches, base))

    def stop_all(self) -> None:
        log.info("stopping cameras...")
        self._alive = False
        self.stop.set()
        for overlay in self._overlays:
            overlay.destroy()
        self._overlays.clear()
        self.on_stop()

    def start_ui(self) -> None:
        self._tick()
        self._drain_log()

    def destroy(self) -> None:  # noqa: A003 - same name as tkinter
        self._alive = False
        try:
            self.canvas.unbind_all("<MouseWheel>")
        except tk.TclError:
            pass
        super().destroy()

    # ------------------------------------------------------------- UI loop

    def _tick(self) -> None:
        if not self._alive or self.stop.is_set():
            return

        self.phase = (self.phase + 0.12) % 1.0
        snapshot = self.engine.snapshot()

        for name, card in self.cards.items():
            state = snapshot.get(name)
            if state is not None:
                card.update_state(state, self.phase)

        if self._overlays:
            self._overlay_tick += 1
            if self._overlay_tick % 3 == 0:
                for overlay in self._overlays:
                    try:
                        overlay.update(math.sin(self.phase * math.tau))
                    except Exception as exc:  # noqa: BLE001
                        log.debug("overlay failure: %s", exc)

        self.after(100, self._tick)

    def _drain_log(self) -> None:
        if not self._alive:
            return

        lines = []
        try:
            while len(lines) < 40:
                lines.append(self.log_queue.get_nowait())
        except queue.Empty:
            pass

        if lines:
            self.log_widget.configure(state="normal")
            self.log_widget.insert("end", "\n".join(lines) + "\n")
            # trim so it does not grow without bound
            if int(self.log_widget.index("end-1c").split(".")[0]) > 400:
                self.log_widget.delete("1.0", "100.0")
            self.log_widget.see("end")
            self.log_widget.configure(state="disabled")

        self.after(200, self._drain_log)
