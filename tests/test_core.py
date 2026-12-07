"""Tests for logic that does not depend on the emulator."""

from __future__ import annotations

import queue
import threading
import zipfile

import numpy as np
import pytest

from evebb import config, devices, probe, updater
from evebb import engine as engine_module
from evebb import system as system_module
from evebb.config import Device, Settings, Watch, load_tokens
from evebb.engine import (
    Engine,
    _base_size,
    _name_crop_offsets,
    _row_has_text,
    _scaled_rect,
    _scaled_watch,
    _watches_fit,
    _WatchState,
    _widen_watch,
)
from evebb.ocr import OcrResult, best_result, best_ticker, is_plausible, normalize
from evebb.vision import crop_hud_text, crop_text, is_changed, signature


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


def _filled_row() -> np.ndarray:
    """A bright block inside the row, with dark background around it."""
    frame = np.zeros((540, 960, 3), np.uint8)
    frame[:] = (20, 20, 24)
    frame[58:68, 805:850] = 255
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


def test_estimate_sin_texto_usa_la_resolucion() -> None:
    frame = np.zeros((540, 960, 3), np.uint8)
    calibration = probe.estimate(frame, (700, 30, 940, 380))

    assert calibration is not None
    assert calibration.estimated
    assert calibration.bands == []
    assert calibration.watch.pitch == pytest.approx(52.0, abs=0.1)
    assert calibration.watch.rows == 7  # ceil(350 / 52): every slot starts inside the box
    assert calibration.watch.x == (700, 940)


def test_estimate_reutiliza_un_pitch_conocido() -> None:
    frame = np.zeros((540, 960, 3), np.uint8)
    calibration = probe.estimate(frame, (700, 30, 940, 380), pitch=40)

    assert calibration is not None
    assert calibration.watch.pitch == 40.0
    assert calibration.watch.rows == 9  # ceil(350 / 40)


def test_engine_descarta_el_placeholder_de_lista_vacia() -> None:
    assert engine_module._is_placeholder("NO SEARCH RESULTS")
    assert engine_module._is_placeholder("no search results")
    assert engine_module._is_placeholder("SIN RESULTADOS")
    assert not engine_module._is_placeholder("Pilot Name")


def test_engine_descarta_la_cabecera_del_panel() -> None:
    assert engine_module._is_placeholder("naves")
    assert engine_module._is_placeholder("NAVES")
    assert engine_module._is_placeholder("ships")
    assert not engine_module._is_placeholder("Naves Pilot")


class _FakeOcr:
    def text(self, gray_row: np.ndarray, key: str) -> str:
        # crop_text returns black text over white padding, so look at ink only
        height, width = gray_row.shape[:2]
        centre = gray_row[height // 4 : 3 * height // 4, width // 4 : 3 * width // 4]
        return "Pilot" if centre.size and (centre < 128).mean() > 0.02 else ""


def _engine_watch(monkeypatch) -> tuple[Engine, Device, _WatchState, queue.Queue]:
    monkeypatch.setattr(engine_module, "EMPTY_GRACE", 0.0)
    monkeypatch.setattr(engine_module, "STABLE_SECONDS", 0.0)

    watch = Watch(name="ships", x=(800, 900), y=54, pitch=52, rows=1, row_height=38)
    device = Device(name="Jita", serial="x", watches=[watch])
    alerts: queue.Queue = queue.Queue()
    engine = engine_module.Engine(
        Settings(devices=[device]), _FakeOcr(), alerts, threading.Event()
    )
    return engine, device, engine_module._WatchState(watch), alerts


def test_engine_detecta_la_primera_nave_tras_arrancar_vacio(monkeypatch) -> None:
    engine, device, state, alerts = _engine_watch(monkeypatch)

    empty = np.zeros((540, 960, 3), np.uint8)
    engine._process_watch(device, empty, state)
    assert state.initialized
    assert state.confirmed == []

    frame = _filled_row()
    engine._process_watch(device, frame, state)
    engine._process_watch(device, frame, state)

    alert = alerts.get_nowait()
    assert alert.added == ["Pilot"]
    assert alert.removed == []


def test_engine_detecta_reentrada_tras_quedarse_vacio(monkeypatch) -> None:
    engine, device, state, alerts = _engine_watch(monkeypatch)

    frame = _filled_row()
    engine._process_watch(device, frame, state)
    assert state.confirmed == ["Pilot"]
    assert alerts.empty()

    empty = np.zeros((540, 960, 3), np.uint8)
    engine._process_watch(device, empty, state)
    engine._process_watch(device, empty, state)
    assert state.confirmed == []
    assert alerts.empty()

    engine._process_watch(device, frame, state)
    engine._process_watch(device, frame, state)
    alert = alerts.get_nowait()
    assert alert.added == ["Pilot"]


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("18 [LASD]Korinfec km [Succubus]", "[LASD]Korinfec"),
        ("Иван Петров", "Иван Петров"),
        ("[RU]Соколов", "[RU]Соколов"),
        ("玩家名字", "玩家名字"),
        ("[TICKER] Name", "[TICKER]Name"),
        ("[LHDY 推盾工具", "[LHDY]推盾工具"),
    ],
)
def test_normalize_conserva_ruso_y_chino(raw: str, expected: str) -> None:
    assert normalize(raw) == expected


