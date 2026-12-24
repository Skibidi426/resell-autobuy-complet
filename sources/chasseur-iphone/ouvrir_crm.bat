@echo off
cd /d "%~dp0"
title CRM
python -X utf8 crm_seul.py
if errorlevel 1 pause
