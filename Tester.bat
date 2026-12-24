@echo off
cd /d "%~dp0" || exit /b 1
python -B -X utf8 -m pytest
if errorlevel 1 goto echec
echo Tests OK
pause
exit /b 0
:echec
echo Echec des tests. Dependances : python -m pip install -r requirements.txt
pause
exit /b 1
