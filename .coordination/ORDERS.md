# Ordres du Lead (Grok Bot) — canal officiel Codex

## Protocole
- Codex lit ce fichier au debut de chaque session et execute les missions dont le statut est A FAIRE ou EN COURS a son nom.
- Chaque mission : un worktree et une branche dediee, commits locaux, AUCUN push, aucune modification de ..\Resell-V1.0 hors .coordination/.
- Compte rendu dans REPORTS.md, section en tete, format : `[ID] AAAA-MM-JJ HH:MM | SHA | commande de test -> resultat | blocages` (100 mots max).
- Ne pas modifier les ordres ; seul le Lead change les statuts.
- Simulation uniquement, aucun achat ni paiement reel, aucun message Discord reel, ne pas toucher config.toml ni aux bases de production.

## Missions (base dcf3b89)
| ID | Prio | Statut | Worktree / branche | Objectif |
|---|---|---|---|---|
| CDX-01 | P0 | FAIT (8be2e5f, cfff8e9) | Resell-cdx01 / feat/codex-search | Parcours complet simule + perf reparation |
| CLD-01 | P0 | FAIT (77b0934) | Resell-cld01 / feat/claude-checkout | Achat simule fiable |
| FIN-02 | P0 | FAIT (22b2bda) | Resell-fin02 / feat/grok-finances | Concordance financiere |
| INT-02 | P0 | FAIT (edf001d, integre) | Resell-rc / livraison/v1-rc | Fusion + suite complete x2 |
| OPC-01 | P0 | FAIT (6458af6, integre) | Resell-opc01 / feat/opencode-discord-v1 | Discord simule, reglages apres redemarrage, Statut-Resell.bat (consigne : Resell-opc01\.mission.txt) |
| LBC-02 | P0 | FAIT (d84e3ef, message 403 clair) | Resell-lbc02 / feat/codex-lbc-403 | Corriger le 403 Leboncoin sans captcha ni proxy, sinon import manuel + erreur claire (consigne : Resell-lbc02\.mission.txt) |
| LBC-03 | P0 | FAIT (d1cb273, integre) | Resell-lbc02 / feat/codex-lbc-403 | Session Leboncoin validee a la main, collecte lente |
| APP-01 | P1 | FAIT (5720641, integre) | Resell-app01 / feat/codex-app-exe | Resell.exe : fenetre d'application CRM + lancement chercheurs, AutoCop, Discord, arret propre (consigne : Resell-app01\.mission.txt) |

Integration v1-rc : edf001d = CDX-01 + CLD-01 + FIN-02 + OPC-01 + APP-01 + LBC-03, sans conflit. Commits locaux, aucun push.
| INT-01 | P0 | FAIT (edf001d) | Resell-rc / livraison/v1-rc | Verification finale et PR #114 vers master |
| DEP-01 | P0 | FAIT (edf001d deploye) | Resell-V1.0 / livraison/v1 | Deploiement fast-forward, sauvegarde Resell-V1.0-backup-20261226 |

## Historique
# Ordres transmis à OpenCode Go

Base 1857260, après AUD01. Uniquement données inventées et temporaires, sans réseau externe, transaction, changement du contrat valide ni refonte. Un commit local ciblé par tâche.

- LBC01 P0 : `../Resell-lbc`, branche `livraison/lbc`. `leboncoin_searcher.py`, `tests/test_leboncoin_searcher.py`. Vérifier filtres, normalisation et déduplication. Corriger les erreurs reproductibles sur entrées malformées ; conserver les annonces valides et le verrou manuel. Ajouter un test et lancer `python -m pytest tests/test_leboncoin_searcher.py -q`.
- CRM01 P0 : `../Resell-crm`, branche `livraison/crm`. `crm.py`, `test_crm.py`. Vérifier les éditions après réouverture SQLite et les erreurs utilisateur. Corriger un défaut démontré ; une saisie invalide doit préserver le stock. Ajouter un test et lancer `python -m pytest test_crm.py -q`.

- GUIDE01 P1 après AUD01 : `../Resell-guide`, branche `livraison/guide`. Kimi rédige uniquement `DEMARRAGE-CRM.md` : Windows, simulation isolée, dossier sans producteur externe ni watchdog, import fichier, URL et arrêt. Vérifier options par lecture et `python -m pytest test_crm.py -q`.

- OFF01 P0 après AUD01, à la suite de GUIDE01 : Kimi, `../Resell-kimi-offres` sur `livraison/kimi-offres`. Seuls `offres_leboncoin.py` et `tests/test_offres_leboncoin.py`. Vérifier import HTML fictif → scan → suivi : vendeur, prix en centimes, déduplication et retrait d’une annonce remplacée indisponible. Refuser les versions booléennes ou flottantes sans mutation et conserver les transitions valides. Corriger les défauts reproduits dans ce périmètre et signaler les autres. `tmp_path`, simulation, aucun envoi. `python -m pytest tests/test_offres_leboncoin.py tests/test_leboncoin_searcher.py --tb=short`.

Synchronisation : les agents renvoient SHA, tests et limites par session. Seul le Lead écrit les sept fichiers à la racine, puis les copie et les versionne dans `../Resell-validation` sur `livraison/integration`. Les agents attendent une décision avant toute reprise. Aucun push.
- PERF01 P0 après AUD01 : Kimi Go, `../Resell-perf`, branche `livraison/perf`. Profiler puis supprimer les calculs redondants dans `reparation_crm.py` uniquement. Résultats, volumes, seuils et invalidation inchangés. Froid <4 s, chaud <1 s. `python -m pytest tests/test_reparation_crm.py --tb=short --durations=2`.


## Ordres Codex — 26/12 22:47 (Grok Bot)

### LBC-04 · P0 · Codex · FAIT (f19abb5, integre b21c1c8, deploye 7dd0723)
- Worktree : C:\Users\rocke\Documents\Resell-lbc04, branche feat/codex-lbc-bouton (base d1cb273, LBC-03).
- Objectif : bouton CRM « Valider Leboncoin » (vue chercheurs ou flux) qui lance la validation manuelle (équivalent de `python leboncoin_searcher.py --validation`, profil Edge-Leboncoin), et affichage de l'état LBC : actif / en pause / validation requise, avec la date de dernière validation.
- Fichiers : leboncoin_searcher.py (lecture d'état seulement si possible), routes API du CRM, static/app.js, index.html.
- Critères : bouton visible, appel API testé avec mock (aucun Edge réel ni requête Leboncoin réelle dans les tests), état affiché, et les 130 tests LBC + tests CRM ciblés passent.
- Interdits : résoudre le CAPTCHA automatiquement, proxy, fausse empreinte, push, toucher Resell-V1.0 ou config.toml.
- Rendu : commit local, compte rendu < 100 mots (SHA, tests) dans .codex-final.txt.

### FLK-01 · P2 · Codex · EN ATTENTE (après LBC-04)
- Stabiliser les tests de temps instables sous charge : test_connecteur_ia::test_brouillon_repond_a_temps_sans_bloquer, test_demarrage_discord::test_boutons_et_modales, test_defauts_post_merge::test_telechargement_ne_bloque_pas_la_boucle.
