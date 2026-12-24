@echo off
cd /d "%USERPROFILE%\Documents\Resell-Autobuy" || exit /b 1
python -X utf8 latence.py --saisie
pause
