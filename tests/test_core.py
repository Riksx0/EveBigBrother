"""Tests de la logica que no depende del emulador."""

from __future__ import annotations

import numpy as np
import pytest

from evebb import config, probe
from evebb.config import Device, Settings, Watch, load_tokens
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


def _panel(rows: int = 6, pitch: int = 52, top: int = 54) -> np.ndarray:
    """Frame sintetico: filas de texto blanco sobre fondo oscuro."""
    frame = np.zeros((540, 960, 3), np.uint8)
    frame[:] = (20, 20, 24)
    for index in range(rows):
        y = top + index * pitch
        frame[y : y + 10, 800:900] = 255
        frame[y + 10 : y + 12, 800:840] = 255
    return frame


def test_calibrate_deduce_la_rejilla() -> None:
    frame = _panel()
    calibration = probe.calibrate(frame, (700, 30, 940, 400))

    assert calibration is not None
    watch = calibration.watch
    assert watch.rows == 6
    assert abs(watch.pitch - 52) <= 1.0
    assert abs(watch.y - 54) <= 2
    # se queda con la columna de los nombres, no con el recuadro entero
    assert 790 <= watch.x[0] <= 802
    assert 898 <= watch.x[1] <= 910


def test_calibrate_descarta_recuadro_sin_texto() -> None:
    frame = np.zeros((540, 960, 3), np.uint8)
    assert probe.calibrate(frame, (100, 100, 400, 300)) is None


def test_calibrate_ignora_la_cabecera_del_panel() -> None:
    frame = _panel(rows=6)
    # "naves" encima de la lista: no debe contarse como una fila mas
    frame[28:40, 800:840] = 255
    calibration = probe.calibrate(frame, (700, 18, 940, 380))

    assert calibration is not None
    assert calibration.watch.rows == 6
    assert abs(calibration.watch.y - 54) <= 2


def test_infer_grid_rellena_una_fila_ausente() -> None:
    y, pitch, rows = probe.infer_grid([54, 106, 210, 262])

    assert abs(y - 54) <= 2
    assert abs(pitch - 52) <= 2
    assert rows == 5


def test_calibrate_vigila_huecos_vacios_bajo_la_lista() -> None:
    frame = _panel(rows=4)  # solo 4 naves visibles...
    calibration = probe.calibrate(frame, (700, 30, 940, 380))  # ...pero 6 huecos

    assert calibration is not None
    assert calibration.watch.rows == 6


def test_calibrate_recorta_a_una_sola_fila() -> None:
    frame = _panel(rows=1)
    calibration = probe.calibrate(frame, (700, 30, 940, 200))
    assert calibration is not None
    assert calibration.watch.rows == 1
    assert calibration.watch.pitch > 0


def test_config_ida_y_vuelta(tmp_path) -> None:
    settings = Settings(
        devices=[
            Device(
                name="Jita",
                serial="127.0.0.1:5585",
                watches=[Watch(name="naves", x=(793, 914), y=54, pitch=51.6, rows=6, row_height=38)],
            )
        ]
    )
    path = tmp_path / "settings.toml"
    config.save(settings, path)

    loaded = config.load(path)
    assert loaded.devices[0].name == "Jita"
    watch = loaded.devices[0].watches[0]
    assert watch.x == (793, 914)
    assert watch.pitch == 51.6
    assert watch.rows == 6

    text = path.read_text(encoding="utf-8")
    assert 'name = "Jita"' in text
    assert "[[device.watch]]" in text
