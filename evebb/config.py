"""Configuracion de Eve Big Brother (TOML)."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = BASE_DIR / "config" / "settings.toml"


@dataclass(slots=True)
class Watch:
    """Una zona vigilada: una rejilla de filas con texto."""

    name: str
    x: tuple[int, int]
    y: int
    pitch: float
    rows: int
    row_height: int = 0
    ocr: bool = True

    def __post_init__(self) -> None:
        if self.row_height <= 0:
            # cubre nombre + segunda linea sin invadir la fila siguiente
            self.row_height = max(12, int(round(self.pitch)) - 14)

    def row_box(self, index: int) -> tuple[int, int, int, int]:
        top = int(round(self.y + index * self.pitch))
        return self.x[0], top, self.x[1], top + self.row_height


@dataclass(slots=True)
class Device:
    name: str
    serial: str
    watches: list[Watch] = field(default_factory=list)
    window_title: str = ""
    enabled: bool = True


@dataclass(slots=True)
class Settings:
    devices: list[Device] = field(default_factory=list)
    poll_interval: float = 0.8
    poll_idle: float = 2.0
    idle_after: float = 15.0
    ui_fps: int = 3
    overlay: bool = False
    discord_min_interval: float = 2.0
    discord_cooldown: float = 45.0
    log_level: str = "INFO"
    framebuffer: tuple[int, int] = (960, 540)
    ignore_file: str = "corporation_names.txt"


def load_tokens(path: Path) -> list[str]:
    """Lista de tokens a ignorar (tickers de corp, pilotos conocidos...).

    Acepta un token por linea o el formato antiguo con comas y comillas.
    """
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8")
    tokens = re.findall(r'"([^"]+)"', text) or re.split(r"[,\s]+", text)
    return sorted({token.strip().upper() for token in tokens if token.strip()})


def load(path: Path | None = None) -> Settings:
    path = path or DEFAULT_CONFIG
    if not path.exists():
        raise FileNotFoundError(f"no se encuentra la configuracion: {path}")

    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    app = raw.get("app", {})
    discord = raw.get("discord", {})
    filters = raw.get("filter", {})

    settings = Settings(
        poll_interval=float(app.get("poll_interval", 0.8)),
        poll_idle=float(app.get("poll_idle", 2.0)),
        idle_after=float(app.get("idle_after", 15.0)),
        ui_fps=int(app.get("ui_fps", 3)),
        overlay=bool(app.get("overlay", False)),
        discord_min_interval=float(discord.get("min_interval", 2.0)),
        discord_cooldown=float(discord.get("cooldown", 45.0)),
        log_level=str(app.get("log_level", "INFO")),
        framebuffer=(
            int(app.get("framebuffer", [960, 540])[0]),
            int(app.get("framebuffer", [960, 540])[1]),
        ),
        ignore_file=str(filters.get("ignore_file", "corporation_names.txt")),
    )

    for entry in raw.get("device", []):
        watches = []
        for w in entry.get("watch", []):
            watches.append(
                Watch(
                    name=str(w["name"]),
                    x=(int(w["x"][0]), int(w["x"][1])),
                    y=int(w["y"]),
                    pitch=float(w["pitch"]),
                    rows=int(w["rows"]),
                    row_height=int(w.get("row_height", 0)),
                    ocr=bool(w.get("ocr", True)),
                )
            )
        settings.devices.append(
            Device(
                name=str(entry["name"]),
                serial=str(entry["serial"]),
                watches=watches,
                window_title=str(entry.get("window_title", "")),
                enabled=bool(entry.get("enabled", True)),
            )
        )

    return settings
