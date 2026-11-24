@echo off
where pythonw >nul 2>&1 && (start "" pythonw "%~dp0ascii_gui.py") || (python "%~dp0ascii_gui.py")
