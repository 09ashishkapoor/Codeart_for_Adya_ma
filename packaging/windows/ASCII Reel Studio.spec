# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller onedir specification for ASCII Reel Studio."""

import sys
from importlib.metadata import PackageNotFoundError, distributions
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules, copy_metadata


ROOT = Path(SPECPATH).resolve().parents[1]
APP_NAME = "ASCII Reel Studio"
ICON = Path(SPECPATH).resolve() / "ascii_reel_studio.ico"

if not (ROOT / "studio_entry.py").is_file():
    raise SystemExit(f"repository root not found from spec directory: {SPECPATH}")

datas = [(str(ROOT / "presets"), "presets"), (str(ROOT / "glyphs"), "glyphs")]

# Sidecars hash the engine/shared source files for reproducibility. Keep those
# files available beside the frozen modules so packaged renders write the same
# hashes instead of failing with "file not found".
for source_name in ("ascii_reel.py", "reveal_reel.py", "studio_common.py"):
    datas.append((str(ROOT / source_name), "."))

# Downloaded and checksum-verified by fetch-assets.ps1. A release without any of
# these would send people hunting for extra downloads, so a missing one is fatal.
ASSETS = ROOT / "build" / "assets"
for asset, folder in (
    ("ffmpeg/ffmpeg.exe", "ffmpeg"),
    ("ffmpeg/ffprobe.exe", "ffmpeg"),
    ("ffmpeg/LICENSE", "licenses/ffmpeg"),
    ("ffmpeg/README.txt", "licenses/ffmpeg"),
    ("u2net/u2net.onnx", "u2net"),
    ("models/depth_anything_v2_small.onnx", "models"),
):
    if not (ASSETS / asset).is_file():
        raise SystemExit(f"missing {ASSETS / asset}; run packaging/windows/fetch-assets.ps1")
    datas.append((str(ASSETS / asset), folder))

# Licence texts for everything redistributed in the bundle.
for text in sorted((Path(SPECPATH).resolve() / "licenses").glob("*.txt")):
    datas.append((str(text), "licenses"))
datas.append((str(Path(sys.base_prefix) / "LICENSE.txt"), "licenses/python"))
BUILD_ONLY = {"pip", "setuptools", "pyinstaller", "pyinstaller-hooks-contrib",
              "altgraph", "pefile", "pywin32-ctypes"}
for dist in distributions():
    if dist.name.lower() in BUILD_ONLY:
        continue
    for file in dist.files or ():
        if file.name.lower().startswith(("license", "licence", "copying", "notice")) \
                and file.suffix.lower() in ("", ".txt", ".md", ".rst"):
            datas.append((str(dist.locate_file(file)),
                          str(Path("licenses") / dist.name / file.parent.name)))

# Preserve package version metadata for reproducible-render sidecars.
for distribution in (
    "numpy",
    "Pillow",
    "opencv-python-headless",
    "PySide6",
    "rembg",
    "onnxruntime",
    "pymatting",
    "scipy",
    "scikit-image",
    "numba",
    "llvmlite",
    "jsonschema",
    "pooch",
    "tqdm",
):
    try:
        datas += copy_metadata(distribution)
    except PackageNotFoundError:
        pass  # rembg releases differ in which of these they depend on

hiddenimports = [
    "ascii_reel",
    "reveal_reel",
    "gallery",
    "cutouts",
    *collect_submodules("rembg.sessions"),
]

a = Analysis(
    [str(ROOT / "studio_entry.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ICON),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=APP_NAME,
)
