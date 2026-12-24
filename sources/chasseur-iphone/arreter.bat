@echo off
rem Arrete le Chasseur d'iPhone (et seulement lui : on verifie que c'est bien Python).
cd /d "%~dp0"
if not exist bot.pid (
  echo Le bot ne tourne pas.
  "%SystemRoot%\System32\timeout.exe" /t 3 >nul
  exit /b
)
set /p PID=<bot.pid
taskkill /F /FI "PID eq %PID%" /FI "IMAGENAME eq pythonw.exe" >nul 2>&1
taskkill /F /FI "PID eq %PID%" /FI "IMAGENAME eq python.exe" >nul 2>&1
del bot.pid
echo Bot arrete.
"%SystemRoot%\System32\timeout.exe" /t 3 >nul
