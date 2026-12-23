@echo off
chcp 65001 >nul
title Demo98 VietSub — Dịch phim • Lồng tiếng • AI Review
cd /d "%~dp0"

if not exist "logs" mkdir "logs"

set "PY_EXE="
if exist "%~dp0.venv\Scripts\python.exe" (
    set "PY_EXE=%~dp0.venv\Scripts\python.exe"
) else if exist "%~dp0venv\Scripts\python.exe" (
    set "PY_EXE=%~dp0venv\Scripts\python.exe"
) else (
    for /f "delims=" %%I in ('where python 2^>nul') do (
        echo %%I | findstr /i "WindowsApps" >nul
        if errorlevel 1 (
            set "PY_EXE=%%I"
            goto :found_py
        )
    )
)

:found_py
if "%PY_EXE%"=="" (
    echo [LOI] Khong tim thay Python 3.11 hoac moi truong ao .venv!
    echo Vui long kiem tra lai cai dat Python trong thu muc du an.
    pause
    exit /b 1
)

echo Dang khoi dong Demo98 VietSub...
"%PY_EXE%" "%~dp0app.py" %*
set "APP_ERR=%ERRORLEVEL%"

if not "%APP_ERR%"=="0" (
    echo.
    echo ==============================================================
    echo [LOI] Demo98 VietSub dung dot ngot voi ma loi %APP_ERR%.
    echo Xem chi tiet nhat ky tai: logs\startup_error.log
    echo ==============================================================
    pause
)
exit /b %APP_ERR%
