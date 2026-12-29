@echo off
setlocal
cd /d "%~dp0"
set "python=py -3"
where py.exe >nul 2>&1 || set "python=python"
if exist ".venv\Scripts\python.exe" (
  set "buildpy=.venv\Scripts\python.exe"
) else (
  %python% -m venv .build_dm || goto fail
  set "buildpy=.build_dm\Scripts\python.exe"
  "%buildpy%" -m pip install "pyinstaller>=6,<7" || goto fail
)
"%buildpy%" -m PyInstaller --noconfirm --clean --onedir --windowed --name TunVN --icon "assets\icons\TunVN.ico" --add-data "assets\icons;assets\icons" --add-data "assets\branding;assets\branding" --add-data "assets\fonts;assets\fonts" --add-data "assets\icons_png;assets\icons_png" --add-data "assets\PNG;assets\PNG" --add-data "version.json;." --add-data "changelog.txt;." app.py || goto fail
copy /Y version.json dist\TunVN\ >nul || goto fail
copy /Y changelog.txt dist\TunVN\ >nul || goto fail
if exist Cai_TTS.cmd copy /Y Cai_TTS.cmd dist\TunVN\ >nul
if exist README.md copy /Y README.md dist\TunVN\ >nul
echo OK: dist\TunVN\TunVN.exe
pause
exit /b 0
:fail
echo Build failed. Check the output above.
pause
exit /b 1
