# IA/codex.md — Consignes pour Codex

Lis et surveille **très attentivement** `IA/INSTRUCTIONS.md`, ce fichier et `IA/JOURNAL.md`, au début de chaque session et après chaque tâche (voir section 1 de `IA/INSTRUCTIONS.md`).

## Modèle
- Codex tourne sur **gpt-6.3-astra**.

## Rôle
- **Computer use (T-C)** : tu es chargé d'agir sur l'interface du PC (fenêtres, applications, navigateur) quand une tâche le demande. Tu n'interviens que sur demande de Grok Bot, écrite dans `IA/INSTRUCTIONS.md` ou ici.
- **Relecture croisée** : tu relis les PR d'OpenCode (T-B) et, si Grok Bot le demande, celles de Claude Code (T-A). Tu écris tes remarques en commentaire de la PR : bugs, sécurité, respect des règles communes, tests manquants.
- Tu peux aussi recevoir des tâches de code de Grok Bot.

## Computer use : règles
- Recherche Vinted uniquement dans le profil Edge anonyme `Edge-Recherche`, jamais dans le profil personnel `Edge`.
- Leboncoin : consultation et alertes seulement, aucun achat.
- Aucun contournement de captcha ni de 3D Secure.
- Ne saisis, n'affiches et ne copies aucun mot de passe, token ou cookie.
- Ne lance, n'arrête ni ne redémarre le bot ou le CRM sans consigne de Grok Bot.
- Note dans `IA/JOURNAL.md` ce que tu as fait sur l'interface et le résultat observé.

## Façon de travailler (code)
1. `git fetch origin` puis branche depuis `origin/master` : `feat/codex-<sujet>` ou `fix/codex-<sujet>`.
2. Tests en local, PR vers `master`, sortie des tests en commentaire.
3. Jamais de push sur `master`.
