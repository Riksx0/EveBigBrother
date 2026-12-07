# EveBigBrother

Passive monitoring of Android emulators: reads the screen over ADB, detects changes in
in-game lists and notifies Discord with a screenshot.

> **Read-only mode.** It does not send input to the game: no taps, no keyboard, no
> automation. It only observes and notifies. The old version sent in-game messages with
> `adb shell input tap`; that part was removed on purpose.

## How it works

```
emulator --ADB--> PNG --cv2--> crop of the watched zone
                                   |
                            per-row signature (text mask)
                                   |
                     changed? --no--> sleep (backoff)
                                   |
                                  yes
                                   |
                     OCR only changed rows (cache)
                                   |
                     names added/removed? --> Discord
```

Design highlights:

- **One capture per cycle**, reused for all zones of the device.
- **Row engine**: each zone is a grid (y, pitch, rows). It compares row by row, so it knows
  *what* changed, not just *that* something changed.
- **Text mask**: text is isolated by saturation/brightness, so ship icons do not pollute the
  comparison or the OCR.
- **Cached OCR**: each row is identified by a hash of its signature. If it did not change,
  Tesseract is not called. At rest the OCR cost is zero.
- **In-process Tesseract** (`tesserocr`), not a process per call.
- **Latin, Cyrillic and CJK names**: each script has its own model and the best
  confident result wins, so `[LASD]Korinfec`, `Иван Петров` and `玩家名字` all work.
- **System label**: the calibrated HUD rectangle is read while running, and the
  detected solar system (for example `Jita`) names the emulator in the dashboard.
- **Adaptive backoff**: polls fast when there is movement and drops to 2 s when idle.

Measured on a 960x540 emulator: **~2.9% of one core** and ~1.3 captures/s.

## Requirements

- Python **3.11+**
- **Android Platform-Tools** (`adb`) on `PATH`, or `adb.exe` in the project root
- Emulator with ADB debugging enabled. The resolution is read from the capture itself: you do
  not type it. The example coordinates assume a 960x540 framebuffer, because they were
  measured there; the app scales the saved zones automatically when the emulator renders at a
  different size.

Tesseract is no longer installed separately: the `tesserocr` dependency provides it. You only
need to download the language models. The `tessdata_best` versions are recommended because the
in-game font is small:

```powershell
mkdir tessdata
$base = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_best/main"
foreach ($lang in "eng", "rus", "chi_sim", "chi_tra") {
    Invoke-WebRequest -Uri "$base/$lang.traineddata" -OutFile "tessdata\$lang.traineddata"
}
```

Latin-only setups can keep just `eng`, but Russian and Chinese pilot names need `rus` and
`chi_sim`/`chi_tra`.

## Installation

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .
```

## Configuration

### 1. Webhook

Copy `.env.example` to `.env`:

```ini
DISCORD_WEBHOOK=https://discord.com/api/webhooks/XXXX/YYYY
```

`.env` is in `.gitignore`. **Never** commit it.

### 2. Devices and zones — `config/settings.toml`

The app fills this file automatically during calibration. You only need to edit it by hand if
you want to fine-tune something or prepare a configuration before opening the program:

```toml
[[device]]
name = "Jita"              # fallback name if the system cannot be read
serial = "127.0.0.1:5585"
window_title = ""          # only for the overlay
system = "Jita"            # last system detected in the HUD
system_zone = [70, 5, 210, 45]   # HUD rectangle with the system label

