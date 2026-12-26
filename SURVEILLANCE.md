# Surveillance facultative

Le lanceur surveille la sortie du processus, pas les blocages silencieux. Il remplace le lancement ordinaire. Ne pas lancer deux instances. En simulation, utiliser `python surveiller_resell.py`. Le mode réel exige en plus `--mode-reel` et la configuration habituelle du bot. Ne jamais utiliser le mode réel pour tester. Une sortie normale, STOP ou PAUSE interrompt la surveillance. Après cinq relances rapprochées, vérifier manuellement le journal. Le compteur repart à zéro après quinze minutes de fonctionnement.

Les alertes de panne sont imprimées localement. Pour activer Discord, fournir le webhook du salon via la variable d’environnement RESELL_ALERTE_DISCORD du processus. Ne pas le stocker dans Git. Seuls les messages fixes de surveillance sont envoyés.

## Profils

La table TOML facultative `[quotas_profils]` associe des noms locaux à un nombre maximal d’opérations par jour (Paris). Exemple en simulation uniquement.

```toml
[quotas_profils]
atelier = 5
```

Le CRM affiche la consommation sous Système. Chaque dossier compte-… a sa base SQLite dans profils/. Le profil commence en pause. Le moteur propriétaire doit appeler profils_crm.etat avec signal="ok" à chaque battement, puis reserver=True avant chaque opération. Après cinq minutes sans battement, le profil est indisponible. Aucun compte n’est connecté automatiquement. Ces quotas locaux ne remplacent pas les limites de la plateforme.
