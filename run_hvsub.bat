@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"

set "LOG_DIR=%~dp0logs"
set "LOG_FILE=%LOG_DIR%\startup_error.log"
if not exist "%LOG_DIR%" mkdir "%LOG_DIR%"

echo ========================================================
echo   Dang khoi dong HVSub Studio...
echo ========================================================

:: 1. Uu tien tim Python trong moi truong ao (.venv hoac venv), tranh Microsoft Store stub
set "PY_EXE="
set "PYW_EXE="

if exist "%~dp0.venv\Scripts\python.exe" (
    set "PY_EXE=%~dp0.venv\Scripts\python.exe"
    if exist "%~dp0.venv\Scripts\pythonw.exe" set "PYW_EXE=%~dp0.venv\Scripts\pythonw.exe"
) else if exist "%~dp0venv\Scripts\python.exe" (
    set "PY_EXE=%~dp0venv\Scripts\python.exe"
    if exist "%~dp0venv\Scripts\pythonw.exe" set "PYW_EXE=%~dp0venv\Scripts\pythonw.exe"
) else (
    for /f "delims=" %%I in ('where python 2^>nul') do (
        echo %%I | findstr /i "WindowsApps" >nul
        if errorlevel 1 (
            if not defined PY_EXE set "PY_EXE=%%I"
        )
    )
)

if not defined PY_EXE (
    echo [LOI] Khong tim thay Python hop le ^(.venv\Scripts\python.exe hoac Python 3.11^).
    echo [LOI] Luu y: Da bo qua ban chuyen huong Microsoft Store ^(WindowsApps^).
    echo [%date% %time%] Khong tim thay Python hop le >> "%LOG_FILE%"
    echo.
    pause
    goto :eof
)

:: 2. Kiem tra nhanh thu vien cot loi & tu dong cai neu thieu (chi cai khi thieu)
"%PY_EXE%" -c "import PySide6, httpx, fastapi, uvicorn, playwright" 1>nul 2>>"%LOG_FILE%"
if errorlevel 1 (
    echo [THONG BAO] Phat hien thieu thu vien, dang kiem tra va cai dat...
    if exist "%~dp0requirements.txt" (
        "%PY_EXE%" -m pip install -r "%~dp0requirements.txt" --quiet 2>>"%LOG_FILE%"
    ) else (
        "%PY_EXE%" -m pip install PySide6 httpx fastapi uvicorn playwright --quiet 2>>"%LOG_FILE%"
    )
    "%PY_EXE%" -c "import PySide6, httpx, fastapi, uvicorn, playwright" 1>nul 2>>"%LOG_FILE%"
    if errorlevel 1 (
        echo.
        echo [LOI] Khong the nap thu vien bat buoc ^(PySide6 / httpx / fastapi / uvicorn / playwright^).
        echo Chi tiet loi da duoc ghi tai: "%LOG_FILE%"
        echo --------------------------------------------------------
        type "%LOG_FILE%"
        echo --------------------------------------------------------
        pause
        goto :eof
    )
)

:: 3. Kiem tra loi cu phap & import cua ung dung truoc khi mo cua so an console
"%PY_EXE%" -c "import app, ui.main_window" 1>nul 2>"%LOG_DIR%\last_check.log"
if errorlevel 1 (
    echo.
    echo [LOI] Phat hien loi cu phap hoac loi import trong ma nguon HVSub!
    type "%LOG_DIR%\last_check.log" >> "%LOG_FILE%"
    echo --------------------------------------------------------
    type "%LOG_DIR%\last_check.log"
    echo --------------------------------------------------------
    echo Chi tiet da duoc luu tai: "%LOG_FILE%"
    echo.
    pause
    goto :eof
)
if exist "%LOG_DIR%\last_check.log" del /q "%LOG_DIR%\last_check.log" >nul 2>&1

:: 4. Khoi chay giao dien chinh HVSub (ho tro --debug de giu cua so CMD xem log)
if /i "%~1"=="--debug" (
    "%PY_EXE%" "%~dp0app.py"
    if errorlevel 1 (
        echo.
        echo [LOI] HVSub da dung bat thuong ^(ma loi %ERRORLEVEL%^). Xem: "%LOG_FILE%"
        pause
    )
    goto :eof
)

if defined PYW_EXE (
    start "" "%PYW_EXE%" "%~dp0app.py"
) else (
    start "" "%PY_EXE%" "%~dp0app.py"
)
endlocal
