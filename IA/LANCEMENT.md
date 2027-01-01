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

### Mode relève (pas de doublon)

Le superviseur fonctionne en **mode relève** : il ne remplace pas une session d'IA qui tourne déjà, il la relève seulement quand elle s'est arrêtée.

- Avant chaque lancement headless, le worker de chaque IA vérifie qu'aucune session de cette IA ne tourne déjà (interactive ou non) :
  - **Claude** : tout `claude.exe` sauf l'application de bureau Claude elle-même (processus Electron sous `WindowsApps\Claude_*\app\claude.exe`). Le moteur Claude Code hébergé par l'app (dossier `claude-code`), le CLI et un `claude.exe` dont le chemin est illisible comptent comme session.
  - **Codex** : tout `codex.exe`. L'app Codex garde ses processus `app-server` / `exec-server` tant qu'elle est ouverte ; comme on ne peut pas distinguer une session inactive, ils comptent comme session (choix sans doublon).
  - **OpenCode** : un `opencode` lancé avec `run`. OpenCode n'est tenté que s'il répond au test horaire (crédit DeepSeek).
  - Si la liste des processus ne peut pas être lue, l'IA est considérée comme en cours.
- Si une session tourne, rien n'est lancé et la vérification est refaite **toutes les 2 minutes**.
- Quand l'IA est arrêtée, le worker la relance avec le prompt de relance (« Relis TRES attentivement IA/INSTRUCTIONS.md, IA/<ia>.md et IA/JOURNAL.md ... ») sur sa branche en cours, lue dans `IA/JOURNAL.md` (section de l'IA, ligne la plus récente dont la branche existe ; les journaux des worktrees locaux sont aussi consultés). Si le worktree du superviseur contient des modifications non committées, il ne change pas de branche.
- Inchangés : pause de 20 min sur limite d'usage, arrêt quand `IA/JOURNAL.md` contient `TOUT FINI`, verrou d'instance unique et logs dans `IA\logs\`.
- Les modes sans confirmation (`bypassPermissions` pour Claude, pas de sandbox pour Codex) sont le choix de l'utilisateur ; les règles communes restent obligatoires (aucun secret, `config.toml` et `sources/` intouchés, aucun achat).

## Scraper Leboncoin direct (6 modèles iPhone 13 / 14)
Guide complet : `IA/SCRAPER-LEBONCOIN.md`.
- Connexion manuelle (1 fois, profil dédié `Edge-Leboncoin`) : `python scraper_leboncoin.py --connexion` (ou `POST /api/leboncoin/connexion`).
- Activation : passer `lbc_scraper_actif = true` dans le `config.toml` local (supervisé automatiquement par `veille_watchdog.py`, heartbeat visible dans `GET /api/leboncoin/statut`).
- Arrêt : remettre `lbc_scraper_actif = false` ou créer `lbc_scraper.stop` dans le dossier de données.
