@echo off
cd /d "%~dp0"
py -m pip install -r requirements.txt
if errorlevel 1 (
  echo.
  echo Instalacja nie powiodla sie. Sprawdz, czy Python jest zainstalowany.
  pause
  exit /b 1
)
echo.
echo Gotowe. Uruchom run.bat
pause
