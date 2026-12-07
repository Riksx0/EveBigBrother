"""Discovery and testing of emulators connected over ADB."""

from __future__ import annotations

import logging
import socket
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import numpy as np

from .capture import Capturer

log = logging.getLogger(__name__)

LOCAL_HOST = "127.0.0.1"

# Ports used by popular emulators. BlueStacks and LDPlayer open consecutive
# ports around 5555 (one per instance, and they move when the instance is
# restarted); Nox uses 62001+, MEmu 21503, MuMu 7555/16384, Genymotion 6555.
EMULATOR_PORT_RANGES = (
    (5554, 5600),
    (62000, 62030),
    (21500, 21510),
    (7555, 7565),
    (16384, 16394),
    (6554, 6556),
)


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


def _port_open(port: int, timeout: float = 0.05) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            return sock.connect_ex((LOCAL_HOST, port)) == 0
    except OSError:
        return False


def local_candidates(timeout: float = 0.05) -> list[str]:
    """Localhost ports that look like an emulator ADB endpoint.

    Probing the socket first is much faster than asking ADB to connect to
    every dead port: a closed port fails immediately, so the whole range takes
    a fraction of a second.
    """
    ports = sorted({port for start, end in EMULATOR_PORT_RANGES for port in range(start, end + 1)})
    with ThreadPoolExecutor(max_workers=32, thread_name_prefix="adb-port") as pool:
        opened = list(pool.map(lambda port: _port_open(port, timeout), ports))
    return [f"{LOCAL_HOST}:{port}" for port, is_open in zip(ports, opened, strict=True) if is_open]


def dedupe_aliases(entries: list[AdbEntry]) -> list[AdbEntry]:
    """Drop the ``emulator-N`` alias of a device already listed over TCP.

    BlueStacks exposes the same instance twice (``emulator-5584`` and
    ``127.0.0.1:5585``). Keeping both would add a duplicate device to the
    setup list, so the console alias is hidden when the TCP entry is online.
    """
    tcp_online = {
        entry.serial
        for entry in entries
        if entry.online and entry.serial.startswith(f"{LOCAL_HOST}:")
    }
    result: list[AdbEntry] = []
    for entry in entries:
        if entry.online and entry.serial.startswith("emulator-"):
            try:
                port = int(entry.serial.split("-", 1)[1]) + 1
            except ValueError:
                port = -1
            if f"{LOCAL_HOST}:{port}" in tcp_online:
                continue
        result.append(entry)
    return result


def scan(timeout: float = 1.0) -> list[AdbEntry]:
    """Return the devices after connecting to every emulator port found."""
    entries = list_devices()
    online = {entry.serial for entry in entries if entry.online}
    for serial in local_candidates():
        if serial not in online:
            connect(serial, timeout=timeout)
    return dedupe_aliases(list_devices())


def reassign_moved(saved_devices, entries: list[AdbEntry]) -> str | None:
    """Point a single offline local device at the emulator's new port.

    Emulators pick a different ADB port when an instance is restarted. When
    there is exactly one saved local device that is offline and exactly one
    new online local device, they are almost certainly the same emulator, so
    the saved entry (name, calibration, system zone) is kept.
    """
    online = {entry.serial for entry in entries if entry.online}
    known = {device.serial for device in saved_devices}
    offline_local = [
        device
        for device in saved_devices
        if device.serial not in online
        and device.serial.startswith(f"{LOCAL_HOST}:")
        and getattr(device, "watches", None)
    ]
    new_online = [
        entry.serial
        for entry in entries
        if entry.online
        and entry.serial not in known
        and entry.serial.startswith(f"{LOCAL_HOST}:")
    ]
    if len(offline_local) == 1 and len(new_online) == 1:
        offline_local[0].serial = new_online[0]
        return new_online[0]
    return None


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
