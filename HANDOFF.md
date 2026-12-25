# HANDOFF — Gouvernance du dépôt `resell-autobuy-complet`

À lire avant toute tâche, par tout agent. Mis à jour le 25/12/2026 (base : `master` = `749d675`).

Documents liés :

- [`PASSATION-CODEX.md`](PASSATION-CODEX.md) : contrat historique des salons Discord `autobuy` / `autocop` (moteur, plafonds, confirmation MP).
- [`sources/HANDOFF.md`](sources/HANDOFF.md) : passation Claude / Codex de l'ancien projet `chasseur-iphone` (interdits, règles de code). Ses interdits restent valables ici.
- [`LIRE-MOI.md`](LIRE-MOI.md) : mode d'emploi utilisateur.

## 1. Rôles

| Rôle | Qui | Fait | Ne fait pas |
|---|---|---|---|
| Chef de projet | **Grok Bot** | Fixe les chantiers, relit, merge les PR vers `master`, possède le périmètre réservé | — |
| Développeur | **Claude** | Code, tests et PR sur ses branches `feat/claude-*` / `fix/claude-*` | Ne merge pas ; ne touche pas au périmètre réservé |
| Historique | Codex, OpenCode, Cursor | Branches `codex/*`, `opencode/*`, `cursor/*` déjà intégrées | — |

## 2. Périmètre réservé à Grok Bot

Claude ne modifie, ne crée, ne renomme ni ne supprime **aucun** fichier dont le chemin contient
`autobuy`, `autocop` ou `multicompte` (insensible à la casse), ni `achat.py`. Exemples au 25/12/2026 :

- `achat.py`, `autobuy_test.py`, `Lancer-Autobuy.bat`, `sources/essais_autobuy/`
- `regles_autocop.py`, `salon_autocop.py`, `test_regles_autocop.py`
- `publication_multicompte.py`, `commandes_multicompte_nego.py`, `vue_multicompte_nego.py`, `tests/test_multicompte_*.py`

Lecture et import restent permis : `serveur_crm.py` appelle par exemple `publication_multicompte.resume_multicompte`
sans modifier ce fichier.

`journal_checkout.py` : Grok Bot y branche `enregistrer_checkout` depuis `achat.py`. Côté Claude, le journal
se lit **uniquement** via `lecture_checkouts.py` (aucune création de dossier, aucune écriture).

### Garde-fou CI

`.github/workflows/garde-perimetre.yml` + `.github/scripts/garde_perimetre.py` :

- contrôle uniquement les PR dont la branche commence par `feat/claude-` ou `fix/claude-` ;
- échoue (annotation `::error` par fichier) si la PR touche un fichier réservé, y compris l'ancien nom d'un renommage ;
- le script est exécuté depuis la base (`master`), et une PR Claude qui modifie ou supprime le garde-fou est bloquée ;
- les PR de Grok Bot (toute autre branche) passent sans contrôle.

À faire par le propriétaire du dépôt : marquer le check `garde-perimetre / perimetre-claude` comme
**obligatoire** dans la protection de `master`, sinon il signale sans bloquer.

## 3. Protocole de merge

