# ASCII Reel Studio

ASCII Reel Studio is a local desktop app for turning photos into vertical,
silent H.264 reels at 1080 × 1920 and 30 fps.

- **Glyph art** maps brightness and edges to animated characters and is designed
  as a seamless loop.
- **Line reveal** draws contour strokes, floods them with colour, and finishes
  on the completed picture as a one-shot.

It is built with Python, PySide6 (Qt), NumPy, Pillow, OpenCV, and FFmpeg.

## Download for Windows

**[Download ASCII Reel Studio v1.1.0](https://github.com/09ashishkapoor/Codeart_for_Adya_ma/releases/download/v1.1.0/ASCII-Reel-Studio-Setup-1.1.0.exe)** ·
[Release notes](https://github.com/09ashishkapoor/Codeart_for_Adya_ma/releases/tag/v1.1.0)

- Windows 10/11, 64-bit. Installs for the current user; no administrator rights
  or separate Python installation are required.
- FFmpeg and FFprobe must already be on `PATH`, with the `libx264` encoder
  available. FFmpeg is not bundled.
- Includes the Python 3.12 runtime, PySide6, rendering libraries, presets, and
  the depth model.
- Cut out downloads its u2net model on first use; use **Keep photo** for photos
  that are already on a black background.
- Installer size: 229.3 MB. SHA-256:
  `BD5ADF07D66EC001A76470610CA1E1EEE27BA9419C03D5888434C491A50230E7`

## Features

- Glyph-art and line-reveal renderers
- 35 looks in devotional, colour, mono, paper, screen, and motion families, each
  shown as a thumbnail of your own photo
- Still previews, draft/proof renders, overlays, glyph look and depth controls,
  batch queue, and a command-line interface
- Optional background removal, audio beat analysis, and depth via
  `requirements-optional.txt`

## Run from source

Requires Python 3.10+ and FFmpeg/FFprobe on `PATH` with `libx264`. From
PowerShell in the repository root:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe .\ascii_gui.py
```

On Windows, you can also activate the virtual environment and launch
`ASCII Reel Studio.bat`. See [STUDIO.md](STUDIO.md) for setup, CLI usage,
presets, and troubleshooting, and [MAKE-A-REEL.md](MAKE-A-REEL.md) for the
short workflow.

## Tests

```powershell
py -3 -m unittest discover -s tests -q
```

## Windows packaging

Build and release instructions for the Windows installer are in
[packaging/windows/README.md](packaging/windows/README.md).
