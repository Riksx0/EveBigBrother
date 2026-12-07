"""Setup screen: pick emulators, calibrate the zone and start the cameras."""

from __future__ import annotations

import logging
import threading
import tkinter as tk
from dataclasses import replace
from tkinter import messagebox, ttk

import cv2
import requests
from PIL import Image, ImageTk

from . import __version__ as APP_VERSION
from . import config, devices, envfile, paths, probe
from . import system as system_module
from .config import Device, Rect, Settings, Watch
from .ocr import Ocr
from .theme import (
    ACCENT,
    ALERT,
    BG,
    BORDER,
    ERROR,
    FONT,
    MONO,
    MUTED,
    OK,
    PANEL,
    PANEL_ALT,
    TEXT,
    button,
)

log = logging.getLogger(__name__)

CANVAS_W = 672
CANVAS_H = 378


def _center_on(window: tk.Toplevel, parent: tk.Misc) -> None:
    """Center a dialog over the main window."""
    root = parent.winfo_toplevel()
    root.update_idletasks()
    window.update_idletasks()
    x = root.winfo_rootx() + (root.winfo_width() - window.winfo_reqwidth()) // 2
    y = root.winfo_rooty() + (root.winfo_height() - window.winfo_reqheight()) // 3
    window.geometry(f"+{max(0, x)}+{max(0, y)}")


