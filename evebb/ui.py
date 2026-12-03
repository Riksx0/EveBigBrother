"""Dashboard: estado en vivo de cada dispositivo con preview y animacion."""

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
from .engine import DeviceState, Engine
from .overlay import Overlay

log = logging.getLogger(__name__)

BG = "#0d1117"
PANEL = "#161b22"
TEXT = "#c9d1d9"
MUTED = "#7d8590"
OK = "#3fb950"
ALERT = "#d29922"
ERROR = "#f85149"
ACCENT = "#58a6ff"

STATUS_COLOR = {
    "ok": OK,
    "alerta": ALERT,
    "sin conexion": ERROR,
    "iniciando": MUTED,
}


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
    def __init__(self, parent: tk.Misc, state: DeviceState, watches: list[Watch], fb: tuple[int, int]):
        super().__init__(parent, bg=PANEL, highlightthickness=2, highlightbackground="#30363d")
        self.watches = watches
        self.fb = fb
        self._photo: ImageTk.PhotoImage | None = None
        self._last_captures = -1
        self._phase = 0.0

        header = tk.Frame(self, bg=PANEL)
        header.pack(fill="x", padx=10, pady=(8, 2))
        self.dot = tk.Label(header, text="●", fg=MUTED, bg=PANEL, font=("Consolas", 12))
        self.dot.pack(side="left")
        tk.Label(header, text=state.name, fg=TEXT, bg=PANEL, font=("Segoe UI", 10, "bold")).pack(
            side="left", padx=6
        )
        self.meta = tk.Label(header, text=state.serial, fg=MUTED, bg=PANEL, font=("Consolas", 8))
        self.meta.pack(side="left")
        self.status = tk.Label(header, text="iniciando", fg=MUTED, bg=PANEL, font=("Consolas", 9))
        self.status.pack(side="right")

        body = tk.Frame(self, bg=PANEL)
        body.pack(fill="x", padx=10, pady=(0, 8))

        self.preview = tk.Label(body, bg="#000000", width=260, height=146)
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

        # el borde late: mas brillante cuando hay alerta reciente
        glow = int(60 + 195 * (0.5 + 0.5 * math.sin(phase * math.tau)))
        border = colour if state.status in ("alerta",) else f"#{glow // 4:02x}{glow // 3:02x}{glow // 2:02x}"
        self.configure(highlightbackground=border)

        self.dot.configure(fg=colour)
        self.status.configure(text=state.status, fg=colour)
        self.stats.configure(
            text=(
                f"capturas   {state.captures}\n"
                f"fps        {state.fps:.2f}\n"
                f"errores    {state.errors}\n"
                f"alertas    {state.last_alert and 'reciente' or '—'}"
            )
        )
        self.rows_label.configure(text="\n".join(state.rows[:9]) or "—")

        if state.preview is not None and state.captures != self._last_captures:
            self._last_captures = state.captures
            self._set_preview(state.preview, colour)

    def _set_preview(self, frame, colour: str) -> None:
        image = frame.copy()
        scale_x = image.shape[1] / self.fb[0]
        scale_y = image.shape[0] / self.fb[1]
        bgr = _hex_to_bgr(colour)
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


