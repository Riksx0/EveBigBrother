"""In-process OCR with a bounded pool, multiple scripts and a per-row cache.

Pilot names in EVE Echoes can be latin, cyrillic or CJK. Each script is
recognized with its own model and the best candidate is kept: a combined
``eng+rus`` model tends to transliterate latin names into cyrillic, so the
models are deliberately kept apart.
"""

from __future__ import annotations

import re
import threading
import time
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from queue import Queue

import cv2
import numpy as np

# Each entry becomes a separate Tesseract model inside every worker.
LANGS = ("eng", "rus", "chi_sim+chi_tra")
# Low-confidence junk would otherwise stick to an unchanged row forever, but
# retrying every frame is too expensive: keep it for a few seconds only.
MIN_CACHE_CONF = 30
LOW_CONF_TTL = 3.0

_KEEP = re.compile(r"[^\w \[\]\(\)\-_.:']", re.UNICODE)
_SPACES = re.compile(r"\s+")
_DISTANCE = re.compile(r"^\d+(?:[.,]\d+)?(?:km|m)?$", re.IGNORECASE)
_SHIP = re.compile(r"\s+km\s+\[.+\]\s*$", re.IGNORECASE)
_CYRILLIC = re.compile(r"[\u0400-\u04FF]")
# Cyrillic letters with no latin lookalike: strong evidence of a real name.
_CYRILLIC_STRONG = re.compile(
    r"[\u0411\u0413\u0414\u0416\u0417\u0418\u0419\u041b\u041f\u0423\u0424\u0426"
    r"\u0427\u0428\u0429\u042a\u042b\u042c\u042d\u042e\u042f"
    r"\u0451\u0431\u0433\u0434\u0436\u0437\u0438\u0439\u043b\u043f\u0443\u0444"
    r"\u0446\u0447\u0448\u0449\u044a\u044b\u044c\u044d\u044e\u044f]"
)
_CJK = re.compile(r"[\u3400-\u4DBF\u4E00-\u9FFF\u3040-\u30FF\uAC00-\uD7AF]")
_LATIN = re.compile(r"[A-Za-z\u00C0-\u024F]")
# Latin corporation ticker at the start of a pilot name: [LASD]Name
_TICKER = re.compile(r"^\[[A-Za-z0-9_.\-]{1,12}\]")


def normalize(text: str) -> str:
    """Clean OCR noise while keeping every alphabet (latin, cyrillic, CJK)."""
    text = unicodedata.normalize("NFC", text)
    # a row may still return the name and the ship type on separate lines
    text = next((line for line in text.splitlines() if line.strip()), "")
    text = _KEEP.sub(" ", text)
    text = _SPACES.sub(" ", text).strip()

    # when the crop caught both lines: "18 Name km [Ship]"
    text = _SHIP.sub("", text)
    tokens = text.split()

    # edge noise: stray characters and distance numbers at the start
    while tokens and (len(tokens[0]) == 1 or _DISTANCE.match(tokens[0])) and len(tokens) > 1:
        tokens.pop(0)
    while tokens and len(tokens[-1]) == 1 and not tokens[-1].isdigit():
        tokens.pop()

    text = " ".join(tokens)
    # "[TICKER] Name" -> "[TICKER]Name"
    text = re.sub(r"\]\s+", "]", text)
    # a closing bracket is easily lost in front of CJK text: "[LHDY 工具"
    text = re.sub(r"^\[([A-Za-z0-9]{2,8})\s+(?=\S)", r"[\1]", text)
    return text.strip()


def is_plausible(text: str) -> bool:
    """Reject OCR noise, but accept short CJK names (two characters are enough)."""
    return any(len(token) >= 4 or _CJK.search(token) for token in text.split())


def _has_cjk(text: str) -> bool:
    return bool(_CJK.search(text))


def _has_cyrillic(text: str) -> bool:
    return bool(_CYRILLIC.search(text))


def _has_strong_cyrillic(text: str) -> bool:
    return bool(_CYRILLIC_STRONG.search(text))


def _has_latin(text: str) -> bool:
    return bool(_LATIN.search(text))


@dataclass(slots=True)
class OcrResult:
    text: str
    confidence: int
    lang: str
    # left edge of the name after the ticker, in the image passed to Tesseract
    split_x: int | None = None


def _score(result: OcrResult) -> float:
    """Prefer the model whose script actually appears in the result."""
    text = result.text
    if not text:
        return -1.0

    score = float(result.confidence)
    if _has_cjk(text):
        score += 25.0 if result.lang.startswith("chi") else -25.0
    if _has_strong_cyrillic(text):
        # a small bonus is enough: an overly large one turns latin names with
        # lookalike glyphs ("01UTNUOOS...") into cyrillic garbage
        score += 8.0 if result.lang == "rus" else -4.0
    elif _has_cyrillic(text) and result.lang == "rus":
        score += 4.0
    if result.lang == "eng" and _has_latin(text):
        score += 4.0
    if result.lang == "rus" and not _has_cyrillic(text):
        score -= 12.0
    if result.lang.startswith("chi") and not _has_cjk(text):
        score -= 12.0
    return score


def best_result(results: list[OcrResult]) -> OcrResult:
    return max(results, key=_score)


def best_ticker_result(results: list[OcrResult]) -> OcrResult | None:
    """The most confident model that read a latin ``[TICKER]``."""
    candidates = [result for result in results if _TICKER.match(result.text)]
    return max(candidates, key=lambda result: result.confidence) if candidates else None


