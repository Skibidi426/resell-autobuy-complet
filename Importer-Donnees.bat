@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
set "ZIP=%~1"
if not defined ZIP set /p "ZIP=Glisse ici le fichier resell-donnees .zip puis Entree : "
if not defined ZIP exit /b 1
set "ZIP=%ZIP:"=%"
"%PY%" -X utf8 migration_pc.py importer "%ZIP%"
set "CODE=%errorlevel%"
if not "%CODE%"=="3" goto fin
set "REP="
set /p "REP=Remplacer ces donnees ? Les anciennes seront gardees. (O/N) : "
if /i not "%REP%"=="O" goto fin
"%PY%" -X utf8 migration_pc.py importer "%ZIP%" --remplacer
set "CODE=%errorlevel%"
:fin
if not "%CODE%"=="0" echo Import non fait, code %CODE%. La cause est au-dessus.
pause
exit /b %CODE%
