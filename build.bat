@echo off
REM Builds key2pad.exe (run this on Windows, in the same folder as key2pad_app.py)
cd /d "%~dp0"

echo [1/3] Installing build tools...
py -m pip install --upgrade pip
py -m pip install keyboard vgamepad pyinstaller
if errorlevel 1 goto fail

echo [2/3] Building key2pad.exe ...
py -m PyInstaller --onefile --noconsole --uac-admin --name key2pad --collect-all vgamepad key2pad_app.py
if errorlevel 1 goto fail

echo [3/3] Done.
echo Your app is here: %~dp0dist\key2pad.exe
echo (On a new PC, install the ViGEmBus driver once before running it.)
pause
exit /b 0

:fail
echo.
echo Build failed. Check that Python is installed and "Add Python to PATH" was ticked.
pause
exit /b 1
