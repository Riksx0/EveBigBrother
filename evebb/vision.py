"""Image processing: text mask, per-row signatures and crops."""

from __future__ import annotations

import hashlib

import cv2
import numpy as np

# Text isolation settings. Icons are colored; in-game text is
# mostly neutral and bright.
SATURATION_MAX = 70
VALUE_MIN = 130
# The HUD label is pure white over a bright planet, so it can use a stricter
# brightness floor: it keeps the glyph interior (an "e" stays an "e") and
# drops the planet highlight that breaks the recognizer at 1080p.
HUD_VALUE_MIN = 170
SIGNATURE_SIZE = (48, 8)
CHANGE_THRESHOLD = 8.0


def text_mask(
    frame_bgr: np.ndarray,
    *,
    saturation_max: int = SATURATION_MAX,
    value_min: int = VALUE_MIN,
) -> np.ndarray:
    """Return a binary mask of the text, discarding icons and color."""
    hsv = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2HSV)
    mask = (
        (hsv[:, :, 1] < saturation_max) & (hsv[:, :, 2] > value_min)
    ).astype(np.uint8) * 255
    return mask


def row_slice(mask: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray:
    x1, y1, x2, y2 = box
    h, w = mask.shape[:2]
    x1, x2 = max(0, min(x1, w)), max(0, min(x2, w))
    y1, y2 = max(0, min(y1, h)), max(0, min(y2, h))
    return mask[y1:y2, x1:x2]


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


def signature(row_mask: np.ndarray) -> np.ndarray:
    """Compact fingerprint, tolerant to background noise."""
    if row_mask.size == 0:
        return np.zeros(SIGNATURE_SIZE[::-1], np.float32)
    return cv2.resize(row_mask, SIGNATURE_SIZE, interpolation=cv2.INTER_AREA).astype(np.float32)


def signature_bytes(sig: np.ndarray) -> str:
    return hashlib.blake2b(sig.tobytes(), digest_size=8).hexdigest()


def is_changed(current: np.ndarray, previous: np.ndarray | None) -> bool:
    if previous is None:
        return True
    return float(cv2.absdiff(current, previous).mean()) > CHANGE_THRESHOLD


def crop_gray(frame_bgr: np.ndarray, box: tuple[int, int, int, int], scale: int = 3) -> np.ndarray:
    x1, y1, x2, y2 = box
    h, w = frame_bgr.shape[:2]
    x1, x2 = max(0, min(x1, w)), max(0, min(x2, w))
    y1, y2 = max(0, min(y1, h)), max(0, min(y2, h))
    gray = cv2.cvtColor(frame_bgr[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY)
    if gray.size == 0:
        return gray
    upscaled = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    pad = 8
    return cv2.copyMakeBorder(upscaled, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=0)


def prepare_text(crop: np.ndarray, scale: int = 4, *, trim: bool = True) -> np.ndarray:
    """Turn a BGR text crop into dark text on white, ready for Tesseract."""
    if crop.size == 0:
        return np.zeros((1, 1), np.uint8)

    # An empty slot has no bright neutral pixels; its dark gradient would
    # otherwise be binarized as text and the OCR would invent CJK glyphs.
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    visible = (hsv[:, :, 1] < SATURATION_MAX) & (hsv[:, :, 2] > VALUE_MIN)
    if int(visible.sum()) < 6:
        blank = np.full((crop.shape[0] * scale, crop.shape[1] * scale), 255, np.uint8)
        pad = 12
        return cv2.copyMakeBorder(blank, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=255)

    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    # flatten the panel gradient without destroying thin strokes
    gray = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(4, 4)).apply(gray)
    up = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    up = cv2.GaussianBlur(up, (3, 3), 0)
    # light text on a dark background -> black text on white
    _, binary = cv2.threshold(up, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)

    # Over a bright planet the background becomes "ink" for Otsu. Fall back to
    # an adaptive threshold that keeps only pixels brighter than their
    # surroundings, which works for both dark and bright backdrops.
    if binary.size and float((binary < 128).mean()) > 0.6:
        block = max(15, 8 * scale + 1)
        if block % 2 == 0:
            block += 1
        adaptive = cv2.adaptiveThreshold(
            up, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY, block, -10
        )
        adaptive = cv2.bitwise_not(adaptive)
        ink = float((adaptive < 128).mean())
        binary = adaptive if 0.005 < ink < 0.6 else np.full_like(up, 255)
    up = binary

    if trim:
        ys, xs = np.where(up < 128)
        if len(xs) and len(ys):
            top = max(0, int(ys.min()) - 4)
            bottom = min(up.shape[0], int(ys.max()) + 5)
            left = max(0, int(xs.min()) - 4)
            right = min(up.shape[1], int(xs.max()) + 5)
            up = up[top:bottom, left:right]

    pad = 12
    return cv2.copyMakeBorder(up, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=255)


def crop_text(
    frame_bgr: np.ndarray,
    box: tuple[int, int, int, int],
    *,
    scale: int = 4,
    fraction: float = 1.0,
    trim: bool = True,
) -> np.ndarray:
    """Crop one text line and prepare it for Tesseract.

    The game draws light text over a dark, slightly graded panel. The crop is
    upscaled, binarized and returned as dark text on a white background, which
    is the layout Tesseract expects. `fraction` keeps only the top part of a
    row, so the ship type on the second line is not fed to the recognizer.
    """
    x1, y1, x2, y2 = box
    h, w = frame_bgr.shape[:2]
    x1, x2 = max(0, min(x1, w)), max(0, min(x2, w))
    y1, y2 = max(0, min(y1, h)), max(0, min(y2, h))
    if fraction < 1.0:
        y2 = y1 + max(8, int(round((y2 - y1) * fraction)))
    return prepare_text(frame_bgr[y1:y2, x1:x2], scale, trim=trim)


def crop_hud_text(
    frame_bgr: np.ndarray,
    box: tuple[int, int, int, int],
    *,
    scale: int = 4,
) -> np.ndarray | None:
    """Isolate the main neutral-bright text line of a HUD label.

    The system label is drawn over planets and right above the constellation
    line, so thresholding the whole rectangle yields garbage. This keeps the
    horizontal bands of the text mask, selects the strongest one, splits it at
    wide gaps (a bright streak on the planet, the colored security status) and
    returns dark text on a white background. Returns ``None`` when the
    rectangle holds no text.
    """
    x1, y1, x2, y2 = box
    height, width = frame_bgr.shape[:2]
    x1, x2 = max(0, min(x1, width)), max(0, min(x2, width))
    y1, y2 = max(0, min(y1, height)), max(0, min(y2, height))
    if x1 >= x2 or y1 >= y2:
        return None

    mask = text_mask(frame_bgr[y1:y2, x1:x2], value_min=HUD_VALUE_MIN)
    box_height = y2 - y1
    bands = find_bands(
        mask,
        min_height=max(4, int(round(box_height * 0.10))),
        max_gap=max(2, int(round(box_height * 0.08))),
    )
    if not bands:
        return None

    # the name is the first line with real text; the dot of an "i" or a small
    # icon above it scores much lower than the line and the constellation
    # below is a separate band
    scores = [int((mask[top:bottom] > 0).sum()) for top, bottom in bands]
    best = max(scores)
    threshold = max(24, int(best * 0.10))
    index = next(position for position, score in enumerate(scores) if score >= threshold)
    band_top, band_bottom = bands[index]
    line = mask[band_top:band_bottom]

    # split the line at wide gaps and keep the leftmost group: the name is the
    # first word and a bright diagonal far to the right is never merged
    max_gap = max(6, min(24, int(round(box_height * 0.35))))
    density = (line > 0).sum(axis=0)
    active = np.where(density > 0)[0]
    if len(active) == 0:
        return None
    left = right = int(active[0])
    for column in active[1:]:
        column = int(column)
        if column - right > max_gap:
            break
        right = column

    band = line[:, left : right + 1]
    if band.size == 0:
        return None

    upscaled = cv2.resize(
        cv2.bitwise_not(band), None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC
    )
    pad = 12
    return cv2.copyMakeBorder(upscaled, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=255)


def thumbnail(frame_bgr: np.ndarray, width: int = 260) -> np.ndarray:
    h, w = frame_bgr.shape[:2]
    height = max(1, int(h * width / w))
    return cv2.resize(frame_bgr, (width, height), interpolation=cv2.INTER_AREA)
