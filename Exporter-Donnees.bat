@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
set "DEST=%~1"
if not defined DEST set /p "DEST=Dossier ou mettre l'export, par exemple E:\resell : "
if not defined DEST exit /b 1
set "DEST=%DEST:"=%"
"%PY%" -X utf8 migration_pc.py exporter --destination "%DEST%\."
set "CODE=%errorlevel%"
if not "%CODE%"=="0" echo Export non fait, code %CODE%. La cause est au-dessus.
pause
exit /b %CODE%
