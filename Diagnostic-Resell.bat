@echo off
cd /d "%~dp0" || exit /b 1
if not exist resell_v1.py cd /d "%~dp0..\Resell-V1.0" || exit /b 1
python -X utf8 resell_v1.py diagnostic
set "CODE=%ERRORLEVEL%"
python -X utf8 resell_v1.py verifier-config
if "%~1"=="" pause
exit /b %CODE%
