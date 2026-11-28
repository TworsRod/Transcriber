@echo off
cd /d "%~dp0"
echo === Live Transcriber setup (Windows) ===
if not exist "requirements.txt" (
  echo ERROR: requirements.txt not found in %~dp0
  echo Keep ALL the files together. Download the whole project as a ZIP and use "Extract All".
  pause
  exit /b 1
)

rem Find a Python this app works with: 64-bit 3.10, 3.11 or 3.12 (3.13+ is too new for some parts).
set "PY="
for %%V in (3.12 3.11 3.10) do (
  if not defined PY (
    py -%%V-64 -c "import sys" >nul 2>nul && set "PY=py -%%V-64"
  )
)
if not defined PY (
  python -c "import sys,struct; sys.exit(0 if (3,10)<=sys.version_info[:2]<=(3,12) and struct.calcsize('P')==8 else 1)" >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo.
  echo ERROR: No suitable Python found. This app needs 64-bit Python 3.10, 3.11 or 3.12.
  echo Your installed Python is probably too new ^(3.13 or 3.14^) or is the 32-bit version.
  echo.
  echo Fix: install Python 3.12 ^(64-bit^) from
  echo   https://www.python.org/downloads/release/python-31210/
  echo Scroll to "Files" and pick "Windows installer ^(64-bit^)". In the installer, tick
  echo "Add python.exe to PATH". You can keep your newer Python installed as well.
  echo Then double-click install_windows.bat again.
  echo.
  pause
  exit /b 1
)
echo Using: %PY%
%PY% --version

if exist ".venv" rmdir /s /q ".venv"
%PY% -m venv .venv
if errorlevel 1 goto :fail
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
if errorlevel 1 goto :fail
pip install --only-binary=:all: -r requirements.txt
if errorlevel 1 goto :fail
call make_shortcut_windows.bat
echo.
echo Setup done. Open "Live Transcriber" from your Desktop (or double-click start_windows.bat).
pause
exit /b 0

:fail
echo.
echo ERROR: Setup failed ^(see the messages above^). Nothing is installed yet.
echo Take a screenshot of this window and send it to Claude.
pause
exit /b 1
