# Application iPhone Resell

## Première version

L’application SwiftUI affiche le CRM, l’état du bot, le mode de simulation, l’état de l’autocop et le dernier heartbeat de la veille Leboncoin. Elle ouvre les annonces dans le navigateur à la demande. L’utilisateur peut préparer une recherche ChatGPT pour trouver des annonces ou des fournisseurs, puis consulter et importer la réponse après validation.

Le premier lot est en lecture seule. La commande des services, la recherche assistée et la distribution sur iPhone ont chacune leur propre validation. L’app et l’iPhone peuvent être fermés pendant que la veille tourne sur le PC.

## Accès au PC

Utiliser `URLSession` en HTTPS avec App Transport Security et stocker le jeton du PC dans le trousseau iOS. Le propriétaire renseigne l’URL et le jeton sur son téléphone. Le jeton ne figure ni dans l’URL, ni dans l’IPA, ni dans les journaux. Une nouvelle association est nécessaire si le jeton est révoqué ou si le téléphone est perdu. [App Transport Security](https://developer.apple.com/documentation/security/preventing-insecure-network-connections)

Le CRM continue d’écouter sur la boucle locale du PC. Tailscale Serve fournit un accès HTTPS privé dans le tailnet et les règles d’accès le limitent aux appareils du propriétaire. Le CRM valide aussi le jeton Bearer et l’hôte, conformément à [la protection existante](securite-acces-distant.md). Avant toute mise en service, vérifier depuis l’iPhone qu’une requête sans jeton par le proxy est rejetée. Tester aussi le refus hors tailnet, la rotation du jeton et le rejet d’un certificat invalide. Le port du CRM ne doit pas être publié sur Internet. [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve)

Utiliser `GET /api/mobile/statut` pour présenter l’état des composants et les données de veille. Les vues de détail utilisent une liste explicite de lectures CRM autorisées. Afficher l’heure de dernière synchronisation si le PC est indisponible et griser les commandes tant que l’état ne peut pas être confirmé.

## Commandes de service

Un service Windows dédié reste joignable quand le CRM ou le bot est arrêté. Il expose une API de commandes distincte en HTTPS privé et utilise des identifiants séparés pour les lectures CRM et les actions. Les routes actuelles du CRM restent en lecture seule à distance.

| Action depuis l’iPhone | Traitement sur le PC |
|---|---|
| Démarrer ou arrêter le bot | Appeler le gestionnaire de services avec une action prédéfinie et attendre son nouvel état. Démarrage en simulation. |
| Démarrer ou arrêter la veille | Appeler le superviseur existant, respecter son verrou et confirmer le heartbeat ou la libération du verrou. L’arrêt du bot ou du CRM ne redémarre ni n’arrête la veille. |
| Démarrer ou suspendre l’autocop | Autoriser les essais en simulation et la suspension depuis l’iPhone. Tout armement réel reste soumis à la confirmation locale du propriétaire et aux règles du moteur. |

Limiter le service aux actions prévues, sans exécution de commande arbitraire. Confirmer les actions dans l’app, puis afficher la réponse du service et l’état observé. Une même demande identifiée ne doit s’exécuter qu’une fois, même si l’app réessaie après une coupure. Journaliser l’action, son résultat et son heure sans jeton ni donnée d’annonce. Aucun parcours iPhone ne déclenche un paiement. Sur Leboncoin, la veille fournit des alertes et l’achat reste manuel.

## Recherche avec ChatGPT

Un formulaire prépare une demande selon la niche, le modèle, le budget et le type de fournisseur. Au premier lot, le propriétaire relit le prompt puis le partage lui-même vers ChatGPT. L’app accepte ensuite un fichier texte ou JSON choisi par le propriétaire et l’envoie à la passerelle d’import après validation de son format. Tester les doublons, les fichiers mal formés, l’absence de réseau et les réponses qui ne contiennent aucun lien exploitable.

Une intégration directe ultérieure passe par une API côté PC avec une autorisation distincte et un aperçu du contenu transmis. Seuls les critères nécessaires partent vers le service choisi. Les réponses et les liens proposés n’autorisent aucune commande de service ou d’achat.

## Construction et installation

1. Dans GitHub Actions, ouvrir le workflow **iPhone**. Il s’exécute sur les PR iOS et peut être lancé manuellement avec **Run workflow**. Le runner macOS lance les tests Swift et compile pour le simulateur et pour l’iPhone.
2. Dans le rapport d’une exécution réussie, télécharger l’artefact **Resell-iPhone-unsigned** et extraire `Resell.ipa`. Le premier essai sur appareil valide la compatibilité du paquet avec la signature Sideloadly.
3. Récupérer l’IPA sur Windows et l’installer par USB avec Sideloadly. Le propriétaire s’authentifie lui-même dans Sideloadly et active le mode développeur si iOS le demande. Avec un compte Apple gratuit, prévoir un renouvellement après sept jours. Le PC n’a besoin ni d’un Mac local ni de Xcode pour installer l’IPA. [FAQ Sideloadly](https://sideloadly.io/faq)
4. Réserver tout workflow de signature Apple automatisée à un environnement privé et approuvé. Le dépôt public et ses artefacts ne contiennent aucun identifiant de signature, profil de provisionnement, jeton CRM ni donnée réelle. [Signature Apple sur les runners macOS](https://docs.github.com/en/actions/how-tos/deploy/deploy-to-third-party-platforms/sign-xcode-applications)

## Découpage en PR

1. **Lecture du CRM** — Contrat de données, écrans d’état et d’annonces, configuration du client HTTPS et tests du jeton absent ou révoqué.
2. **Distribution iPhone** — Runner macOS, artefact de test et installation Sideloadly vérifiée sur un iPhone. Vérifier la réinstallation et la conservation des données locales.
3. **Commandes Windows** — API et client des commandes prévues, tests des refus et des requêtes répétées. Vérifier le lancement du bot en simulation et l’indépendance du heartbeat en cas de redémarrage du CRM.
4. **Recherche assistée** — Préparation et partage du prompt, fichier d’import validé, aperçu des résultats et tests d’échec.