def _hex_to_bgr(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    r, g, b = (int(value[i : i + 2], 16) for i in (0, 2, 4))
    return b, g, r


class Dashboard:
    def __init__(
        self,
        settings: Settings,
        engine: Engine,
        stop: threading.Event,
        log_queue: queue.Queue[str],
        ocr,
        notifier,
    ) -> None:
        self.settings = settings
        self.engine = engine
        self.stop = stop
        self.log_queue = log_queue
        self.ocr = ocr
        self.notifier = notifier
        self.phase = 0.0
        self._index = 0
        self._overlays: list[Overlay] = []
        self._overlay_tick = 0

        self.root = tk.Tk()
        self.root.title("Eve Big Brother")
        self.root.configure(bg=BG)
        self.root.geometry("720x820")
        try:
            self.root.iconphoto(True, tk.PhotoImage(file="icon.png"))
        except tk.TclError:
            pass

        self._build_header()
        self._build_cards()
        self._build_log()

        self.root.protocol("WM_DELETE_WINDOW", self.stop_all)

    # ------------------------------------------------------------------ UI

    def _build_header(self) -> None:
        bar = tk.Frame(self.root, bg=BG)
        bar.pack(fill="x", padx=12, pady=(10, 4))

        tk.Label(bar, text="EVE BIG BROTHER", fg=ACCENT, bg=BG, font=("Consolas", 13, "bold")).pack(
            side="left"
        )
        tk.Label(
            bar, text="solo lectura · deteccion + alertas", fg=MUTED, bg=BG, font=("Segoe UI", 8)
        ).pack(side="left", padx=10)

        self.overlay_var = tk.BooleanVar(value=self.settings.overlay)
        ttk.Checkbutton(
            bar, text="overlay", variable=self.overlay_var, command=self._toggle_overlay
        ).pack(side="right")

        self.stop_button = tk.Button(
            bar, text="Detener", command=self.stop_all, bg=PANEL, fg=ERROR, relief="flat", padx=10
        )
        self.stop_button.pack(side="right", padx=6)

    def _build_cards(self) -> None:
        container = tk.Frame(self.root, bg=BG)
        container.pack(fill="both", expand=True, padx=12, pady=4)

        self.canvas = tk.Canvas(container, bg=BG, highlightthickness=0)
        scroll = ttk.Scrollbar(container, orient="vertical", command=self.canvas.yview)
        self.inner = tk.Frame(self.canvas, bg=BG)
        self.inner.bind(
            "<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        )
        self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=scroll.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.canvas.bind_all("<MouseWheel>", lambda e: self.canvas.yview_scroll(int(-e.delta / 120), "units"))

        snapshot = self.engine.snapshot()
        self.cards: dict[str, DeviceCard] = {}
        for device in self.settings.devices:
            if not device.enabled:
                continue
            state = snapshot[device.name]
            card = DeviceCard(self.inner, state, device.watches, self.settings.framebuffer)
            card.pack(fill="x", pady=4)
            self.cards[device.name] = card

    def _build_log(self) -> None:
        frame = tk.Frame(self.root, bg=BG)
        frame.pack(fill="x", padx=12, pady=(0, 10))
        tk.Label(frame, text="log", fg=MUTED, bg=BG, font=("Consolas", 8)).pack(anchor="w")
        self.log_widget = tk.Text(
            frame, height=8, bg="#010409", fg=MUTED, relief="flat", font=("Consolas", 8), wrap="none"
        )
        self.log_widget.pack(fill="x")
        self.log_widget.configure(state="disabled")

    # ------------------------------------------------------------- acciones

    def _toggle_overlay(self) -> None:
        if not self.overlay_var.get():
            for overlay in self._overlays:
                overlay.destroy()
            self._overlays.clear()
            return

        for device in self.settings.devices:
            if not device.enabled or not device.window_title:
                log.warning("overlay: '%s' no tiene window_title configurado", device.name)
                continue
            self._overlays.append(
                Overlay(self.root, device, device.watches, self.settings.framebuffer)
            )

    def stop_all(self) -> None:
        log.info("deteniendo...")
        self.stop.set()
        for overlay in self._overlays:
            overlay.destroy()
        self._overlays.clear()
        self.root.after(300, self.root.destroy)

    # ----------------------------------------------------------- bucle UI

    def run(self) -> None:
        self._tick()
        self._drain_log()
        self.root.mainloop()

    def _tick(self) -> None:
        if self.stop.is_set():
            return

        self.phase = (self.phase + 0.12) % 1.0
        snapshot = self.engine.snapshot()

        names = list(self.cards)
        if names:
            # refresco rotatorio: reparte el presupuesto de UI entre dispositivos
            name = names[self._index % len(names)]
            self._index += 1
            self.cards[name].update_state(snapshot[name], self.phase)
            for other in names:
                if other != name:
                    self.cards[other].update_state(snapshot[other], self.phase)

        if self._overlays:
            self._overlay_tick += 1
            if self._overlay_tick % 3 == 0:
                for overlay in self._overlays:
                    try:
                        overlay.update(math.sin(self.phase * math.tau))
                    except Exception as exc:  # noqa: BLE001
                        log.debug("overlay fallo: %s", exc)

        self.root.after(100, self._tick)

    def _drain_log(self) -> None:
        lines = []
        try:
            while len(lines) < 40:
                lines.append(self.log_queue.get_nowait())
        except queue.Empty:
            pass

        if lines:
            self.log_widget.configure(state="normal")
            self.log_widget.insert("end", "\n".join(lines) + "\n")
            # recorta para no crecer sin limite
            if int(self.log_widget.index("end-1c").split(".")[0]) > 400:
                self.log_widget.delete("1.0", "100.0")
            self.log_widget.see("end")
            self.log_widget.configure(state="disabled")

        self.root.after(200, self._drain_log)
