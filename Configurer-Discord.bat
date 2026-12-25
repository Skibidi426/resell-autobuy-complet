@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
"%PY%" -X utf8 latence.py --saisie
set "CODE=%errorlevel%"
if "%CODE%"=="0" goto fin
echo.
"%PY%" -c "import tomllib" >nul 2>nul || echo Python 3.11 ou plus est introuvable. Installe-le depuis python.org, puis relance ce fichier.
"%PY%" -c "import discord, playwright, keyring" >nul 2>nul || echo Un module manque. Commande : "%PY%" -m pip install -r requirements.txt
echo Programme interrompu, code %CODE%. La cause est au-dessus.
:fin
pause
exit /b %CODE%
