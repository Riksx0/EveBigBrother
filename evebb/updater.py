"""Comprobacion y aplicacion de actualizaciones.

La app distribuida es un onedir de PyInstaller. Al arrancar consulta la ultima
release de GitHub; si hay una version mas nueva y trae un `.zip` del programa,
el usuario solo pulsa «Actualizar»: se descarga, un script de PowerShell espera
a que la app cierre, reemplaza los archivos y vuelve a abrir el ejecutable.

Variables de entorno utiles:
- ``EVEBB_DISABLE_UPDATE=1``  desactiva la comprobacion.
- ``EVEBB_UPDATE_URL=...``    manifiesto JSON alternativo (pruebas/self-host).
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import requests

from . import __version__, paths

log = logging.getLogger(__name__)

GITHUB_REPO = "Riksx0/EveBigBrother"
RELEASES_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
EXE_NAME = "EveBigBrother.exe"
ASSET_HINT = "EveBigBrother"
USER_AGENT = f"EveBigBrother/{__version__}"
TIMEOUT = 10.0

Progress = Callable[[int, int], None]


@dataclass(slots=True)
class UpdateInfo:
    version: str
    url: str
    notes: str = ""
    size: int = 0
    asset: str = ""


# --------------------------------------------------------------------- version


def parse_version(text: str) -> tuple[int, int, int]:
    """'v3.1.2' -> (3, 1, 2); tolera sufijos como '-beta' y fechas."""
    numbers = [int(part) for part in re.findall(r"\d+", text or "")[:3]]
    while len(numbers) < 3:
        numbers.append(0)
    return tuple(numbers)  # type: ignore[return-value]


def is_newer(remote: str, local: str = __version__) -> bool:
    return parse_version(remote) > parse_version(local)


# ----------------------------------------------------------------- comprobacion


def updates_supported() -> bool:
    """Solo el .exe empaquetado puede reemplazarse a si mismo."""
    return paths.is_frozen() and not os.environ.get("EVEBB_DISABLE_UPDATE")


def check_for_update(timeout: float = TIMEOUT) -> UpdateInfo | None:
    """Devuelve la actualizacion disponible o None si no hay/estamos offline."""
    if not updates_supported():
        return None

    custom = os.environ.get("EVEBB_UPDATE_URL", "").strip()
    try:
        info = _from_manifest(custom, timeout) if custom else _from_github(timeout)
    except Exception as exc:  # noqa: BLE001 - sin red no se molesta al usuario
        log.info("no se pudo comprobar actualizaciones: %s", exc)
        return None

    if info is None or not info.url:
        return None
    if not is_newer(info.version):
        return None
    log.info("actualizacion disponible: %s (actual %s)", info.version, __version__)
    return info


def _from_github(timeout: float) -> UpdateInfo | None:
    response = requests.get(
        RELEASES_API,
        headers={"Accept": "application/vnd.github+json", "User-Agent": USER_AGENT},
        timeout=timeout,
    )
    if response.status_code == 404:
        return None
    response.raise_for_status()
    data = response.json()
    asset = pick_asset(data.get("assets") or [])
    if asset is None:
        return None
    return UpdateInfo(
        version=str(data.get("tag_name") or data.get("name") or ""),
        url=asset["browser_download_url"],
        notes=str(data.get("body") or "").strip(),
        size=int(asset.get("size") or 0),
        asset=str(asset.get("name") or ""),
    )


def _from_manifest(url: str, timeout: float) -> UpdateInfo | None:
    response = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=timeout)
    response.raise_for_status()
    data = response.json()
    if not data.get("version") or not data.get("url"):
        return None
    return UpdateInfo(
        version=str(data["version"]),
        url=str(data["url"]),
        notes=str(data.get("notes") or "").strip(),
        size=int(data.get("size") or 0),
        asset=str(data.get("name") or ""),
    )


def pick_asset(assets: list[dict]) -> dict | None:
    """Elige el .zip de Windows de la release."""
    zips = [asset for asset in assets if str(asset.get("name", "")).lower().endswith(".zip")]
    if not zips:
        return None
    preferred = [asset for asset in zips if ASSET_HINT.lower() in str(asset.get("name", "")).lower()]
    return (preferred or zips)[0]


# ------------------------------------------------------------------- descarga


def download(info: UpdateInfo, dest: Path, progress: Progress | None = None) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with requests.get(
        info.url,
        stream=True,
        timeout=60,
        headers={"User-Agent": USER_AGENT},
    ) as response:
        response.raise_for_status()
        total = int(response.headers.get("Content-Length") or info.size or 0)
        done = 0
        with dest.open("wb") as handle:
            for chunk in response.iter_content(chunk_size=256 * 1024):
                if not chunk:
                    continue
                handle.write(chunk)
                done += len(chunk)
                if progress is not None:
                    progress(done, total)
    return dest


def extract(zip_path: Path, workdir: Path) -> Path:
    """Descomprime la release y devuelve la carpeta que contiene el .exe."""
    target = workdir / "new"
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True, exist_ok=True)
    root = target.resolve()

    with zipfile.ZipFile(zip_path) as archive:
        for member in archive.infolist():
            destination = (target / member.filename).resolve()
            if root not in destination.parents and destination != root:
                raise RuntimeError("el zip de actualizacion contiene rutas no seguras")
        archive.extractall(target)

    return find_exe_root(target)


def find_exe_root(base: Path) -> Path:
    direct = base / EXE_NAME
    if direct.exists():
        return base
    candidates = [path.parent for path in base.rglob(EXE_NAME)]
    if not candidates:
        raise RuntimeError(f"el paquete de actualizacion no contiene {EXE_NAME}")
    return min(candidates, key=lambda path: len(path.parts))


def install_dir() -> Path:
    return Path(sys.executable).resolve().parent


# ------------------------------------------------------------------- aplicacion

_SCRIPT = r"""$ErrorActionPreference = 'Continue'
$waitPid = __PID__
$source = __SOURCE__
$target = __TARGET__
$exe = __EXE__
$log = __LOG__

