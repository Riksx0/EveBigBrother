"""Tests for logic that does not depend on the emulator."""

from __future__ import annotations

import zipfile

import numpy as np
import pytest

from evebb import config, probe, updater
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
    noisy[0:2, 0:3] = 255  # star in the corner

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
    """Synthetic frame: rows of white text on a dark background."""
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
    # keeps the column with the names, not the whole box
    assert 790 <= watch.x[0] <= 802
    assert 898 <= watch.x[1] <= 910


def test_calibrate_descarta_recuadro_sin_texto() -> None:
    frame = np.zeros((540, 960, 3), np.uint8)
    assert probe.calibrate(frame, (100, 100, 400, 300)) is None


def test_calibrate_ignora_la_cabecera_del_panel() -> None:
    frame = _panel(rows=6)
    # "ships" header above the list: it must not count as one more row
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
    frame = _panel(rows=4)  # only 4 ships visible...
    calibration = probe.calibrate(frame, (700, 30, 940, 380))  # ...but 6 slots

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
                watches=[Watch(name="ships", x=(793, 914), y=54, pitch=51.6, rows=6, row_height=38)],
            )
        ]
    )
    path = tmp_path / "settings.toml"
    config.save(settings, path)

    loaded = config.load(path)
    assert loaded.devices[0].name == "Jita"
    watch = loaded.devices[0].watches[0]
    assert watch.name == "ships"
    assert watch.x == (793, 914)
    assert watch.pitch == 51.6
    assert watch.rows == 6

    text = path.read_text(encoding="utf-8")
    assert 'name = "Jita"' in text
    assert "[[device.watch]]" in text


def test_config_migrates_legacy_watch_name(tmp_path) -> None:
    path = tmp_path / "settings.toml"
    path.write_text(
        '[[device]]\nname = "Jita"\nserial = "127.0.0.1:5585"\n\n'
        '[[device.watch]]\nname = "naves"\nx = [793, 914]\ny = 54\npitch = 51.6\nrows = 6\n',
        encoding="utf-8",
    )

    loaded = config.load(path)

    assert loaded.devices[0].watches[0].name == "ships"


def test_parse_version_tolera_v_y_sufijos() -> None:
    assert updater.parse_version("v3.1.2") == (3, 1, 2)
    assert updater.parse_version("3.2") == (3, 2, 0)
    assert updater.parse_version("") == (0, 0, 0)


def test_is_newer_compara_por_componentes() -> None:
    assert updater.is_newer("3.1.0", "3.0.9")
    assert updater.is_newer("v4.0.0", "3.9.9")
    assert not updater.is_newer("3.1.0", "3.1.0")
    assert not updater.is_newer("3.0.9", "3.1.0")


def test_pick_asset_elige_el_zip_del_programa() -> None:
    assets = [
        {"name": "notas.txt", "browser_download_url": "https://x/notas.txt"},
        {"name": "otra-cosa.zip", "browser_download_url": "https://x/otra.zip"},
        {"name": "EveBigBrother-win64.zip", "browser_download_url": "https://x/eve.zip"},
    ]
    picked = updater.pick_asset(assets)

    assert picked is not None
    assert picked["browser_download_url"] == "https://x/eve.zip"
    assert updater.pick_asset([{"name": "solo.txt"}]) is None


def test_extract_localiza_el_exe_dentro_de_una_carpeta(tmp_path) -> None:
    package = tmp_path / "package" / "EveBigBrother"
    (package / "_internal").mkdir(parents=True)
    (package / "EveBigBrother.exe").write_bytes(b"exe")
    (package / "_internal" / "dato.txt").write_text("x", encoding="utf-8")

    archive = tmp_path / "update.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        for path in package.rglob("*"):
            if path.is_file():
                handle.write(path, path.relative_to(tmp_path / "package"))

    workdir = tmp_path / "work"
    workdir.mkdir()
    root = updater.extract(archive, workdir)

    assert (root / "EveBigBrother.exe").exists()
    assert (root / "_internal" / "dato.txt").exists()


def test_make_update_script_inyecta_rutas_y_pid(tmp_path) -> None:
    script = updater.make_update_script(tmp_path / "new", tmp_path / "app", 4321, tmp_path / "update.log")

    assert "4321" in script
    assert str(tmp_path / "app") in script
    assert "robocopy" in script