class SetupScreen(tk.Frame):
    def __init__(self, parent: tk.Misc, app) -> None:
        super().__init__(parent, bg=BG)
        self.app = app
        self.settings: Settings = app.settings
        self._status: dict[str, str] = {}
        self._rows: list[tk.Frame] = []
        self._scanning = False
        self._alive = True

        self._build_header()
        self._build_devices()
        self._build_footer()
        self.refresh()

        self.after(250, self._scan)

    def destroy(self) -> None:  # noqa: A003 - same name as tkinter
        self._alive = False
        super().destroy()

    # ------------------------------------------------------------------ UI

    def _build_header(self) -> None:
        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x", padx=14, pady=(12, 2))
        tk.Label(bar, text="EveBigBrother", fg=ACCENT, bg=BG, font=(MONO, 14, "bold")).pack(side="left")
        tk.Label(bar, text="read-only · detection + alerts", fg=MUTED, bg=BG, font=(FONT, 8)).pack(
            side="left", padx=10
        )
        tk.Label(bar, text=f"v{APP_VERSION}", fg=MUTED, bg=BG, font=(MONO, 8)).pack(side="right")

        sub = tk.Frame(self, bg=BG)
        sub.pack(fill="x", padx=14, pady=(0, 6))
        tk.Label(
            sub,
            text="1. connect your emulators   2. calibrate the name list   3. START CAMERAS",
            fg=MUTED,
            bg=BG,
            font=(FONT, 9),
        ).pack(side="left")

    def _build_devices(self) -> None:
        box = tk.Frame(self, bg=PANEL, highlightthickness=1, highlightbackground=BORDER)
        box.pack(fill="both", expand=True, padx=14, pady=4)

        head = tk.Frame(box, bg=PANEL)
        head.pack(fill="x", padx=10, pady=(8, 4))
        tk.Label(head, text="Emulators", fg=TEXT, bg=PANEL, font=(FONT, 10, "bold")).pack(side="left")
        self.scan_button = button(head, "Scan for emulators", self._scan, fg=ACCENT)
        self.scan_button.pack(side="right")
        self.add_button = button(head, "Add manually", self._add_manual)
        self.add_button.pack(side="right", padx=6)

        self.list_frame = tk.Frame(box, bg=PANEL)
        self.list_frame.pack(fill="both", expand=True, padx=6, pady=(0, 8))

        self.hint = tk.Label(
            box,
            text="",
            fg=MUTED,
            bg=PANEL,
            font=(FONT, 8),
            justify="left",
            anchor="w",
            wraplength=640,
        )
        self.hint.pack(fill="x", padx=10, pady=(0, 8))

    def _build_footer(self) -> None:
        footer = tk.Frame(self, bg=BG)
        footer.pack(fill="x", padx=14, pady=(4, 12))

        hook = tk.Frame(footer, bg=BG)
        hook.pack(fill="x", pady=(0, 8))
        tk.Label(hook, text="Discord webhook", fg=MUTED, bg=BG, font=(FONT, 8)).pack(anchor="w")
        line = tk.Frame(hook, bg=BG)
        line.pack(fill="x")
        self.webhook_var = tk.StringVar(value=envfile.webhook())
        self.webhook_entry = tk.Entry(
            line,
            textvariable=self.webhook_var,
            bg="#010409",
            fg=TEXT,
            insertbackground=TEXT,
            relief="flat",
            font=(MONO, 8),
        )
        self.webhook_entry.pack(side="left", fill="x", expand=True, ipady=5)
        self.test_button = button(line, "Test", self._test_webhook)
        self.test_button.pack(side="left", padx=(6, 0))

        start = button(footer, "START CAMERAS", self._start, fg="#0d1117", bg=OK, padx=24)
        start.configure(font=(FONT, 11, "bold"))
        start.pack(fill="x", ipady=6)
        self.start_button = start

        self.footer_status = tk.Label(footer, text="", fg=MUTED, bg=BG, font=(FONT, 8))
        self.footer_status.pack(anchor="w", pady=(6, 0))

    # ----------------------------------------------------------------- list

    def refresh(self) -> None:
        self.settings = self.app.settings
        # destroy every child, including the "No emulators yet" label that is
        # not tracked in self._rows (otherwise each scan stacks another copy)
        for child in self.list_frame.winfo_children():
            child.destroy()
        self._rows.clear()

        if not self.settings.devices:
            tk.Label(
                self.list_frame,
                text="No emulators yet.\nUse “Scan for emulators” or “Add manually”.",
                fg=MUTED,
                bg=PANEL,
                font=(FONT, 9),
                justify="center",
            ).pack(pady=28)
            return

        for device in self.settings.devices:
            self._rows.append(self._device_row(device))

    def _device_row(self, device: Device) -> tk.Frame:
        row = tk.Frame(self.list_frame, bg=PANEL_ALT, highlightthickness=1, highlightbackground=BORDER)
        row.pack(fill="x", pady=3)

        inner = tk.Frame(row, bg=PANEL_ALT)
        inner.pack(fill="x", padx=8, pady=6)

        connected = self._status.get(device.serial, "unknown")
        calibrated = bool(device.watches)
        colour = OK if connected == "connected" and calibrated else ALERT if calibrated else MUTED
        if connected == "offline":
            colour = ERROR

        tk.Label(inner, text="●", fg=colour, bg=PANEL_ALT, font=(MONO, 11)).pack(side="left")

        name_var = tk.StringVar(value=device.name)
        name_entry = tk.Entry(
            inner,
            textvariable=name_var,
            bg=PANEL_ALT,
            fg=TEXT,
            insertbackground=TEXT,
            relief="flat",
            font=(FONT, 9, "bold"),
            width=16,
        )
        name_entry.pack(side="left", padx=(4, 8))

        def rename(*_args, d=device, var=name_var) -> None:
            value = var.get().strip()
            if value:
                d.name = value

        name_var.trace_add("write", rename)

        tk.Label(inner, text=device.serial, fg=MUTED, bg=PANEL_ALT, font=(MONO, 8)).pack(side="left")

        if device.system:
            tk.Label(
                inner,
                text=f"·  system {device.system}",
                fg=ACCENT,
                bg=PANEL_ALT,
                font=(MONO, 8),
            ).pack(side="left", padx=8)

        zone = device.watches[0] if device.watches else None
        zone_text = f"{zone.rows} rows · pitch {zone.pitch:g} px" if zone else "not calibrated"
        tk.Label(inner, text=f"·  {zone_text}", fg=OK if zone else ALERT, bg=PANEL_ALT, font=(MONO, 8)).pack(
            side="left", padx=8
        )

        remove = button(inner, "Remove", lambda: self._remove(device), fg=ERROR, bg=PANEL_ALT, padx=8)
        remove.pack(side="right")
        calibrate = button(
            inner,
            "Calibrate" if not zone else "Recalibrate",
            lambda: self._calibrate(device),
            fg=ACCENT,
            bg=PANEL_ALT,
            padx=8,
        )
        calibrate.pack(side="right", padx=6)

        return row

    # --------------------------------------------------------------- actions

    def _scan(self) -> None:
        if self._scanning or not self._alive:
            return
        self._scanning = True
        self.scan_button.configure(state="disabled", text="Scanning…")
        self.hint.configure(text="scanning for emulators on the ADB server…")

        def work() -> None:
            found = devices.scan()
            self.after(0, lambda: self._scan_done(found))

        threading.Thread(target=work, name="scan-adb", daemon=True).start()

    def _scan_done(self, entries: list[devices.AdbEntry]) -> None:
        if not self._alive:
            return
        self._scanning = False
        self.scan_button.configure(state="normal", text="Scan for emulators")

        self._status.clear()
        for entry in entries:
            if entry.online:
                self._status[entry.serial] = "connected"
            elif entry.state in ("offline", "unauthorized"):
                self._status[entry.serial] = "offline"

        known = {device.serial for device in self.settings.devices}
        moved = devices.reassign_moved(self.settings.devices, entries)
        if moved:
            known.add(moved)
        added = 0
        for entry in entries:
            if entry.online and entry.serial not in known:
                self.settings.devices.append(
                    Device(
                        name=devices.default_name([d.name for d in self.settings.devices]),
                        serial=entry.serial,
                    )
                )
                added += 1

        self.refresh()
        online = sum(1 for state in self._status.values() if state == "connected")
        if online == 0:
            self.hint.configure(
                text=(
                    "No running emulator was found. Open the emulator, enable ADB debugging "
                    "and press “Scan for emulators” again."
                )
            )
        else:
            self.hint.configure(
                text=f"{online} emulator(s) connected."
                + (f" {added} new one(s) added." if added else "")
                + "  Press “Calibrate” on each one and draw a box around the full list of names."
            )

    def _add_manual(self) -> None:
        ManualDialog(self, self.settings, self.refresh)

    def _remove(self, device: Device) -> None:
        if not messagebox.askyesno("Remove emulator", f"Remove “{device.label}” from the list?"):
            return
        self.settings.devices = [d for d in self.settings.devices if d is not device]
        self.refresh()

    def _calibrate(self, device: Device) -> None:
        CalibrationDialog(self, device, self.settings, self.refresh)

    # -------------------------------------------------------------- webhook

    def _test_webhook(self) -> None:
        hook = self.webhook_var.get().strip()
        if not hook.startswith("https://discord.com/api/webhooks/"):
            messagebox.showerror("Webhook", "Paste the full Discord webhook URL.")
            return

        self.test_button.configure(state="disabled", text="Sending…")
        self.footer_status.configure(text="sending test message…", fg=MUTED)

        def work() -> None:
            try:
                response = requests.post(
                    hook,
                    data={"content": "**EveBigBrother** · connection test ✅"},
                    timeout=10,
                )
                ok = response.status_code in (200, 204)
                detail = "" if ok else f"{response.status_code}: {response.text[:160]}"
            except requests.RequestException as exc:
                ok = False
                detail = str(exc)
            self.after(0, lambda: self._test_done(ok, detail))

        threading.Thread(target=work, name="test-webhook", daemon=True).start()

    def _test_done(self, ok: bool, detail: str) -> None:
        if not self._alive:
            return
        self.test_button.configure(state="normal", text="Test")
        if ok:
            self.footer_status.configure(text="✓ message sent; check your Discord channel", fg=OK)
        else:
            self.footer_status.configure(text=f"✗ could not send: {detail}", fg=ERROR)

    # ---------------------------------------------------------------- start

    def _start(self) -> None:
        if not self.settings.devices:
            messagebox.showerror("No emulators", "Add at least one emulator before starting.")
            return

        missing = [d.label for d in self.settings.devices if not d.watches]
        if missing:
            messagebox.showerror(
                "Not calibrated",
                "These emulators have no zone drawn:\n\n"
                + "\n".join(f"· {name}" for name in missing)
                + "\n\nPress “Calibrate” on each one.",
            )
            return

        hook = self.webhook_var.get().strip()
        if hook and not hook.startswith("https://discord.com/api/webhooks/"):
            messagebox.showerror("Webhook", "The webhook URL does not look valid.")
            return
        if not hook and not messagebox.askyesno(
            "No webhook",
            "No webhook configured.\n\nThe program will detect changes and show them on "
            "screen, but it will not send alerts to Discord.\n\nStart anyway?",
        ):
            return

        # save names/zones and the webhook for next time
        try:
            envfile.write_webhook(hook)
        except OSError as exc:
            log.warning("could not save the webhook: %s", exc)
        try:
            saved = config.save(self.settings, self.app.config_path)
            log.info("configuration saved to %s", saved)
        except OSError as exc:
            messagebox.showerror("Configuration", f"Could not save the configuration:\n{exc}")
            return

        self.footer_status.configure(text="starting cameras…", fg=MUTED)
        self.update_idletasks()
        self.app.start_cameras(self.settings, hook)


