# Ordres transmis à OpenCode Go

Base 1857260, après AUD01. Uniquement données inventées et temporaires, sans réseau externe, transaction, changement du contrat valide ni refonte. Un commit local ciblé par tâche.

- LBC01 P0 : `../Resell-lbc`, branche `livraison/lbc`. `leboncoin_searcher.py`, `tests/test_leboncoin_searcher.py`. Vérifier filtres, normalisation et déduplication. Corriger les erreurs reproductibles sur entrées malformées ; conserver les annonces valides et le verrou manuel. Ajouter un test et lancer `python -m pytest tests/test_leboncoin_searcher.py -q`.
- CRM01 P0 : `../Resell-crm`, branche `livraison/crm`. `crm.py`, `test_crm.py`. Vérifier les éditions après réouverture SQLite et les erreurs utilisateur. Corriger un défaut démontré ; une saisie invalide doit préserver le stock. Ajouter un test et lancer `python -m pytest test_crm.py -q`.

- GUIDE01 P1 après AUD01 : `../Resell-guide`, branche `livraison/guide`. Kimi rédige uniquement `DEMARRAGE-CRM.md` : Windows, simulation isolée, dossier sans producteur externe ni watchdog, import fichier, URL et arrêt. Vérifier options par lecture et `python -m pytest test_crm.py -q`.

- OFF01 P0 après AUD01, à la suite de GUIDE01 : Kimi, `../Resell-kimi-offres` sur `livraison/kimi-offres`. Seuls `offres_leboncoin.py` et `tests/test_offres_leboncoin.py`. Vérifier import HTML fictif → scan → suivi : vendeur, prix en centimes, déduplication et retrait d’une annonce remplacée indisponible. Refuser les versions booléennes ou flottantes sans mutation et conserver les transitions valides. Corriger les défauts reproduits dans ce périmètre et signaler les autres. `tmp_path`, simulation, aucun envoi. `python -m pytest tests/test_offres_leboncoin.py tests/test_leboncoin_searcher.py --tb=short`.

Synchronisation : les agents renvoient SHA, tests et limites par session. Seul le Lead écrit les sept fichiers à la racine, puis les copie et les versionne dans `../Resell-validation` sur `livraison/integration`. Les agents attendent une décision avant toute reprise. Aucun push.
- PERF01 P0 après AUD01 : Kimi Go, `../Resell-perf`, branche `livraison/perf`. Profiler puis supprimer les calculs redondants dans `reparation_crm.py` uniquement. Résultats, volumes, seuils et invalidation inchangés. Froid <4 s, chaud <1 s. `python -m pytest tests/test_reparation_crm.py --tb=short --durations=2`.
