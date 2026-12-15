# Windows packaging

This folder builds a per-user Windows installer for ASCII Reel Studio. The
target PC does **not** need Python or pip. It does need `ffmpeg` and `ffprobe`
on `PATH`, with the `libx264` encoder available.

## What is bundled

- The current PySide6 GUI, both render engines, and all JSON presets.
- Python 3.11 (the interpreter used for the build), NumPy, Pillow, OpenCV,
  PySide6, rembg, and ONNX Runtime.
- Any `models/*.onnx` present at build time (the local depth model is included
  when present); ffmpeg and ffprobe are intentionally not bundled.
- The Auto-cut u2net model is not embedded. As documented in
  [STUDIO.md](../../STUDIO.md), rembg downloads it on first use; on the target
  PC the default cache is `%USERPROFILE%\.rembg\models\u2net\u2net.onnx`.

## Build

Build on 64-bit Windows from the repository root:

```powershell
py -3 -m pip install -r packaging\windows\requirements-build.txt
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\windows\build.ps1
```

The build needs [Inno Setup 6](https://jrsoftware.org/isinfo.php) on `PATH` or
in its default install location. The script also uses `py -3` and only builds
on the same Python version/architecture as the packages in that interpreter.

Outputs:

- Portable folder: `dist\ASCII Reel Studio\ASCII Reel Studio.exe`
- Installer: `dist\installer\ASCII-Reel-Studio-Setup-1.0.0.exe`

Use `-SkipInstaller` to build only the portable folder.

## Install and run

Copy the single Setup executable to the other Windows PC and run it. It
installs for the current user under `%LOCALAPPDATA%\Programs\ASCII Reel Studio`
and creates Start-menu (and optional desktop) shortcuts. No administrator
rights are required. Use **Black key** for photos already on a black background;
**Auto cut** downloads the u2net model on first use unless its cache was copied.

The installer is not code-signed. Windows SmartScreen may show an unknown
publisher warning until the executable is signed with a trusted certificate.

## Release assets

GitHub release
[v1.0.0](https://github.com/09ashishkapoor/Codeart_for_Adya_ma/releases/tag/v1.0.0)
hosts `ASCII-Reel-Studio-Setup-1.0.0.exe` and its SHA-256 checksum. The release
tag points at the synced `main` commit that contains this packaging setup.
