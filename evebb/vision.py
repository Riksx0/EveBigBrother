"""Image processing: text mask, per-row signatures and crops."""

from __future__ import annotations

import hashlib

import cv2
import numpy as np

# Text isolation settings. Icons are colored; in-game text is
# mostly neutral and bright.
SATURATION_MAX = 70
VALUE_MIN = 130
SIGNATURE_SIZE = (48, 8)
CHANGE_THRESHOLD = 8.0


def text_mask(frame_bgr: np.ndarray) -> np.ndarray:
    """Return a binary mask of the text, discarding icons and color."""
    hsv = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2HSV)
    mask = ((hsv[:, :, 1] < SATURATION_MAX) & (hsv[:, :, 2] > VALUE_MIN)).astype(np.uint8) * 255
    return mask


def row_slice(mask: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray:
    x1, y1, x2, y2 = box
    h, w = mask.shape[:2]
    x1, x2 = max(0, min(x1, w)), max(0, min(x2, w))
    y1, y2 = max(0, min(y1, h)), max(0, min(y2, h))
    return mask[y1:y2, x1:x2]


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
    crop = frame_bgr[y1:y2, x1:x2]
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


def crop_hud_text(
    frame_bgr: np.ndarray,
    box: tuple[int, int, int, int],
    *,
    scale: int = 4,
) -> np.ndarray | None:
    """Isolate the topmost neutral-bright text line of a HUD label.

    The system label is drawn over planets and right above the constellation
    line, so thresholding the whole rectangle yields garbage. This keeps the
    connected components of the text mask, selects the topmost line, drops
    satellite noise (a bright diagonal on the planet, the security status)
    and returns dark text on a white background. Returns ``None`` when the
    rectangle holds no text.
    """
    x1, y1, x2, y2 = box
    height, width = frame_bgr.shape[:2]
    x1, x2 = max(0, min(x1, width)), max(0, min(x2, width))
    y1, y2 = max(0, min(y1, height)), max(0, min(y2, height))
    if x1 >= x2 or y1 >= y2:
        return None

    mask = text_mask(frame_bgr[y1:y2, x1:x2])
    box_height = y2 - y1
    min_height = max(4, int(round(box_height * 0.12)))
    max_height = max(min_height + 2, int(round(box_height * 0.8)))
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)

    components: list[tuple[int, int, int, int]] = []
    for index in range(1, count):
        cx, cy, cw, ch, area = (int(value) for value in stats[index])
        if cw < 1 or ch < min_height or ch > max_height or area < 6:
            continue
        components.append((cx, cy, cw, ch))
    if not components:
        return None

    # the first (topmost) component seeds the line; then keep every component
    # that overlaps it vertically, which excludes the line drawn below
    components.sort(key=lambda component: (component[1], component[0]))
    seed = components[0]
    seed_top, seed_bottom = seed[1], seed[1] + seed[3]
    line = [
        component
        for component in components
        if min(seed_bottom, component[1] + component[3]) - max(seed_top, component[1])
        > 0.5 * min(seed[3], component[3])
    ]
    line.sort(key=lambda component: component[0])

    # split the line at wide gaps: the name is the leftmost group, so a bright
    # streak far to the right is never merged into the crop
    max_gap = max(6, min(24, int(round(box_height * 0.35))))
    groups: list[list[tuple[int, int, int, int]]] = [[line[0]]]
    for component in line[1:]:
        previous = groups[-1][-1]
        if component[0] - (previous[0] + previous[2]) > max_gap:
            groups.append([component])
        else:
            groups[-1].append(component)

    group = groups[0]
    left = min(component[0] for component in group)
    right = max(component[0] + component[2] for component in group)
    top = min(component[1] for component in group)
    bottom = max(component[1] + component[3] for component in group)
    band = mask[top:bottom, left:right]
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
