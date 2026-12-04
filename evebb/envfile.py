"""Lectura y escritura del `.env` (webhook de Discord)."""

from __future__ import annotations

from pathlib import Path

from . import paths


def read_env(path: Path | None = None) -> dict[str, str]:
    path = path or paths.env_path()
    data: dict[str, str] = {}
    if not path.exists():
        return data
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        data[key.strip()] = value.strip().strip('"').strip("'")
    return data


def webhook() -> str:
    return (read_env().get("DISCORD_WEBHOOK") or "").strip()


def write_webhook(value: str, path: Path | None = None) -> None:
    """Guarda el webhook conservando el resto de claves."""
    path = path or paths.env_path()
    data = read_env(path)
    data["DISCORD_WEBHOOK"] = value.strip()
    body = "\n".join(f"{key}={val}" for key, val in data.items()) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
