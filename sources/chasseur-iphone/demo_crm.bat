@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Demonstration du CRM
python -X utf8 crm_demo.py
if errorlevel 1 pause
