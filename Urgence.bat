@echo off
cd /d "%~dp0" || exit /b 1
if exist simulation type nul > simulation\STOP
if exist local type nul > local\STOP