def test_plausible_acepta_nombres_cortos_cjk() -> None:
    assert is_plausible("玩家")
    assert is_plausible("Иван")
    assert not is_plausible("ab")


def test_ocr_prefiere_latin_cuando_el_ruso_es_ruido() -> None:
    results = [
        OcrResult("01UTNUOOSJOVKPI", 15, "eng"),
        OcrResult("ОТИТМО05ЗОМКР", 10, "rus"),
        OcrResult("0DLUTNU00SJOVKPI", 15, "chi_sim+chi_tra"),
    ]
    assert best_result(results).text == "01UTNUOOSJOVKPI"


def test_ocr_prefiere_ruso_cuando_hay_cirilico_real() -> None:
    results = [
        OcrResult("MBaH MeTpos", 34, "eng"),
        OcrResult("Иван Петров", 96, "rus"),
        OcrResult("MBaH MeTpoe", 65, "chi_sim+chi_tra"),
    ]
    assert best_result(results).text == "Иван Петров"


def test_ocr_prefiere_chino_cuando_hay_cjk() -> None:
    results = [
        OcrResult("[CHOY]EIR", 51, "eng"),
        OcrResult("[CHDOY]推盾工具", 40, "chi_sim+chi_tra"),
    ]
    assert best_result(results).text == "[CHDOY]推盾工具"


def test_best_ticker_ignora_el_ticker_cirilico() -> None:
    results = [
        OcrResult("[RIK]Qumakpart", 61, "eng"),
        OcrResult("[НК] Димакрат", 23, "rus"),
    ]
    assert best_ticker(results) == "[RIK]"


def test_crop_text_ignora_el_fondo_de_un_hueco_vacio() -> None:
    frame = np.zeros((540, 960, 3), np.uint8)
    frame[:] = (20, 20, 24)
    frame[60:64, 800:900] = (60, 60, 68)  # panel line, still dark

    image = crop_text(frame, (794, 53, 916, 77), scale=4)

    assert (image < 128).mean() < 0.01


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Jita 0.9", "Jita"),
        ("Jita0.9", "Jita"),
        ("Jita 09", "Jita"),
        ("Sistema Jita 0.9", "Jita"),
        ("System: Jita 0.5", "Jita"),
        ("Jita -0.2 Kimotoro", "Jita"),
        ("Jita\nKimotoro < The Forge", "Jita"),
        ("玩家 0.9", "玩家"),
        ("0.9", ""),
        ("", ""),
    ],
)
def test_parse_system_extrae_el_nombre(raw: str, expected: str) -> None:
    assert system_module.parse_system(raw) == expected


def test_crop_text_devuelve_texto_oscuro_sobre_blanco() -> None:
    frame = np.zeros((540, 960, 3), np.uint8)
    frame[:] = (20, 20, 24)
    frame[58:70, 805:850] = 255

    image = crop_text(frame, (800, 54, 900, 92), scale=4)

    assert image.ndim == 2
    assert image[0, 0] == 255  # white padding
    assert (image < 128).any()  # black text strokes


