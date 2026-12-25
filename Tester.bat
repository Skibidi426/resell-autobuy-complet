@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
"%PY%" -B -X utf8 -m pytest %*
set "CODE=%errorlevel%"
if not "%CODE%"=="0" goto echec
echo Tests OK
pause
exit /b 0
:echec
echo.
"%PY%" -c "import tomllib" >nul 2>nul || echo Python 3.11 ou plus est introuvable. Installe-le depuis python.org, puis relance ce fichier.
"%PY%" -c "import pytest, discord, playwright, keyring" >nul 2>nul || echo Un module manque. Commande : "%PY%" -m pip install -r requirements.txt
echo Echec des tests, code %CODE%. La cause est au-dessus.
pause
exit /b %CODE%
