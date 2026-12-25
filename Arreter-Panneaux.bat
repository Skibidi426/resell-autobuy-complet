@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "CODE=0"
rem Les deux dossiers : le mode a pu changer depuis le lancement du service.
if exist simulation type nul > simulation\STOP_PANNEAUX || set "CODE=1"
if exist local type nul > local\STOP_PANNEAUX || set "CODE=1"
if "%CODE%"=="0" exit /b 0
echo Windows refuse le fichier STOP_PANNEAUX. Les panneaux tournent sans doute encore : fais Ctrl+C dans leur console.
pause
exit /b 1
