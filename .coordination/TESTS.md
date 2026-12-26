# Validation locale

Worktree `../Resell-validation`, Python/pytest 8.4.2, données de test isolées. Référence : `python -m pytest --tb=short -k "not edge"`.

INT01 : `python -m pytest tests/test_parcours_lbc_crm.py tests/test_crm_flux_live_reglages.py --tb=short` : 7 réussis en 14,92 s. Double import (2 puis 0 dépôts), flux filtré, création et édition du stock, redémarrage du serveur, relecture et suppression, filtres DDR5/iPhone sous Edge avec requêtes externes bloquées. Le 403 initial venait de l'absence d'Origin dans le client de test DELETE ; client corrigé, contrôle serveur conservé.
LBC01 sur `8e79157` : `python -m pytest tests/test_leboncoin_searcher.py tests/test_parcours_lbc_crm.py tests/test_offres_leboncoin.py --tb=short --disable-warnings` : 118 réussis, 9 avertissements en 46,99 s. `git diff --check 1857260 HEAD` propre.