class ManualDialog(tk.Toplevel):
    def __init__(self, parent: SetupScreen, settings: Settings, on_saved) -> None:
        super().__init__(parent)
        self.settings = settings
        self.on_saved = on_saved
        self.title("Add emulator")
        self.configure(bg=BG)
        self.resizable(False, False)
        self.transient(parent.winfo_toplevel())

        body = tk.Frame(self, bg=BG)
        body.pack(padx=16, pady=14, fill="both", expand=True)

        tk.Label(body, text="ADB serial", fg=MUTED, bg=BG, font=(FONT, 8)).grid(row=0, column=0, sticky="w")
        self.serial_var = tk.StringVar(value="127.0.0.1:")
        serial = tk.Entry(
            body,
            textvariable=self.serial_var,
            bg="#010409",
            fg=TEXT,
            insertbackground=TEXT,
            relief="flat",
            font=(MONO, 9),
            width=32,
        )
        serial.grid(row=1, column=0, columnspan=2, sticky="we", ipady=5, pady=(2, 10))

        tk.Label(body, text="Name", fg=MUTED, bg=BG, font=(FONT, 8)).grid(row=2, column=0, sticky="w")
        self.name_var = tk.StringVar(value=devices.default_name([d.name for d in settings.devices]))
        name = tk.Entry(
            body,
            textvariable=self.name_var,
            bg="#010409",
            fg=TEXT,
            insertbackground=TEXT,
            relief="flat",
            font=(FONT, 9),
            width=32,
        )
        name.grid(row=3, column=0, columnspan=2, sticky="we", ipady=5, pady=(2, 10))

        self.status = tk.Label(body, text="", fg=MUTED, bg=BG, font=(FONT, 8), wraplength=360, justify="left")
        self.status.grid(row=4, column=0, columnspan=2, sticky="w", pady=(0, 8))

        test = button(body, "Test connection", self._test, fg=ACCENT)
        test.grid(row=5, column=0, sticky="w")
        actions = tk.Frame(body, bg=BG)
        actions.grid(row=5, column=1, sticky="e")
        button(actions, "Cancel", self.destroy).pack(side="left", padx=4)
        self.add = button(actions, "Add", self._add, fg=OK)
        self.add.pack(side="left")

        self.bind("<Return>", lambda _e: self._add())
        self.bind("<Escape>", lambda _e: self.destroy())
        _center_on(self, parent)
        self.after(50, self._grab)

    def _grab(self) -> None:
        try:
            self.grab_set()
        except tk.TclError:
            pass

    def _serial(self) -> str:
        return self.serial_var.get().strip()

    def _test(self) -> None:
        serial = self._serial()
        if not serial:
            return
        self.status.configure(text="testing…", fg=MUTED)

        def work() -> None:
            result = devices.grab_frame(serial)
            detail = f"OK · {result.frame.shape[1]}x{result.frame.shape[0]}" if result.ok else result.error
            self.after(0, lambda: self.status.configure(text=detail, fg=OK if result.ok else ERROR))

        threading.Thread(target=work, daemon=True).start()

    def _add(self) -> None:
        serial = self._serial()
        name = self.name_var.get().strip()
        if not serial:
            self.status.configure(text="type the ADB serial", fg=ERROR)
            return
        if any(d.serial == serial for d in self.settings.devices):
            self.status.configure(text="that serial is already in the list", fg=ALERT)
            return
        self.settings.devices.append(Device(name=name or serial, serial=serial))
        self.on_saved()
        self.destroy()


