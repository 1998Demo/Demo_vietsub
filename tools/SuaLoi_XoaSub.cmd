@echo off
chcp 65001 >nul
setlocal
set "ROOT=%~dp0.."
echo ========================================================
echo   TUNVN SMART SUB REMOVER - SUA LOI & KHOI PHUC MANIFEST
echo ========================================================
if exist "%ROOT%\cache\subtitle_detection" rd /s /q "%ROOT%\cache\subtitle_detection"
if exist "%ROOT%\cache\subtitle_masks" rd /s /q "%ROOT%\cache\subtitle_masks"
mkdir "%ROOT%\cache\subtitle_detection" 2>nul
mkdir "%ROOT%\cache\subtitle_masks" 2>nul
set "PY=%ROOT%\runtime\subremover\Scripts\python.exe"
if not exist "%PY%" set "PY=%ROOT%\.venv\Scripts\python.exe"
"%PY%" -c "import sys; sys.path.insert(0, r'%ROOT%'); from modules.subtitle_remover import SubRemoverModelManager; p=SubRemoverModelManager(r'%ROOT%').write_manifest(); print('Manifest OK:', p)"
call "%~dp0KiemTra_XoaSub.cmd"
pause
