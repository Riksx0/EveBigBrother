"""Pantalla de inicio: elegir emuladores, calibrar la zona y arrancar camaras."""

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
from . import config, devices, envfile, probe
from .config import Device, Settings, Watch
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

# puertos habituales de emuladores conocidos; se prueban en segundo plano
COMMON_PORTS = (5585, 5555, 5557, 21503, 62001, 62025, 62026)

CANVAS_W = 672
CANVAS_H = 378


def _center_on(window: tk.Toplevel, parent: tk.Misc) -> None:
    """Coloca un dialogo centrado sobre la ventana principal."""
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

    def destroy(self) -> None:  # noqa: A003 - mismo nombre que tkinter
        self._alive = False
        super().destroy()

    # ------------------------------------------------------------------ UI

    def _build_header(self) -> None:
        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x", padx=14, pady=(12, 2))
        tk.Label(bar, text="EveBigBrother", fg=ACCENT, bg=BG, font=(MONO, 14, "bold")).pack(side="left")
        tk.Label(bar, text="solo lectura · deteccion + alertas", fg=MUTED, bg=BG, font=(FONT, 8)).pack(
            side="left", padx=10
        )
        tk.Label(bar, text=f"v{APP_VERSION}", fg=MUTED, bg=BG, font=(MONO, 8)).pack(side="right")

        sub = tk.Frame(self, bg=BG)
        sub.pack(fill="x", padx=14, pady=(0, 6))
        tk.Label(
            sub,
            text="1. conecta tus emuladores   2. calibra la lista de nombres   3. START CAMERAS",
            fg=MUTED,
            bg=BG,
            font=(FONT, 9),
        ).pack(side="left")

    def _build_devices(self) -> None:
        box = tk.Frame(self, bg=PANEL, highlightthickness=1, highlightbackground=BORDER)
        box.pack(fill="both", expand=True, padx=14, pady=4)

        head = tk.Frame(box, bg=PANEL)
        head.pack(fill="x", padx=10, pady=(8, 4))
        tk.Label(head, text="Emuladores", fg=TEXT, bg=PANEL, font=(FONT, 10, "bold")).pack(side="left")
        self.scan_button = button(head, "Buscar emuladores", self._scan, fg=ACCENT)
        self.scan_button.pack(side="right")
        self.add_button = button(head, "Añadir manual", self._add_manual)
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
        tk.Label(hook, text="Webhook de Discord", fg=MUTED, bg=BG, font=(FONT, 8)).pack(anchor="w")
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
        self.test_button = button(line, "Probar", self._test_webhook)
        self.test_button.pack(side="left", padx=(6, 0))

        start = button(footer, "START CAMERAS", self._start, fg="#0d1117", bg=OK, padx=24)
        start.configure(font=(FONT, 11, "bold"))
        start.pack(fill="x", ipady=6)
        self.start_button = start

        self.footer_status = tk.Label(footer, text="", fg=MUTED, bg=BG, font=(FONT, 8))
        self.footer_status.pack(anchor="w", pady=(6, 0))

    # ------------------------------------------------------------- listado

    def refresh(self) -> None:
        self.settings = self.app.settings
        for row in self._rows:
            row.destroy()
        self._rows.clear()

        if not self.settings.devices:
            tk.Label(
                self.list_frame,
                text="Todavía no hay emuladores.\nUsa «Buscar emuladores» o «Añadir manual».",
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

        connected = self._status.get(device.serial, "desconocido")
        calibrated = bool(device.watches)
        colour = OK if connected == "conectado" and calibrated else ALERT if calibrated else MUTED
        if connected == "sin conexion":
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

        zone = device.watches[0] if device.watches else None
        zone_text = f"{zone.rows} filas · paso {zone.pitch:g} px" if zone else "sin calibrar"
        tk.Label(inner, text=f"·  {zone_text}", fg=OK if zone else ALERT, bg=PANEL_ALT, font=(MONO, 8)).pack(
            side="left", padx=8
        )

        remove = button(inner, "Quitar", lambda: self._remove(device), fg=ERROR, bg=PANEL_ALT, padx=8)
        remove.pack(side="right")
        calibrate = button(
            inner,
            "Calibrar" if not zone else "Recalibrar",
            lambda: self._calibrate(device),
            fg=ACCENT,
            bg=PANEL_ALT,
            padx=8,
        )
        calibrate.pack(side="right", padx=6)

        return row

    # ------------------------------------------------------------- acciones

    def _scan(self) -> None:
        if self._scanning or not self._alive:
            return
        self._scanning = True
        self.scan_button.configure(state="disabled", text="Buscando…")
        self.hint.configure(text="buscando emuladores en el servidor ADB…")

        def work() -> None:
            entries = devices.list_devices()
            online = {entry.serial for entry in entries if entry.online}
            for port in COMMON_PORTS:
                serial = f"127.0.0.1:{port}"
                if serial in online:
                    continue
                devices.connect(serial, timeout=0.8)
            found = devices.list_devices()
            self.after(0, lambda: self._scan_done(found))

        threading.Thread(target=work, name="scan-adb", daemon=True).start()

    def _scan_done(self, entries: list[devices.AdbEntry]) -> None:
        if not self._alive:
            return
        self._scanning = False
        self.scan_button.configure(state="normal", text="Buscar emuladores")

        self._status.clear()
        for entry in entries:
            if entry.online:
                self._status[entry.serial] = "conectado"
            elif entry.state in ("offline", "unauthorized"):
                self._status[entry.serial] = "sin conexion"

        known = {device.serial for device in self.settings.devices}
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
        online = sum(1 for state in self._status.values() if state == "conectado")
        if online == 0:
            self.hint.configure(
                text=(
                    "No se encontró ningún emulador encendido. Abre el emulador, activa la depuración ADB "
                    "y vuelve a pulsar «Buscar emuladores»."
                )
            )
        else:
            self.hint.configure(
                text=f"{online} emulador(es) conectado(s)."
                + (f" Se añadieron {added} nuevo(s)." if added else "")
                + "  Pulsa «Calibrar» en cada uno y dibuja un recuadro sobre la lista completa de nombres."
            )

    def _add_manual(self) -> None:
        ManualDialog(self, self.settings, self.refresh)

    def _remove(self, device: Device) -> None:
        if not messagebox.askyesno("Quitar emulador", f"¿Quitar «{device.name}» de la lista?"):
            return
        self.settings.devices = [d for d in self.settings.devices if d is not device]
        self.refresh()

    def _calibrate(self, device: Device) -> None:
        CalibrationDialog(self, device, self.settings, self.refresh)

    # -------------------------------------------------------------- webhook

    def _test_webhook(self) -> None:
        hook = self.webhook_var.get().strip()
        if not hook.startswith("https://discord.com/api/webhooks/"):
            messagebox.showerror("Webhook", "Pega la URL completa del webhook de Discord.")
            return

        self.test_button.configure(state="disabled", text="Enviando…")
        self.footer_status.configure(text="enviando mensaje de prueba…", fg=MUTED)

        def work() -> None:
            try:
                response = requests.post(
                    hook,
                    data={"content": "**EveBigBrother** · prueba de conexión ✅"},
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
        self.test_button.configure(state="normal", text="Probar")
        if ok:
            self.footer_status.configure(text="✓ mensaje enviado; revisa tu canal de Discord", fg=OK)
        else:
            self.footer_status.configure(text=f"✗ no se pudo enviar: {detail}", fg=ERROR)

    # ---------------------------------------------------------------- start

    def _start(self) -> None:
        if not self.settings.devices:
            messagebox.showerror("Sin emuladores", "Añade al menos un emulador antes de arrancar.")
            return

        missing = [d.name for d in self.settings.devices if not d.watches]
        if missing:
            messagebox.showerror(
                "Falta calibrar",
                "Estos emuladores no tienen zona dibujada:\n\n"
                + "\n".join(f"· {name}" for name in missing)
                + "\n\nPulsa «Calibrar» en cada uno.",
            )
            return

        hook = self.webhook_var.get().strip()
        if hook and not hook.startswith("https://discord.com/api/webhooks/"):
            messagebox.showerror("Webhook", "La URL del webhook no parece válida.")
            return
        if not hook and not messagebox.askyesno(
            "Sin webhook",
            "No hay webhook configurado.\n\nEl programa detectará cambios y los mostrará en "
            "pantalla, pero no enviará alertas a Discord.\n\n¿Arrancar igualmente?",
        ):
            return

        # guarda nombres/zonas y el webhook para la proxima vez
        try:
            envfile.write_webhook(hook)
        except OSError as exc:
            log.warning("no se pudo guardar el webhook: %s", exc)
        try:
            saved = config.save(self.settings, self.app.config_path)
            log.info("configuracion guardada en %s", saved)
        except OSError as exc:
            messagebox.showerror("Configuración", f"No se pudo guardar la configuración:\n{exc}")
            return

        self.footer_status.configure(text="arrancando camaras…", fg=MUTED)
        self.update_idletasks()
        self.app.start_cameras(self.settings, hook)


class ManualDialog(tk.Toplevel):
    def __init__(self, parent: SetupScreen, settings: Settings, on_saved) -> None:
        super().__init__(parent)
        self.settings = settings
        self.on_saved = on_saved
        self.title("Añadir emulador")
        self.configure(bg=BG)
        self.resizable(False, False)
        self.transient(parent.winfo_toplevel())

        body = tk.Frame(self, bg=BG)
        body.pack(padx=16, pady=14, fill="both", expand=True)

        tk.Label(body, text="Serial ADB", fg=MUTED, bg=BG, font=(FONT, 8)).grid(row=0, column=0, sticky="w")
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

        tk.Label(body, text="Nombre", fg=MUTED, bg=BG, font=(FONT, 8)).grid(row=2, column=0, sticky="w")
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

        test = button(body, "Probar conexión", self._test, fg=ACCENT)
        test.grid(row=5, column=0, sticky="w")
        actions = tk.Frame(body, bg=BG)
        actions.grid(row=5, column=1, sticky="e")
        button(actions, "Cancelar", self.destroy).pack(side="left", padx=4)
        self.add = button(actions, "Añadir", self._add, fg=OK)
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
        self.status.configure(text="probando…", fg=MUTED)

        def work() -> None:
            result = devices.grab_frame(serial)
            detail = f"OK · {result.frame.shape[1]}x{result.frame.shape[0]}" if result.ok else result.error
            self.after(0, lambda: self.status.configure(text=detail, fg=OK if result.ok else ERROR))

        threading.Thread(target=work, daemon=True).start()

    def _add(self) -> None:
        serial = self._serial()
        name = self.name_var.get().strip()
        if not serial:
            self.status.configure(text="escribe el serial ADB", fg=ERROR)
            return
        if any(d.serial == serial for d in self.settings.devices):
            self.status.configure(text="ese serial ya está en la lista", fg=ALERT)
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

        self.title(f"Calibrar · {device.name}")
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
        tk.Label(head, text=self.device.name, fg=TEXT, bg=BG, font=(FONT, 10, "bold")).pack(side="left")
        tk.Label(head, text=self.device.serial, fg=MUTED, bg=BG, font=(MONO, 8)).pack(side="left", padx=8)

        self.canvas = tk.Canvas(body, width=CANVAS_W, height=CANVAS_H, bg="#000000", highlightthickness=0)
        self.canvas.pack()
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._motion)
        self.canvas.bind("<ButtonRelease-1>", self._release)

        self.info = tk.Label(
            body,
            text="abre la lista de jugadores en el emulador y espera la captura…",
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
        self.refresh_button = button(tools, "Actualizar captura", self._capture, fg=ACCENT)
        self.refresh_button.pack(side="left")

        tk.Label(tools, text="copiar zona de", fg=MUTED, bg=BG, font=(FONT, 8)).pack(side="left", padx=(14, 4))
        self.copy_var = tk.StringVar(value="")
        self.copy_box = ttk.Combobox(tools, textvariable=self.copy_var, state="readonly", width=18)
        self.copy_box.pack(side="left")
        self.copy_box.bind("<<ComboboxSelected>>", self._copy_zone)
        self._fill_copy_list()

        actions = tk.Frame(body, bg=BG)
        actions.pack(fill="x", pady=(10, 0))
        button(actions, "Cancelar", self.destroy).pack(side="right")
        self.save_button = button(actions, "Usar esta zona", self._save, fg=OK)
        self.save_button.configure(state="disabled")
        self.save_button.pack(side="right", padx=6)

    def _fill_copy_list(self) -> None:
        names = [d.name for d in self.settings.devices if d is not self.device and d.watches]
        self.copy_box.configure(values=names)
        if not names:
            self.copy_box.configure(state="disabled")

    def _capture(self) -> None:
        self.refresh_button.configure(state="disabled", text="Capturando…")
        self.info.configure(text="capturando pantalla del emulador…", fg=MUTED)

        def work() -> None:
            result = devices.grab_frame(self.device.serial)
            self.after(0, lambda: self._show(result))

        threading.Thread(target=work, name=f"calib-{self.device.serial}", daemon=True).start()

    def _show(self, result: devices.GrabResult) -> None:
        self.refresh_button.configure(state="normal", text="Actualizar captura")
        if not result.ok:
            self.info.configure(
                text=f"no se pudo capturar: {result.error}\nComprueba que el emulador está encendido.", fg=ERROR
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
        self.info.configure(
            text=f"{width}x{height} · dibuja un recuadro que cubra la lista de nombres (incluidos los huecos)",
            fg=MUTED,
        )
        self.calibration = None
        self.save_button.configure(state="disabled")

    # -------------------------------------------------------------- dibujo

    def _to_frame(self, x: float, y: float) -> tuple[int, int]:
        return int(round(x / self.scale)), int(round(y / self.scale))

    def _press(self, event) -> None:
        if self.frame is None:
            self.info.configure(text="espera a que termine la captura para poder dibujar…", fg=ALERT)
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
            self.info.configure(text="el recuadro es muy pequeño; arrastra sobre la lista de nombres", fg=ALERT)
            return

        fx1, fy1 = self._to_frame(left, top)
        fx2, fy2 = self._to_frame(right, bottom)
        calibration = probe.calibrate(self.frame, (fx1, fy1, fx2, fy2))
        if calibration is None:
            self.info.configure(
                text="no se detectó texto en ese recuadro. Prueba a rodear solo los nombres.", fg=ALERT
            )
            self.save_button.configure(state="disabled")
            return

        self.calibration = calibration
        self._draw_calibration()
        watch = calibration.watch
        extra = ""
        colour = OK
        if watch.rows > 10 or watch.pitch < 30:
            extra = "  ·  revisa el recuadro: parece incluir otras zonas"
            colour = ALERT
        self.info.configure(
            text=(
                f"✓ {watch.rows} filas · paso {watch.pitch:g} px · "
                f"x {watch.x[0]}..{watch.x[1]} · y {watch.y}{extra}"
            ),
            fg=colour,
        )
        self.save_button.configure(state="normal")

    def _draw_calibration(self) -> None:
        if self.calibration is None:
            return
        self.canvas.delete("grid")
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

    # -------------------------------------------------------------- guardar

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
                    text=f"aviso: la zona de «{name}» se sale de esta pantalla; revísala", fg=ALERT
                )
                return

        self.calibration = probe.Calibration(watch=watch, bands=[])
        self.save_button.configure(state="normal")
        self.info.configure(text=f"zona copiada de «{name}» ({watch.rows} filas). Pulsa «Usar esta zona».", fg=OK)

    def _apply(self, watch: Watch) -> None:
        for index, existing in enumerate(self.device.watches):
            if existing.name == watch.name:
                self.device.watches[index] = watch
                return
        self.device.watches.append(watch)

    def _save(self) -> None:
        if self.calibration is None:
            return
        self._apply(self.calibration.watch)
        self.on_saved()
        self.destroy()
