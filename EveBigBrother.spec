# -*- mode: python ; coding: utf-8 -*-
"""EveBigBrother onedir build.

Usage:
    pyinstaller --noconfirm --clean EveBigBrother.spec

Produces dist/EveBigBrother/ with the .exe, tessdata and the Tesseract DLLs.
"""

import glob
import os

from PyInstaller.utils.hooks import collect_submodules

SITE = os.path.join(os.getcwd(), ".venv", "Lib", "site-packages")

# tesserocr loads libtesseract/libleptonica from tesserocr.libs, a sibling
# directory of the package that PyInstaller does not discover on its own.
tess_dlls = [(path, ".") for path in glob.glob(os.path.join(SITE, "tesserocr.libs", "*.dll"))]

a = Analysis(
    ["bigbrothereve.py"],
    pathex=["."],
    binaries=tess_dlls,
    datas=[
        ("tessdata", "tessdata"),
        ("config", "config"),
        ("icon.png", "."),
        ("icon.ico", "."),
        ("corporation_names.txt", "."),
        (".env.example", "."),
    ],
    hiddenimports=[
        "tesserocr",
        "evebb.updater",
        "evebb.updatedialog",
        *collect_submodules("adbutils"),
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytesseract", "matplotlib", "pandas", "tkinter.test", "test"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="EveBigBrother",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon="icon.ico",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="EveBigBrother",
)
