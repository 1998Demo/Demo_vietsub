@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo Khong tim thay .venv\Scripts\pythonw.exe
    pause
    exit /b 1
)
start "" "%~dp0.venv\Scripts\pythonw.exe" -m connectors.gemini_web.test_app