def test_crop_text_de_una_fila_vacia_no_inventa_tinta() -> None:
    frame = np.zeros((540, 960, 3), np.uint8)

    image = crop_text(frame, (800, 54, 900, 92), scale=4)

    assert image.size
    assert (image < 128).mean() < 0.01


def test_crop_hud_text_aisla_la_primera_linea_del_sistema() -> None:
    frame = np.zeros((60, 240, 3), np.uint8)
    frame[:] = (15, 15, 18)
    # "Jita" in white, glyph by glyph
    for left, right in ((20, 25), (29, 34), (38, 42), (46, 51)):
        frame[10:21, left:right] = (245, 245, 245)
    # green security status: saturated, so the text mask ignores it
    frame[12:20, 60:78] = (40, 200, 40)
    # constellation line right below the name
    frame[32:42, 18:110] = (200, 200, 200)
    # bright diagonal on the planet, far to the right
    for offset in range(11):
        frame[15 + offset, 150 + offset : 153 + offset] = 255

    image = crop_hud_text(frame, (0, 0, 240, 45), scale=4)

    assert image is not None
    ink_columns = np.where((image < 128).any(axis=0))[0]
    width = (ink_columns[-1] - ink_columns[0] + 1) / 4
    assert 28 <= width <= 38  # only "Jita", not the security or the streak


def test_crop_hud_text_devuelve_none_si_no_hay_texto() -> None:
    frame = np.zeros((60, 240, 3), np.uint8)
    frame[:] = (20, 20, 24)

    assert crop_hud_text(frame, (0, 0, 240, 45)) is None


def test_row_has_text_ignora_un_hueco_vacio() -> None:
    empty = np.zeros((24, 122), np.uint8)
    assert not _row_has_text(empty)

    text = empty.copy()
    text[5:15, 10:80] = 255
    assert _row_has_text(text)


def test_scaled_watch_adapta_la_zona_al_cambiar_resolucion() -> None:
    watch = Watch(name="ships", x=(794, 916), y=53, pitch=52.0, rows=6, row_height=38)

    scaled = _scaled_watch(watch, (960, 540), (1920, 1080))

    assert scaled.x == (1588, 1832)
    assert scaled.y == 106
    assert scaled.pitch == 104.0
    assert scaled.row_height == 76
    assert watch.x == (794, 916)  # the saved calibration is not mutated
    assert _scaled_rect((65, 2, 210, 45), (960, 540), (1920, 1080)) == (130, 4, 420, 90)


def test_base_size_no_reescala_un_config_ya_en_1080() -> None:
    # a config whose zone already exceeds the 960 framebuffer was measured on
    # a bigger frame: scaling it again would push it off-screen
    device = Device(
        name="Jita",
        serial="127.0.0.1:5586",
        watches=[Watch(name="ships", x=(1589, 1659), y=108, pitch=107.0, rows=5, row_height=93)],
    )

    assert _base_size(device, (960, 540)) is None


def test_base_size_escala_un_config_en_960() -> None:
    device = Device(
        name="Jita",
        serial="127.0.0.1:5585",
        watches=[Watch(name="ships", x=(794, 916), y=53, pitch=52.0, rows=6, row_height=38)],
    )

    assert _watches_fit(device.watches, (960, 540))
    assert _base_size(device, (960, 540)) == (960, 540)


def test_base_size_prefiere_el_tamano_guardado_en_la_calibracion() -> None:
    device = Device(
        name="Jita",
        serial="127.0.0.1:5585",
        watches=[Watch(name="ships", x=(10, 20), y=10, pitch=20.0, rows=1, row_height=12)],
        calibrated_size=(1280, 720),
    )

    assert _base_size(device, (960, 540)) == (1280, 720)


