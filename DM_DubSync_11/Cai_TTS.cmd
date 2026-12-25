@echo off
setlocal
cd /d "%~dp0"
if exist "%~dp0..\bin\ffmpeg.exe" set "PATH=%~dp0..\bin;%PATH%"
set PYTHONUTF8=1
if exist "%~dp0..\.venv\Scripts\python.exe" (
  set "python="%~dp0..\.venv\Scripts\python.exe""
) else (
  set "python=py -3"
  where py.exe >nul 2>&1 || set "python=python"
)
echo DM TOOL - TTS CPU
echo 1. Piper  2. Kokoro Vietnamese (can Git)  3. VieNeu Turbo
choice /c 123 /n /m "Chon kenh: "
if errorlevel 3 (set "k=vieneu") else if errorlevel 2 (set "k=kokoro") else (set "k=piper")
%python% channels.py install %k% || goto fail
%python% channels.py test %k% || goto fail
start "" "Thu_%k%.wav"
pause
exit /b 0
:fail
echo Cai hoac thu giong that bai. Xem thong bao phia tren.
pause
exit /b 1
