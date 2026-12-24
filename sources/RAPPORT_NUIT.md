# Rapport de la nuit du 23 au 24 décembre 2026

**Tout est enregistré, stable et testé : 567 essais automatiques, 0 problème, 79 enregistrements Git.** Rien n'a été acheté, envoyé ni publié. Je n'ai modifié ni ta base ni tes réglages.

## À faire par toi

1. **Essaie sans risque** : dans `Documents\Resell bot`, double-clique sur `chasseur-iphone\demo_crm.bat`. Le CRM s'ouvre avec des données inventées, effacées à la fermeture.
2. **Relance le vrai service** : double-clique sur `chasseur-iphone\service.bat` et attends « Tout est prêt. » Il est arrêté depuis environ 0 h 15, sans doute depuis la fermeture de l'application Codex. Il fait une sauvegarde avant de démarrer. Le CRM est ensuite sur <http://127.0.0.1:47726>.
3. **Avant de connecter Vinted dans le Chrome du bot, tape `/autocop pause`** si tu ne veux pas d'achat automatique. AUTOCOP peut payer seul une DDR5 à moins de 50 €, une fois par jour. C'était déjà ton réglage.
4. **Es-tu en micro-entreprise ?** Si oui, mets 12,3 % de cotisations dans le CRM, onglet « Calculateur », partie « Mes réglages ». Sans ce réglage, les bénéfices affichés seraient trop beaux.

Le guide pas à pas du CRM est dans `MODE_EMPLOI_CRM.md`.

## Ajouté

- **CRM** : coller une annonce pour la chiffrer, conseils de négociation, contrôles du téléphone, écrans à commander (boutique la moins chère, port compté une fois), brouillon écrit à la main, dépenses générales, corbeille de 30 jours, livre des ventes pour Excel, journal en clair, démonstration.
- **Discord** : l'expert lit une annonce collée sans IA et prépare le message à copier. L'annonce de revente s'adapte au Mac ou à la tour et écrit les défauts dès le titre.
- **Argent** : le taux de cotisations compte partout, CRM et alertes. Chaque nouvelle fiche prévoit 10 € de petits frais. Le prix d'achat maximum comprend le port et la protection.
- **Sauvegarde** : brouillons et photos compris, copie relue après écriture, retour possible dans un dossier neuf.
- **Codex** : relancé automatiquement à 3 h 36. Il a relu le code quatre fois, puis sa limite l'a arrêté jusqu'à 8 h 36.

## Corrigé

- **113 erreurs démontrées par Codex**, dont des calculs de lots, une vente Discord comptée deux fois et une négociation remise à zéro.
- **Annonces mal comprises** : iCloud pas retiré, téléphone volé, châssis plié, mot de passe BIOS, barrette morte. Les fautes d'orthographe (« bloké », « sallume pu ») et six langues étrangères sont maintenant lues. Une phrase inquiétante que le bot ne comprend pas est recopiée dans l'alerte : « À lire toi-même ».
- **AUTOCOP ne paie plus seul** si un mot n'est pas compris, ou si le vendeur a moins de 3 avis ou moins de 4,5/5. Il reste le bouton.
- **Alertes Discord** : elles ne se perdent plus pendant une coupure d'Internet, et un abonné injoignable ne prive plus les autres.
- **Vitesse** : une annonce au texte énorme ne fige plus le bot.

## Tests

- **Argent** : plus de 300 parties au hasard (achats, ventes, lots, retours). CRM, bilan Discord et livre Excel donnent le même total, au centime.
- **Mise à jour** : 124 fiches inventées créées avec la version d'hier soir s'ouvrent dans la nouvelle. Seul le seuil de vente change sur 37 d'entre elles, car il est mieux calculé.
- **Solidité** : plus de 15 000 requêtes absurdes, aucune donnée abîmée. Avec 3 000 fiches, la page s'ouvre en moins d'une seconde.

## Pas prouvé

- **Le tri des annonces se trompera encore.** Il n'a vu que des phrases inventées. À chaque nouvelle liste mal écrite, 4 à 8 pannes sur 10 passaient à côté : je les ai corrigées, mais d'autres tournures existent. Lis toujours l'annonce en entier avant de payer.
- `service.bat`, la sauvegarde et l'expert Discord ont été essayés en simulation, jamais sur ton vrai service.
- Les prix de revente et de pièces restent des estimations. Vérifie les dix premiers avant d'acheter.

## À savoir

- `/nego x2` envoie de vrais messages Vinted si tu l'actives. C'est coupé par défaut, laisse-le coupé.
- Une image créée par IA ne doit pas être la photo principale d'une annonce : mets d'abord une vraie photo du téléphone.
- Le code secret de l'ancien autobuy est apparu une fois dans mes sorties, sur ton PC. Ce circuit est désactivé, le risque est faible.
- Pour revenir à la version d'hier soir, demande-moi : elle est gardée dans Git sous le nom `depart-nuit`.
