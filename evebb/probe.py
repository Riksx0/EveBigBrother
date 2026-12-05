"""Assisted calibration: infer the row grid from a crop.

The user only draws a rectangle around the list of names; from there `y`,
`pitch` and `rows` are derived by looking at where the mask has text, without
typing numbers by hand or assuming a specific resolution.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from . import vision
from .config import Watch

DEFAULT_PITCH = 52.0
DEFAULT_FRAME_HEIGHT = 540.0


@dataclass(slots=True)
class Calibration:
    watch: Watch
    bands: list[tuple[int, int]]  # text bands in absolute coordinates
    used: bool = True
    estimated: bool = False  # grid inferred without text (empty list)


def row_height_for(pitch: float) -> int:
    """Height of the OCR crop for a row, covering name + ship type."""
    rounded = int(round(pitch))
    return max(12, min(rounded - 14, rounded - 2))


def find_bands(
    mask: np.ndarray,
    *,
    min_height: int = 6,
    max_gap: int = 4,
    threshold_ratio: float = 0.04,
) -> list[tuple[int, int]]:
    """Horizontal bands with text in a mask (255 = text)."""
    if mask.size == 0:
        return []

    profile = (mask > 0).sum(axis=1).astype(np.float32)
    peak = float(profile.max())
    if peak <= 0:
        return []

    # the relative threshold ignores the noise of one or two stray specks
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
    """Columns with the most text in the mask, as (left, right).

    Used to discard distance numbers and icons when the user draws the box too
    wide: the names form the widest block.
    """
    if mask.size == 0:
        return None

    density = (mask > 0).sum(axis=0)
    best: tuple[int, int, int] | None = None  # (pixels, left, right)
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
    """Infer (y, pitch, rows) from the detected text bands.

    Tries every gap between bands as the pitch (and its divisors, in case an
    intermediate row is missing) and keeps the grid that explains the most
    bands; on a tie the larger pitch wins (avoids phantom grids).
    Missing rows *between* detected ones are filled in, so a temporarily
    empty row does not reduce the number of watched rows.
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
    name: str = "ships",
    ocr: bool = True,
) -> Calibration | None:
    """Turn a rectangle drawn by the user into a `Watch`."""
    height, width = frame.shape[:2]
    x1, y1, x2, y2 = rect
    x1, x2 = sorted((max(0, min(x1, width)), max(0, min(x2, width))))
    y1, y2 = sorted((max(0, min(y1, height)), max(0, min(y2, height))))
    if x2 - x1 < 20 or y2 - y1 < 12:
        return None

    mask = vision.text_mask(frame[y1:y2, x1:x2])

    # if the box included distance numbers or icons, keep the column block
    # where the names are before measuring the rows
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
        # a single row: the pitch cannot be known; use the band height + padding
        pitch = float(max(heights) + 8)

    # drop headers or partial bands (they do not fit the grid)
    tolerance = max(3.0, pitch * 0.12)
    bands = [
        band
        for band in bands
        if abs((band[0] - y) - round((band[0] - y) / pitch) * pitch) <= tolerance
    ]

    # refine the columns using only the valid rows (keeps the header
    # "ships" from widening the crop towards the icon)
    row_mask = np.zeros_like(mask)
    for top, bottom in bands:
        row_mask[top - y1 : bottom - y1] = mask[top - y1 : bottom - y1]
    columns = widest_column_run(row_mask)
    if columns is not None:
        left, right = columns
        new_x1 = max(x1, x1 + left - 2)
        # the right edge is left loose (longer names may not be in that
        # capture), but without reaching the scrollbar
        new_x2 = min(x2, max(x1 + right + 12, new_x1 + 124))
        if new_x2 - new_x1 >= 20:
            x1, x2 = new_x1, new_x2

    # also watch some empty slots below the last visible row: while calibrating
    # the list may have fewer ships than slots, and we want to detect the ones
    # that appear later. If the box was drawn too tall, rows are not invented.
    max_rows = max(1, int((y2 - y) // pitch))
    if len(tops) >= 2:
        rows = max(rows, min(max_rows, rows + 2))
    else:
        rows = 1
    rows = max(1, min(rows, 24))

    # the OCR crop must cover name + ship type (second line in color, which
    # the mask does not see), without spilling into the next row
    watch = Watch(
        name=name,
        x=(x1, x2),
        y=int(round(y)),
        pitch=round(pitch, 1),
        rows=rows,
        row_height=row_height_for(pitch),
        ocr=ocr,
    )
    return Calibration(watch=watch, bands=bands)


def estimate(
    frame: np.ndarray,
    rect: tuple[int, int, int, int],
    *,
    name: str = "ships",
    ocr: bool = True,
    pitch: float | None = None,
) -> Calibration | None:
    """Estimate a row grid from the rectangle when the list has no text.

    The user draws the box around the list slots (including empty ones). The
    pitch falls back to the current watch's value, or to a default scaled with
    the frame height, so an empty panel can be calibrated without waiting for
    a ship to appear.
    """
    height, width = frame.shape[:2]
    x1, y1, x2, y2 = rect
    x1, x2 = sorted((max(0, min(x1, width)), max(0, min(x2, width))))
    y1, y2 = sorted((max(0, min(y1, height)), max(0, min(y2, height))))
    if x2 - x1 < 20 or y2 - y1 < 12:
        return None

    if pitch is None or pitch <= 0:
        # measured on a 960x540 framebuffer; scale it with the actual frame
        pitch = DEFAULT_PITCH * height / DEFAULT_FRAME_HEIGHT
    pitch = max(20.0, min(220.0, float(pitch)))

    # the box should cover the slots, so the first slot starts at its top edge;
    # a small offset keeps the OCR crop away from the panel border
    top = y1 + min(6.0, max(2.0, pitch * 0.08))
    rows = max(1, math.ceil((y2 - y1) / pitch))
    rows = min(rows, 24)

    watch = Watch(
        name=name,
        x=(x1, x2),
        y=int(round(top)),
        pitch=round(pitch, 1),
        rows=rows,
        row_height=row_height_for(pitch),
        ocr=ocr,
    )
    return Calibration(watch=watch, bands=[], estimated=True)


def preview_boxes(watch: Watch, frame_height: int) -> list[tuple[int, int, int, int]]:
    """Absolute boxes for each row, clipped to the frame height."""
    boxes = []
    for index in range(watch.rows):
        top = int(round(watch.y + index * watch.pitch))
        bottom = min(frame_height, top + watch.row_height)
        if top < frame_height:
            boxes.append((watch.x[0], top, watch.x[1], bottom))
    return boxes
