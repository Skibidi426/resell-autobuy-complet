# AUTOBUY Discord · DDR5

## Réglages Discord et alertes sans achat

Utiliser `Lancer-Panneaux.bat` pour ouvrir les réglages et surveiller les imports locaux. Ce service ne lance aucun achat. `Arreter-Panneaux.bat` le ferme. Un seul service Discord peut répondre aux boutons à la fois.

- Dans **#autocop**, choisir **Plafond et budget**. Le premier montant limite chaque commande automatique, frais compris. Le second limite la somme des commandes automatiques sur la journée locale. Avec 200 € par commande, 300 € par jour et 125 € déjà engagés, il reste 175 €. Une confirmation privée sous 60 secondes enregistre les limites et laisse le pilote arrêté. Les achats automatiques nécessitent une activation séparée et sont désactivés dans cette copie.
- Dans **#autop**, choisir **Ajouter un article**, puis saisir « iPhone 14 Pro parfait état sous 200 ou batterie à changer sous 180 ». Vérifier les deux variantes affichées et enregistrer. Les prix limites sont exclus, hors frais. Le filtre repose sur le texte des annonces et ne vérifie pas l’état réel du produit. Chaque variante peut être retirée séparément.
- Les alertes portent sur les nouvelles annonces importées dans le dossier d’entrée. Le service ne recherche pas de lui-même les annonces sur Vinted. Les filtres d’articles ne déclenchent aucun paiement. Les règles du moteur d’achat concernent la DDR5.
- Le coffre Windows et les sessions du navigateur ne sont pas inclus dans le ZIP. Les journaux du dossier peuvent contenir des informations privées.

## Démarrage du moteur d’achat séparé

1. Extraire l’archive. Utiliser uniquement les lanceurs de la racine. Le dossier sources contient 161 fichiers du projet d’origine conservés comme référence, y compris les anciens circuits autonomes. Ne pas lancer ces derniers pour ce parcours.
2. Sur ce PC, Python 3.13, Edge, discord.py et Playwright sont déjà disponibles. Sur un autre PC Windows avec Python 3.11+ et Edge, installer les dépendances avec `python -m pip install "discord.py>=2.7,<3" "playwright>=1.50,<2" keyring`.
3. Lancer Tester.bat pour les scénarios hors ligne. Aucune clé requise.
4. Double-cliquer sur Lancer-Autobuy.bat. Si une ancienne simulation tourne encore, l’arrêter d’abord depuis le tableau. Cette copie conserve le réglage dry_run = false. Le moteur peut donc effectuer des achats réels. Pour les tests, utiliser Tester.bat.
5. Le jeton du bot Discord se saisit dans la console masquée uniquement. Le programme utilise le propriétaire de l’application, ou celui de son équipe. Vérifier le nom affiché et le recopier uniquement si c’est bien votre compte. Aucun identifiant de salon à fournir. Si le propriétaire est une autre personne, quitter le programme.
6. Le test Goofy (Test-Goofy.bat, ou Configurer-Discord.bat pour saisir un nouveau jeton) inscrit chaque étape et, en cas d’arrêt, la trace complète dans latence-test.log. Ne jamais coller le jeton dans un message.
7. En mode réel, ouvrir sa session Vinted dans la fenêtre Edge dédiée et valider dans la console. Une fois connecté, le bot envoie un MP de démarrage sans bouton puis une alerte privée par nouvelle fiche admissible. En cas d’échec, aucun envoi public de secours. Le bouton AUTOBUY autorise une tentative de paiement sans confirmation supplémentaire du bot. Les anciennes alertes sont inutilisables après un redémarrage.
8. Arrêter via Urgence.bat, le tableau ou Ctrl+C. Un ordre déjà envoyé ne peut pas être annulé par ce bouton. Vérifier la commande dans Edge en cas de doute.

## Entrée des annonces

Le Searcher surveille simulation/entree ou local/entree toutes les 100 ms. Le tableau permet de saisir une annonce. Une source autorisée peut aussi déposer un JSON UTF-8 par fiche avec un nom unique croissant, écrit en .tmp puis renommé en .json. Utiliser seulement ces champs, sans information privée. Exemple destiné exclusivement à la simulation

```json
{"url":"https://www.vinted.fr/items/42","titre":"RAM DDR5 16 Go SO-DIMM","description":"Fonctionne parfaitement","disponible":true,"prix":"40.00"}
```

Le bot ne recherche pas de lui-même les offres du catalogue. Les versions antérieures au démarrage et les doublons ne déclenchent pas de ping. Les alertes expirent 90 secondes après import. Données SQLite, fichiers traités et journaux persistent dans le dossier du mode choisi. Seul le tableau local et le Searcher écrivent les annonces. Le bot Discord relit les changements toutes les 100 ms et utilise une fenêtre Edge prête avant le clic en mode achat.

## Effet du clic et limites

Les [conditions de Vinted](https://www.vinted.fr/terms_and_conditions) imposent une autorisation pour les outils externes. Le mode achat est bloqué par défaut. Le réglage autorisation_plateforme ne fournit aucune autorisation. Ne déclarer cette autorisation que si Vinted a effectivement permis l’usage envisagé. Le programme exige également dry_run = false pour le mode achat.

Avec ces conditions réunies, la connexion est manuelle dans une fenêtre Edge temporaire dédiée. Le programme ne reprend pas le profil habituel. Garder la fenêtre ouverte. Le bouton AUTOBUY est la confirmation financière. Un clic autorise une tentative de paiement pour cette annonce jusqu’à 50 € livré, ou moins selon plafond_euros. Il n’y a pas de deuxième confirmation du bot. Les éventuels contrôles bancaires restent manuels. Les frais exacts sont connus seulement au récapitulatif. Les informations de livraison et de paiement doivent déjà être sélectionnées par le site.

Aucune commande au ping. Le programme vérifie le propriétaire, le salon, le message, la fraîcheur, le prix et la correspondance exacte du titre et de la description. Le contrôle final exige un article unique correspondant, un montant article inchangé, la livraison, la protection et un total EUR cohérent, stable et sous plafond. Si le site change ou demande une vérification, le bot peut s’arrêter sans achat. Aucun contournement ni relance de paiement. Une tentative est enregistrée avant le dernier clic, même si sa suite est incertaine.

Après l’entrée dans le parcours de commande, les autres ordres sont bloqués pour la session. Vérifier Edge et l’historique Vinted avant de redémarrer. Les anciennes alertes restent inactives. Un paiement demandé ne prouve pas une vente confirmée. Le journal discord.log relève le délai import → ping et clic → résultat, hors délai humain.

Le code actif utilise les contrôles du projet initial dans controles.py. Les fichiers sources sont une copie de travail du code et de ses ressources. Les identifiants, profils, bases, sauvegardes, fichiers personnels, journaux historiques, copies Git et dossiers de travail annexes sont exclus. L’original reste inchangé.

