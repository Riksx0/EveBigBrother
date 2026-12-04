"""Descubrimiento y prueba de emuladores conectados por ADB."""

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
    """Dispositivos que el servidor ADB conoce (conectados o no)."""
    import adbutils

    try:
        return [AdbEntry(d.serial, d.state) for d in adbutils.adb.list()]
    except Exception as exc:  # noqa: BLE001 - adb puede no estar en el PATH
        log.warning("no se pudo listar dispositivos ADB: %s", exc)
        return []


def connect(serial: str, timeout: float = 5.0) -> None:
    """Asegura la conexion TCP (para emuladores por 127.0.0.1:puerto)."""
    import adbutils

    try:
        adbutils.adb.connect(serial, timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - connect falla si ya estaba conectado
        log.debug("connect(%s): %s", serial, exc)


def kill_server() -> None:
    """Para el servidor ADB empaquetado antes de actualizar (libera adb.exe)."""
    import adbutils

    try:
        adbutils.adb.server_kill()
    except Exception as exc:  # noqa: BLE001 - puede no haber servidor arrancado
        log.debug("no se pudo parar el servidor ADB: %s", exc)


@dataclass(slots=True)
class GrabResult:
    frame: np.ndarray | None
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.frame is not None


def grab_frame(serial: str) -> GrabResult:
    """Una captura puntual, para la pantalla de calibracion."""
    connect(serial)
    capturer = Capturer(serial)
    try:
        frame = capturer.grab()
    finally:
        capturer.close()
    if frame is None:
        return GrabResult(None, capturer.last_error or "sin respuesta del emulador")
    return GrabResult(frame)


def default_name(existing: list[str]) -> str:
    """Nombre libre del estilo 'Emulador 2'."""
    used = {name.strip().lower() for name in existing}
    index = 1
    while f"emulador {index}" in used:
        index += 1
    return f"Emulador {index}"
