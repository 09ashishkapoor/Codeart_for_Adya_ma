# Windows packaging

This folder builds a per-user Windows installer for ASCII Reel Studio. The
target PC does **not** need Python or pip. It does need `ffmpeg` and `ffprobe`
on `PATH`, with the `libx264` encoder available.

## What is bundled

- The current PySide6 GUI, both render engines, and all JSON presets.
- Python 3.12 (the interpreter used for the build), NumPy, Pillow, OpenCV,
  PySide6, rembg, and ONNX Runtime.
- Any `models/*.onnx` present at build time (the local depth model is included
  when present); ffmpeg and ffprobe are intentionally not bundled.
- The Cut out u2net model is not embedded. As documented in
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
- Installer: `dist\installer\ASCII-Reel-Studio-Setup-<version>.exe`

Use `-SkipInstaller` to build only the portable folder.
Use `-Python <path>` to build with a virtual environment.

The version comes from `MyAppVersion` in `installer.iss`.
Build releases from a clean clone: everything in `presets/` is bundled, including looks you saved yourself.
Copy the depth model into the clone's `models/` folder first, or the release ships without it.

## Install and run

Copy the single Setup executable to the other Windows PC and run it. It
installs for the current user under `%LOCALAPPDATA%\Programs\ASCII Reel Studio`
and creates Start-menu (and optional desktop) shortcuts. No administrator
rights are required. Use **Keep photo** for photos already on a black background;
**Cut out** downloads the u2net model on first use unless its cache was copied.

The installer is not code-signed. Windows SmartScreen may show an unknown
publisher warning until the executable is signed with a trusted certificate.

## Release assets

GitHub
[releases](https://github.com/09ashishkapoor/Codeart_for_Adya_ma/releases)
host the Setup executable and its SHA-256 checksum. Each release tag points at
the commit the installer was built from.