class CalibrationDialog(tk.Toplevel):
    def __init__(self, parent: SetupScreen, device: Device, settings: Settings, on_saved) -> None:
        super().__init__(parent)
        self.device = device
        self.settings = settings
        self.on_saved = on_saved
        self.frame = None
        self.photo: ImageTk.PhotoImage | None = None
        self.calibration: probe.Calibration | None = None
        self.scale = 1.0
        self._drag_start: tuple[float, float] | None = None
        self._drag_id: int | None = None
        self._rect: Rect | None = None
        self.system = device.system
        self.system_rect: Rect | None = device.system_zone
        self.mode = "ships"
        self._temp_ocr: Ocr | None = None

        self.title(f"Calibrate · {device.label}")
        self.configure(bg=BG)
        self.resizable(False, False)
        self.transient(parent.winfo_toplevel())

        self._build()
        _center_on(self, parent)
        self._capture()

    def _build(self) -> None:
        body = tk.Frame(self, bg=BG)
        body.pack(padx=12, pady=10, fill="both", expand=True)

        head = tk.Frame(body, bg=BG)
        head.pack(fill="x", pady=(0, 6))
        tk.Label(head, text=self.device.label, fg=TEXT, bg=BG, font=(FONT, 10, "bold")).pack(side="left")
        tk.Label(head, text=self.device.serial, fg=MUTED, bg=BG, font=(MONO, 8)).pack(side="left", padx=8)

        mode = tk.Frame(body, bg=BG)
        mode.pack(fill="x", pady=(0, 6))
        tk.Label(mode, text="draw:", fg=MUTED, bg=BG, font=(FONT, 8)).pack(side="left")
        self.mode_var = tk.StringVar(value="ships")
        for value, text in (("ships", "Ship list"), ("system", "System label")):
            tk.Radiobutton(
                mode,
                text=text,
                variable=self.mode_var,
                value=value,
                command=self._set_mode,
                bg=BG,
                fg=TEXT,
                selectcolor=PANEL,
                activebackground=BG,
                activeforeground=TEXT,
                font=(FONT, 8),
                highlightthickness=0,
                bd=0,
            ).pack(side="left", padx=(8, 0))

        self.canvas = tk.Canvas(body, width=CANVAS_W, height=CANVAS_H, bg="#000000", highlightthickness=0)
        self.canvas.pack()
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._motion)
        self.canvas.bind("<ButtonRelease-1>", self._release)

        self.info = tk.Label(
            body,
            text="open the player list in the emulator and wait for the capture…",
            fg=MUTED,
            bg=BG,
            font=(FONT, 9),
            justify="left",
            anchor="w",
            wraplength=CANVAS_W,
        )
        self.info.pack(fill="x", pady=(6, 2))

        tools = tk.Frame(body, bg=BG)
        tools.pack(fill="x", pady=(4, 0))
        self.refresh_button = button(tools, "Refresh capture", self._capture, fg=ACCENT)
        self.refresh_button.pack(side="left")

        tk.Label(tools, text="copy zone from", fg=MUTED, bg=BG, font=(FONT, 8)).pack(side="left", padx=(14, 4))
        self.copy_var = tk.StringVar(value="")
        self.copy_box = ttk.Combobox(tools, textvariable=self.copy_var, state="readonly", width=18)
        self.copy_box.pack(side="left")
        self.copy_box.bind("<<ComboboxSelected>>", self._copy_zone)
        self._fill_copy_list()

        tune = tk.Frame(body, bg=BG)
        tune.pack(fill="x", pady=(6, 0))
        tk.Label(tune, text="pitch", fg=MUTED, bg=BG, font=(FONT, 8)).pack(side="left")
        self.pitch_var = tk.StringVar(value="")
        self.pitch_box = ttk.Spinbox(
            tune,
            from_=20,
            to=220,
            increment=1,
            width=6,
            textvariable=self.pitch_var,
            command=self._tune,
        )
        self.pitch_box.pack(side="left", padx=(4, 12))
        self.pitch_box.bind("<Return>", self._tune)
        self.pitch_box.bind("<FocusOut>", self._tune)
        tk.Label(tune, text="rows", fg=MUTED, bg=BG, font=(FONT, 8)).pack(side="left")
        self.rows_var = tk.StringVar(value="")
        self.rows_box = ttk.Spinbox(
            tune,
            from_=1,
            to=24,
            increment=1,
            width=4,
            textvariable=self.rows_var,
            command=self._tune,
        )
        self.rows_box.pack(side="left", padx=4)
        self.rows_box.bind("<Return>", self._tune)
        self.rows_box.bind("<FocusOut>", self._tune)
        self.pitch_box.configure(state="disabled")
        self.rows_box.configure(state="disabled")

        actions = tk.Frame(body, bg=BG)
        actions.pack(fill="x", pady=(10, 0))
        self.empty_button = button(actions, "Empty list", self._estimate, fg=ACCENT)
        self.empty_button.configure(state="disabled")
        self.empty_button.pack(side="left")
        button(actions, "Cancel", self.destroy).pack(side="right")
        self.save_button = button(actions, "Use this zone", self._save, fg=OK)
        self.save_button.configure(state="disabled")
        self.save_button.pack(side="right", padx=6)

    def _fill_copy_list(self) -> None:
        names = [d.name for d in self.settings.devices if d is not self.device and d.watches]
        self.copy_box.configure(values=names)
        if not names:
            self.copy_box.configure(state="disabled")

    def _capture(self) -> None:
        self.refresh_button.configure(state="disabled", text="Capturing…")
        self.info.configure(text="capturing emulator screen…", fg=MUTED)

        def work() -> None:
            result = devices.grab_frame(self.device.serial)
            self.after(0, lambda: self._show(result))

        threading.Thread(target=work, name=f"calib-{self.device.serial}", daemon=True).start()

    def _show(self, result: devices.GrabResult) -> None:
        self.refresh_button.configure(state="normal", text="Refresh capture")
        if not result.ok:
            self.info.configure(
                text=f"could not capture: {result.error}\nCheck that the emulator is running.", fg=ERROR
            )
            return

        self.frame = result.frame
        height, width = self.frame.shape[:2]
        self.scale = min(CANVAS_W / width, CANVAS_H / height)
        image = cv2.cvtColor(self.frame, cv2.COLOR_BGR2RGB)
        image = cv2.resize(image, (int(width * self.scale), int(height * self.scale)))
        self.photo = ImageTk.PhotoImage(Image.fromarray(image))
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, image=self.photo, anchor="nw")
        self.info.configure(text=self._instructions(), fg=MUTED)
        self._rect = None
        self.calibration = None
        self.empty_button.configure(state="disabled")
        self.pitch_var.set("")
        self.rows_var.set("")
        self.pitch_box.configure(state="disabled")
        self.rows_box.configure(state="disabled")
        self.save_button.configure(state="normal" if self.system_rect else "disabled")
        self._draw_calibration()

    def _instructions(self) -> str:
        if self.mode == "system":
            return (
                "draw a box around the system label (for example “Jita 0.9”).\n"
                "Only the top line is read, so the constellation below is ignored."
            )
        return (
            "draw a box covering the name list (including empty slots).\n"
            "No ships? Press “Empty list” after drawing to estimate the rows."
        )

    def _set_mode(self) -> None:
        self.mode = self.mode_var.get()
        self.info.configure(text=self._instructions(), fg=MUTED)
        self._draw_calibration()

    # --------------------------------------------------------------- drawing

    def _to_frame(self, x: float, y: float) -> tuple[int, int]:
        return int(round(x / self.scale)), int(round(y / self.scale))

    def _press(self, event) -> None:
        if self.frame is None:
            self.info.configure(text="wait for the capture to finish before drawing…", fg=ALERT)
            return
        self._drag_start = (event.x, event.y)
        if self._drag_id is not None:
            self.canvas.delete(self._drag_id)
        self.canvas.delete("grid")
        self._drag_id = self.canvas.create_rectangle(
            event.x, event.y, event.x, event.y, outline=ACCENT, width=2
        )

    def _motion(self, event) -> None:
        if self._drag_start is None or self._drag_id is None:
            return
        x0, y0 = self._drag_start
        self.canvas.coords(self._drag_id, x0, y0, event.x, event.y)

    def _release(self, event) -> None:
        if self._drag_start is None:
            return
        x0, y0 = self._drag_start
        self._drag_start = None
        left, right = sorted((x0, event.x))
        top, bottom = sorted((y0, event.y))
        if right - left < 8 or bottom - top < 6:
            self.info.configure(text="the box is too small; drag over the name list", fg=ALERT)
            return

        fx1, fy1 = self._to_frame(left, top)
        fx2, fy2 = self._to_frame(right, bottom)
        if self.mode == "system":
            self._set_system((fx1, fy1, fx2, fy2))
            return

        self._rect = (fx1, fy1, fx2, fy2)
        self.empty_button.configure(state="normal")

        calibration = probe.calibrate(self.frame, self._rect)
        # A tall box with a single band is usually the header or the
        # "NO SEARCH RESULTS" placeholder, not a real row: estimate the grid.
        if (
            calibration is not None
            and calibration.watch.rows <= 2
            and (fy2 - fy1) > calibration.watch.pitch * 2.5
        ):
            calibration = self._estimated()
        if calibration is None:
            calibration = self._estimated()
            if calibration is None:
                self.info.configure(
                    text="that box is too small; drag it over the name list", fg=ALERT
                )
                self.save_button.configure(state="disabled")
                return

        self._set_calibration(calibration)

    def _draw_calibration(self) -> None:
        self.canvas.delete("grid")
        if self.calibration is not None:
            watch = self.calibration.watch
            for top, bottom in self.calibration.bands:
                self.canvas.create_rectangle(
                    watch.x[0] * self.scale,
                    top * self.scale,
                    watch.x[1] * self.scale,
                    bottom * self.scale,
                    outline=OK,
                    width=2,
                    tags="grid",
                )
            self.canvas.create_rectangle(
                watch.x[0] * self.scale,
                watch.y * self.scale,
                watch.x[1] * self.scale,
                (watch.y + watch.pitch * watch.rows) * self.scale,
                outline=ALERT,
                width=2,
                dash=(4, 3),
                tags="grid",
            )

        if self.system_rect is not None:
            x1, y1, x2, y2 = self.system_rect
            self.canvas.create_rectangle(
                x1 * self.scale,
                y1 * self.scale,
                x2 * self.scale,
                y2 * self.scale,
                outline=ACCENT,
                width=2,
                dash=(2, 2),
                tags="grid",
            )
            self.canvas.create_text(
                x1 * self.scale + 3,
                y1 * self.scale + 2,
                text=f"system: {self.system or '…'}",
                fill=ACCENT,
                anchor="nw",
                font=(MONO, 8),
                tags="grid",
            )

    def _set_system(self, rect: Rect) -> None:
        self.system_rect = rect
        error = ""
        try:
            self.system = system_module.read_system(self.frame, rect, self._ocr())
        except Exception as exc:  # noqa: BLE001 - show the error instead of crashing
            log.exception("could not read the system label")
            self.system = ""
            error = str(exc)
        self._draw_calibration()
        if self.system:
            self.info.configure(
                text=f"system: “{self.system}” · this will name the emulator", fg=OK
            )
        elif error:
            self.info.configure(text=f"could not read the system label: {error}", fg=ALERT)
        else:
            self.info.configure(
                text="could not read the system label; draw it again or check the box.", fg=ALERT
            )
        self.save_button.configure(state="normal")

    def _ocr(self) -> Ocr:
        if self.app.ocr is not None:
            return self.app.ocr
        if self._temp_ocr is None:
            self._temp_ocr = Ocr(paths.tessdata_dir(), workers=1)
        return self._temp_ocr

    def _set_calibration(self, calibration: probe.Calibration) -> None:
        self.calibration = calibration
        watch = calibration.watch
        self.pitch_var.set(f"{watch.pitch:g}")
        self.rows_var.set(str(watch.rows))
        self.pitch_box.configure(state="normal")
        self.rows_box.configure(state="normal")
        self._draw_calibration()
        self._update_info()
        self.save_button.configure(state="normal")

    def _update_info(self) -> None:
        if self.calibration is None:
            return
        watch = self.calibration.watch
        extra = ""
        colour = OK
        if self.calibration.estimated:
            extra = "  ·  estimated grid (empty list): adjust pitch/rows if needed"
            colour = ALERT
        elif (
            watch.rows == 1
            and self._rect is not None
            and (self._rect[3] - self._rect[1]) > watch.pitch * 2.5
        ):
            extra = "  ·  only one row found; if the list is empty press “Empty list”"
            colour = ALERT
        elif watch.rows > 10 or watch.pitch < 30:
            extra = "  ·  check the box: it seems to include other areas"
            colour = ALERT
        self.info.configure(
            text=(
                f"✓ {watch.rows} rows · pitch {watch.pitch:g} px · "
                f"x {watch.x[0]}..{watch.x[1]} · y {watch.y}{extra}"
            ),
            fg=colour,
        )

    def _tune(self, _event=None) -> None:
        if self.calibration is None:
            return
        try:
            pitch = float(self.pitch_var.get().replace(",", "."))
            rows = int(self.rows_var.get())
        except ValueError:
            return
        pitch = max(20.0, min(220.0, pitch))
        rows = max(1, min(24, rows))
        watch = replace(
            self.calibration.watch,
            pitch=round(pitch, 1),
            rows=rows,
            row_height=probe.row_height_for(pitch),
        )
        self.calibration = replace(self.calibration, watch=watch)
        self.pitch_var.set(f"{watch.pitch:g}")
        self.rows_var.set(str(watch.rows))
        self._draw_calibration()
        self._update_info()

    def _default_pitch(self) -> float | None:
        watch = next((w for w in self.device.watches if w.name == "ships"), None)
        if watch is None and self.device.watches:
            watch = self.device.watches[0]
        return watch.pitch if watch is not None else None

    def _estimated(self) -> probe.Calibration | None:
        if self.frame is None or self._rect is None:
            return None
        return probe.estimate(self.frame, self._rect, pitch=self._default_pitch())

    def _estimate(self) -> None:
        if self._rect is None:
            self.info.configure(text="draw a box around the list first", fg=ALERT)
            return
        calibration = self._estimated()
        if calibration is None:
            self.info.configure(text="that box is too small; drag it over the name list", fg=ALERT)
            return
        self._set_calibration(calibration)

    # ------------------------------------------------------------------ save

    def _copy_zone(self, _event=None) -> None:
        name = self.copy_var.get()
        source = next((d for d in self.settings.devices if d.name == name), None)
        if source is None or not source.watches:
            return

        watch = replace(source.watches[0])
        if self.frame is not None:
            height, width = self.frame.shape[:2]
            fits = watch.x[1] <= width and watch.y + watch.pitch * watch.rows <= height
            if not fits:
                self.info.configure(
                    text=f"warning: the zone for “{name}” is outside this screen; check it", fg=ALERT
                )
                return

        self._rect = None
        self._set_calibration(probe.Calibration(watch=watch, bands=[]))
        self.info.configure(text=f"zone copied from “{name}” ({watch.rows} rows). Press “Use this zone”.", fg=OK)

    def _apply(self, watch: Watch) -> None:
        for index, existing in enumerate(self.device.watches):
            if existing.name == watch.name:
                self.device.watches[index] = watch
                return
        self.device.watches.append(watch)

    def _save(self) -> None:
        if self.calibration is None and self.system_rect is None:
            return
        if self.calibration is not None:
            self._apply(self.calibration.watch)
        if self.system_rect is not None:
            self.device.system_zone = self.system_rect
        if self.system:
            self.device.system = self.system
        if self.frame is not None:
            # remember the resolution these coordinates were measured at so
            # the engine can scale them if the emulator changes size later
            height, width = self.frame.shape[:2]
            self.device.calibrated_size = (width, height)
            self.settings.framebuffer = (width, height)
        self.on_saved()
        self.destroy()

    def destroy(self) -> None:  # noqa: A003 - same name as tkinter
        if self._temp_ocr is not None:
            self._temp_ocr.close()
            self._temp_ocr = None
        super().destroy()
