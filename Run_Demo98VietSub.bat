@echo off
chcp 65001 >nul
REM Demo98 VietSub - Auto-Setup & GUI Launcher
cd /d "%~dp0"
if not exist "logs" mkdir "logs"

set "PYW_EXE="
if exist "%~dp0.venv\Scripts\pythonw.exe" set "PYW_EXE=%~dp0.venv\Scripts\pythonw.exe"
if "%PYW_EXE%"=="" if exist "%~dp0venv\Scripts\pythonw.exe" set "PYW_EXE=%~dp0venv\Scripts\pythonw.exe"

if "%PYW_EXE%"=="" (
    echo [Demo98 VietSub] Lan chay dau tien: dang tu dong tao .venv va cai thu vien...
    where uv >nul 2>&1
    if %errorlevel%==0 (
        uv venv --python 3.11 .venv
        uv pip install --python "%~dp0.venv\Scripts\python.exe" -r requirements.txt
    ) else (
        py -3.11 -m venv .venv 2>nul || python -m venv .venv
        "%~dp0.venv\Scripts\python.exe" -m pip install --upgrade pip
        "%~dp0.venv\Scripts\python.exe" -m pip install -r requirements.txt
    )
    if exist "%~dp0.venv\Scripts\pythonw.exe" set "PYW_EXE=%~dp0.venv\Scripts\pythonw.exe"
)

if not exist "%~dp0models\piper\ngochuyen1-ngoc_huyen.onnx" (
    if exist "%~dp0.venv\Scripts\python.exe" (
        echo [Demo98 VietSub] Dang tai bo giong doc Viet Local V1 (Ngoc Huyen V1)...
        "%~dp0.venv\Scripts\python.exe" -c "from providers.tts.piper_provider import PiperTTSProvider; from core.models import ProviderSpec; PiperTTSProvider(ProviderSpec(id='local_v1', name='Local V1', kind='tts', adapter='')).ensure_default_voices()"
    )
)

if not "%PYW_EXE%"=="" (
    start "" "%PYW_EXE%" "%~dp0app.py" %*
    exit /b 0
)

set "PY_EXE="
if exist "%~dp0.venv\Scripts\python.exe" set "PY_EXE=%~dp0.venv\Scripts\python.exe"
if "%PY_EXE%"=="" (
    echo [ERROR] Khong the tao moi truong Python .venv. Vui long cai Python 3.11.
    pause
    exit /b 1
)
start "" /b "%PY_EXE%" "%~dp0app.py" %*
exit /b 0
