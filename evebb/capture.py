"""Screen capture over ADB, without writing to disk."""

from __future__ import annotations

import logging
import time

import adbutils
import cv2
import numpy as np

log = logging.getLogger(__name__)


class CaptureError(RuntimeError):
    pass


class Capturer:
    """Keeps one ADB connection per device and returns BGR frames."""

    def __init__(self, serial: str) -> None:
        self.serial = serial
        self._device: adbutils.AdbDevice | None = None
        self.failures = 0
        self.last_error = ""

    def _connect(self) -> adbutils.AdbDevice:
        try:
            adbutils.adb.connect(self.serial, timeout=5)
        except Exception:  # noqa: BLE001 - connect fails when already connected
            pass
        device = adbutils.adb.device(self.serial)
        device.shell(["true"], timeout=5)
        return device

    def grab(self) -> np.ndarray | None:
        """Return a BGR frame (h, w, 3) or None if the capture fails."""
        for attempt in (0, 1):
            try:
                if self._device is None:
                    self._device = self._connect()
                frame = self._grab_once(self._device)
                if frame is not None:
                    self.failures = 0
                    return frame
            except Exception as exc:  # noqa: BLE001
                self.last_error = f"{type(exc).__name__}: {exc}"
                self._device = None
                if attempt == 0:
                    log.warning("[%s] capture failed, reconnecting: %s", self.serial, self.last_error)
                    time.sleep(0.5)

        self.failures += 1
        return None

    def _grab_once(self, device: adbutils.AdbDevice) -> np.ndarray | None:
        # PNG: the transfer is 4x smaller (500 KB vs 2 MB), and decoding on the
        # host costs ~10x less CPU than receiving the raw framebuffer in chunks.
        payload: bytes = device.shell(["screencap", "-p"], encoding=None, timeout=15)
        frame = cv2.imdecode(np.frombuffer(payload, np.uint8), cv2.IMREAD_COLOR)
        if frame is None:
            raise CaptureError(f"invalid PNG ({len(payload)} bytes)")
        return frame

    def close(self) -> None:
        self._device = None
