"""Rutas de la aplicacion, compatibles con ejecucion normal y con PyInstaller.

- Recursos de solo lectura (tessdata, iconos, config por defecto): dentro del
  ejecutable (sys._MEIPASS) o en la raiz del proyecto en desarrollo.
- Datos del usuario (config, .env, logs): junto al codigo en desarrollo y en
  %APPDATA%\\EveBigBrother cuando esta empaquetado, para que el .exe funcione
  aunque este instalado en Program Files.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

APP_NAME = "EveBigBrother"


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def resource_dir() -> Path:
    """Donde viven los recursos empaquetados (solo lectura)."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent.parent


def data_dir() -> Path:
    """Donde viven los archivos que el usuario puede editar."""
    if is_frozen():
        base = Path(os.environ.get("APPDATA") or Path.home()) / APP_NAME
    else:
        base = Path(__file__).resolve().parent.parent
    base.mkdir(parents=True, exist_ok=True)
    return base


def _bootstrap(target: Path, source: Path) -> Path:
    if not target.exists() and source.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    return target


def config_path() -> Path:
    """settings.toml editable por el usuario."""
    if is_frozen():
        return _bootstrap(data_dir() / "settings.toml", resource_dir() / "config" / "settings.toml")
    return resource_dir() / "config" / "settings.toml"


def env_path() -> Path:
    if is_frozen():
        return data_dir() / ".env"
    return resource_dir() / ".env"


def ignore_list_path(name: str) -> Path:
    if is_frozen():
        return _bootstrap(data_dir() / name, resource_dir() / name)
    return resource_dir() / name


def tessdata_dir() -> Path:
    return resource_dir() / "tessdata"


def log_path() -> Path:
    return data_dir() / "evebb.log"


def icon_path() -> Path:
    return resource_dir() / "icon.png"
