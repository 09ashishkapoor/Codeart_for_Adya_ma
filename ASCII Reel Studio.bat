@echo off
setlocal EnableExtensions DisableDelayedExpansion

set "ROOT=%~dp0"
set "PYTHON_EXE="

rem Prefer the project virtual environment when present, then a working Python
rem on PATH (so an activated virtual environment wins), then the Windows Python
rem launcher. Every candidate must be Python 3.10+.
for %%P in ("%ROOT%.venv\Scripts\python.exe" "%ROOT%venv\Scripts\python.exe") do (
    if not defined PYTHON_EXE if exist "%%~P" (
        "%%~P" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
        if not errorlevel 1 set "PYTHON_EXE=%%~P"
    )
)
if not defined PYTHON_EXE (
    for /f "delims=" %%P in ('where python 2^>nul') do (
        if not defined PYTHON_EXE (
            "%%~P" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
            if not errorlevel 1 set "PYTHON_EXE=%%~P"
        )
    )
)
if not defined PYTHON_EXE (
    where py >nul 2>&1
    if not errorlevel 1 (
        for /f "delims=" %%P in ('py -3 -c "import sys; print(sys.executable if sys.version_info >= (3, 10) else '')" 2^>nul') do set "PYTHON_EXE=%%P"
    )
)

if not defined PYTHON_EXE goto :no_python
if not exist "%ROOT%ascii_gui.py" goto :missing_gui
if not exist "%ROOT%studio_common.py" goto :missing_studio_common

echo ASCII Reel Studio - dependency preflight
echo.

"%PYTHON_EXE%" -c "import sys; print('Python %%d.%%d.%%d' %% sys.version_info[:3]); raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"
if errorlevel 1 goto :old_python

"%PYTHON_EXE%" -c "import numpy" >nul 2>&1
if errorlevel 1 goto :missing_numpy
"%PYTHON_EXE%" -c "from PIL import Image" >nul 2>&1
if errorlevel 1 goto :missing_pillow
"%PYTHON_EXE%" -c "import cv2" >nul 2>&1
if errorlevel 1 goto :missing_opencv
"%PYTHON_EXE%" -c "import PySide6" >nul 2>&1
if errorlevel 1 goto :missing_pyside6
"%PYTHON_EXE%" -c "import sys; sys.path.insert(0, sys.argv[1]); import studio_common" "%ROOT%." >nul 2>&1
if errorlevel 1 goto :missing_studio_common

where ffmpeg >nul 2>&1
if errorlevel 1 goto :missing_ffmpeg
ffmpeg -version >nul 2>&1
if errorlevel 1 goto :broken_ffmpeg
ffmpeg -hide_banner -encoders 2>nul | findstr /I /C:"libx264" >nul
if errorlevel 1 goto :missing_libx264

where ffprobe >nul 2>&1
if errorlevel 1 goto :missing_ffprobe
ffprobe -version >nul 2>&1
if errorlevel 1 goto :broken_ffprobe

rem Use only the pythonw sibling of the checked interpreter so the GUI runs
rem in the same environment. If it is absent, use the checked console Python.
for %%I in ("%PYTHON_EXE%") do set "PYTHONW_EXE=%%~dpnIw.exe"

echo Preflight OK: Python 3.10+, NumPy, Pillow, OpenCV, PySide6, studio_common.py, FFmpeg/libx264, and FFprobe.
echo.

if exist "%PYTHONW_EXE%" (
    start "ASCII Reel Studio" /wait "%PYTHONW_EXE%" "%ROOT%ascii_gui.py"
    if errorlevel 1 goto :gui_failed
) else (
    echo Sibling pythonw was not found; using the checked Python with a console window.
    "%PYTHON_EXE%" "%ROOT%ascii_gui.py"
    if errorlevel 1 goto :gui_failed
)

endlocal
exit /b 0

:no_python
echo [ERROR] No working Python 3.10+ interpreter was found.
echo Install Python 3.10 or newer from https://www.python.org/downloads/
echo and make sure python or the py launcher is on PATH.
goto :fail

:old_python
echo [ERROR] Python 3.10 or newer is required.
echo Update Python or activate a Python 3.10+ virtual environment, then retry.
goto :fail

:missing_numpy
echo [ERROR] NumPy could not be imported with "%PYTHON_EXE%".
goto :missing_python_package

:missing_pillow
echo [ERROR] Pillow could not be imported with "%PYTHON_EXE%".
goto :missing_python_package

:missing_opencv
echo [ERROR] OpenCV ^(cv2^) could not be imported with "%PYTHON_EXE%".
goto :missing_python_package

:missing_pyside6
echo [ERROR] PySide6 could not be imported with "%PYTHON_EXE%".
goto :missing_python_package

:missing_python_package
echo Activate the Python 3.10+ environment you want to use, then run:
echo   "%PYTHON_EXE%" -m pip install -r "%ROOT%requirements.txt"
goto :fail

:missing_ffmpeg
echo [ERROR] ffmpeg was not found on PATH.
echo Install an FFmpeg build with libx264, reopen the terminal, and retry.
goto :fail

:broken_ffmpeg
echo [ERROR] ffmpeg was found but could not run.
echo Reinstall a working FFmpeg build and make sure its folder is on PATH.
goto :fail

:missing_libx264
echo [ERROR] This FFmpeg build does not provide the libx264 encoder.
echo Install a standard FFmpeg build with H.264/libx264 support, then retry.
goto :fail

:missing_ffprobe
echo [ERROR] ffprobe was not found on PATH.
echo Install FFmpeg ^(including ffprobe^), reopen the terminal, and retry.
goto :fail

:broken_ffprobe
echo [ERROR] ffprobe was found but could not run.
echo Reinstall a working FFmpeg build and make sure its folder is on PATH.
goto :fail

:python_unusable
echo [ERROR] Could not determine the selected Python executable.
echo Reactivate your virtual environment or repair the Python installation.
goto :fail

:missing_gui
echo [ERROR] The studio GUI file is missing or incomplete:
echo   "%ROOT%ascii_gui.py"
echo Restore the repository files and retry.
goto :fail

:missing_studio_common
echo [ERROR] Could not import the shared studio module:
echo   "%ROOT%studio_common.py"
echo Restore the repository file or repair its imports, then retry.
goto :fail

:gui_failed
echo [ERROR] The Studio GUI could not start or exited with an error.
echo Check the messages above and see STUDIO.md for troubleshooting.
goto :fail

:fail
echo.
pause
endlocal
exit /b 1