[[device.watch]]
name = "ships"
x = [794, 916]             # text columns (no icons or distances)
y = 53                     # y of the text on the first row
pitch = 52.0               # row height
rows = 6                   # watched slots inside the panel
```

To add more emulators, duplicate the `[[device]]` block with another `serial` (`adb devices`
shows it). To also watch the "Local" panel, add another `[[device.watch]]` (there is a
commented example in the file).

### 3. Filter

`corporation_names.txt` contains tokens that do **not** trigger an alert (your allies, known
NPCs). One token per line. It also accepts the old comma/quoted format.

## Usage

### Desktop app

```powershell
python -m evebb
```

1. The setup screen **scans for emulators** over ADB and adds them automatically. The scan
   checks the ports used by BlueStacks, LDPlayer, Nox, MEmu and MuMu, so it also finds an
   instance after it moves to a different port. You can also add one manually with its serial
   (`adb devices`).
2. Press **Calibrate** on each emulator: you will see its screen and only need to **draw a
   box** around the list of names (including empty slots). The program infers the row pitch,
   trims icons and distances, and shows the rows it will watch. You can also **copy the zone**
   from another calibrated emulator. If the list is empty, press **Empty list** after
   drawing: the grid is estimated from the box and you can adjust `pitch` and `rows` before
   saving.
3. Paste your **Discord webhook** and press **Test** if you want to check it.
4. **START CAMERAS**.

The live screen shows, per device:

- live preview with the watched zone marked and a **pulsing border**,
- rows detected by OCR,
- captures, fps, errors and last alert,
- live log.

**Stop cameras** returns to the setup screen without closing the program, so you can
recalibrate or add another emulator.

### Headless

```powershell
python -m evebb --headless      # log + alerts only
python -m evebb --overlay       # floating frame over the emulator
```

Rotating log in `evebb.log` (2 MB x 3).

### Distributable executable

```powershell
pyinstaller EveBigBrother.spec
```

Produces `dist/EveBigBrother/EveBigBrother.exe` (onedir). User data (configuration and filter)
is stored in `%APPDATA%\EveBigBrother`; no separate Python or `adb` is needed: the executable
bundles what it needs.

### Automatic updates

At startup, the `.exe` queries the latest GitHub release. If there is a newer version it shows
a prompt with the notes and a single **Update** button:

1. downloads the release `.zip`,
2. the app closes,
3. a script replaces the files and
4. it reopens already on the new version.

Nothing has to be deleted or reinstalled. The configuration, webhook and calibrated emulators
are preserved because they live in `%APPDATA%\EveBigBrother`.

> Install the app in a folder you can write to (for example
> `C:\Users\your_user\EveBigBrother`). In `Program Files` Windows blocks the replacement and
> the update cannot be applied.

#### Publishing an update (maintainer)

1. Bump `__version__` in `evebb/__init__.py` and the version in `pyproject.toml`.
2. Build with `pyinstaller EveBigBrother.spec`.
3. Compress **the contents** of `dist/EveBigBrother` (the `.exe` and `_internal/`) into a zip
   named for example `EveBigBrother-win64.zip`.
4. Create a GitHub release with tag `vX.Y.Z` (for example `v3.3.0`) and attach that zip. The
   tag is the version users will see.

The app picks the first `.zip` whose name contains `EveBigBrother`. To test without publishing
anything you can point it at your own manifest:

```powershell
$env:EVEBB_UPDATE_URL = "https://your-server/manifest.json"
```

```json
{"version": "9.9.9", "url": "https://your-server/EveBigBrother.zip", "notes": "test"}
```

### Overlay (optional)

Draws a glowing frame over the analyzed zone, above the emulator window. It requires setting
part of that window's title in `window_title` (for example `"BlueStacks"`). The window is
click-through: the game still receives the mouse.

## Calibrating the geometry

From the app: **Calibrate** → draw a box over the list of names. The program detects the text
bands, computes the row pitch, discards headers and partial rows, trims icons and distances,
and shows you the result before saving. You do not type a resolution or coordinates.

You do not need ships in the panel to calibrate. If no text is found (or only the
`naves` header / `NO SEARCH RESULTS` placeholder), press **Empty list**: the grid is estimated
from the box height using a pitch scaled to the framebuffer (52 px at 960x540), and the dialog
lets you fine-tune `pitch` and `rows` with a live preview. The same estimated mode is used
automatically when the drawn box has no text.

When the cameras start with an empty list, the watch waits about a second, then accepts the
empty state as the baseline. The first ship that appears is reported as **added**, so no alert
is lost. If the whole list empties later, the baseline is reset and the next ship is reported
again.

If you change resolution or the game UI moves, recalibrate. Recalibrating records the size of
the frame, so later resolution changes are scaled automatically. To debug by hand you can record
samples with:

```powershell
python tools/collect_samples.py --device Jita --seconds 120
```

It saves frames and crops in `samples/Jita/`.

## Structure

```
evebb/
  __main__.py    entry point, arguments, logging
  app.py         GUI controller: start/stop cameras
  setup.py       setup screen, adding emulators and calibration
  updatedialog.py  update prompt and application
  updater.py     update check, download and .exe replacement
  config.py      TOML load/save and dataclasses
  devices.py     ADB discovery and single-frame capture
  probe.py       automatic grid detection when drawing the zone
  paths.py       paths in development and in the .exe
  envfile.py     read/write the webhook in .env
  theme.py       shared palette and buttons
  capture.py     diskless ADB capture
  vision.py      text mask and per-row signatures
  ocr.py         tesserocr + pool + cache
  engine.py      per-device threads and detection
  notify.py      Discord with cooldown and rate limit
  ui.py          live screen
  overlay.py     floating frame (optional)
config/settings.toml
corporation_names.txt
EveBigBrother.spec
tools/
tests/
```

## Migrating from version 2.x

- `devices.txt` is gone: devices live in `config/settings.toml`.
- `discord_webhook.txt` is gone: the webhook goes in `.env`.
- Messages are no longer sent to the game.
- The coordinates from `bigbrothereve.py` are replaced by configurable zones.

`bigbrothereve.py` still exists as a compatibility launcher.

## Known issues

- The emulator's `screencap` command takes ~180 ms: that caps it at ~5 captures/s per device.
  It is the emulator, not the program.
- If the panel is enlarged in-game, increase `rows` in the configuration; otherwise the new
  rows are not read.
- OCR on very stylized fonts can confuse characters (`[STCA]Chonk` → `ISTCAIChoank`). For
  specific names, add them to `corporation_names.txt`.

## Disclaimer

Automating a game may violate its terms of service. This project only reads the screen, but
the risk exists and is the user's responsibility.
