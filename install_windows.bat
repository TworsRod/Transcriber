@echo off
cd /d "%~dp0"
if not exist "requirements.txt" (
  echo ERROR: requirements.txt not found in %~dp0
  echo Keep ALL the files together. Download the whole project as a ZIP and use "Extract All".
  pause
  exit /b 1
)
echo === Live Transcriber setup (Windows) ===
where python >nul 2>nul
if errorlevel 1 (
  echo Python is not installed. Install it from https://www.python.org/downloads/
  echo IMPORTANT: tick "Add python.exe to PATH" in the installer, then run this again.
  pause
  exit /b 1
)
python -m venv .venv
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt
echo.
echo Setup done. Double-click "start_windows.bat" to open the app.
pause
