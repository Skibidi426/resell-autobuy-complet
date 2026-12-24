# Installe la relance automatique de Codex : 24/12 à 3 h 36, puis toutes les 10 minutes jusqu'à 7 h.
# La tâche tourne sans fenêtre, sous ton compte, et Windows l'efface toute seule après sa date de fin.
# Retirer : Unregister-ScheduledTask -TaskName 'ResellBot - relance Codex' -Confirm:$false
param([datetime]$Debut = '2026-12-24T03:36:00', [datetime]$Fin = '2026-12-24T07:00:00')
$ErrorActionPreference = 'Stop'
$racine = Split-Path $PSScriptRoot -Parent
$python = Join-Path (Split-Path (Get-Command python).Source) 'pythonw.exe'
if (-not (Test-Path $python)) { throw 'pythonw.exe introuvable' }
$action = New-ScheduledTaskAction -Execute $python -Argument "-X utf8 `"$PSScriptRoot\relance_codex.py`"" -WorkingDirectory $racine
$declencheur = New-ScheduledTaskTrigger -Once -At $Debut -RepetitionInterval (New-TimeSpan -Minutes 10) -RepetitionDuration ($Fin - $Debut)
$declencheur.EndBoundary = $Fin.ToString('s')
$options = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -WakeToRun -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 4) -DeleteExpiredTaskAfter (New-TimeSpan -Hours 12)
Register-ScheduledTask -TaskName 'ResellBot - relance Codex' -Action $action -Trigger $declencheur -Settings $options -Description 'Confie a Codex les taches de outils\taches_codex.json. Ne lance pas le bot, aucun achat.' -Force | Out-Null
Get-ScheduledTask -TaskName 'ResellBot - relance Codex' | Get-ScheduledTaskInfo | Select-Object TaskName, NextRunTime
