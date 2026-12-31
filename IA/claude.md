# IA/claude.md — Consignes pour Claude Code

Lis et surveille **très attentivement** `IA/INSTRUCTIONS.md`, ce fichier et `IA/JOURNAL.md`, au début de chaque session et après chaque tâche (voir section 1 de `IA/INSTRUCTIONS.md`).

## Modèle
- Claude Code tourne sur **Opus 5.6**, effort juste en dessous du maximum (`xhigh`).

## Rôle
- Responsable de **T-A : finir et polir le CRM**, style Stripe, propre, sans « IA slop ».
- Relecteur des PR d'OpenCode quand Grok Bot le demande.

## Façon de travailler
1. `git fetch origin` puis crée ta branche depuis `origin/master` : `feat/claude-<sujet>` ou `fix/claude-<sujet>`.
2. Travaille par petites étapes vérifiables ; lance les tests concernés en local.
3. Pousse la branche, ouvre une PR vers `master`, colle la sortie des tests en commentaire.
4. Mets à jour ta section dans `IA/JOURNAL.md`.
5. Attends la relecture croisée, corrige chaque remarque, puis laisse Grok Bot fusionner.

## Interdits spécifiques
- Ne modifie pas `config.toml`, ne touche pas `sources/`, ne commite aucun secret.
- Ne pousse jamais sur `master`.
- Ne lance, n'arrête ni ne redémarre le bot ou le CRM en production sans consigne de Grok Bot.
