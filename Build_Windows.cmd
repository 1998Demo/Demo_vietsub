@echo off
setlocal
cd /d "%~dp0"
set "python=py -3"
where py.exe >nul 2>&1 || set "python=python"
%python% -m venv .build_dm || goto fail
set "buildpy=.build_dm\Scripts\python.exe"
"%buildpy%" -m pip install "pyinstaller>=6,<7" || goto fail
"%buildpy%" -m PyInstaller --onedir --windowed --name DMStudio app.py || goto fail
copy /Y channels.py dist\DMStudio\ >nul || goto fail
copy /Y Cai_TTS.cmd dist\DMStudio\ >nul || goto fail
copy /Y README.md dist\DMStudio\ >nul || goto fail
echo OK: dist\DMStudio\DMStudio.exe
pause
exit /b 0
:fail
echo Build failed. Check the output above.
pause
exit /b 1
