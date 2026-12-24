@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Service Discord et CRM
python -X utf8 service.py
echo.
pause
