@echo off
cd /d "%~dp0" || exit /b 1
python -X utf8 latence.py --saisie
pause
