# Third-party notices

ASCII Reel Studio's own code is under the [MIT License](LICENSE).
The Windows installer also includes the software below, which stays under its own licences.
Full licence texts are in the `_internal\licenses` folder of the installed app.

## FFmpeg (GPL version 3)

The app runs `ffmpeg.exe` and `ffprobe.exe` as separate programs to write and check videos.
They are unmodified copies from the 9.1 "essentials" build by gyan.dev, which includes the x264 encoder.

- Build: <https://github.com/GyanD/codexffmpeg/releases/tag/9.1>
- FFmpeg source code for this build: <https://github.com/FFmpeg/FFmpeg/commit/74e4393595>
- x264 source code: <https://code.videolan.org/videolan/x264>
- Other included libraries and their versions: <https://www.gyan.dev/ffmpeg/builds/#libraries>

The build's full configuration is in `_internal\licenses\ffmpeg\README.txt`.

## Qt and PySide6 (LGPL version 3)

The app window uses PySide6 and Qt, which are included unmodified as separate files in `_internal\PySide6`.
You may replace them with your own compatible versions.

- Source code: <https://code.qt.io/cgit/pyside/pyside-setup.git/> and <https://download.qt.io/official_releases/qt/>

## Models (Apache License 2.0)

- U²-Net, for background removal: <https://github.com/xuebinqin/U-2-Net>, converted to ONNX by [rembg](https://github.com/danielgatis/rembg)
- Depth Anything V2 Small, for depth motion: <https://huggingface.co/depth-anything/Depth-Anything-V2-Small>, converted to ONNX by [onnx-community](https://huggingface.co/onnx-community/depth-anything-v2-small)

## Python and Python packages

| Component | Licence |
| --- | --- |
| Python | PSF License |
| NumPy, SciPy, protobuf, fastjsonschema | BSD-3-Clause |
| Numba, llvmlite | BSD-2-Clause |
| Pillow | MIT-CMU |
| OpenCV | Apache-2.0 |
| ONNX Runtime, rembg, PyMatting | MIT |
| FlatBuffers | Apache-2.0 |
| tqdm, certifi | MPL-2.0 |

Some of these include further components, listed in their licence files.

## Sample photo

The images in `docs/images` show [Nataraja, Shiva as the Lord of Dance](https://www.clevelandart.org/art/1930.331) from the Cleveland Museum of Art, released under CC0.
They are not part of the installer.
