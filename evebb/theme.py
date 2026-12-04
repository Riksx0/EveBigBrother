"""Paleta y utilidades visuales compartidas por las pantallas."""

from __future__ import annotations

BG = "#0d1117"
PANEL = "#161b22"
PANEL_ALT = "#1c2129"
BORDER = "#30363d"
TEXT = "#c9d1d9"
MUTED = "#7d8590"
OK = "#3fb950"
ALERT = "#d29922"
ERROR = "#f85149"
ACCENT = "#58a6ff"

STATUS_COLOR = {
    "ok": OK,
    "alerta": ALERT,
    "sin conexion": ERROR,
    "iniciando": MUTED,
    "sin calibrar": MUTED,
}

FONT = "Segoe UI"
MONO = "Consolas"


def hex_to_bgr(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    r, g, b = (int(value[i : i + 2], 16) for i in (0, 2, 4))
    return b, g, r


def button(parent, text: str, command, *, fg: str = TEXT, bg: str = PANEL_ALT, padx: int = 10):
    import tkinter as tk

    return tk.Button(
        parent,
        text=text,
        command=command,
        bg=bg,
        fg=fg,
        activebackground=BORDER,
        activeforeground=TEXT,
        relief="flat",
        bd=0,
        padx=padx,
        pady=4,
        font=(FONT, 9),
        cursor="hand2",
    )
