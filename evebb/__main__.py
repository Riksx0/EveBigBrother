"""Punto de entrada: `python -m evebb`."""

from __future__ import annotations

import argparse
import ctypes
import logging
import logging.handlers
import os
import queue
import sys
import threading
import time
from pathlib import Path

import cv2
from dotenv import load_dotenv

from . import config, envfile, paths
from .engine import Engine
from .notify import Alert, Notifier
from .ocr import Ocr


def _setup_logging(level: str, log_queue: queue.Queue[str] | None) -> None:
    fmt = logging.Formatter(
        fmt="%(asctime)s %(levelname)-7s [%(threadName)-12s] %(message)s", datefmt="%H:%M:%S"
    )
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    file_handler = logging.handlers.RotatingFileHandler(
        paths.log_path(), maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    handlers.append(file_handler)

    if log_queue is not None:
        from .ui import QueueLogHandler

        queue_handler = QueueLogHandler(log_queue)
        handlers.append(queue_handler)

    for handler in handlers:
        handler.setFormatter(fmt)

    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO), handlers=handlers, force=True)


def _set_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:  # noqa: BLE001
        pass


def _run_headless(settings: config.Settings, workers: int) -> int:
    log = logging.getLogger("evebb")
    log.info("dispositivos: %s", ", ".join(d.name for d in settings.devices))
    log.info("ocr: %d worker(s) | framebuffer %dx%d", workers, *settings.framebuffer)

    ignore = config.load_tokens(paths.ignore_list_path(settings.ignore_file))
    log.info("filtro: %d token(s) ignorados", len(ignore))

    webhook = envfile.webhook()
    if not webhook:
        log.error("DISCORD_WEBHOOK no configurada: las alertas se perderan")

    stop = threading.Event()
    alerts: queue.Queue[Alert] = queue.Queue()
    ocr = Ocr(paths.tessdata_dir(), workers=workers)
    notifier = Notifier(
        webhook,
        alerts,
        stop,
        min_interval=settings.discord_min_interval,
        cooldown=settings.discord_cooldown,
    )
    engine = Engine(settings, ocr, alerts, stop, ignore=ignore)

    notifier.start()
    engine.start()

    try:
        while not stop.is_set():
            time.sleep(0.5)
    except KeyboardInterrupt:
        log.info("interrumpido")
    finally:
        stop.set()
        engine.join(3.0)
        notifier.join(3.0)
        hits, misses = ocr.stats()
        total = hits + misses
        ratio = (hits / total * 100) if total else 0.0
        log.info(
            "resumen: %d alertas enviadas | ocr %d llamadas, %.1f%% cache",
            notifier.sent,
            total,
            ratio,
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="evebb", description="Eve Big Brother: deteccion pasiva + alertas")
    parser.add_argument("--config", type=Path, default=config.DEFAULT_CONFIG)
    parser.add_argument("--headless", action="store_true", help="sin interfaz, solo log y alertas")
    parser.add_argument("--overlay", action="store_true", help="activa el marco flotante sobre el emulador")
    parser.add_argument("--log-level", help="DEBUG, INFO, WARNING, ERROR")
    parser.add_argument("--ocr-workers", type=int, default=0, help="instancias de Tesseract (default: auto)")
    args = parser.parse_args(argv)

    load_dotenv(paths.env_path())
    settings = config.load(args.config)
    if args.overlay:
        settings.overlay = True
    level = args.log_level or settings.log_level

    log_queue: queue.Queue[str] | None = None if args.headless else queue.Queue(maxsize=500)
    _setup_logging(level, log_queue)
    log = logging.getLogger("evebb")

    # Menos voracidad de CPU: una hebra por libreria.
    cv2.setNumThreads(1)
    os.environ.setdefault("OMP_THREAD_LIMIT", "1")
    _set_dpi_awareness()

    tessdata = paths.tessdata_dir()
    if not (tessdata / "eng.traineddata").exists():
        message = f"falta {tessdata / 'eng.traineddata'} (descarga eng.traineddata de tessdata_fast)"
        log.error(message)
        if not args.headless:
            _gui_fatal(message)
        return 2

    workers = args.ocr_workers or max(1, min(4, (os.cpu_count() or 4) // 2))

    if args.headless:
        if not settings.devices:
            log.error("no hay dispositivos en %s", args.config)
            return 2
        return _run_headless(settings, workers)

    from .app import App

    log.info("interfaz lista | %d dispositivo(s) en la configuracion", len(settings.devices))
    try:
        App(settings, log_queue, config_path=args.config).run()
    except KeyboardInterrupt:
        log.info("interrumpido")
    return 0


def _gui_fatal(message: str) -> None:
    """Aviso visible cuando el .exe no tiene consola."""
    try:
        import tkinter as tk
        from tkinter import messagebox

        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("Eve Big Brother", message)
        root.destroy()
    except Exception:  # noqa: BLE001
        pass


if __name__ == "__main__":
    raise SystemExit(main())
