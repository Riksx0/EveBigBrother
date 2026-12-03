#!/usr/bin/env python3
"""Eve Big Brother - monitoreo pasivo de listas de jugadores con alertas a Discord.

MODO SOLO LECTURA.
Captura por ADB la region configurada del emulador, detecta cambios y avisa por
webhook. NO envia input al juego: se eliminaron los taps y el envio de mensajes
in-game, que es lo que violaba los terminos de servicio del juego.
"""

from __future__ import annotations

import logging
import logging.handlers
import os
import re
import subprocess
import sys
import threading
import time
from io import BytesIO
from pathlib import Path

import cv2
import pytesseract
import requests
from dotenv import load_dotenv
from PIL import Image, ImageFile

ImageFile.LOAD_TRUNCATED_IMAGES = True

# --------------------------------------------------------------------------- #
# Configuracion
# --------------------------------------------------------------------------- #

BASE_DIR = Path(__file__).resolve().parent


def _setup_logging() -> logging.Logger:
    level = getattr(logging, os.getenv("LOG_LEVEL", "INFO").upper(), logging.INFO)
    fmt = logging.Formatter(
        fmt="%(asctime)s %(levelname)-7s [%(threadName)-10s] %(message)s",
        datefmt="%H:%M:%S",
    )

    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(fmt)

    file_handler = logging.handlers.RotatingFileHandler(
        BASE_DIR / "evebb.log", maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)

    logging.basicConfig(level=level, handlers=[stream, file_handler], force=True)
    return logging.getLogger("evebb")


load_dotenv(BASE_DIR / ".env")
log = _setup_logging()

DISCORD_WEBHOOK = (os.getenv("DISCORD_WEBHOOK") or "").strip()

# Intervalo de sondeo del hilo de imagen, en segundos.
POLL_INTERVAL = 0.8

# Evento global de parada. Todos los hilos duermen con .wait() para salir al instante.
STOP = threading.Event()

# Evita que varios hilos escriban al webhook a la vez.
MUTEX = threading.Lock()


# --------------------------------------------------------------------------- #
# Carga de ficheros de configuracion
# --------------------------------------------------------------------------- #


def load_corporation_names(file_path: str | Path) -> list[str]:
    """Devuelve los tickers normalizados.

    Acepta el formato viejo (todo en una linea, entre comillas y separado por
    comas) y el nuevo (un ticker por linea). El formato viejo hacia que cada
    "nombre" fuese una linea entera y el filtro no coincidiese nunca.
    """
    text = Path(file_path).read_text(encoding="utf-8")
    tokens = re.findall(r'"([^"]+)"', text) or re.split(r"[,\s]+", text)
    return sorted({t.strip().upper() for t in tokens if t.strip()})


def load_devices(file_path: str | Path) -> dict[str, list]:
    """Mapa 'nombre -> [serial ADB, activo]'."""
    devices: dict[str, list] = {}
    for line in Path(file_path).read_text(encoding="utf-8").splitlines():
        parts = line.strip().split()
        if len(parts) == 2:
            devices[parts[0]] = [parts[1], False]
    return devices


DEVICES = load_devices(BASE_DIR / "devices.txt")
CORPORATION_NAMES = load_corporation_names(BASE_DIR / "corporation_names.txt")

if not DEVICES:
    log.warning("devices.txt no tiene ningun dispositivo con formato 'Nombre serial'")
if not CORPORATION_NAMES:
    log.warning("corporation_names.txt esta vacio: no se filtrara ninguna corporacion")
if not DISCORD_WEBHOOK:
    log.error("DISCORD_WEBHOOK no esta configurada en .env: las alertas se perderan")


# --------------------------------------------------------------------------- #
# Captura y comparacion
# --------------------------------------------------------------------------- #


def screenc(serial: str, out_path: Path) -> bool:
    """Captura la pantalla del emulador a disco."""
    try:
        result = subprocess.run(
            f'adb -s {serial} exec-out screencap -p > "{out_path}"',
            shell=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=20,
        )
    except subprocess.TimeoutExpired:
        log.warning("[%s] captura agotada (timeout)", serial)
        return False

    if result.returncode != 0 or not out_path.exists() or out_path.stat().st_size == 0:
        log.warning("[%s] captura fallida: %s", serial, result.stderr.decode(errors="ignore").strip())
        return False
    return True


