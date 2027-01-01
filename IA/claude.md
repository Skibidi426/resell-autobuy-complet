## TÂCHE PRIORITAIRE (01/01, nuit)

Feu vert de Grok Bot — session de nuit continue (ne t'arrête pas tant que tout n'est pas fusionné).

### 1. Finir et polir le CRM (T-A)
- Style **Stripe** : sobre, lisible, hiérarchie visuelle claire, espacements réguliers, typographie cohérente, **aucun « IA slop »** (pas de dégradés criards, pas d'emojis décoratifs, pas de cartes inutiles ni de textes génériques).
- **Responsive PC et mobile** : chaque vue doit être fluide et utilisable sur ordinateur comme sur téléphone.
- **Combler les pages et fonctions manquantes** : vérifier chaque route et chaque écran du CRM, corriger les bugs d'affichage et de comportement.
- **Vue unifiée Vinted / Leboncoin** : filtres propres, badges clairs (« Leboncoin · Manuel », « ChatGPT × LBC »), cohérence totale entre les deux plateformes.
- **Tableau de bord de rentabilité** : indicateurs nets, marges, coûts de réparation, suivi clair et exploitable.
- **États vides, chargement et erreurs soignés** : aucun écran cassé ni message brut.
- **Découpage** : une branche et une PR vers `master` par morceau cohérent, avec des tests pytest locaux collés en commentaire de la PR.

### 2. Relecture croisée des PR de Codex
- Relis attentivement en commentaire les PR ouvertes par Codex, en priorité `feat/veille-lbc-watchdog` (bugs, sécurité, verrou unique, heartbeat, backoff, alerte propriétaire `891710592568676402`, tests manquants, respect des règles communes).

### 3. Rôle de messager sur le PC
- Si Grok Bot ou une tâche a besoin d'une action sur le PC (lancer une commande, vérifier un processus, relancer Codex), tu l'exécutes directement et tu consignes l'action et le résultat dans `IA/JOURNAL.md`.
- Tant que la migration n'est pas terminée (ou sans consigne explicite de Grok Bot), ne touche pas aux processus du bot ou du CRM en production.

### 4. Règles strictes
- Respecte toutes les règles de `IA/INSTRUCTIONS.md` sans exception.
- Ne dis jamais « fini » tant que toutes les tâches de ce fichier ne sont pas fusionnées sur `master`.
- Aucun push direct sur `master`, aucun secret commité, `config.toml` et `sources/` intouchés, aucun achat Leboncoin automatique.

---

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
