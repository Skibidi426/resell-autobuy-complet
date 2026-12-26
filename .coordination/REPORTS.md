# Rapports et décisions
[LBC-04 integration] 2026-12-26 23:15 | f19abb5 -> rc b21c1c8 -> v1 7dd0723 | tests cibles LBC+CRM+parcours+finances -> 203 passed | Revue diff OK (validation manuelle, Popen mocke, aucun secret). Push v1-rc, deploiement OK : 15 vues 200, bouton present, comptes inchanges.
[LBC-04] 2026-12-26 22:59 | f19abb5 | python -B -m pytest -q tests/test_{leboncoin_searcher,offres_leboncoin,parcours_lbc_crm,crm_flux_live_reglages,securite_api_crm}.py -k "not edge_reel_sur_page_locale and not edge_filtre_leboncoin_local" -> 165 réussis, 2 exclus (Edge réel interdit). Test Node simulé OK. | Bouton Valider Leboncoin, état et dernière validation dans Veille live. Branche feat/codex-lbc-bouton propre, compte rendu .codex-final.txt vérifié. Aucun push. Prêt pour revue du Lead.
[OPC-01] 2026-12-26 22:51 | 6458af6 | python -X utf8 -m pytest -q --tb=short tests/test_discord_reglages_v1.py tests/test_lancement_v1.py tests/test_crm_flux_live_reglages.py -p no:cacheprovider -> 13/13 réussis sur le worktree dédié, quatre avertissements discord.py. Notifications simulées, persistance et santé vérifiées. | Aucun blocage. Intégration déjà signalée par le Lead.
[INT-01] 2026-12-26 22:45 | edf001d | LBC 130 passed ; passe complete 2082 passed, 1 echec perf instable (passe seul ensuite) ; 15 vues 200 sur copie port 47893 ; reglage conserve apres redemarrage ; parcours, finances, CLD-01, OPC-01 OK ; Resell.exe --local fenetre ouverte puis arret sans processus restant | Leboncoin direct reste bloque par CAPTCHA DataDome : validation manuelle ou import manuel. Aucun push.
[LBC-03] 2026-12-26 22:01 | d1cb273 | pytest LBC (3 fichiers) -> 130 passed | Session validee : python leboncoin_searcher.py --validation ouvre Edge visible sur le profil dedie Edge-Leboncoin, validation a la main du CAPTCHA. Collecte 60-120 s, max 30 pages/h, priorite iPhone, depots dans le flux CRM. 403/CAPTCHA -> validation requise + alerte Discord (file existante), reprise seulement apres validation. Edge non ouvert pour l'utilisateur.
[LBC-02] 2026-12-26 21:17 | d84e3ef | pytest LBC (3 fichiers) -> 126 passed ; essai reel lire_page Edge -> HTTP 403 DataDome, 0 annonce | DataDome sert un CAPTCHA (403, x-datadome: protected) a curl, a Edge headless, a Edge visible pilote par Playwright et a Edge lance normalement puis lu par CDP : pas de passage propre sans resoudre le CAPTCHA. Import manuel conserve. Test Edge intermittent (delais 5 s sous charge CPU) stabilise.
[APP-01] 2026-12-26 21:01 | 5720641 | build_exe.bat -> dist\Resell.exe OK ; exe --local sur copie temp port 47891 -> CRM dry/alive, fenetre WindowsForms, fermeture -> 0 processus ; port 47832 occupe -> refus propre, V1 intacte ; pytest lanceur+lancement 7 passed | aucun

Go (`opencode-go/kimi-k3.2-flash`) : deux envois confirmés.
- LBC01 : `ses_d4cd2c6abffehaAT1Ff6t8YpJw`.
- CRM01 : `ses_d4cd2c6a8ffemKU86N1SvyxTZo`.
- GUIDE01 : session Kimi `ses_d4cd35f3bffdT5uZAWN7s0ibWX`, transmission confirmée.
- OFF01 : transmission confirmée dans la même session, en file après GUIDE01.
- LBC01 : `087e269`, 114 tests annoncés. Revue du diff : normalisation des champs vendeur, types et doublons ; aucun changement du transport. Intégration de contrôle `8e79157`.
- Décision LBC01 : accepté après revue et 118 tests réussis, dont le double import et les filtres Edge. Le format réel du site reste hors validation.
- PERF01 : lancement confirmé `ses_d4cc92db1ffeKXKU2nxu551y3x`.
- CRM01 : `f1f1004` intégré en `00bdd66`. Accepté après contrôle des éditions, versions et erreurs, complément Lead pour borner les identifiants à l’entier SQLite positif, 45 tests verts.
- PERF01 : arrêt de la session sur limite d’usage Go de 5 h. Aucun résultat annoncé, reprise par le Lead.
- GUIDE01 accepté : `b755194`, simulation et source dossier vérifiées.
- OFF01 accepté : `3789127`, versions strictes et transitions persistantes. Le Lead a complété la propagation des changements de disponibilité à prix constant et vérifié la migration.
- PERF01 terminé par le Lead : le profilage montre des délais de fermeture du pool Windows. Les lots courts privilégient maintenant le traitement local, sans changement des limites de validation.
- RUN01 : quota Go épuisé, prise en charge locale. Les réglages effectifs du dossier initial sélectionnaient le mode réel. Démarrage V1 isolé avec verrou simulation, sans moteur de paiement. Les scripts racine visent le worktree V1.
