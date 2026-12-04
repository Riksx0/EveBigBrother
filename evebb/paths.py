"""Application paths, compatible with normal runs and with PyInstaller.

- Read-only resources (tessdata, icons, default config): inside the
  executable (sys._MEIPASS) or in the project root during development.
- User data (config, .env, logs): next to the code in development and in
  %APPDATA%\\EveBigBrother when packaged, so the .exe works even when
  installed in Program Files.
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
    """Where the packaged resources live (read-only)."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent.parent


def data_dir() -> Path:
    """Where the files the user can edit live."""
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
    """User-editable settings.toml."""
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
