@echo off
chcp 65001 >nul
setlocal
set "ROOT=%~dp0.."
set "PY=%ROOT%\runtime\subremover\Scripts\python.exe"
if not exist "%PY%" set "PY=%ROOT%\.venv\Scripts\python.exe"
echo ========================================================
echo   TUNVN SMART SUB REMOVER - KIEM TRA HE THONG & MODEL
echo ========================================================
"%PY%" -c "import sys; sys.path.insert(0, r'%ROOT%'); from modules.subtitle_remover import DeviceManager, SubRemoverModelManager; dm=DeviceManager(r'%ROOT%'); mm=SubRemoverModelManager(r'%ROOT%'); print('THIET BI:', dm.summary_text()); [print(f\"  - {m['name']}: {m['status']} ({m['actual_mb']} MB)\") for m in mm.list_status()]"
