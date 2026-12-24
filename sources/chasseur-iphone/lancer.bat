@echo off
cd /d "%~dp0"
echo Demarrage...
powershell.exe -NoProfile -Command "$ErrorActionPreference='Stop'; $script=(Resolve-Path 'bot.py').Path; function Test-BotActif { if (!(Test-Path 'bot.pid')) {return $false}; $numero=(Get-Content 'bot.pid' -Raw).Trim(); if ($numero -notmatch '^[0-9]+$') {return $false}; $actif=Get-CimInstance Win32_Process -Filter ('ProcessId='+$numero); return ($actif.Name -eq 'pythonw.exe' -and $actif.CommandLine.Contains($script)) }; if (Test-BotActif) {Write-Host 'Bot deja en cours.'; exit 0}; $proc=Start-Process -FilePath (Get-Command pythonw.exe).Source -WindowStyle Hidden -ArgumentList ([string][char]34+$script+[char]34) -WorkingDirectory (Get-Location).Path -PassThru; for ($i=0; $i -lt 60; $i++) { Start-Sleep -Milliseconds 500; if ($proc.HasExited) {break}; if (Test-BotActif) { Write-Host 'Bot lance. Verifie la connexion Discord dans bot.log.'; exit 0 } }; Write-Host 'Demarrage non confirme. Consulte bot.log.'; exit 1"
if errorlevel 1 (
  pause
  exit /b 1
)
powershell.exe -NoProfile -Command "Start-Sleep -Seconds 3"
exit /b 0

