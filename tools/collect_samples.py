#!/usr/bin/env python3
"""Recolector de muestras para calibrar la deteccion.

Graba capturas del emulador en samples/<dispositivo>/ para poder ajustar la
geometria de las zonas (config/settings.toml) sin tener el juego abierto.

Uso:
    python tools/collect_samples.py --device Jita --seconds 120
    python tools/collect_samples.py --device Jita --interval 1.5 --seconds 60
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from evebb import config  # noqa: E402


def capture(adb: str, serial: str, out: Path) -> bool:
    result = subprocess.run(
        [adb, "-s", serial, "exec-out", "screencap", "-p"], capture_output=True, timeout=20
    )
    if result.returncode != 0 or not result.stdout:
        return False
    out.write_bytes(result.stdout)
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, default=config.DEFAULT_CONFIG)
    parser.add_argument("--device", help="nombre del dispositivo en la config (por defecto: el primero)")
    parser.add_argument("--adb", default=str(BASE_DIR / "adb.exe"), help="ruta a adb.exe")
    parser.add_argument("--interval", type=float, default=2.0)
    parser.add_argument("--seconds", type=float, default=120.0)
    args = parser.parse_args()

    settings = config.load(args.config)
    if not settings.devices:
        print("no hay dispositivos en la configuracion")
        return 1

    name = args.device or settings.devices[0].name
    device = next((d for d in settings.devices if d.name == name), None)
    if device is None:
        print(f"dispositivo '{name}' no encontrado. Opciones: {', '.join(d.name for d in settings.devices)}")
        return 1

    adb = args.adb if Path(args.adb).exists() else "adb"
    out_dir = BASE_DIR / "samples" / device.name
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"dispositivo : {device.name} ({device.serial})")
    print(f"salida      : {out_dir}")
    print(f"zonas       : {', '.join(w.name for w in device.watches)}")
    print(f"ritmo       : 1 captura cada {args.interval}s durante {args.seconds}s\n")

    start = time.time()
    saved = 0
    try:
        while time.time() - start < args.seconds:
            stamp = int((time.time() - start) * 1000)
            frame_path = out_dir / f"frame_{stamp:07d}.png"
            if capture(adb, device.serial, frame_path):
                from PIL import Image

                with Image.open(frame_path) as image:
                    for watch in device.watches:
                        top = watch.y
                        bottom = int(round(watch.y + watch.pitch * watch.rows))
                        image.crop((watch.x[0], top, watch.x[1], bottom)).save(
                            out_dir / f"{watch.name}_{stamp:07d}.png"
                        )
                saved += 1
                print(f"\r  guardadas: {saved}", end="", flush=True)
            else:
                print("\n  ! captura fallida")
            time.sleep(max(args.interval, 0.2))
    except KeyboardInterrupt:
        print("\n  interrumpido")

    print(f"\n\nlisto: {saved} frames en {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
