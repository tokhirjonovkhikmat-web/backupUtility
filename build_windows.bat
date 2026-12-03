@echo off
setlocal
cd /d "%~dp0"
echo.
echo ==========================================
echo       BACKUP UTILITY v3.0.0 BUILDER
echo ==========================================
echo.
where py >nul 2>nul
if errorlevel 1 (
  echo Python Launcher (py) topilmadi. Python 3.10+ ni o'rnating.
  pause
  exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
  echo Virtual muhit yaratilmoqda...
  py -3 -m venv .venv
  if errorlevel 1 goto error
)
echo Paketlar o'rnatilmoqda...
".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto error
".venv\Scripts\python.exe" -m pip install -r requirements-build.txt
if errorlevel 1 goto error
echo EXE yig'ilmoqda...
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --onedir --name BackupUtility --add-data "static;static" --collect-all apscheduler --collect-all flask --collect-all waitress app.py
if errorlevel 1 goto error
echo.
echo Tayyor: dist\BackupUtility\BackupUtility.exe
echo EXE bilan birga dist\BackupUtility papkasini to'liq ko'chiring.
echo storage, settings.json va logs shu papka yonida saqlanadi.
pause
exit /b 0
:error
echo.
echo Build xatoligi. Yuqoridagi xabarni tekshiring.
pause
exit /b 1
