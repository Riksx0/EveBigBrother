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

    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    # flatten the panel gradient without destroying thin strokes
    gray = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(4, 4)).apply(gray)
    up = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    up = cv2.GaussianBlur(up, (3, 3), 0)
    # light text on a dark background -> black text on white
    _, up = cv2.threshold(up, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)

    # An empty slot is uniformly dark: Otsu then labels the whole crop as ink.
    # Real text never covers most of the line, so treat that as "no text".
    if up.size and float((up < 128).mean()) > 0.6:
        up = np.full_like(up, 255)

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


def thumbnail(frame_bgr: np.ndarray, width: int = 260) -> np.ndarray:
    h, w = frame_bgr.shape[:2]
    height = max(1, int(h * width / w))
    return cv2.resize(frame_bgr, (width, height), interpolation=cv2.INTER_AREA)
