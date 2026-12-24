# ASCII Reel Studio

Turn a photo into an animated ASCII-art reel, ready for Instagram.
It was made for devotional images and works with any photo.

ASCII Reel Studio is a desktop app that runs on your own computer.
Load a photo, pick a look from a gallery that previews every style on that photo, and render a vertical 1080 × 1920 video at 30 fps.
Your photos are processed locally and are never uploaded.

![A bronze Nataraja rendered as a golden glyph loop on the left and as a line reveal on the right](docs/images/demo.gif)

- **Glyph art** (left) builds the picture from animated characters and loops seamlessly.
- **Line reveal** (right) draws the outlines, floods them with colour, and ends on the finished picture.

## Looks

There are 34 glyph looks plus line reveal, grouped as devotional, colour, mono, paper, screen, and motion.

![Six looks on one photo: Living color, Sacred script, Blood moon, Ink scroll, Marigold poster, and Midnight blue](docs/images/looks.webp)

*Living color, Sacred script, Blood moon, Ink scroll, Marigold poster, and Midnight blue.*

## Download for Windows

**[Download ASCII Reel Studio v1.2.0](https://github.com/09ashishkapoor/Codeart_for_Adya_ma/releases/download/v1.2.0/ASCII-Reel-Studio-Setup-1.2.0.exe)** (451 MB) ·
[Release notes](https://github.com/09ashishkapoor/Codeart_for_Adya_ma/releases/tag/v1.2.0)

Everything is included, so there is nothing else to install.
Once installed, the app works without an internet connection and needs about 1 GB of disk space.

1. **Run the file you downloaded.**
2. **If Windows shows a blue "Windows protected your PC" screen**, click **More info**, then **Run anyway**.
3. **Open ASCII Reel Studio** from the Start menu.

### Is it safe?

Yes, if you downloaded it from this page.
Windows shows that warning because the installer does not carry a paid signing certificate, not because it found a virus.
The app does not upload your photos, and all of its code is here for anyone to read.

If you want to check that your download is genuine, run `Get-FileHash` on it in PowerShell and compare the SHA-256:

```text
45CDC84617F315901DC25D612AC339966CD754F38C096EA032028B7A2371476D
```

### Please note

- **Tested on Windows 11 only.** It may work on 64-bit Windows 10, but that has not been tested.
- **Provided as is, with no guarantees.** You use it at your own risk, so keep your original photos backed up. See the [licence](LICENSE).

## Make your first reel

![The ASCII Reel Studio window with a photo, a styled preview, and the look gallery](docs/images/window.webp)

1. Choose a photo, or drop one onto the window.
2. Pick **Cut out** to remove the background, or **Keep photo** if the subject is already on black.
3. Click a look in the gallery to preview it full size.
4. Press **Render reel**.

The video is silent, so you can add music in Instagram.
Turn on **Instagram zones** to see which areas Instagram covers with its own buttons and text.

## More features

- Adjustable glow, camera motion, texture, and print effects, with the option to save your own looks
- Titles, end cards, and mantra text
- 3D depth motion
- A batch queue with an adjustable CPU limit
- A command line for scripted, repeatable renders

## Run from source

You need Python 3.10 or newer, plus FFmpeg and FFprobe on `PATH` with the `libx264` encoder.
On Windows, in PowerShell:

```powershell
git clone https://github.com/09ashishkapoor/Codeart_for_Adya_ma.git
cd Codeart_for_Adya_ma
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-optional.txt
.\.venv\Scripts\python.exe ascii_gui.py
```

`requirements-optional.txt` adds background removal, depth, and beat detection.
Leave it out for a smaller install.
The first cut-out downloads a model of about 168 MB, and depth needs a [model you download yourself](STUDIO.md#depth-camera-glyph).
For macOS and Linux steps, see [STUDIO.md](STUDIO.md#fresh-machine-setup).

To render from the command line:

```powershell
.\.venv\Scripts\python.exe ascii_reel.py photo.jpg --bg auto --preset living-color --seconds 6 -o out\reel.mp4
```

## Documentation

- [MAKE-A-REEL.md](MAKE-A-REEL.md): the command-line workflow on one page
- [STUDIO.md](STUDIO.md): full guide, every option, and troubleshooting
- [packaging/windows](packaging/windows/README.md): building the Windows installer
- [docs/history](docs/history/README.md): old roadmaps and design notes

## Tests

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -q
```

## Licence

ASCII Reel Studio is free under the [MIT License](LICENSE).
The Windows installer also includes FFmpeg, Qt, and other software under their own licences, listed in [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).

## Credits

Built with Python, [PySide6](https://doc.qt.io/qtforpython-6/), NumPy, Pillow, OpenCV, and [FFmpeg](https://ffmpeg.org/).
Background removal uses [rembg](https://github.com/danielgatis/rembg), and depth uses [Depth Anything V2 Small](https://huggingface.co/onnx-community/depth-anything-v2-small).

The sample photo is [Nataraja, Shiva as the Lord of Dance](https://www.clevelandart.org/art/1930.331) from the Cleveland Museum of Art, released under CC0.
