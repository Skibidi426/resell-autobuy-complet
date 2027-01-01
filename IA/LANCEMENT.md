# IA/LANCEMENT.md — Commandes de lancement des IA (PC PNL26-PF5KQZEM)

Toutes les commandes se lancent dans PowerShell sur **PNL26-PF5KQZEM**, depuis la racine du clone du repo `Skibidi426/resell-autobuy-complet` sur ce PC : `C:\Users\Yassine\Documents\resell-autobuy-complet`.
Ne pas lancer les IA sur les tâches de développement avant le feu vert de Grok Bot.

## Claude Code — Opus 5.6, effort xhigh
```powershell
& "$HOME\.local\bin\claude.exe" --model claude-opus-5-6 --effort xhigh "Lis et surveille TRÈS attentivement IA/INSTRUCTIONS.md, IA/claude.md et IA/JOURNAL.md. Relis-les au début de la session, après chaque tâche et très régulièrement (git fetch origin puis git show origin/master:IA/...). Respecte toutes les règles communes. Travaille uniquement par PR, jamais de push sur master. Note ton état dans IA/JOURNAL.md. Ne commence aucune tâche de développement tant que IA/INSTRUCTIONS.md ne donne pas le feu vert de Grok Bot."
```
Valeurs d'effort vérifiées avec `claude --help` (Claude Code 2.1.358) : low, medium, high, xhigh, max. `xhigh` est le niveau juste en dessous du maximum. L'identifiant `opus-5.6` est refusé par cette version (« unrecognized_model ») ; `claude-opus-5-6` ne déclenche pas cet avertissement, et le test réel, une fois Claude Code connecté, a confirmé le modèle `claude-opus-5-6` (Opus 5.6).

## Codex — gpt-6.3-astra
```powershell
& "C:\Program Files\WindowsApps\OpenAI.Codex_26.1218.14179.0_x64__2p2nqsd0c76g0\app\resources\codex.exe" -m gpt-6.3-astra -c model_reasoning_effort=high "Lis et surveille TRÈS attentivement IA/INSTRUCTIONS.md, IA/codex.md et IA/JOURNAL.md. Relis-les au début de la session, après chaque tâche et très régulièrement (git fetch origin puis git show origin/master:IA/...). Respecte toutes les règles communes. Tu es chargé du computer use quand Grok Bot le demande, et de la relecture croisée des PR. Travaille uniquement par PR, jamais de push sur master. Note ton état dans IA/JOURNAL.md. Ne commence aucune tâche tant que IA/INSTRUCTIONS.md ne donne pas le feu vert de Grok Bot."
```
Pour une exécution non interactive : `codex exec --skip-git-repo-check -m gpt-6.3-astra --effort high "<même texte>"`.

## OpenCode — DeepSeek
```powershell
& "$env:LOCALAPPDATA\Programs\ai.opencode.desktop\opencode-cli.exe" run -m unaligned/deepseek-v4.1-flash-1214 "Lis et surveille TRÈS attentivement IA/INSTRUCTIONS.md, IA/opencode.md et IA/JOURNAL.md. Relis-les au début de la session, après chaque tâche et très régulièrement (git fetch origin puis git show origin/master:IA/...). Respecte toutes les règles communes. Travaille uniquement par PR, jamais de push sur master. Note ton état dans IA/JOURNAL.md. Ne commence aucune tâche de développement tant que IA/INSTRUCTIONS.md ne donne pas le feu vert de Grok Bot."
```
`run` exécute le prompt puis rend la main ; pour une session interactive, lancer `opencode-cli.exe` sans argument et choisir le modèle `unaligned/deepseek-v4.1-flash-1214`.

## Prompt de relance (quand une IA s'arrête)
```
Relis TRÈS attentivement IA/INSTRUCTIONS.md, IA/<ia>.md et IA/JOURNAL.md sur origin/master (git fetch origin). Applique les nouvelles consignes, reprends ta tâche là où ton journal s'est arrêté, et mets à jour IA/JOURNAL.md.
```

## Superviseur nocturne (`IA/superviseur.ps1`)

Le superviseur lance une boucle autonome par IA (Claude Code, Codex, et OpenCode uniquement s'il répond au test horaire), chacune dans son propre worktree (`Resell-Autobuy-wt-<ia>`), sans toucher au bot, au CRM ni à `config.toml`.

### Lancer le superviseur (mode détaché avec fenêtre visible « Superviseur IA »)
```powershell
Start-Process powershell.exe -WindowStyle Hidden -ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File','C:\Users\Yassine\Documents\Resell-Autobuy\IA\superviseur.ps1'
```

### Arrêter le superviseur et tous ses workers
```powershell
& 'C:\WINDOWS\System32\WindowsPowerShell\v1.0\powershell.exe' -NoProfile -ExecutionPolicy Bypass -File 'C:\Users\Yassine\Documents\Resell-Autobuy\IA\superviseur.ps1' -Stop
```

### Journaux (logs)
- Dossier (ignoré par git) : `C:\Users\Yassine\Documents\Resell-Autobuy\IA\logs\`
- Fichiers quotidiens :
  - `IA\logs\superviseur-<AAAA-MM-JJ>.log`
  - `IA\logs\claude-<AAAA-MM-JJ>.log`
  - `IA\logs\codex-<AAAA-MM-JJ>.log`
  - `IA\logs\opencode-<AAAA-MM-JJ>.log`
- Verrou et PIDs : `IA\logs\superviseur.lock`, `IA\logs\superviseur.pid`, `IA\logs\superviseur.pids.json`.
