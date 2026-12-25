@echo off
cd /d "%~dp0"
if exist "..\..\bin\ffmpeg.exe" set "PATH=%~dp0..\..\bin;%PATH%"
if exist "..\..\ffmpeg.exe" set "PATH=%~dp0..\..;%PATH%"
where ffmpeg >nul 2>&1 || echo FFmpeg missing. See README.md
if exist "..\..\.venv\Scripts\python.exe" (
  "..\..\.venv\Scripts\python.exe" app.py
) else (
  where py >nul 2>&1
  if errorlevel 1 (
    python app.py
  ) else (
    py -3 app.py
  )
)
if errorlevel 1 pause
