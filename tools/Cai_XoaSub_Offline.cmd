@echo off
chcp 65001 >nul
setlocal
set "ROOT=%~dp0.."
echo ========================================================
echo   TUNVN SMART SUB REMOVER - CAI DAT GOI OFFLINE
echo ========================================================
if exist "%ROOT%\TunVN_SubRemover_Offline.zip" (
    echo [1/2] Dang giai nen TunVN_SubRemover_Offline.zip vao %ROOT% ...
    powershell -NoProfile -Command "Expand-Archive -Path '%ROOT%\TunVN_SubRemover_Offline.zip' -DestinationPath '%ROOT%' -Force"
) else (
    echo [!] Khong thay TunVN_SubRemover_Offline.zip cung thu muc, kiem tra tai nguyen co san...
)
echo [2/2] Kiem tra model va thiet bi...
call "%~dp0KiemTra_XoaSub.cmd"
pause
