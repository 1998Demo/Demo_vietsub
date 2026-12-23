@echo off
REM Demo98 VietSub - Silent GUI Launcher (pythonw.exe)
cd /d "%~dp0"
if not exist "logs" mkdir "logs"

set "PYW_EXE="
if exist "%~dp0.venv\Scripts\pythonw.exe" set "PYW_EXE=%~dp0.venv\Scripts\pythonw.exe"
if "%PYW_EXE%"=="" if exist "%~dp0venv\Scripts\pythonw.exe" set "PYW_EXE=%~dp0venv\Scripts\pythonw.exe"

if not "%PYW_EXE%"=="" (
    start "" "%PYW_EXE%" "%~dp0app.py" %*
    exit /b 0
)

set "PY_EXE="
if exist "%~dp0.venv\Scripts\python.exe" set "PY_EXE=%~dp0.venv\Scripts\python.exe"
if "%PY_EXE%"=="" (
    echo [ERROR] Python .venv not found in project folder.
    pause
    exit /b 1
)
start "" /b "%PY_EXE%" "%~dp0app.py" %*
exit /b 0