function Write-Log([string]$message) {
    try { "$(Get-Date -Format o) $message" | Out-File -Append -Encoding utf8 -FilePath $log } catch {}
}

Write-Log "esperando a que cierre EveBigBrother (pid $waitPid)"
while (Get-Process -Id $waitPid -ErrorAction SilentlyContinue) { Start-Sleep -Milliseconds 400 }
Start-Sleep -Milliseconds 800

# el adb empaquetado puede seguir vivo y bloquear _internal\adbutils\...\adb.exe
Get-Process adb -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -and $_.Path.StartsWith($target, [System.StringComparison]::OrdinalIgnoreCase) } |
    Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 500

$ok = $false
for ($attempt = 1; $attempt -le 5 -and -not $ok; $attempt++) {
    Write-Log "copiando archivos (intento $attempt)"
    robocopy $source $target /MIR /R:3 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -lt 8) { $ok = $true } else { Start-Sleep -Seconds 2 }
}

if ($ok) {
    Write-Log "actualizacion aplicada; reiniciando"
} else {
    Write-Log "no se pudo copiar (robocopy $LASTEXITCODE); se abre la version anterior"
}
Start-Process -FilePath $exe -WorkingDirectory (Split-Path -Parent $exe)

Start-Sleep -Seconds 1
Remove-Item -Recurse -Force $source -ErrorAction SilentlyContinue
Remove-Item -Force -LiteralPath $PSCommandPath -ErrorAction SilentlyContinue
"""


def _ps(value: Path | str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def make_update_script(staging: Path, install: Path, pid: int, log_path: Path) -> str:
    return (
        _SCRIPT.replace("__PID__", str(pid))
        .replace("__SOURCE__", _ps(staging))
        .replace("__TARGET__", _ps(install))
        .replace("__EXE__", _ps(install / EXE_NAME))
        .replace("__LOG__", _ps(log_path))
    )


def apply_update(staging: Path, install: Path, pid: int) -> Path:
    """Lanza el script que reemplaza la app cuando el proceso actual termine."""
    workdir = staging.parent
    script = workdir / "apply_update.ps1"
    log_path = workdir / "update.log"
    script.write_text(make_update_script(staging, install, pid, log_path), encoding="utf-8")

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-WindowStyle",
            "Hidden",
            "-File",
            str(script),
        ],
        cwd=str(workdir),
        creationflags=creationflags,
        close_fds=True,
    )
    log.info("actualizador lanzado; cerrando para reiniciar en la nueva version")
    return script


def new_workdir() -> Path:
    """Carpeta temporal nueva; limpia restos de actualizaciones antiguas."""
    base = Path(tempfile.gettempdir())
    cutoff = time.time() - 24 * 3600
    for old in base.glob("evebb-update-*"):
        try:
            if old.is_dir() and old.stat().st_mtime < cutoff:
                shutil.rmtree(old, ignore_errors=True)
        except OSError:
            pass
    return Path(tempfile.mkdtemp(prefix="evebb-update-"))
