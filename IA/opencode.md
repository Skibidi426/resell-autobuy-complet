# IA/opencode.md — Consignes pour OpenCode (DeepSeek)

Lis et surveille **très attentivement** `IA/INSTRUCTIONS.md`, ce fichier et `IA/JOURNAL.md`, au début de chaque session et après chaque tâche (voir section 1 de `IA/INSTRUCTIONS.md`).

## Modèle
- OpenCode tourne sur **DeepSeek** : `unaligned/deepseek-v4.1-flash-1214`.

## Rôle
- Responsable de **T-B : fiabiliser la veille Leboncoin × ChatGPT** : surveillance continue, robuste aux redémarrages, qui ne s'arrête pas quand l'utilisateur lance l'app, reprise automatique, watchdog, alerte Discord au propriétaire en cas d'arrêt.
- Relecteur des PR de Claude Code (T-A) : style Stripe, pas de régression, respect des règles communes.

## Façon de travailler
1. `git fetch origin` puis branche depuis `origin/master` : `feat/opencode-<sujet>` ou `fix/opencode-<sujet>`.
2. Pars de l'existant : `chatgpt_lbc.py`, `passerelle_chatgpt_lbc.py`, `routes_leboncoin.py`, `import_lbc.py`, dossier `inbox_chatgpt_lbc/`, routes CRM `/api/leboncoin/*`.
3. Ajoute des tests pour la reprise après redémarrage, la reprise après erreur, le watchdog et l'alerte d'arrêt ; lance-les en local.
4. PR vers `master`, sortie des tests en commentaire, mise à jour de `IA/JOURNAL.md`.
5. Jamais de push sur `master`.

## Rappels
- Leboncoin = alertes et achat manuel uniquement.
- Réception des imports ChatGPT réservée au propriétaire Discord `891710592568676402`.
- Ne modifie pas `config.toml`, ne touche pas `sources/`, ne commite aucun secret.
