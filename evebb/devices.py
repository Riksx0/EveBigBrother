"""Discovery and testing of emulators connected over ADB."""

from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np

from .capture import Capturer

log = logging.getLogger(__name__)


@dataclass(slots=True)
class AdbEntry:
    serial: str
    state: str

    @property
    def online(self) -> bool:
        return self.state == "device"


def list_devices(timeout: float = 5.0) -> list[AdbEntry]:
    """Devices known to the ADB server (connected or not)."""
    import adbutils

    try:
        return [AdbEntry(d.serial, d.state) for d in adbutils.adb.list()]
    except Exception as exc:  # noqa: BLE001 - adb may not be on PATH
        log.warning("could not list ADB devices: %s", exc)
        return []


def connect(serial: str, timeout: float = 5.0) -> None:
    """Ensure the TCP connection (for emulators at 127.0.0.1:port)."""
    import adbutils

    try:
        adbutils.adb.connect(serial, timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - connect fails when it was already connected
        log.debug("connect(%s): %s", serial, exc)


def kill_server() -> None:
    """Stop the bundled ADB server before updating (releases adb.exe)."""
    import adbutils

    try:
        adbutils.adb.server_kill()
    except Exception as exc:  # noqa: BLE001 - there may be no server running
        log.debug("could not stop the ADB server: %s", exc)


@dataclass(slots=True)
class GrabResult:
    frame: np.ndarray | None
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.frame is not None


def grab_frame(serial: str) -> GrabResult:
    """A single capture, for the calibration screen."""
    connect(serial)
    capturer = Capturer(serial)
    try:
        frame = capturer.grab()
    finally:
        capturer.close()
    if frame is None:
        return GrabResult(None, capturer.last_error or "no response from the emulator")
    return GrabResult(frame)


def default_name(existing: list[str]) -> str:
    """A free name such as 'Emulator 2'."""
    used = {name.strip().lower() for name in existing}
    index = 1
    while f"emulator {index}" in used:
        index += 1
    return f"Emulator {index}"
