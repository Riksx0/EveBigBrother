"""Calibracion asistida: deduce la rejilla de filas a partir de un recorte.

El usuario solo dibuja un rectangulo alrededor de la lista de nombres; de ahi se
sacan `y`, `pitch` y `rows` mirando donde hay texto en la mascara, sin escribir
numeros a mano ni asumir una resolucion concreta.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import vision
from .config import Watch


@dataclass(slots=True)
class Calibration:
    watch: Watch
    bands: list[tuple[int, int]]  # franjas de texto en coordenadas absolutas
    used: bool = True


def find_bands(
    mask: np.ndarray,
    *,
    min_height: int = 6,
    max_gap: int = 4,
    threshold_ratio: float = 0.04,
) -> list[tuple[int, int]]:
    """Franjas horizontales con texto en una mascara (255 = texto)."""
    if mask.size == 0:
        return []

    profile = (mask > 0).sum(axis=1).astype(np.float32)
    peak = float(profile.max())
    if peak <= 0:
        return []

    # el umbral relativo ignora el ruido de una o dos motas sueltas
    active = profile > max(1.5, peak * threshold_ratio)

    runs: list[list[int]] = []
    start: int | None = None
    for y, on in enumerate(active):
        if on and start is None:
            start = y
        elif not on and start is not None:
            runs.append([start, y])
            start = None
    if start is not None:
        runs.append([start, len(active)])

    merged: list[list[int]] = []
    for top, bottom in runs:
        if merged and top - merged[-1][1] <= max_gap:
            merged[-1][1] = bottom
        else:
            merged.append([top, bottom])

    return [(top, bottom) for top, bottom in merged if bottom - top >= min_height]


def widest_column_run(
    mask: np.ndarray,
    *,
    max_gap: int = 6,
    min_density: int = 3,
) -> tuple[int, int] | None:
    """Columnas con mas texto de la mascara, como (izquierda, derecha).

    Sirve para descartar los numeros de distancia y los iconos cuando el usuario
    dibuja el recuadro demasiado ancho: los nombres forman el bloque mas ancho.
    """
    if mask.size == 0:
        return None

    density = (mask > 0).sum(axis=0)
    best: tuple[int, int, int] | None = None  # (pixeles, izq, der)
    start: int | None = None
    gap = 0
    for x, value in enumerate(density):
        if value >= min_density:
            if start is None:
                start = x
            gap = 0
        elif start is not None:
            gap += 1
            if gap > max_gap:
                end = x - gap
                total = int(density[start : end + 1].sum())
                if best is None or total > best[0]:
                    best = (total, start, end)
                start = None
                gap = 0
    if start is not None:
        end = len(density) - 1
        while end > start and density[end] < min_density:
            end -= 1
        total = int(density[start : end + 1].sum())
        if best is None or total > best[0]:
            best = (total, start, end)

    if best is None:
        return None
    _, left, right = best
    return left, right


def infer_grid(tops: list[int]) -> tuple[float, float, int]:
    """Deduce (y, pitch, filas) de las franjas de texto detectadas.

    Prueba como paso todos los huecos entre franjas (y sus divisores, por si
    falta una fila intermedia) y se queda con la rejilla que explica mas
    franjas; en caso de empate gana el paso mayor (evita rejillas fantasma).
    Las filas que falten *entre* las detectadas se rellenan, de modo que una
    fila transitoriamente apagada no reduce el numero de filas vigiladas.
    """
    if not tops:
        return 0.0, 0.0, 0
    if len(tops) == 1:
        return float(tops[0]), 0.0, 1

    diffs = [b - a for a, b in zip(tops, tops[1:], strict=False) if b - a >= 6]
    candidates: set[float] = set()
    for diff in diffs:
        for divisor in (1, 2, 3, 4):
            pitch = diff / divisor
            if 28 <= pitch <= 220:
                candidates.add(round(pitch, 2))
    if not candidates:
        return float(tops[0]), 0.0, 1

    best_score = -1
    best_pitch = 0.0
    best_origin = tops[0]
    for origin in tops:
        for pitch in candidates:
            tolerance = max(3.0, pitch * 0.12)
            score = sum(
                1
                for top in tops
                if abs((top - origin) - round((top - origin) / pitch) * pitch) <= tolerance
            )
            if score > best_score or (score == best_score and pitch > best_pitch):
                best_score, best_pitch, best_origin = score, pitch, origin

    aligned = [
        top
        for top in tops
        if abs((top - best_origin) - round((top - best_origin) / best_pitch) * best_pitch)
        <= max(3.0, best_pitch * 0.12)
    ]
    if not aligned:
        return float(tops[0]), 0.0, 1

    y = float(min(aligned))
    rows = int(round((max(aligned) - y) / best_pitch)) + 1
    return y, float(best_pitch), max(1, rows)


def calibrate(
    frame: np.ndarray,
    rect: tuple[int, int, int, int],
    *,
    name: str = "naves",
    ocr: bool = True,
) -> Calibration | None:
    """Convierte un rectangulo dibujado por el usuario en una `Watch`."""
    height, width = frame.shape[:2]
    x1, y1, x2, y2 = rect
    x1, x2 = sorted((max(0, min(x1, width)), max(0, min(x2, width))))
    y1, y2 = sorted((max(0, min(y1, height)), max(0, min(y2, height))))
    if x2 - x1 < 20 or y2 - y1 < 12:
        return None

    mask = vision.text_mask(frame[y1:y2, x1:x2])

    # si el recuadro incluia numeros de distancia o iconos, quedarse con el
    # bloque de columnas donde estan los nombres antes de medir las filas
    columns = widest_column_run(mask)
    if columns is not None:
        left, right = columns
        new_x1 = max(x1, x1 + left - 2)
        new_x2 = min(x2, x1 + right + 3)
        if new_x2 - new_x1 >= 20:
            x1, x2 = new_x1, new_x2
            mask = vision.text_mask(frame[y1:y2, x1:x2])

    bands = [(y1 + top, y1 + bottom) for top, bottom in find_bands(mask)]
    if not bands:
        return None

    tops = [top for top, _ in bands]
    heights = [bottom - top for top, bottom in bands]
    y, pitch, rows = infer_grid(tops)

    if pitch <= 0:
        # una sola fila: no hay forma de saber el paso; usa el alto de la franja + aire
        pitch = float(max(heights) + 8)

    # descarta cabeceras o franjas a medias (no encajan en la rejilla)
    tolerance = max(3.0, pitch * 0.12)
    bands = [
        band
        for band in bands
        if abs((band[0] - y) - round((band[0] - y) / pitch) * pitch) <= tolerance
    ]

    # afina las columnas usando solo las filas validas (evita que la cabecera
    # "naves" ensanche el recorte hacia el icono)
    row_mask = np.zeros_like(mask)
    for top, bottom in bands:
        row_mask[top - y1 : bottom - y1] = mask[top - y1 : bottom - y1]
    columns = widest_column_run(row_mask)
    if columns is not None:
        left, right = columns
        new_x1 = max(x1, x1 + left - 2)
        # el borde derecho se deja holgado (los nombres mas largos pueden no
        # estar en esa captura), pero sin llegar a la barra de scroll
        new_x2 = min(x2, max(x1 + right + 12, new_x1 + 124))
        if new_x2 - new_x1 >= 20:
            x1, x2 = new_x1, new_x2

    # vigilar tambien algun hueco vacio bajo la ultima fila visible: al calibrar
    # la lista puede tener menos naves que huecos, y queremos detectar las que
    # aparezcan despues. Si el recuadro se dibujo muy alto no se inventan filas.
    max_rows = max(1, int((y2 - y) // pitch))
    if len(tops) >= 2:
        rows = max(rows, min(max_rows, rows + 2))
    else:
        rows = 1
    rows = max(1, min(rows, 24))

    # el recorte de OCR debe cubrir nombre + tipo de nave (segunda linea en color,
    # que la mascara no ve), sin invadir la fila siguiente
    row_height = int(round(pitch)) - 14
    row_height = max(12, min(row_height, int(round(pitch)) - 2))

    watch = Watch(
        name=name,
        x=(x1, x2),
        y=int(round(y)),
        pitch=round(pitch, 1),
        rows=rows,
        row_height=row_height,
        ocr=ocr,
    )
    return Calibration(watch=watch, bands=bands)


def preview_boxes(watch: Watch, frame_height: int) -> list[tuple[int, int, int, int]]:
    """Cajas absolutas de cada fila, recortadas al alto del frame."""
    boxes = []
    for index in range(watch.rows):
        top = int(round(watch.y + index * watch.pitch))
        bottom = min(frame_height, top + watch.row_height)
        if top < frame_height:
            boxes.append((watch.x[0], top, watch.x[1], bottom))
    return boxes