def test_widen_watch_ensancha_una_zona_estrecha() -> None:
    # an old rectangle can cover only the first characters of the names
    watch = Watch(name="ships", x=(1589, 1659), y=108, pitch=107.0, rows=5, row_height=93)

    widened = _widen_watch(watch)

    assert widened.x == (1589, 1803)  # pitch * 2 wide
    assert watch.x == (1589, 1659)  # the saved calibration is not mutated


def test_widen_watch_no_toca_una_zona_correcta() -> None:
    watch = Watch(name="ships", x=(1588, 1832), y=106, pitch=104.0, rows=6, row_height=76)

    assert _widen_watch(watch) is watch


def test_name_crop_offsets_se_queda_con_la_primera_linea() -> None:
    row = np.zeros((40, 122), np.uint8)
    row[8:20, 5:110] = 255  # name
    row[26:36, 5:80] = 255  # ship type

    top, bottom = _name_crop_offsets(row, 40)

    assert top == 6
    assert bottom == 24  # stops before the second line


def test_name_crop_offsets_cae_en_la_franja_sin_texto() -> None:
    assert _name_crop_offsets(np.zeros((38, 122), np.uint8), 38) == (0, 24)


def test_puertos_escaneados_incluyen_blue_stacks_y_nox() -> None:
    # BlueStacks moves the ADB port when an instance restarts (5585 -> 5586),
    # so the scan must cover the whole range, not just the default port.
    for port in (5555, 5585, 5586, 62001, 21503, 7555, 16384):
        assert any(start <= port <= end for start, end in devices.EMULATOR_PORT_RANGES)


def test_reassign_moved_reutiliza_el_equipo_apagado() -> None:
    saved = [
        Device(
            name="Jita",
            serial="127.0.0.1:5586",
            watches=[Watch(name="ships", x=(794, 916), y=53, pitch=52.0, rows=6)],
        )
    ]
    entries = [
        devices.AdbEntry("127.0.0.1:5585", "device"),
        devices.AdbEntry("127.0.0.1:5586", "offline"),
        devices.AdbEntry("emulator-5554", "offline"),
    ]

    moved = devices.reassign_moved(saved, entries)

    assert moved == "127.0.0.1:5585"
    assert saved[0].serial == "127.0.0.1:5585"
    assert saved[0].watches  # calibration is kept


def test_reassign_moved_no_adivina_si_hay_varios() -> None:
    saved = [
        Device(name="A", serial="127.0.0.1:5586", watches=[Watch("ships", (1, 2), 3, 4.0, 1)]),
        Device(name="B", serial="127.0.0.1:5587", watches=[Watch("ships", (1, 2), 3, 4.0, 1)]),
    ]
    entries = [devices.AdbEntry("127.0.0.1:5585", "device")]

    assert devices.reassign_moved(saved, entries) is None
    assert saved[0].serial == "127.0.0.1:5586"


def test_dedupe_aliases_oculta_el_alias_del_mismo_emulador() -> None:
    entries = [
        devices.AdbEntry("emulator-5584", "device"),
        devices.AdbEntry("127.0.0.1:5585", "device"),
        devices.AdbEntry("emulator-5554", "offline"),
    ]

    result = [entry.serial for entry in devices.dedupe_aliases(entries)]

    assert result == ["127.0.0.1:5585", "emulator-5554"]


def test_config_ida_y_vuelta(tmp_path) -> None:
    settings = Settings(
        devices=[
            Device(
                name="Jita",
                serial="127.0.0.1:5585",
                watches=[Watch(name="ships", x=(793, 914), y=54, pitch=51.6, rows=6, row_height=38)],
                system="Jita",
                system_zone=(120, 20, 260, 52),
                calibrated_size=(1920, 1080),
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
    assert loaded.devices[0].system == "Jita"
    assert loaded.devices[0].system_zone == (120, 20, 260, 52)
    assert loaded.devices[0].calibrated_size == (1920, 1080)
    assert loaded.devices[0].label == "Jita"

    text = path.read_text(encoding="utf-8")
    assert 'name = "Jita"' in text
    assert 'system = "Jita"' in text
    assert "system_zone = [120, 20, 260, 52]" in text
    assert "calibrated_size = [1920, 1080]" in text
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
