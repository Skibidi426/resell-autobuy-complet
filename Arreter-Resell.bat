@echo off
REM La veille LBC survit a cet arret du CRM.
REM Pour sa maintenance, creer veille.stop dans son dossier de donnees
REM (simulation, local, ou le dossier local du projet Resell-Autobuy en mode reel V1).
REM Attendre que le statut de la veille soit inactif avant la mise a jour.
REM Supprimer veille.stop, puis relancer le CRM ou le bot du mode utilise.
cd /d "%~dp0" || exit /b 1
if not exist resell_v1.py cd /d "%~dp0..\Resell-V1.0" || exit /b 1
python -X utf8 resell_v1.py stop
if errorlevel 1 pause
