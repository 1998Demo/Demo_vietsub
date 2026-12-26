@echo off
setlocal
cd /d "%~dp0"
set "PATH=%~dp0bin;%PATH%"
set PYTHONUTF8=1
if exist "%~dp0.venv\Scripts\pythonw.exe" (
  start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0app.py"
  exit /b 0
)
if exist "%~dp0.venv\Scripts\python.exe" (
  "%~dp0.venv\Scripts\python.exe" "%~dp0app.py"
  exit /b %errorlevel%
)
where pyw.exe >nul 2>&1
if not errorlevel 1 (
  start "" pyw.exe -3 "%~dp0app.py"
  exit /b 0
)
py -3 "%~dp0app.py"
if errorlevel 1 pause