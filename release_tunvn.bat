@echo off
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONUNBUFFERED=1
"D:\Demo98_Vietsub\.venv\Scripts\python.exe" "D:\Demo98_Vietsub\release_tunvn.py" %*
exit /b %ERRORLEVEL%
