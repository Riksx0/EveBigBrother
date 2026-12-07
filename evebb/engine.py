"""Detection engine: one thread per device, state shared with the UI."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field, replace
from queue import Queue

import cv2
import numpy as np

from . import probe, vision
from . import system as system_module
from .capture import Capturer
from .config import Device, Settings, Watch
from .notify import Alert
from .ocr import Ocr, is_plausible

log = logging.getLogger(__name__)

# An empty list is a valid state, but wait a moment for OCR to settle before
# accepting it as the initial state.
EMPTY_GRACE = 1.0
STABLE_SECONDS = 0.25

# The HUD label changes only when the pilot jumps; reading it every few
# seconds is enough and keeps the extra OCR cost low.
SYSTEM_INTERVAL = 6.0

# An empty slot has no bright neutral pixels. Skipping OCR for those rows saves
# three Tesseract calls each and stops the model from inventing glyphs.
TEXT_MIN_PIXELS = 8

# Text drawn by the game when the panel has no results. It is not a pilot.
_PLACEHOLDER_MARKERS = (
    "NO SEARCH RESULTS",
    "NO SEARCH",
    "SEARCH RESULTS",
    "SIN RESULTADOS",
)

# Column headers that the OCR may pick up when they fall inside the zone.
_HEADERS = {"NAVES", "SHIPS", "PILOTS", "PILOTOS", "JUGADORES", "PLAYERS"}


def _is_placeholder(text: str) -> bool:
    compact = " ".join(text.upper().split())
    return compact in _HEADERS or any(marker in compact for marker in _PLACEHOLDER_MARKERS)


def _row_has_text(row_mask: np.ndarray) -> bool:
    """A row without neutral-bright pixels is an empty slot, not a name."""
    return int(row_mask.sum()) // 255 >= TEXT_MIN_PIXELS


def _name_crop_offsets(row_mask: np.ndarray, row_height: int) -> tuple[int, int]:
    """Top and bottom offsets of the name line inside a row.

    The row holds the name on top and the ship type below it. Tesseract reads
    the name better when the crop stops before the second line, and a fixed
    fraction of the row does not work once the resolution (or the font size)
    changes, so the first text band measured on the mask is used instead.
    """
    bands = probe.find_bands(row_mask, min_height=5, max_gap=4)
    if not bands:
        height = max(10, min(row_height, int(round(row_height * 0.62))))
        return 0, height
    top = max(0, bands[0][0] - 2)
    bottom = bands[0][1] + 6
    if len(bands) > 1:
        bottom = min(bottom, bands[1][0] - 2)
    bottom = min(row_height, max(bottom, top + 10))
    return top, bottom


def _scale_factors(
    base: tuple[int, int], frame_size: tuple[int, int]
) -> tuple[float, float]:
    width, height = base
    frame_width, frame_height = frame_size
    scale_x = frame_width / width if width else 1.0
    scale_y = frame_height / height if height else 1.0
    return scale_x, scale_y


def _scaled_watch(watch: Watch, base: tuple[int, int], frame_size: tuple[int, int]) -> Watch:
    """The same zone expressed in the pixels of a different resolution."""
    scale_x, scale_y = _scale_factors(base, frame_size)
    if abs(scale_x - 1.0) < 0.01 and abs(scale_y - 1.0) < 0.01:
        return watch
    return Watch(
        name=watch.name,
        x=(int(round(watch.x[0] * scale_x)), int(round(watch.x[1] * scale_x))),
        y=int(round(watch.y * scale_y)),
        pitch=round(watch.pitch * scale_y, 1),
        rows=watch.rows,
        row_height=max(12, int(round(watch.row_height * scale_y))),
        ocr=watch.ocr,
    )


def _scaled_rect(rect: tuple[int, int, int, int] | None, base: tuple[int, int], frame_size: tuple[int, int]) -> tuple[int, int, int, int] | None:
    if rect is None:
        return None
    scale_x, scale_y = _scale_factors(base, frame_size)
    if abs(scale_x - 1.0) < 0.01 and abs(scale_y - 1.0) < 0.01:
        return rect
    x1, y1, x2, y2 = rect
    return (
        int(round(x1 * scale_x)),
        int(round(y1 * scale_y)),
        int(round(x2 * scale_x)),
        int(round(y2 * scale_y)),
    )


def _widen_watch(watch: Watch) -> Watch:
    """Ensure the OCR strip is wide enough for a full ship name.

    An old calibration (or a rectangle drawn too tight) can cover only the
    first characters; the name column always starts at the left edge, so the
    strip is extended to the right by roughly two row pitches.
    """
    minimum = max(1, int(round(watch.pitch * 2.0)))
    width = watch.x[1] - watch.x[0]
    if width >= minimum:
        return watch
    return replace(watch, x=(watch.x[0], watch.x[0] + minimum))


def _watches_fit(watches: list[Watch], base: tuple[int, int]) -> bool:
    """True when every zone lies inside the calibration reference frame."""
    width, height = base
    for watch in watches:
        bottom = watch.y + watch.pitch * watch.rows
        if watch.x[1] > width or bottom > height + 1:
            return False
    return True


def _base_size(device: Device, framebuffer: tuple[int, int]) -> tuple[int, int] | None:
    """Resolution the stored coordinates were measured at, if it is known.

    Configs saved by this version carry `calibrated_size`. Older ones do not,
    and the emulator may already have written its coordinates for a bigger
    frame (the stored values can exceed the framebuffer). In that case scaling
    would double them, so no scaling is applied.
    """
    if device.calibrated_size is not None:
        return device.calibrated_size
    if device.watches and not _watches_fit(device.watches, framebuffer):
        return None
    return framebuffer


@dataclass(slots=True)
class DeviceState:
    name: str
    serial: str
    system: str = ""
    status: str = "starting"
    preview: np.ndarray | None = None
    rows: list[str] = field(default_factory=list)
    captures: int = 0
    errors: int = 0
    last_alert: float = 0.0
    last_error: str = ""
    fps: float = 0.0
    watches: list[str] = field(default_factory=list)
    frame_size: tuple[int, int] = (0, 0)


class _WatchState:
    __slots__ = (
        "watch",
        "sigs",
        "texts",
        "confirmed",
        "pending",
        "pending_at",
        "initialized",
        "started_at",
    )

    def __init__(self, watch: Watch) -> None:
        self.watch = watch
        self.sigs: list[np.ndarray | None] = [None] * watch.rows
        self.texts: list[str] = [""] * watch.rows
        self.confirmed: list[str] = []
        self.pending: list[str] | None = None
        self.pending_at = 0.0
        self.initialized = False
        self.started_at = time.monotonic()


class Engine:
    def __init__(
        self,
        settings: Settings,
        ocr: Ocr,
        alerts: Queue[Alert],
        stop: threading.Event,
        ignore: list[str] | None = None,
    ) -> None:
        self.settings = settings
        self.ocr = ocr
        self.alerts = alerts
        self.stop = stop
        self.ignore = [token.upper() for token in (ignore or [])]
        self._lock = threading.Lock()
        self.states: dict[str, DeviceState] = {
            device.name: DeviceState(
                name=device.name,
                serial=device.serial,
                system=device.system,
                watches=[w.name for w in device.watches],
            )
            for device in settings.devices
            if device.enabled and device.watches
        }
        self._threads: list[threading.Thread] = []

    # ------------------------------------------------------------------ API

    def start(self) -> None:
        for device in self.settings.devices:
            if not device.enabled:
                continue
            if not device.watches:
                log.warning("[%s] no calibrated zone, skipping", device.name)
                continue
            thread = threading.Thread(
                target=self._run_device, args=(device,), name=f"dev-{device.name}", daemon=True
            )
            thread.start()
            self._threads.append(thread)
        log.info("engine started with %d device(s)", len(self._threads))

    def join(self, timeout: float | None = None) -> None:
        for thread in self._threads:
            thread.join(timeout)

    def snapshot(self) -> dict[str, DeviceState]:
        with self._lock:
            return {
                name: DeviceState(
                    name=state.name,
                    serial=state.serial,
                    system=state.system,
                    status=state.status,
                    preview=None if state.preview is None else state.preview,
                    rows=list(state.rows),
                    captures=state.captures,
                    errors=state.errors,
                    last_alert=state.last_alert,
                    last_error=state.last_error,
                    fps=state.fps,
                    watches=list(state.watches),
                    frame_size=state.frame_size,
                )
                for name, state in self.states.items()
            }

    # -------------------------------------------------------------- interno

    def _update(self, name: str, **changes) -> None:
        with self._lock:
            state = self.states.get(name)
            if state is None:
                return
            for key, value in changes.items():
                setattr(state, key, value)

    def _run_device(self, device: Device) -> None:
        capturer = Capturer(device.serial)
        # coordinates were drawn at this resolution; if the emulator changes
        # size, every zone is scaled by the same ratio. A legacy config without
        # a reference size is used as-is so it is never scaled twice.
        base_size = _base_size(device, self.settings.framebuffer)
        frame_size = base_size
        watches = [_WatchState(_widen_watch(watch)) for watch in device.watches]
        if base_size is not None:
            system_zone = _scaled_rect(device.system_zone, base_size, frame_size)
        else:
            system_zone = device.system_zone
        last_change = time.monotonic()
        last_capture = 0.0
        last_system = 0.0
        fps = 0.0
        captures = 0

        while not self.stop.is_set():
            started = time.monotonic()
            frame = capturer.grab()

            if frame is None:
                self._update(
                    device.name,
                    status="offline",
                    errors=capturer.failures,
                    last_error=capturer.last_error,
                )
                self.stop.wait(3.0)
                continue

            captured_size = (frame.shape[1], frame.shape[0])
            if base_size is not None and captured_size != frame_size:
                frame_size = captured_size
                watches = [
                    _WatchState(_widen_watch(_scaled_watch(watch, base_size, frame_size)))
                    for watch in device.watches
                ]
                system_zone = _scaled_rect(device.system_zone, base_size, frame_size)
                log.info(
                    "[%s] resolution %dx%d -> %dx%d, zones scaled",
                    device.name,
                    base_size[0],
                    base_size[1],
                    frame_size[0],
                    frame_size[1],
                )

            now = time.monotonic()
            if last_capture:
                delta = now - last_capture
                if delta > 0:
                    fps = 0.85 * fps + 0.15 * (1.0 / delta)
            last_capture = now

            if system_zone and now - last_system >= SYSTEM_INTERVAL:
                last_system = now
                label = system_module.read_system(frame, system_zone, self.ocr)
                if label and label != device.system:
                    device.system = label
                    self._update(device.name, system=label)
                    log.info("[%s] system detected: %s", device.name, label)

            changed = False
            for watch_state in watches:
                if self.stop.is_set():
                    break
                changed |= self._process_watch(device, frame, watch_state)

            if changed:
                last_change = time.monotonic()

            captures += 1
            self._update(
                device.name,
                status="ok",
                preview=vision.thumbnail(frame, 260),
                captures=captures,
                errors=capturer.failures,
                fps=round(fps, 2),
                rows=[
                    text
                    for text in watches[0].texts
                    if is_plausible(text) and not _is_placeholder(text)
                ]
                if watches
                else [],
                frame_size=(frame.shape[1], frame.shape[0]),
            )

            elapsed = time.monotonic() - started
            idle = time.monotonic() - last_change > self.settings.idle_after
            interval = self.settings.poll_idle if idle else self.settings.poll_interval
            self.stop.wait(max(0.0, interval - elapsed))

        capturer.close()
        log.info("[%s] thread finished", device.label)

    def _process_watch(self, device: Device, frame: np.ndarray, ws: _WatchState) -> bool:
        watch = ws.watch
        x1, x2 = watch.x
        top = watch.y
        bottom = int(round(watch.y + watch.pitch * watch.rows))

        # the mask is only computed inside the watched zone (13x fewer pixels)
        sub = frame[max(0, top):bottom, max(0, x1):x2]
        if sub.size == 0:
            return False
        mask = vision.text_mask(sub)

        changed_rows = []
        for index in range(watch.rows):
            y0 = int(round(index * watch.pitch))
            sig = vision.signature(mask[y0 : y0 + watch.row_height])
            if vision.is_changed(sig, ws.sigs[index]):
                changed_rows.append(index)
            ws.sigs[index] = sig

        # Stable frames still need to confirm a pending change (and to let an
        # empty list initialize after the grace period). Only go idle when
        # there is nothing pending and the watch is already initialized.
        if not changed_rows and ws.pending is None and ws.initialized:
            return False

        for index in changed_rows:
            box = watch.row_box(index)
            sig = ws.sigs[index]
            key = vision.signature_bytes(sig) if sig is not None else str(index)
            y0 = int(round(index * watch.pitch))
            row_mask = mask[y0 : y0 + watch.row_height]
            has_text = _row_has_text(row_mask)
            if watch.ocr and has_text:
                # crop only the first text line: the ship type on the second
                # line confuses the recognizer, and its position changes with
                # the resolution
                top_offset, bottom_offset = _name_crop_offsets(row_mask, watch.row_height)
                name_box = (box[0], box[1] + top_offset, box[2], box[1] + bottom_offset)
                ws.texts[index] = self.ocr.text(
                    vision.crop_text(frame, name_box, scale=4), key
                )
            else:
                ws.texts[index] = ""

        now = time.monotonic()
        current = [
            text for text in ws.texts if is_plausible(text) and not _is_placeholder(text)
        ]

        if not ws.initialized:
            if current:
                ws.confirmed = current
                ws.initialized = True
                log.info("[%s/%s] initial state: %d row(s)", device.label, watch.name, len(current))
                return True
            # Starting with an empty list must still set the baseline: otherwise
            # the first ship that appears is mistaken for the initial state.
            if now - ws.started_at < EMPTY_GRACE:
                return True
            ws.confirmed = []
            ws.initialized = True
            log.info("[%s/%s] initial state: empty, waiting for ships", device.label, watch.name)
            return True

        if not current:
            # All slots are empty. Confirm it, then reset the baseline so the
            # next ship (including a returning one) is reported as new.
            if not ws.confirmed:
                ws.pending = None
                return False
            if ws.pending != []:
                ws.pending = []
                ws.pending_at = now
                return True
            if now - ws.pending_at < STABLE_SECONDS:
                return True
            ws.confirmed = []
            ws.pending = None
            log.info("[%s/%s] list is now empty", device.label, watch.name)
            return True

        if current == ws.confirmed:
            ws.pending = None
            return True

        if ws.pending != current:
            ws.pending = current
            ws.pending_at = now
            return True

        # confirmed after a few milliseconds of stability
        if now - ws.pending_at < STABLE_SECONDS:
            return True

        added = [text for text in current if text not in ws.confirmed]
        removed = [text for text in ws.confirmed if text not in current]
        ws.confirmed = current
        ws.pending = None

        # drop entries that belong to known corporations/pilots
        if self.ignore:
            added = [text for text in added if not self._is_ignored(text)]
            removed = [text for text in removed if not self._is_ignored(text)]

        if not added and not removed:
            return True

        log.info("[%s/%s] change: +%d -%d", device.label, watch.name, len(added), len(removed))
        self._update(device.name, status="alert", last_alert=time.time())
        self.alerts.put(
            Alert(
                device=device.label,
                watch=watch.name,
                added=added,
                removed=removed,
                image=self._encode_region(frame, watch),
            )
        )
        return True

    def _is_ignored(self, text: str) -> bool:
        haystack = text.upper()
        return any(token in haystack for token in self.ignore)

    @staticmethod
    def _encode_region(frame: np.ndarray, watch: Watch) -> bytes:
        x1, x2 = watch.x
        top = watch.y
        bottom = int(round(watch.y + watch.pitch * watch.rows))
        region = frame[max(0, top):bottom, max(0, x1):x2]
        ok, buffer = cv2.imencode(".png", region)
        return buffer.tobytes() if ok else b""
