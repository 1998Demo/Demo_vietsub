@echo off
chcp 65001 >nul
REM Demo98 VietSub - Auto-Setup & Safe GUI Launcher
cd /d "%~dp0"
if not exist "logs" mkdir "logs"

set "PY_EXE="
set "PYW_EXE="
if exist "%~dp0.venv\Scripts\python.exe" set "PY_EXE=%~dp0.venv\Scripts\python.exe"
if exist "%~dp0.venv\Scripts\pythonw.exe" set "PYW_EXE=%~dp0.venv\Scripts\pythonw.exe"
if "%PY_EXE%"=="" if exist "%~dp0venv\Scripts\python.exe" set "PY_EXE=%~dp0venv\Scripts\python.exe"
if "%PYW_EXE%"=="" if exist "%~dp0venv\Scripts\pythonw.exe" set "PYW_EXE=%~dp0venv\Scripts\pythonw.exe"

if "%PY_EXE%"=="" (
    echo [Demo98 VietSub] Lan chay dau tien: dang tu dong tao .venv va cai thu vien...
    where uv >nul 2>&1
    if %errorlevel%==0 (
        uv venv --python 3.11 .venv
        uv pip install --python "%~dp0.venv\Scripts\python.exe" -r requirements.txt
    ) else (
        py -3.11 -m venv .venv 2>nul
        if not exist "%~dp0.venv\Scripts\python.exe" python -m venv .venv
        if exist "%~dp0.venv\Scripts\python.exe" (
            "%~dp0.venv\Scripts\python.exe" -m pip install --upgrade pip
            "%~dp0.venv\Scripts\python.exe" -m pip install -r requirements.txt
        )
    )
    if exist "%~dp0.venv\Scripts\python.exe" set "PY_EXE=%~dp0.venv\Scripts\python.exe"
    if exist "%~dp0.venv\Scripts\pythonw.exe" set "PYW_EXE=%~dp0.venv\Scripts\pythonw.exe"
)

if "%PY_EXE%"=="" (
    echo [ERROR] Khong tim thay Python 3.11 de tao moi truong .venv.
    echo Vui long cai Python 3.11 tu https://www.python.org/downloads/ roi chay lai.
    pause
    exit /b 1
)

REM Kiem tra nhanh PySide6 da san sang chua; neu thieu thi tu dong cai bo sung
"%PY_EXE%" -c "import PySide6, httpx" >nul 2>&1
if errorlevel 1 (
    echo [Demo98 VietSub] Dang cai dat thu vien con thieu: PySide6, httpx...
    "%PY_EXE%" -m pip install -r requirements.txt
    "%PY_EXE%" -c "import PySide6, httpx" >nul 2>&1
    if errorlevel 1 (
        echo [ERROR] Cai dat thu vien that bai. Xem loi phia tren de khac phuc.
        pause
        exit /b 1
    )
)

REM Kiem tra nhanh cu phap app.py truoc khi chay nen bang pythonw (tranh tat im lang)
"%PY_EXE%" -c "import app" 2>"logs\launcher_error.log"
if errorlevel 1 (
    echo [ERROR] Khong the khoi dong Demo98 VietSub! Chi tiet loi:
    type "logs\launcher_error.log"
    pause
    exit /b 1
)

if exist "%~dp0models\piper\ngochuyen1-ngoc_huyen.onnx" goto _skip_voice_dl
if exist "%~dp0models\piper\piper-voices-vi\ngochuyen1-ngoc_huyen.onnx" goto _skip_voice_dl
echo [Demo98 VietSub] Dang tai bo giong doc Viet Local V1 - Ngoc Huyen V1...
"%PY_EXE%" -c "from providers.tts.piper_provider import PiperTTSProvider; from core.models import ProviderSpec; PiperTTSProvider(ProviderSpec(id='local_v1', name='Local V1', kind='tts', adapter='')).ensure_default_voices()" 2>nul
:_skip_voice_dl

if not "%PYW_EXE%"=="" (
    start "" "%PYW_EXE%" "%~dp0app.py" %*
    exit /b 0
)

start "" /b "%PY_EXE%" "%~dp0app.py" %*
exit /b 0
