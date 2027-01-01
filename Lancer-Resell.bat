@echo off
cd /d "%~dp0" || exit /b 1
if not exist resell_v1.py cd /d "%~dp0..\Resell-V1.0" || exit /b 1
python -X utf8 veille_watchdog.py --launch %*
python -X utf8 resell_v1.py start %*
if errorlevel 1 pause
