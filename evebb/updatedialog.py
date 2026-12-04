"""Dialogo de actualizacion: descargar, aplicar y reiniciar."""

from __future__ import annotations

import logging
import os
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from . import __version__ as APP_VERSION
from . import devices, updater
from .theme import ACCENT, BG, ERROR, FONT, MUTED, OK, PANEL, TEXT, button

log = logging.getLogger(__name__)


class UpdateDialog(tk.Toplevel):
    def __init__(self, app, info: updater.UpdateInfo) -> None:
        super().__init__(app.root)
        self.app = app
        self.info = info
        self._busy = False
        self._closed = False
        self._last_progress = 0.0

        self.title("EveBigBrother · actualización disponible")
        self.configure(bg=BG)
        self.resizable(False, False)
        self.transient(app.root)
        self.protocol("WM_DELETE_WINDOW", self._close_now)

        body = tk.Frame(self, bg=BG)
        body.pack(padx=16, pady=14, fill="both", expand=True)

        tk.Label(body, text="Actualización disponible", fg=ACCENT, bg=BG, font=(FONT, 14, "bold")).pack(anchor="w")
        tk.Label(
            body,
            text=f"Nueva versión: {info.version}    ·    tienes la {APP_VERSION}",
            fg=TEXT,
            bg=BG,
            font=(FONT, 9),
        ).pack(anchor="w", pady=(4, 8))

        notes = (info.notes or "Sin notas de esta versión.").strip()
        if len(notes) > 2500:
            notes = notes[:2500] + "\n…"

        box = tk.Frame(body, bg=PANEL, highlightthickness=1, highlightbackground="#30363d")
        box.pack(fill="both", expand=True)
        self.notes = tk.Text(
            box,
            height=9,
            width=62,
            bg=PANEL,
            fg=TEXT,
            insertbackground=TEXT,
            relief="flat",
            wrap="word",
            font=(FONT, 9),
            padx=8,
            pady=6,
        )
        scroll = ttk.Scrollbar(box, orient="vertical", command=self.notes.yview)
        self.notes.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.notes.pack(side="left", fill="both", expand=True)
        self.notes.insert("1.0", notes)
        self.notes.configure(state="disabled")

        self.progress = ttk.Progressbar(body, mode="determinate", maximum=100)
        self.progress.pack(fill="x", pady=(12, 4))

        self.status = tk.Label(body, text="Pulsa «Actualizar» para instalar la nueva versión.", fg=MUTED, bg=BG, font=(FONT, 8))
        self.status.pack(anchor="w")

        actions = tk.Frame(body, bg=BG)
        actions.pack(fill="x", pady=(10, 0))
        self.later = button(actions, "Ahora no", self._close_now)
        self.later.pack(side="right")
        self.update_button = button(actions, "Actualizar", self._start, fg="#0d1117", bg=OK, padx=18)
        self.update_button.configure(font=(FONT, 10, "bold"))
        self.update_button.pack(side="right", padx=(0, 8))
        self.update_button.focus_set()

        self.bind("<Escape>", lambda _e: self._close_now())
        self.update_idletasks()
        root = app.root
        x = root.winfo_rootx() + (root.winfo_width() - self.winfo_reqwidth()) // 2
        y = root.winfo_rooty() + (root.winfo_height() - self.winfo_reqheight()) // 3
        self.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.after(80, self._grab)

    # ------------------------------------------------------------------ UI

    def _grab(self) -> None:
        try:
            self.grab_set()
        except tk.TclError:
            pass

    def _status(self, text: str, colour: str = MUTED) -> None:
        if self._closed:
            return
        self.status.configure(text=text, fg=colour)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        state = "disabled" if busy else "normal"
        self.update_button.configure(state=state)
        self.later.configure(state=state)

    def _close_now(self) -> None:
        if self._busy:
            return
        self._closed = True
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()

    # -------------------------------------------------------------- actualizar

    def _start(self) -> None:
        if self._busy:
            return
        self._set_busy(True)
        self._status("descargando actualización…")
        self.progress.configure(mode="determinate", maximum=100, value=0)
        threading.Thread(target=self._work, name="update-download", daemon=True).start()

    def _work(self) -> None:
        try:
            workdir = updater.new_workdir()
            zip_path = workdir / "update.zip"
            updater.download(self.info, zip_path, self._on_progress)
            self._call(lambda: self._status("descomprimiendo…"))
            staging = updater.extract(zip_path, workdir)
            zip_path.unlink(missing_ok=True)
        except Exception as exc:  # noqa: BLE001 - se informa al usuario
            log.exception("fallo al preparar la actualizacion")
            detail = str(exc)
            self._call(lambda: self._fail(detail))
            return
        self._call(lambda: self._restart(staging))

    def _on_progress(self, done: int, total: int) -> None:
        now = time.monotonic()
        if total > 0 and done < total and now - self._last_progress < 0.15:
            return  # no saturar el hilo de la interfaz con cientos de eventos
        self._last_progress = now

        def paint() -> None:
            if self._closed:
                return
            if total > 0:
                self.progress.configure(value=min(100, done * 100 / total))
                self._status(f"descargando… {done / 1e6:.1f} / {total / 1e6:.1f} MB")
            else:
                self._status(f"descargando… {done / 1e6:.1f} MB")

        self._call(paint)

    def _restart(self, staging) -> None:
        if self._closed:
            return
        self.progress.configure(value=100)
        self._status("aplicando actualización y reiniciando…", OK)
        self.update_idletasks()

        # liberar el adb empaquetado para que robocopy pueda reemplazar sus DLL/exe
        try:
            devices.kill_server()
        except Exception:  # noqa: BLE001
            pass

        try:
            updater.apply_update(staging, updater.install_dir(), os.getpid())
        except Exception as exc:  # noqa: BLE001
            log.exception("no se pudo lanzar el actualizador")
            self._fail(str(exc))
            return

        self._closed = True
        self.app.quit()

    def _fail(self, detail: str) -> None:
        if self._closed:
            return
        self._set_busy(False)
        self.progress.configure(mode="indeterminate")
        self.progress.stop()
        self._status("no se pudo actualizar. Puedes intentarlo de nuevo.", ERROR)
        messagebox.showerror(
            "Actualización",
            "No se pudo descargar o aplicar la actualización.\n\n"
            f"{detail}\n\n"
            "Comprueba tu conexión y vuelve a intentarlo. Si el programa está en una "
            "carpeta protegida (por ejemplo Archivos de programa), muévelo a una carpeta "
            "donde puedas escribir.",
            parent=self,
        )

    def _call(self, callback) -> None:
        try:
            self.after(0, callback)
        except tk.TclError:
            pass
