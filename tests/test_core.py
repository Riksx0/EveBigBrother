"""Tests de la logica que no depende del emulador."""

from __future__ import annotations

import numpy as np
import pytest

from evebb.config import load_tokens
from evebb.ocr import normalize
from evebb.vision import is_changed, signature


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("37 O1UTNUOOSJOVKPI (Reaper)", "O1UTNUOOSJOVKPI (Reaper)"),
        ("14 GuristasSergeant (Dominix Navy Issue]", "GuristasSergeant (Dominix Navy Issue]"),
        ("| Evenios (Punisher)", "Evenios (Punisher)"),
        ("  ", ""),
    ],
)
def test_normalize_quita_basura(raw: str, expected: str) -> None:
    assert normalize(raw) == expected


def test_signature_estable_ante_ruido_ligero() -> None:
    base = np.zeros((38, 122), np.uint8)
    base[10:20, 5:60] = 255
    noisy = base.copy()
    noisy[0:2, 0:3] = 255  # estrella en la esquina

    assert not is_changed(signature(noisy), signature(base))


def test_signature_detecta_cambio_de_texto() -> None:
    base = np.zeros((38, 122), np.uint8)
    base[10:20, 5:60] = 255
    changed = np.zeros((38, 122), np.uint8)
    changed[10:20, 5:110] = 255

    assert is_changed(signature(changed), signature(base))


def test_load_tokens_formatos(tmp_path) -> None:
    old = tmp_path / "old.txt"
    old.write_text('"CRB","PAND", "REAS"\n"GRA"', encoding="utf-8")
    assert load_tokens(old) == ["CRB", "GRA", "PAND", "REAS"]

    new = tmp_path / "new.txt"
    new.write_text("crb\nPAND\n\n  reas  \n", encoding="utf-8")
    assert load_tokens(new) == ["CRB", "PAND", "REAS"]

    assert load_tokens(tmp_path / "missing.txt") == []
