@echo off
setlocal
cd /d "%~dp0"
echo.
echo ==========================================
echo        BACKUP UTILITY v3.0.0
echo ==========================================
echo.
where py >nul 2>nul
if errorlevel 1 (
  where python >nul 2>nul
  if errorlevel 1 (
    echo Python 3.10+ topilmadi. Python o'rnating.
    pause
    exit /b 1
  )
  set PYTHON=python
) else (
  set PYTHON=py -3
)
if not exist ".venv\Scripts\python.exe" (
  echo Virtual muhit yaratilmoqda...
  %PYTHON% -m venv .venv
  if errorlevel 1 goto error
)
echo Paketlar tekshirilmoqda...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto error
echo Ilova ishga tushmoqda: http://127.0.0.1:5000
echo To'xtatish uchun Ctrl+C bosing.
".venv\Scripts\python.exe" app.py
goto end
:error
echo Xatolik yuz berdi. Python va internet ulanishini tekshiring.
pause
:end
endlocal
