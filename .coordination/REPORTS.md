# Rapports et décisions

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
