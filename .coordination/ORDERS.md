# Ordres transmis à OpenCode Go

Base 1857260, après AUD01. Uniquement données inventées et temporaires, sans réseau externe, transaction, changement du contrat valide ni refonte. Un commit local ciblé par tâche.

- LBC01 P0 : `../Resell-lbc`, branche `livraison/lbc`. `leboncoin_searcher.py`, `tests/test_leboncoin_searcher.py`. Vérifier filtres, normalisation et déduplication. Corriger les erreurs reproductibles sur entrées malformées ; conserver les annonces valides et le verrou manuel. Ajouter un test et lancer `python -m pytest tests/test_leboncoin_searcher.py -q`.
- CRM01 P0 : `../Resell-crm`, branche `livraison/crm`. `crm.py`, `test_crm.py`. Vérifier les éditions après réouverture SQLite et les erreurs utilisateur. Corriger un défaut démontré ; une saisie invalide doit préserver le stock. Ajouter un test et lancer `python -m pytest test_crm.py -q`.

- GUIDE01 P1 après AUD01 : `../Resell-guide`, branche `livraison/guide`. Kimi rédige uniquement `DEMARRAGE-CRM.md` : Windows, simulation isolée, dossier sans producteur externe ni watchdog, import fichier, URL et arrêt. Vérifier options par lecture et `python -m pytest test_crm.py -q`.

Synchronisation : les agents renvoient SHA, tests et limites par session. Seul le Lead écrit les sept fichiers à la racine, puis les copie et les versionne dans `../Resell-validation` sur `livraison/integration`. Les agents attendent une décision avant toute reprise. Aucun push.
