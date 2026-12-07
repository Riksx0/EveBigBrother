"""EveBigBrother configuration (TOML)."""

from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .paths import config_path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = config_path()

Rect = tuple[int, int, int, int]


@dataclass(slots=True)
class Watch:
    """A watched zone: a grid of text rows."""

    name: str
    x: tuple[int, int]
    y: int
    pitch: float
    rows: int
    row_height: int = 0
    ocr: bool = True

    def __post_init__(self) -> None:
        if self.row_height <= 0:
            # covers name + second line without spilling into the next row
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
    system: str = ""
    system_zone: Rect | None = None
    # framebuffer size the zone coordinates were measured at; lets the engine
    # rescale them when the emulator resolution changes
    calibrated_size: tuple[int, int] | None = None

    @property
    def label(self) -> str:
        """Name shown in the UI, alerts and logs."""
        return self.system or self.name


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
    """List of tokens to ignore (corp tickers, known pilots...).

    Accepts one token per line or the old comma/quoted format.
    """
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8")
    tokens = re.findall(r'"([^"]+)"', text) or re.split(r"[,\s]+", text)
    return sorted({token.strip().upper() for token in tokens if token.strip()})


def load(path: Path | None = None) -> Settings:
    path = path or DEFAULT_CONFIG
    if not path.exists():
        raise FileNotFoundError(f"configuration not found: {path}")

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
                    # migrate the old Spanish name of the default watch
                    name="ships" if str(w["name"]) == "naves" else str(w["name"]),
                    x=(int(w["x"][0]), int(w["x"][1])),
                    y=int(w["y"]),
                    pitch=float(w["pitch"]),
                    rows=int(w["rows"]),
                    row_height=int(w.get("row_height", 0)),
                    ocr=bool(w.get("ocr", True)),
                )
            )
        zone = entry.get("system_zone")
        system_zone: Rect | None = None
        if isinstance(zone, list) and len(zone) == 4:
            system_zone = (int(zone[0]), int(zone[1]), int(zone[2]), int(zone[3]))

        size = entry.get("calibrated_size")
        calibrated_size: tuple[int, int] | None = None
        if isinstance(size, list) and len(size) == 2:
            calibrated_size = (int(size[0]), int(size[1]))

        settings.devices.append(
            Device(
                name=str(entry["name"]),
                serial=str(entry["serial"]),
                watches=watches,
                window_title=str(entry.get("window_title", "")),
                enabled=bool(entry.get("enabled", True)),
                system=str(entry.get("system", "")),
                system_zone=system_zone,
                calibrated_size=calibrated_size,
            )
        )

    return settings


def _quote(value: str) -> str:
    # basic TOML and JSON strings share the same escapes
    return json.dumps(value, ensure_ascii=False)


def dumps(settings: Settings) -> str:
    """Serialize `Settings` in the same format as `config/settings.toml`."""
    lines = [
        "[app]",
        f"poll_interval = {settings.poll_interval}",
        f"poll_idle = {settings.poll_idle}",
        f"idle_after = {settings.idle_after}",
        f"ui_fps = {settings.ui_fps}",
        f"overlay = {str(settings.overlay).lower()}",
        f"log_level = {_quote(settings.log_level)}",
        f"framebuffer = [{settings.framebuffer[0]}, {settings.framebuffer[1]}]",
        "",
        "[discord]",
        f"min_interval = {settings.discord_min_interval}",
        f"cooldown = {settings.discord_cooldown}",
        "",
        "[filter]",
        f"ignore_file = {_quote(settings.ignore_file)}",
        "",
    ]

    for device in settings.devices:
        lines += [
            "[[device]]",
            f"name = {_quote(device.name)}",
            f"serial = {_quote(device.serial)}",
            f"window_title = {_quote(device.window_title)}",
            f"enabled = {str(device.enabled).lower()}",
        ]
        if device.system:
            lines.append(f"system = {_quote(device.system)}")
        if device.system_zone is not None:
            x1, y1, x2, y2 = device.system_zone
            lines.append(f"system_zone = [{x1}, {y1}, {x2}, {y2}]")
        if device.calibrated_size is not None:
            width, height = device.calibrated_size
            lines.append(f"calibrated_size = [{width}, {height}]")
        lines.append("")
        for watch in device.watches:
            lines += [
                "[[device.watch]]",
                f"name = {_quote(watch.name)}",
                f"x = [{watch.x[0]}, {watch.x[1]}]",
                f"y = {watch.y}",
                f"pitch = {watch.pitch}",
                f"rows = {watch.rows}",
                f"row_height = {watch.row_height}",
                f"ocr = {str(watch.ocr).lower()}",
                "",
            ]

    return "\n".join(lines)


def save(settings: Settings, path: Path | None = None) -> Path:
    """Write the configuration atomically (temp file + replace)."""
    path = path or DEFAULT_CONFIG
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(dumps(settings), encoding="utf-8")
    temp.replace(path)
    return path
