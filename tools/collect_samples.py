#!/usr/bin/env python3
"""Recolector de muestras para calibrar la deteccion.

Graba capturas del emulador en samples/ para poder ajustar despues, sin el juego
abierto:
  - umbrales de color para aislar el texto de los iconos
  - altura de fila y segmentacion del listado
  - perfiles de OCR y fuzzy matching

Uso:
    python tools/collect_samples.py --device Jita --seconds 120
    python tools/collect_samples.py --device Jita --interval 1.5 --seconds 60

Las muestras van a samples/<device>/ y NO se suben al repo (.gitignore).
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# Regiones del programa actual (540x960). Se guardan tambien recortadas para
# poder iterar sobre ellas directamente.
TICKER_REGION = (728, 43, 956, 212)
PLAYER_REGION = (774, 502, 956, 537)


def load_devices() -> dict[str, str]:
    devices: dict[str, str] = {}
    for line in (BASE_DIR / "devices.txt").read_text(encoding="utf-8").splitlines():
        parts = line.strip().split()
        if len(parts) == 2:
            devices[parts[0]] = parts[1]
    return devices


def capture(serial: str, out: Path) -> bool:
    result = subprocess.run(
        f'adb -s {serial} exec-out screencap -p > "{out}"',
        shell=True,
        capture_output=True,
        timeout=20,
    )
    return result.returncode == 0 and out.exists() and out.stat().st_size > 0


def crop(src: Path, dst: Path, box: tuple[int, int, int, int]) -> None:
    try:
        from PIL import Image

        with Image.open(src) as img:
            img.crop(box).save(dst)
    except Exception as exc:  # noqa: BLE001 - una muestra corrupta no debe cortar la grabacion
        print(f"  ! recorte fallido: {exc}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--device", help="nombre del dispositivo en devices.txt (por defecto: el primero)")
    parser.add_argument("--interval", type=float, default=2.0, help="segundos entre capturas (default 2.0)")
    parser.add_argument("--seconds", type=float, default=120.0, help="duracion total en segundos (default 120)")
    args = parser.parse_args()

    devices = load_devices()
    if not devices:
        print("devices.txt esta vacio o mal formado (formato: 'Nombre serial')")
        return 1

    name = args.device or next(iter(devices))
    if name not in devices:
        print(f"dispositivo '{name}' no esta en devices.txt. Opciones: {', '.join(devices)}")
        return 1

    serial = devices[name]
    out_dir = BASE_DIR / "samples" / name
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"dispositivo : {name} ({serial})")
    print(f"salida      : {out_dir}")
    print(f"ritmo       : 1 captura cada {args.interval}s durante {args.seconds}s")
    print("Ctrl+C para terminar antes.\n")

    # Comprobacion rapida de que ADB ve el dispositivo.
    probe = subprocess.run(["adb", "-s", serial, "get-state"], capture_output=True, text=True)
    if probe.returncode != 0 or "device" not in probe.stdout:
        print(f"ADB no ve el dispositivo. Ejecuta 'adb connect {serial}' y comprueba 'adb devices'.")
        return 1

    start = time.time()
    saved = 0
    try:
        while time.time() - start < args.seconds:
            stamp = int((time.time() - start) * 1000)
            full = out_dir / f"frame_{stamp:07d}.png"
            if capture(serial, full):
                crop(full, out_dir / f"ticker_{stamp:07d}.png", TICKER_REGION)
                crop(full, out_dir / f"players_{stamp:07d}.png", PLAYER_REGION)
                saved += 1
                print(f"\r  guardadas: {saved}", end="", flush=True)
            else:
                print("\n  ! captura fallida, reintentando...")
            time.sleep(max(args.interval, 0.2))
    except KeyboardInterrupt:
        print("\n  interrumpido por el usuario")

    print(f"\n\nlisto: {saved} frames en {out_dir}")
    print("Dime la ruta cuando termines y ajusto la deteccion con muestras reales.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
