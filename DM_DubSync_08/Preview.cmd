@echo off
setlocal
cd /d "%~dp0"
if exist "%~dp0..\bin\ffmpeg.exe" set "PATH=%~dp0..\bin;%PATH%"
if exist "%~dp0..\.venv\Scripts\pythonw.exe" (
  start "" "%~dp0..\.venv\Scripts\pythonw.exe" "%~dp0preview.py"
  exit /b
)
where pyw.exe >nul 2>&1
if not errorlevel 1 (
  start "" pyw.exe -3 "%~dp0preview.py"
  exit /b
)
where pythonw.exe >nul 2>&1
if not errorlevel 1 (
  start "" pythonw.exe "%~dp0preview.py"
  exit /b
)
where py.exe >nul 2>&1
if errorlevel 1 (
  python preview.py
) else (
  py -3 preview.py
)
if errorlevel 1 pause
