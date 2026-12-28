@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
set "python=py -3"
where py.exe >nul 2>&1 || set "python=python"
echo DM TOOL - TTS CPU
echo 1. Piper  2. Kokoro Vietnamese (can Git)  3. VieNeu  4. VieNeu v3 Turbo - Giong phim
choice /c 1234 /n /m "Chon kenh: "
if errorlevel 4 (set "k=v3turbo") else if errorlevel 3 (set "k=vieneu") else if errorlevel 2 (set "k=kokoro") else (set "k=piper")
%python% channels.py install %k% || goto fail
%python% channels.py test %k% || goto fail
start "" "Thu_%k%.wav"
pause
exit /b 0
:fail
echo Cai hoac thu giong that bai. Xem thong bao phia tren.
pause
exit /b 1
