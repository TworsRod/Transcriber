@echo off
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$d=[Environment]::GetFolderPath('Desktop'); $s=(New-Object -ComObject WScript.Shell).CreateShortcut($d+'\Live Transcriber.lnk'); $s.TargetPath='%~dp0start_windows.bat'; $s.WorkingDirectory='%~dp0'; $s.Description='Live Transcriber'; $s.Save()"
if errorlevel 1 (
  echo Could not create the desktop shortcut. You can still open the app with start_windows.bat.
) else (
  echo Desktop shortcut "Live Transcriber" created.
)
