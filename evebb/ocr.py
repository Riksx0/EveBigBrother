"""OCR in-process con pool acotado y cache por firma de fila."""

from __future__ import annotations

import re
import threading
from collections import OrderedDict
from pathlib import Path
from queue import Queue

import cv2
import numpy as np

_KEEP = re.compile(r"[^A-Za-z0-9 \[\]\(\)\-_.:]")
_SPACES = re.compile(r"\s+")


def normalize(text: str) -> str:
    text = _KEEP.sub(" ", text)
    text = _SPACES.sub(" ", text).strip()
    tokens = text.split()

    # basura de borde: caracteres sueltos y numeros de distancia al principio
    while tokens and (len(tokens[0]) == 1 or tokens[0].isdigit()) and len(tokens) > 1:
        tokens.pop(0)
    while tokens and len(tokens[-1]) == 1 and not tokens[-1].isdigit():
        tokens.pop()
    return " ".join(tokens)


class Ocr:
    """Reutiliza instancias de Tesseract (no thread-safe) mediante un pool."""

    def __init__(self, tessdata: Path, workers: int = 2) -> None:
        # import perezoso: permite usar el resto del paquete sin Tesseract
        from tesserocr import OEM, PSM, PyTessBaseAPI

        self._pool: Queue = Queue()
        for _ in range(max(1, workers)):
            self._pool.put(
                PyTessBaseAPI(path=str(tessdata), psm=PSM.SINGLE_BLOCK, oem=OEM.LSTM_ONLY, lang="eng")
            )
        self._cache: OrderedDict[str, str] = OrderedDict()
        self._cache_max = 2000
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    def text(self, gray_row: np.ndarray, key: str) -> str:
        if gray_row.size == 0:
            return ""

        with self._lock:
            cached = self._cache.get(key)
            if cached is not None:
                self._cache.move_to_end(key)
                self.hits += 1
                return cached

        api = self._pool.get()
        try:
            rgb = cv2.cvtColor(gray_row, cv2.COLOR_GRAY2RGB)
            api.SetImageBytes(rgb.tobytes(), rgb.shape[1], rgb.shape[0], 3, rgb.shape[1] * 3)
            raw = api.GetUTF8Text()
            api.Clear()
        finally:
            self._pool.put(api)

        result = normalize(raw)
        with self._lock:
            self.misses += 1
            self._cache[key] = result
            if len(self._cache) > self._cache_max:
                self._cache.popitem(last=False)
        return result

    def stats(self) -> tuple[int, int]:
        with self._lock:
            return self.hits, self.misses