def crop(x1: int, y1: int, x2: int, y2: int, src: Path, dst: Path) -> bool:
    try:
        with Image.open(src) as img:
            img.crop((x1, y1, x2, y2)).save(dst)
        return True
    except Exception as exc:  # noqa: BLE001 - la captura puede llegar corrupta
        log.debug("recorte fallido %s: %s", dst.name, exc)
        return False


def load_gray(path1: Path, path2: Path):
    return cv2.imread(str(path1), 0), cv2.imread(str(path2), 0)


def images_differ(src, tpl) -> tuple[bool, float]:
    """True si las imagenes difieren. Devuelve tambien el score de correlacion."""
    if src is None or tpl is None:
        return False, 0.0
    try:
        result = cv2.matchTemplate(src, tpl, cv2.TM_CCOEFF_NORMED)
    except cv2.error:
        return False, 0.0
    _, max_val, _, _ = cv2.minMaxLoc(result)
    return max_val < 0.99, float(max_val)


def ocr_text(image_path: Path) -> str:
    try:
        with Image.open(image_path) as img:
            return pytesseract.image_to_string(img)
    except Exception as exc:  # noqa: BLE001
        log.warning("OCR fallido en %s: %s", image_path.name, exc)
        return ""


def find_corporation(text: str, corporation_names: list[str]) -> str | None:
    """Primer ticker conocido que aparezca en el texto OCR."""
    haystack = text.upper()
    for name in corporation_names:
        if name in haystack:
            return name
    return None


# --------------------------------------------------------------------------- #
# Discord
# --------------------------------------------------------------------------- #


def post_discord(content: str, image: Image.Image | None = None) -> bool:
    """Envia un mensaje (con imagen opcional) al webhook."""
    if not DISCORD_WEBHOOK:
        log.error("alerta descartada, falta DISCORD_WEBHOOK: %s", content)
        return False

    files = None
    if image is not None:
        buffer = BytesIO()
        image.save(buffer, format="PNG")
        buffer.seek(0)
        files = {"file": ("image.png", buffer)}

    try:
        response = requests.post(
            DISCORD_WEBHOOK, data={"content": content}, files=files, timeout=10
        )
    except requests.RequestException as exc:
        log.error("fallo de red al enviar a Discord: %s", exc)
        return False

    if response.status_code in (200, 204):
        log.info("alerta enviada a Discord")
        return True

    if response.status_code == 429:
        retry_after = response.json().get("retry_after", "?")
        log.warning("Discord rate limit, reintentar en %s s", retry_after)
        return False

    log.error("Discord respondio %s: %s", response.status_code, response.text[:200])
    return False


def send_alert(tag: str, screenshot: Path | None, extra: str = "") -> None:
    """Envia el screenshot del dispositivo al webhook (o solo texto si no hay imagen)."""
    with MUTEX:
        message = f"**{tag}** {extra}".strip()
        if screenshot is None:
            post_discord(message)
            return
        try:
            with Image.open(screenshot) as image:
                post_discord(message, image)
        except OSError as exc:
            log.error("[%s] no se pudo abrir la captura: %s", tag, exc)


# --------------------------------------------------------------------------- #
# Bucle por dispositivo
# --------------------------------------------------------------------------- #


def start_monitoring() -> None:
    """Arranca un hilo por dispositivo."""
    if STOP.is_set():
        log.warning("monitoreo ya detenido; reinicia la aplicacion para volver a arrancar")
        return

    for tag in DEVICES:
        thread = threading.Thread(target=monitor_device, args=(tag,), name=f"dev-{tag}", daemon=True)
        thread.start()
        log.info("[%s] hilo iniciado (%s)", tag, DEVICES[tag][0])

    log.info("sistema de deteccion en linea; monitoreando: %s", ", ".join(DEVICES))
    send_alert("Sistema", None, extra=f"en linea. Monitoreando: {', '.join(DEVICES)}")


