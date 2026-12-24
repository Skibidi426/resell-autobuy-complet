#!/bin/sh
cd "$(dirname "$0")" || exit 1
# Relance le bot proprement : arrête seulement SON processus (bot.pid), puis le redémarre sans fenêtre et attend qu'il soit connecté.
P=$(cat bot.pid 2>/dev/null); [ -n "$P" ] && taskkill //F //FI "PID eq $P" //FI "IMAGENAME eq pythonw.exe" >/dev/null
sleep 2; rm -f bot.pid; AVANT=$(wc -l < bot.log)
powershell -NoProfile -Command "Start-Process -FilePath pythonw -ArgumentList 'bot.py' -WorkingDirectory (Get-Location).Path -WindowStyle Hidden"
for i in $(seq 1 60); do sleep 1; [ -s bot.pid ] && tail -n +$((AVANT + 1)) bot.log | grep -q "Connecté en tant que" && break; done
echo "pid $(cat bot.pid 2>/dev/null || echo ABSENT)"; tail -n +$((AVANT + 1)) bot.log | grep -v "Lien d'invitation" | tail -${1:-3}
