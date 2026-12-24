param([string]$Profil = 'autobuy_edge_')
# Ferme uniquement les Edge invisibles de mes tests (profil temporaire autobuy_edge_*), jamais un autre navigateur.
function Get-Mes { ,@(Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" | Where-Object { $_.CommandLine -like "*$Profil*" }) }
foreach ($i in 1..8) { $m = Get-Mes; if ($m.Count -eq 0) { break }
  $m | Sort-Object { $_.CommandLine -like '*--type=*' } | ForEach-Object { try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop } catch {} }
  Start-Sleep 1 }
Get-ChildItem $env:TEMP -Directory -Filter "$Profil*" | ForEach-Object { Remove-Item -LiteralPath $_.FullName -Recurse -Force -Confirm:$false -ErrorAction SilentlyContinue }
"Edge de test restants : $((Get-Mes).Count)"
