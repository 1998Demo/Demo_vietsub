@echo off
chcp 65001 >nul
setlocal
set "ROOT=%~dp0.."
set "PY=%ROOT%\runtime\subremover\Scripts\python.exe"
if not exist "%PY%" set "PY=%ROOT%\.venv\Scripts\python.exe"
echo ========================================================
echo   TUNVN SMART SUB REMOVER - TAI BO MODEL CHINH THUC
echo ========================================================
"%PY%" -c "import sys; sys.path.insert(0, r'%ROOT%'); from modules.subtitle_remover import SubRemoverModelManager; mm=SubRemoverModelManager(r'%ROOT%'); [print(mid, mm.download_model(mid)) for mid in ('ppocr_v6_tiny','sttn_det','sttn_auto','lama')]"
pause
