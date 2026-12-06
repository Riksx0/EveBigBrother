"""Read the current solar system from the HUD.

The game draws the system name (for example ``Jita 0.9``) above the
constellation and region. The user calibrates that small rectangle once and the
engine re-reads it while the cameras run, so the emulator can be named after
the system the pilot is in.
"""

from __future__ import annotations

import re
import unicodedata

import numpy as np

from . import vision
from .config import Rect
from .ocr import Ocr

# "Jita 0.9" / "Jita 09" / "Jita -0.2 Kimotoro" -> drop the security status
# and anything the OCR glued after it
_SECURITY_REST = re.compile(r"\s+[-+]?\d[\d\s.,]*.*$")
# some captures lose the space: "Jita0.9"
_SECURITY_GLUED = re.compile(r"(?<=[^\W\d_])[-+]?\d+[.,]\d+\s*$")
_LABEL = re.compile(r"^(?:solar system|sistema|system)\s*[:·-]?\s*", re.IGNORECASE)
_ALLOWED = re.compile(r"[^\w \-'.]", re.UNICODE)


def parse_system(raw: str) -> str:
    """Turn the OCR output of the HUD label into a system name."""
    text = unicodedata.normalize("NFC", raw or "").strip()
    if not text:
        return ""

    first = next((line.strip() for line in text.splitlines() if line.strip()), "")
    first = _LABEL.sub("", first)
    # security status: 0.9, 0.5, -0.2, 1.0 (also cuts a second line glued on)
    first = _SECURITY_REST.sub("", first)
    first = _SECURITY_GLUED.sub("", first)
    first = _ALLOWED.sub(" ", first)
    first = " ".join(first.split())

    if not 2 <= len(first) <= 40:
        return ""
    if not any(character.isalpha() for character in first):
        return ""
    return first


def read_system(frame: np.ndarray, rect: Rect, ocr: Ocr) -> str:
    """OCR the calibrated HUD rectangle and return the system name."""
    x1, y1, x2, y2 = rect
    mask = vision.text_mask(frame[y1:y2, x1:x2])
    key = "system:" + vision.signature_bytes(vision.signature(mask))
    image = vision.crop_hud_text(frame, rect, scale=4)
    if image is None:
        return ""
    return parse_system(ocr.text(image, key))
