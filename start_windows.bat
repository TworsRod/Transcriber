@echo off
rem Always run from the folder this file lives in
cd /d "%~dp0"
if not exist "app.py" (
  echo.
  echo ERROR: app.py was not found next to this file.
  echo This file is in: %~dp0
  echo Keep ALL the files together in one folder - do not move start_windows.bat on its own.
  echo Easiest fix: download the whole project as a ZIP, right-click it, choose "Extract All",
  echo then open the extracted folder and double-click start_windows.bat there.
  echo.
  pause
  exit /b 1
)
if not exist ".venv\Scripts\activate.bat" (
  echo.
  echo Setup has not been run yet. Double-click install_windows.bat first, then try again.
  echo.
  pause
  exit /b 1
)
call .venv\Scripts\activate.bat
python app.py
if errorlevel 1 pause
