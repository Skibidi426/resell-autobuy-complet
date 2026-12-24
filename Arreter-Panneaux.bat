@echo off
cd /d "%~dp0" || exit /b 1
rem Les deux dossiers : le mode a pu changer depuis le lancement du service.
if exist simulation type nul > simulation\STOP_PANNEAUX
if exist local type nul > local\STOP_PANNEAUX
