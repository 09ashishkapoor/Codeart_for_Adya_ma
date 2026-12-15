ASCII Reel Studio 1.0.0 — Windows
=================================

Launch "ASCII Reel Studio" from the Start menu or desktop shortcut.

This build includes its own Python runtime and the app's Python dependencies.
You do not need Python installed on this PC.

Requirement already expected on this PC
---------------------------------------
FFmpeg and FFprobe must be on PATH, and FFmpeg must include the libx264
encoder. Check from a new terminal:

    ffmpeg -version
    ffprobe -version
    ffmpeg -hide_banner -encoders

Auto cut and depth
------------------
Background removal (Auto cut) needs a u2net model. The first render downloads
it once (about 168 MB) to:

    %USERPROFILE%\.rembg\models\u2net\u2net.onnx

Use Black key for a photo that already has a black background. A depth model
is included when one was present in the build's models folder; otherwise
choose your own ONNX model under Glyph FX.

Outputs
-------
The default output folder is:

    %USERPROFILE%\Documents\ASCII Reel Studio

The app stores its settings in %USERPROFILE%\.ascii_reel_studio.json.
For the full workflow and troubleshooting, see the STUDIO.md and MAKE-A-REEL.md
files in the source repository.
