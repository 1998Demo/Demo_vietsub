@echo off
REM Demo98 VietSub — Khởi động chế độ ẩn cửa sổ dòng lệnh (pythonw.exe)
chcp 65001 >nul
cd /d "%~dp0"

if not exist "logs" mkdir "logs"

set "PYW_EXE="
if exist "%~dp0.venv\Scripts\pythonw.exe" (
    set "PYW_EXE=%~dp0.venv\Scripts\pythonw.exe"
) else if exist "%~dp0venv\Scripts\pythonw.exe" (
    set "PYW_EXE=%~dp0venv\Scripts\pythonw.exe"
) else (
    for /f "delims=" %%I in ('where pythonw 2^>nul') do (
        echo %%I | findstr /i "WindowsApps" >nul
        if errorlevel 1 (
            set "PYW_EXE=%%I"
            goto :launch_gui
        )
    )
)

:launch_gui
if not "%PYW_EXE%"=="" (
    start "" "%PYW_EXE%" "%~dp0app.py" %*
    exit /b 0
)

REM Dự phòng nếu máy không có pythonw.exe
set "PY_EXE="
if exist "%~dp0.venv\Scripts\python.exe" set "PY_EXE=%~dp0.venv\Scripts\python.exe"
if "%PY_EXE%"=="" (
    echo [LOI] Khong tim thay Python 3.11 hoac moi truong ao .venv!
    pause
    exit /b 1
)
start "" /b "%PY_EXE%" "%~dp0app.py" %*
exit /b 0
