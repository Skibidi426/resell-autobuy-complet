# Validation locale

Worktree `../Resell-validation`, Python/pytest 8.4.2, données de test isolées. Référence : `python -m pytest --tb=short -k "not edge"`.

INT01 : `python -m pytest tests/test_parcours_lbc_crm.py tests/test_crm_flux_live_reglages.py --tb=short` : 7 réussis en 14,92 s. Double import (2 puis 0 dépôts), flux filtré, création et édition du stock, redémarrage du serveur, relecture et suppression, filtres DDR5/iPhone sous Edge avec requêtes externes bloquées. Le 403 initial venait de l'absence d'Origin dans le client de test DELETE ; client corrigé, contrôle serveur conservé.
LBC01 sur `8e79157` : `python -m pytest tests/test_leboncoin_searcher.py tests/test_parcours_lbc_crm.py tests/test_offres_leboncoin.py --tb=short --disable-warnings` : 118 réussis, 9 avertissements en 46,99 s. `git diff --check 1857260 HEAD` propre.
Suite initiale hors Edge : 2 041 réussis, 54 désélectionnés, 1 échec en 542,68 s. `tests/test_reparation_crm.py::ExactitudeEtPerformance::test_volume_realiste_repond_vite_et_peu_de_requetes` : 8,173 s à froid pour un plafond de 4 s. Réussi seul, reproduit en module à 4,650 s (25 autres tests réussis).
CRM01 : `python -m pytest test_crm.py tests/test_parcours_lbc_crm.py tests/test_crm_flux_live_reglages.py tests/test_securite_api_crm.py --tb=short --disable-warnings` : 45 réussis en 38,41 s, y compris les identifiants hors plage SQLite.
Dernières exécutions `python -m pytest … --tb=short --disable-warnings` :
- `tests/test_offres_leboncoin.py tests/test_leboncoin_searcher.py` : 122 réussis, 9 avertissements (26,53 s). Ancienne table SQLite temporaire migrée : prix conservé et disponibilité modifiable.
- `tests/test_perf_reparation.py tests/test_reparation_crm.py` : 31 réussis (9,32 s), seuils inchangés.
- `tests/test_parcours_lbc_crm.py test_crm.py` : 9 réussis (8,85 s), dont Edge et redémarrage local.
- RUN01 sur Windows : `python -m pip check` OK. 338 tests ciblés sur le socle (Discord, niches, import, stock, compta, studio, API) puis 76 sur le lanceur, la trésorerie, la réparation, le CRM et les parcours, avec recouvrement. Aucun échec. `python -m pytest tests/test_lancement_v1.py tests/test_parcours_lbc_crm.py test_crm.py tests/test_crm_flux_live_reglages.py tests/test_parent_crm.py tests/test_tresorerie_livre_police.py tests/test_reparation_crm.py tests/test_perf_reparation.py --disable-warnings --tb=short`.
- RUN01 réel : 15 vues Edge, 52 réponses distinctes observées sans erreur HTTP ni JS ; contrôle Studio après chargement. Lancement local, redémarrage avec Discord, arrêt batch, arrêt HTTP `/stop` et relance vérifiés. API système : worker et Discord OK, source dossier, paiement bloqué. 26 commandes serveur associées, salon privé vérifié. Embed sur destinataire simulé uniquement.
