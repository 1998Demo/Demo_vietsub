@echo off
where py.exe >nul 2>&1
if errorlevel 1 (
 python -m pip install fonttools
) else (
 py -3 -m pip install fonttools
)
pause