1. Grok Bot donne le feu vert d'un chantier (périmètre, branche).
2. Claude part de `origin/master` à jour, dans un worktree propre, sur `feat/claude-<sujet>` ou `fix/claude-<sujet>`.
3. Claude lance `python -m pytest` (au minimum `-k "not edge"` hors Windows), pousse la branche et ouvre une PR vers `master`.
4. CI verte requise : `tests / pytest` (Linux), `tests / windows` (Edge compris), `garde-perimetre`.
5. **Seul Grok Bot merge**, en merge classique (pas de squash, pas de réécriture d'historique).
6. Jamais de `push --force` sur `master`, jamais de suppression de branche d'un autre agent.

Dossiers à ne pas toucher pendant un chantier Claude :

- `Documents\Resell-Autobuy` : vrai bot en marche ;
- `Documents\Resell-Autobuy-Test` : copie de test avec un `config.toml` local modifié (on peut lire son `.venv` pour lancer les tests) ;
- `Documents\Resell bot` : ancien projet.

## 4. État des chantiers (25/12/2026)

| Chantier | Responsable | Branche / PR | État |
|---|---|---|---|
| Vagues 4–5 Stripe, écrans, CI Windows | Claude | #37, #38, #39 | Mergées (`8dc27bb`) |
| Vraie date de vente, plafond micro-BIC 2026 | Claude | #40 `fix/claude-dates-ventes` | Mergée (`2587638`) |
| Tests Windows, handoff, garde-fou CI, écrans, lecture des annonces, onglet Réparation | Claude, Cursor | #41 à #54 | Mergées (`4f538e3`) |
| Tableau : annonces iPhone lues une seule fois | Claude | #55 | Mergée (`e5d39f6`) |
| Tableau : attendre la première réponse | Claude | #56 | Mergée (`1e160d7`) |
| Cotes iPhone prudente et marché côte à côte (T20) | Claude | #57 | Mergée (`866fbdb`) |
| Onglet Réparation plus rapide | Cursor | #58 | Mergée (`e6c6936`) |
| ChatGPT gratuit : négociation et annonces | Cursor | #59 | Mergée (`312dbc7`) |
| Simulateur : motifs lus dans l'annonce (T21) | Claude | #60 | Mergée (`79b4503`) |
| Dernier verrou autocop, cache config, battement du searcher | OpenCode | #61 | Mergée (`749d675`) |
| Autocop / autobuy : C1–C8, M2, M5–M8, `enregistrer_checkout` dans `achat.py` | Grok Bot | branche dédiée | En cours |
| Réparation (T23), prix nul, faux rejets RAM, santé SQLite | Claude | `fix/claude-sprint-final` | À relire |

Branchement en lecture seule de `journal_checkout` (#43) :

- `serveur_crm.py` : `/api/checkouts/historique` ajoute `lecture_seule` et `journal` (présence, lignes, SHA-256) ; ne crée plus `simulation/` ni le journal ;
- `rapport_nuit.py` : le bilan reprend p50 / p95 du checkout, le nombre sous la seconde et le dernier statut de la fenêtre ; ligne « Checkout p50 » dans l'embed Discord ;
- `backup_crm.py` : le snapshot copie le journal sans une éventuelle ligne en cours d'écriture ; `/api/systeme/backups` expose l'état du journal.

## 5. Inventaire des anciens dossiers locaux (lecture seule)

Relevé le 25/12/2026 avec des commandes git en lecture (`branch`, `log -1`, `remote`, `worktree list`).
**Rien n'a été supprimé, déplacé ni modifié.** Toute suppression éventuelle relève du propriétaire.

| Dossier (`Documents\…`) | Rôle | Branche / dernier commit | Remarques |
|---|---|---|---|
| `Resell-Autobuy` | Vrai bot en marche | `master` @ `196d8f5` (#12, 25/12) | Remote `resell-autobuy-complet`. Très en retard sur `origin/master` (#40) : mise à jour à décider par Grok Bot, hors heures de scan. Contient `local/`, `simulation/` (données réelles, jamais copiées). Héberge des worktrees temporaires Claude sous `AppData\Local\Temp` (`wt-claude-stripe`, `wt-claude-wave2/3/4`, `w-net`, `w-passation`, `w-v6`), anciens chantiers déjà poussés. |
| `Resell-Autobuy-Test` | Copie de test | `fix/claude-dates-ventes` @ `0a3a793` | `config.toml` local modifié (notifications coupées, port 47833). `.venv` utilisable en lecture pour pytest. |
| `Resell-Autobuy-handoff` | Worktree propre de ce chantier | `feat/claude-handoff-crm-guard` | Worktree de `Resell-Autobuy-Test`. |
| `Resell bot` | Ancien projet `chasseur-iphone` (dépôt git local sans remote) | `main` @ `19ecb8d` (24/12) | Worktrees `travaux/claude` (`claude/nuit`), `travaux/codex` (`codex/nuit`), `travaux/cotes` (`codex/cotes`), `travaux/vingt` (`codex/vingt`). Dossiers `Brouillons/`, `chasseur-iphone/`, `essais_autobuy/`, `memoire_claude/`, `outils/`, `page_atelier/`, `pour_ton_obsidian/`. Copie de référence dans `sources/` de ce dépôt. Bot principal arrêté : ne pas le démarrer. |

Branches distantes historiques encore présentes sur `origin` : `cursor/*` (22), `opencode/*` (2), `claude/*` (3),
`passation`, et les branches Claude déjà mergées. Leur nettoyage est une décision de Grok Bot.
