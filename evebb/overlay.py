"""Overlay opcional: marco que brilla sobre la zona analizada del emulador.

Solo se activa si el dispositivo tiene `window_title` en la configuracion.
La ventana es transparente y click-through: el juego sigue recibiendo el raton.
"""

from __future__ import annotations

import ctypes
import logging
import tkinter as tk
from ctypes import wintypes

from .config import Device, Watch

log = logging.getLogger(__name__)

user32 = ctypes.windll.user32
EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000


def _find_window(title_part: str) -> int | None:
    result: list[int] = []

    def callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length == 0:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        if title_part.lower() in buffer.value.lower():
            result.append(hwnd)
            return False
        return True

    user32.EnumWindows(EnumWindowsProc(callback), 0)
    return result[0] if result else None


def _client_origin(hwnd: int) -> tuple[int, int, int, int] | None:
    rect = wintypes.RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(rect)):
        return None
    point = wintypes.POINT(0, 0)
    if not user32.ClientToScreen(hwnd, ctypes.byref(point)):
        return None
    return point.x, point.y, rect.right - rect.left, rect.bottom - rect.top


class Overlay:
    """Una ventana flotante por dispositivo."""

    def __init__(self, root: tk.Tk, device: Device, watches: list[Watch], framebuffer: tuple[int, int]):
        self.root = root
        self.device = device
        self.watches = watches
        self.fb_w, self.fb_h = framebuffer
        self.window: tk.Toplevel | None = None
        self.canvas: tk.Canvas | None = None
        self.items: list[int] = []
        self._missing_logged = False

    def update(self, phase: float) -> None:
        hwnd = _find_window(self.device.window_title)
        if hwnd is None:
            if not self._missing_logged:
                log.warning("overlay: no encuentro la ventana '%s'", self.device.window_title)
                self._missing_logged = True
            self._hide()
            return

        origin = _client_origin(hwnd)
        if origin is None:
            self._hide()
            return

        x, y, width, height = origin
        if width < 32 or height < 32:
            self._hide()
            return

        if self.window is None:
            self._create()

        assert self.window is not None and self.canvas is not None
        self.window.geometry(f"{width}x{height}+{x}+{y}")

        sx = width / self.fb_w
        sy = height / self.fb_h

        # pulso: brillo entre 90 y 255
        level = int(90 + 165 * abs(phase))
        color = f"#{level:02x}{(level // 2 + 60):02x}ff"

        rects = []
        for watch in self.watches:
            x1, x2 = watch.x
            y1 = watch.y
            y2 = int(round(watch.y + watch.pitch * watch.rows))
            rects.append((x1 * sx, y1 * sy, x2 * sx, y2 * sy))

        if len(self.items) != len(rects):
            self.canvas.delete("all")
            self.items = [
                self.canvas.create_rectangle(*rect, outline=color, width=2) for rect in rects
            ]
        else:
            for item, rect in zip(self.items, rects, strict=False):
                self.canvas.coords(item, *rect)
                self.canvas.itemconfig(item, outline=color)

    def _create(self) -> None:
        assert self.root is not None
        window = tk.Toplevel(self.root)
        window.overrideredirect(True)
        window.attributes("-topmost", True)
        window.attributes("-alpha", 0.55)
        window.attributes("-transparentcolor", "#010203")
        window.configure(bg="#010203")
        self.canvas = tk.Canvas(window, bg="#010203", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        window.update_idletasks()

        hwnd = window.winfo_id()
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(
            hwnd,
            GWL_EXSTYLE,
            style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
        )
        self.window = window

    def _hide(self) -> None:
        if self.window is not None:
            self.window.withdraw()

    def destroy(self) -> None:
        if self.window is not None:
            self.window.destroy()
            self.window = None
