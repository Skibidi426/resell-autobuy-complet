@echo off
setlocal
cd /d "%~dp0" || exit /b 1
call "%~dp0build_exe.bat"
if errorlevel 1 goto echec
python -B -X utf8 -c "from app_resell import installer; installer()"
if errorlevel 1 goto echec
exit /b 0
:echec
echo Echec de l'installation. Consultez le message ci-dessus.
pause
exit /b 1
