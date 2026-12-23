# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller onedir specification for ASCII Reel Studio."""

from importlib.metadata import PackageNotFoundError
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules, copy_metadata


ROOT = Path(SPECPATH).resolve().parents[1]
APP_NAME = "ASCII Reel Studio"
ICON = Path(SPECPATH).resolve() / "ascii_reel_studio.ico"

if not (ROOT / "studio_entry.py").is_file():
    raise SystemExit(f"repository root not found from spec directory: {SPECPATH}")

datas = [(str(ROOT / "presets"), "presets")]

# Sidecars hash the engine/shared source files for reproducibility. Keep those
# files available beside the frozen modules so packaged renders write the same
# hashes instead of failing with "file not found".
for source_name in ("ascii_reel.py", "reveal_reel.py", "studio_common.py"):
    datas.append((str(ROOT / source_name), "."))

# The depth model is a local, git-ignored asset. Include any model present at
# build time so depth works out of the box; the build still succeeds without it.
models_dir = ROOT / "models"
if models_dir.is_dir():
    for model in sorted(models_dir.glob("*.onnx")):
        datas.append((str(model), "models"))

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
