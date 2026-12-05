"""Entry point: `python -m evebb`."""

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
    log.info("devices: %s", ", ".join(d.label for d in settings.devices))
    log.info("ocr: %d worker(s) | framebuffer %dx%d", workers, *settings.framebuffer)

    ignore = config.load_tokens(paths.ignore_list_path(settings.ignore_file))
    log.info("filter: %d ignored token(s)", len(ignore))

    webhook = envfile.webhook()
    if not webhook:
        log.error("DISCORD_WEBHOOK not set: alerts will be lost")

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
        log.info("interrupted")
    finally:
        stop.set()
        engine.join(3.0)
        notifier.join(3.0)
        hits, misses = ocr.stats()
        total = hits + misses
        ratio = (hits / total * 100) if total else 0.0
        log.info(
            "summary: %d alerts sent | ocr %d calls, %.1f%% cache",
            notifier.sent,
            total,
            ratio,
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="evebb", description="EveBigBrother: passive detection + alerts")
    parser.add_argument("--config", type=Path, default=config.DEFAULT_CONFIG)
    parser.add_argument("--headless", action="store_true", help="headless: log and alerts only")
    parser.add_argument("--overlay", action="store_true", help="enable the floating frame over the emulator")
    parser.add_argument("--log-level", help="DEBUG, INFO, WARNING, ERROR")
    parser.add_argument("--ocr-workers", type=int, default=0, help="Tesseract instances (default: auto)")
    args = parser.parse_args(argv)

    load_dotenv(paths.env_path())
    settings = config.load(args.config)
    if args.overlay:
        settings.overlay = True
    level = args.log_level or settings.log_level

    log_queue: queue.Queue[str] | None = None if args.headless else queue.Queue(maxsize=500)
    _setup_logging(level, log_queue)
    log = logging.getLogger("evebb")

    # Lower CPU appetite: one thread per library.
    cv2.setNumThreads(1)
    os.environ.setdefault("OMP_THREAD_LIMIT", "1")
    _set_dpi_awareness()

    tessdata = paths.tessdata_dir()
    if not (tessdata / "eng.traineddata").exists():
        message = (
            f"missing {tessdata / 'eng.traineddata'} "
            "(download eng/rus/chi_sim/chi_tra from tessdata_best)"
        )
        log.error(message)
        if not args.headless:
            _gui_fatal(message)
        return 2

    workers = args.ocr_workers or max(1, min(2, (os.cpu_count() or 4) // 4))

    if args.headless:
        if not settings.devices:
            log.error("no devices in %s", args.config)
            return 2
        return _run_headless(settings, workers)

    from .app import App

    log.info("UI ready | %d device(s) in the configuration", len(settings.devices))
    try:
        App(settings, log_queue, config_path=args.config).run()
    except KeyboardInterrupt:
        log.info("interrupted")
    return 0


def _gui_fatal(message: str) -> None:
    """Visible warning when the .exe has no console."""
    try:
        import tkinter as tk
        from tkinter import messagebox

        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("EveBigBrother", message)
        root.destroy()
    except Exception:  # noqa: BLE001
        pass


if __name__ == "__main__":
    raise SystemExit(main())