def best_ticker(results: list[OcrResult]) -> str:
    result = best_ticker_result(results)
    return _TICKER.match(result.text).group(0) if result is not None else ""


def name_split(api) -> int | None:
    """Left edge of the word that follows a ``[TICKER]``, from TSV boxes."""
    try:
        tsv = api.GetTSVText(0)
    except Exception:  # noqa: BLE001 - boxes are an optional refinement
        return None

    words: list[tuple[int, str]] = []
    for line in tsv.splitlines()[1:]:
        parts = line.split("\t")
        if len(parts) < 12 or parts[0] != "5" or parts[4] != "1":
            continue
        text = parts[11].strip()
        if not text:
            continue
        try:
            words.append((int(parts[6]), text))
        except ValueError:
            continue

    words.sort()
    for (left, text), (right, _) in zip(words, words[1:], strict=False):
        if text.endswith("]") and right > left + 4:
            return right
    return None


class _Worker:
    """One Tesseract API per script; a worker is used by one thread at a time."""

    def __init__(self, tessdata: Path, langs: tuple[str, ...]) -> None:
        from tesserocr import OEM, PSM, PyTessBaseAPI

        self.apis = {}
        for lang in langs:
            api = PyTessBaseAPI(
                path=str(tessdata), psm=PSM.SINGLE_BLOCK, oem=OEM.LSTM_ONLY, lang=lang
            )
            api.SetVariable("user_defined_dpi", "300")
            api.SetVariable("preserve_interword_spaces", "1")
            self.apis[lang] = api


class Ocr:
    """Reuse Tesseract workers (not thread-safe) through a pool."""

    def __init__(
        self,
        tessdata: Path,
        workers: int = 2,
        langs: tuple[str, ...] = LANGS,
    ) -> None:
        self._langs = langs
        self._pool: Queue[_Worker] = Queue()
        for _ in range(max(1, workers)):
            self._pool.put(_Worker(tessdata, langs))
        self._cache: OrderedDict[str, tuple[str, float]] = OrderedDict()
        self._cache_max = 2000
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    def text(self, image: np.ndarray, key: str) -> str:
        if image.size == 0:
            return ""

        now = time.monotonic()
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None:
                text, expires = cached
                if not expires or now < expires:
                    self._cache.move_to_end(key)
                    self.hits += 1
                    return text
                del self._cache[key]

        worker = self._pool.get()
        try:
            results = [self._read(worker, lang, image) for lang in self._langs]
            result = self._refine_name(worker, image, results)
        finally:
            self._pool.put(worker)

        with self._lock:
            self.misses += 1
            # empty rows and confident readings stay cached; noisy readings are
            # retried after a short delay so a bad frame does not stick
            if not result.text or result.confidence >= MIN_CACHE_CONF:
                expires = 0.0
            else:
                expires = now + LOW_CONF_TTL
            self._cache[key] = (result.text, expires)
            if len(self._cache) > self._cache_max:
                self._cache.popitem(last=False)
        return result.text

    def _refine_name(
        self, worker: _Worker, image: np.ndarray, results: list[OcrResult]
    ) -> OcrResult:
        """Re-read only the name when the row starts with a ``[TICKER]``.

        The latin models read the ticker well but transliterate cyrillic names
        (``[RIK]Qumakpart``), while the russian model reads the name perfectly
        but turns ``[RIK]`` into ``[НК]``. Reading both halves separately and
        joining them gives ``[RIK]Димакрат``.
        """
        best = best_result(results)
        # CJK models already read mixed ticker + chinese names; re-cropping
        # there would cut a glyph and lose characters.
        if _has_cjk(best.text):
            return best
        if not any(_has_strong_cyrillic(result.text) for result in results):
            return best

        ticker_result = best_ticker_result(results)
        if ticker_result is None:
            return best

        split_x = ticker_result.split_x
        if split_x is None:
            splits = [result.split_x for result in results if result.split_x is not None]
            if not splits:
                return best
            split_x = max(splits)
        # the latin box is tight around the name; two pixels of margin keep
        # the first cyrillic glyph intact
        split_x -= 2
        if split_x <= 8 or image.shape[1] - split_x < 20:
            return best

        name_image = np.ascontiguousarray(image[:, split_x:])
        names = [self._read(worker, lang, name_image) for lang in self._langs]
        name = best_result(names)
        cleaned = name.text.lstrip(" ]")
        if not cleaned:
            return best

        # only trust the separate name when it is at least as clear as the
        # whole-row reading; otherwise keep the row as Tesseract returned it
        if name.confidence < best.confidence - 5:
            return best
        return OcrResult(best_ticker(results) + cleaned, name.confidence, name.lang)

    @staticmethod
    def _read(worker: _Worker, lang: str, image: np.ndarray) -> OcrResult:
        api = worker.apis[lang]
        rgb = cv2.cvtColor(image, cv2.COLOR_GRAY2RGB)
        api.SetImageBytes(rgb.tobytes(), rgb.shape[1], rgb.shape[0], 3, rgb.shape[1] * 3)
        raw = api.GetUTF8Text()
        confidence = int(api.MeanTextConf())
        split_x = name_split(api) if "]" in raw else None
        api.Clear()
        return OcrResult(normalize(raw), confidence, lang, split_x)

    def stats(self) -> tuple[int, int]:
        with self._lock:
            return self.hits, self.misses

    def close(self) -> None:
        while not self._pool.empty():
            worker = self._pool.get_nowait()
            for api in worker.apis.values():
                try:
                    api.End()
                except Exception:  # noqa: BLE001 - best effort during shutdown
                    pass
