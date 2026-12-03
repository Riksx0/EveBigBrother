"""Procesado de imagen: mascara de texto, firmas por fila y recortes."""

from __future__ import annotations

import hashlib

import cv2
import numpy as np

# Configuracion del aislado de texto. Los iconos son coloreados; el texto del
# juego es practicamente neutro y claro.
SATURATION_MAX = 70
VALUE_MIN = 130
SIGNATURE_SIZE = (48, 8)
CHANGE_THRESHOLD = 8.0


def text_mask(frame_bgr: np.ndarray) -> np.ndarray:
    """Devuelve una mascara binaria con el texto, descartando iconos y color."""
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
    """Huella compacta y tolerante al ruido de fondo."""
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


def thumbnail(frame_bgr: np.ndarray, width: int = 260) -> np.ndarray:
    h, w = frame_bgr.shape[:2]
    height = max(1, int(h * width / w))
    return cv2.resize(frame_bgr, (width, height), interpolation=cv2.INTER_AREA)
