"""Application controller: setup screen -> cameras -> setup."""

from __future__ import annotations

import logging
import queue
import threading
import tkinter as tk
from pathlib import Path

from . import config, paths, updater
from .config import Settings
from .engine import Engine
from .notify import Notifier
from .ocr import Ocr
from .setup import SetupScreen
from .theme import BG
from .ui import LiveScreen
from .updatedialog import UpdateDialog

log = logging.getLogger(__name__)


class App:
    def __init__(
        self,
        settings: Settings,
        log_queue: queue.Queue[str],
        config_path: Path | None = None,
    ) -> None:
        self.settings = settings
        self.log_queue = log_queue
        self.config_path = config_path or paths.config_path()
        self.ocr: Ocr | None = None
        self.engine: Engine | None = None
        self.notifier: Notifier | None = None
        self.stop: threading.Event | None = None
        self.live: LiveScreen | None = None
        self._update_dialog = None
        self._closing = False

        self.root = tk.Tk()
        self.root.title("EveBigBrother")
        self.root.configure(bg=BG)
        self.root.geometry("740x880")
        self.root.minsize(700, 760)
        try:
            self.root.iconphoto(True, tk.PhotoImage(file=str(paths.icon_path())))
        except tk.TclError:
            pass

        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        self.root.report_callback_exception = self._tk_error

        self.setup = SetupScreen(self.root, self)
        self.setup.pack(fill="both", expand=True)
        self.root.after(1200, self._check_updates)

    # ------------------------------------------------------------------ API

    def run(self) -> None:
        self.root.mainloop()

    def start_cameras(self, settings: Settings, webhook: str) -> None:
        if self.live is not None:
            return

        active = [device for device in settings.devices if device.enabled and device.watches]
        if not active:
            log.error("no calibrated emulators; cameras not started")
            return

        # each worker loads three script models; keep the pool small
        workers = max(1, min(4, 2 * len(active)))
        if self.ocr is None:
            self.ocr = Ocr(paths.tessdata_dir(), workers=workers)

        stop = threading.Event()
        alerts: queue.Queue = queue.Queue()
        notifier = Notifier(
            webhook,
            alerts,
            stop,
            min_interval=settings.discord_min_interval,
            cooldown=settings.discord_cooldown,
        )
        ignore = config.load_tokens(paths.ignore_list_path(settings.ignore_file))
        engine = Engine(settings, self.ocr, alerts, stop, ignore=ignore)

        notifier.start()
        engine.start()

        self.settings = settings
        self.stop, self.notifier, self.engine = stop, notifier, engine

        self.setup.pack_forget()
        self.live = LiveScreen(
            self.root,
            settings,
            engine,
            stop,
            self.log_queue,
            self.ocr,
            notifier,
            self.stop_cameras,
        )
        self.live.pack(fill="both", expand=True)
        self.live.start_ui()

    def stop_cameras(self) -> None:
        if self.stop is not None:
            self.stop.set()
        if self.engine is not None:
            self.engine.join(2.0)
        if self.notifier is not None:
            self.notifier.join(2.0)

        if self.ocr is not None:
            hits, misses = self.ocr.stats()
            total = hits + misses
            ratio = (hits / total * 100) if total else 0.0
            log.info(
                "cameras stopped | %d alert(s) sent | ocr %d calls (%.0f%% cache)",
                self.notifier.sent if self.notifier else 0,
                total,
                ratio,
            )

        if self.live is not None:
            self.live.destroy()
            self.live = None
        self.engine = None
        self.notifier = None
        self.stop = None

        if not self._closing:
            self.setup.refresh()
            self.setup.pack(fill="both", expand=True)

    def quit(self) -> None:
        self._closing = True
        self.stop_cameras()
        self.root.destroy()

    # -------------------------------------------------------------- interno

    def _check_updates(self) -> None:
        """Check for a new version without blocking startup."""
        if not updater.updates_supported():
            return

        def work() -> None:
            info = updater.check_for_update()
            if info is None:
                return
            try:
                self.root.after(0, lambda: self._offer_update(info))
            except tk.TclError:
                pass

        threading.Thread(target=work, name="update-check", daemon=True).start()

    def _offer_update(self, info: updater.UpdateInfo) -> None:
        if self._update_dialog is not None or self._closing:
            return
        dialog = UpdateDialog(self, info)
        dialog.bind("<Destroy>", self._update_closed, add="+")
        self._update_dialog = dialog

    def _update_closed(self, event) -> None:
        if event.widget is self._update_dialog:
            self._update_dialog = None

    def _tk_error(self, exc_type, value, traceback) -> None:
        log.error("UI error: %s", value, exc_info=(exc_type, value, traceback))