def monitor_device(tag: str) -> None:
    serial = DEVICES[tag][0]
    shot = BASE_DIR / f"{tag}_1.png"
    new_list = BASE_DIR / f"new_{tag}_list.png"
    new_players = BASE_DIR / f"new_{tag}_playerList.png"
    old_players = BASE_DIR / f"old_{tag}_playerList.png"

    # Estado inicial: se parte de las plantillas de referencia.
    new_list.write_bytes((BASE_DIR / "list.png").read_bytes())
    old_players.write_bytes((BASE_DIR / "playerList.png").read_bytes())
    new_players.write_bytes((BASE_DIR / "playerList.png").read_bytes())

    threading.Thread(target=_watch_player_list, args=(tag,), name=f"list-{tag}", daemon=True).start()
    _watch_local_chat(tag, serial, shot, new_list)


def _watch_local_chat(tag: str, serial: str, shot: Path, new_list: Path) -> None:
    """Detecta cambios de texto en la lista de jugadores (OCR)."""
    last_text: str | None = None

    while not STOP.is_set():
        if not screenc(serial, shot):
            STOP.wait(3.0)
            continue

        if not crop(728, 43, 956, 212, shot, new_list):
            STOP.wait(1.0)
            continue

        text = ocr_text(new_list)

        known = find_corporation(text, CORPORATION_NAMES)
        if known:
            log.debug("[%s] corporacion conocida %s, se ignora", tag, known)
            last_text = text
            STOP.wait(0.5)
            continue

        if text != last_text:
            last_text = text
            log.info("[%s] cambio de texto detectado, enviando alerta", tag)
            send_alert(tag, shot)

        STOP.wait(0.5)


def _watch_player_list(tag: str, serial: str) -> None:
    """Detecta cambios de imagen en el listado de naves."""
    shot = BASE_DIR / f"{tag}_2.png"
    new_players = BASE_DIR / f"new_{tag}_playerList.png"
    old_players = BASE_DIR / f"old_{tag}_playerList.png"
    misses = 0

    while not STOP.is_set():
        if not screenc(serial, shot):
            STOP.wait(3.0)
            continue

        STOP.wait(POLL_INTERVAL)

        if not crop(774, 502, 956, 537, shot, new_players):
            continue

        new_img, old_img = load_gray(new_players, old_players)
        differ, score = images_differ(new_img, old_img)

        if score <= 0.01:
            log.debug("[%s] posible fallo de captura (score %.4f)", tag, score)
            STOP.wait(3.0)
            continue

        if not differ:
            continue

        misses += 1
        if misses < 2:
            log.debug("[%s] posible cambio, confirmando...", tag)
            STOP.wait(2.0)
            continue

        misses = 0
        log.info("[%s] naves detectadas en el listado (score %.4f)", tag, score)
        send_alert(tag, shot)

        if new_img is not None:
            cv2.imwrite(str(old_players), new_img, [cv2.IMWRITE_PNG_COMPRESSION, 0])

        # Ventana de gracia para no repetir la alerta mientras se estabiliza.
        STOP.wait(40.0)


# --------------------------------------------------------------------------- #
# Interfaz (el dashboard real llega en la fase 4)
# --------------------------------------------------------------------------- #


def main() -> None:
    import tkinter as tk

    root = tk.Tk()
    root.title("Eve Big Brother")
    try:
        root.iconphoto(True, tk.PhotoImage(file=str(BASE_DIR / "icon.png")))
    except tk.TclError:
        pass

    frame = tk.Frame(root)
    frame.pack(side="bottom", fill="x")

    status = tk.Label(
        root,
        text=f"{len(DEVICES)} dispositivo(s) | webhook {'OK' if DISCORD_WEBHOOK else 'FALTA'} | modo solo lectura",
        fg="green" if DISCORD_WEBHOOK else "red",
    )
    status.pack(pady=6)

    start_button = tk.Button(frame, text="Start Monitoring", command=start_monitoring)
    start_button.pack(side="top", padx=5, pady=5)

    def on_stop() -> None:
        log.info("deteniendo monitoreo...")
        STOP.set()
        start_button.config(state="disabled")
        root.after(400, root.destroy)

    stop_button = tk.Button(frame, text="Stop Monitoring", command=on_stop)
    stop_button.pack(side="top", padx=5, pady=5)

    tk.Label(frame, text="Discord: riksx | GitHub: Riksx0").pack(side="bottom", padx=5, pady=5)

    root.protocol("WM_DELETE_WINDOW", on_stop)
    root.mainloop()
    log.info("aplicacion cerrada")


if __name__ == "__main__":
    main()
