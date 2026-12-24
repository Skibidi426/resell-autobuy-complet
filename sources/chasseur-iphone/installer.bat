@echo off
rem Installe ce dont le bot a besoin (a faire une seule fois).
cd /d "%~dp0"
python -m pip install -r requirements.txt
if errorlevel 1 goto erreur
python -m pip check
if errorlevel 1 goto erreur
echo.
echo Installation terminee. Tu peux fermer cette fenetre.
pause
exit /b 0
:erreur
echo Echec de l'installation. Consulte les erreurs ci-dessus.
pause
exit /b 1
