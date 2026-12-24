# Windows packaging

This folder builds a per-user Windows installer for ASCII Reel Studio. The
target PC does **not** need Python, FFmpeg, or an internet connection.
Releases are tested on Windows 11 only.

## What is bundled

- The current PySide6 GUI, both render engines, and all JSON presets.
- Python 3.12 (the interpreter used for the build), NumPy, Pillow, OpenCV,
  PySide6, rembg, and ONNX Runtime.
- FFmpeg and FFprobe with `libx264`, the u2net model for **Cut out**, and the
  Depth Anything V2 Small model. The packaged app always uses these copies.
- Licence texts, in `_internal\licenses`. If you change what is bundled, update
  [THIRD-PARTY-NOTICES.md](../../THIRD-PARTY-NOTICES.md).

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
`fetch-assets.ps1` runs as part of the build. It downloads FFmpeg and both models (about 400 MB) into `build\assets` and checks each SHA-256.
The text shown before installing is `BEFORE-YOU-INSTALL.txt`; it repeats `LICENSE`, so keep the two in step.

## Install and run

Run the Setup executable on the target PC. It
installs for the current user under `%LOCALAPPDATA%\Programs\ASCII Reel Studio`
and creates Start-menu (and optional desktop) shortcuts. No administrator
rights are required.

The installer is not code-signed. Windows SmartScreen may show an unknown
publisher warning until the executable is signed with a trusted certificate.

## Release assets

GitHub
[releases](https://github.com/09ashishkapoor/Codeart_for_Adya_ma/releases)
host the Setup executable and its SHA-256 checksum. Each release tag points at
the commit the installer was built from.
