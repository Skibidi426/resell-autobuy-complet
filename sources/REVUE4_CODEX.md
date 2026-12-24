# C9 · 25 erreurs reproduites hors ligne

**À traiter en premier** — Un demi-kit passe le contrôle AUTOCOP, une offre unitaire peut dépasser le plafond du lot et l’expert affiche 106 € de marge en confondant le port avec le prix. Les tests s’arrêtent aux calculs, aux écritures temporaires et aux interactions simulées.

Chaque ligne renvoie à une méthode de `chasseur-iphone/tests_revue4_codex.py` en ajoutant `test_` au nom indiqué. Les lignes de code sont celles de la copie relue. Les corrections restent à faire.

## Achats et négociation

| Gravité et test | Fichier et lignes | Cas et résultat observé | Attendu et correction proposée |
|---|---|---|---|
| Critique · `fraction_du_kit` | autocop.py 138–154, 173–179 | « Kit RAM DDR5 32 Go 2x16 Go DIMM », 40 €, « Je vends 16 Go du kit. Fonctionne. » Le contrôle `admissible` accepte la fiche. | Exiger une vérification manuelle. Distinguer la quantité proposée à la vente de la capacité unitaire autorisée dans les caractéristiques. |
| Critique · `offre_piece` | nego_ia.py 39–43, 129–141 et nego_envoi.py 146–148 | Minimum 38 €, plafond 43 €. Le validateur accepte « Bonjour, je propose 38 € pièce pour les deux. » Cela représente 76 € pour le lot. | Refuser cette formulation. Construire la partie chiffrée du message à partir du total validé et préciser « pour le kit entier ». |
| Critique · `prix_par_module` | ram.py 58, moteur_ram.py 150–155 et nego_x2.py 147–152 | « RAM DDR5 2x16 Go DIMM », 168 €, « Prix par module », plafond d’achat 120 €. Le calcul x2 propose 110 € en valorisant les deux barrettes à 330 €. | Aucune offre x2. Reconnaître « par module » comme prix unitaire avant de déterminer le nombre de barrettes achetées. |
| Élevée · `port_tour` | nego.py 59, 171–176 et moteur_pc.py 182 | « PC fixe i5-10400 RAM 16 Go SSD 512 Go », 100 €, budget 95 €. Le maximum de 83 € coûte 102,85 € avec 4,85 € de protection et 15 € de port. | Plafond de 75 € au plus. Utiliser le port de l’évaluation de la tour au lieu du forfait portable de 7 €. |
| Élevée · `negocier_de_nouveau` | nego.py 217–224 et nego_discord.py 125–141 | Kit DDR5 à 100 €, annonce 42. Offre de 80 € marquée envoyée, relance datée, message 7. Un deuxième appel à `proposer` remet l’étape à « ouverte » et efface les trois valeurs. | Conserver la négociation en cours. En cas de conflit sur l’identifiant, actualiser uniquement les données de l’annonce. |

## Diagnostic et estimation

Les deux iPhone 13 sont affichés à 80 € avec une revente fictive de 200 €. Le PC portable est un « PC portable Dell Latitude i5-10310U 8 Go SSD 256 Go ». Les SSD sont à 40 € sauf dans la série de ventes.

| Gravité et test | Fichier et lignes | Cas et résultat observé | Attendu et correction proposée |
|---|---|---|---|
| Critique · `compte_non_dissocie` | analyse.py 313, 338–340 | « Le compte Apple n'est pas dissocié » passe avec 110,30 € de marge, même avec le filtrage facultatif des risques désactivé. | Bloquer le téléphone. Ajouter « dissocié » aux verbes de retrait dont la négation indique un compte encore lié. |
| Critique · `eau_apres_et` | analyse.py 64–81, 268 | « Pas de chargeur et il a pris l'eau » passe sans exclusion avec 110,30 € de marge. | Signaler le dégât des eaux. Arrêter la portée de « pas de chargeur » devant la nouvelle proposition « et il a… ». |
| Critique · `batterie_dangereuse` | pc.py 452 | Portable à 80 €, « La batterie, gonflée, est à remplacer. » Aucun risque ni réparation retenu, marge de 93,30 €. | Exclure le PC pour danger. Accepter l’adjectif entre virgules après « batterie » tout en conservant la détection des négations. |
| Critique · `kit_ssd` | ssd.py 87, 189–194 et moteur_ssd.py 93–96 | « Kit de 4 To SSD Samsung NVMe », « Un SSD de 4 To avec son câble. » Le moteur compte quatre disques de 4 To, valorisés à 1 264,80 €, marge de 1 218,60 €. | Un disque ou quantité à vérifier. Exclure les nombres suivis d’une unité de capacité lors du comptage des lots. |
| Élevée · `usure_totale` | ssd.py 91, 198–202 et moteur_ssd.py 178–179 | « SSD Samsung NVMe 1 To », « Usure 100 % ». La santé reste inconnue, aucune exclusion, marge de 48,80 €. | Santé à 0 %, disque exclu. Accepter 100 dans le motif d’usure et borner la mesure avant soustraction. |
| Élevée · `vente_emballage` | ventes.py 178–180, 211–215 | Après sept SSD à 60 € et sept à 100 €, un « SSD Samsung NVMe 1 To » vu à 80 € est relu vendu à 200 € avec « Boîte vide sans le SSD ». Le prix appris atteint 92 €. | Rester à 14 ventes comparables, sans prix fiable. Réappliquer `pas_un_ssd` au titre et à la description de la fiche finale. |
| Moyenne · `zero_secteur` | ssd.py 62–66 et moteur_ssd.py 176–177 | « SSD Samsung NVMe 1 To », « SMART : 0 secteur défectueux ». Le moteur exclut le disque comme « En panne ». | Accepter ce bilan sain. Neutraliser le groupe indiquant explicitement zéro secteur défectueux avant la recherche de panne. |

## Discord et CRM

| Gravité et test | Fichier et lignes | Cas et résultat observé | Attendu et correction proposée |
|---|---|---|---|
| Critique · `port_pris_pour_le_prix` | crm_lecture.py 53–69 et expert_discord.py 89–103, 119–123 | Quatre lignes « iPhone 13 128 Go écran cassé », « Livraison 4 € », « 160 € », « avec protection acheteurs ». L’expert annonce « Chiffré », prix 3,14 €, marge 106 €. | Afficher « à vérifier » ou retrouver 151,71 € hors protection. Écarter les frais déjà identifiés avant de chercher le total protégé, puis rattacher la mention au montant voisin. |
| Critique · `pieces_non_chiffrees` | crm_stock.py 266–269 et atelier.js 182–190, 199–212 | Piste iPhone 13, achat 60 €, cible 200 €, pièces inconnues. SQLite fournit une fiche avec `chiffrable=false`. À l’ouverture, le formulaire affiche 140 € de marge et 200 € d’achat maximum. | Masquer les deux chiffres tant que les pièces restent à chiffrer. Appliquer dans `simule` la même règle que dans la liste et la réévaluer à la saisie. |
| Élevée · `centimes_apres_euro` | discord_bot.py 72–73, 305–314 | Dans le formulaire d’achat, « 85€50 » et 0 € de pièces créent un achat à 8 550 €. | Lire 85,50 € ou refuser la saisie. Valider le format complet avant conversion par `montant`, sans concaténer les chiffres autour de « € ». |
| Élevée · `vente_rejouee` | discord_bot.py 1383–1396 et moteur.py 580–595 | Lot de trois acheté 100 €. Deux traitements de la même interaction 123, une unité à 60 €. Le CRM contient deux ventes et le bilan indique 120 € de chiffre d’affaires. | Une vente à 60 €. Enregistrer l’identifiant d’interaction avec une contrainte unique dans la transaction qui retire la quantité du stock. |
| Élevée · `achat_autre_membre` | discord_bot.py 203–204, 305–314 et moteur.py 570–571 | Propriétaire 5. Le membre 8 déclare l’annonce 42 achetée pour 85 €. Le statut commun passe de `alerte` à `achete`. | Conserver le statut commun. Séparer le suivi personnel du membre de la mise à jour globale, réservée au propriétaire. |
| Élevée · `salon_manquant` | eclair.py 81–89, 107–109 et pc_discord.py 80–84 | Salon 7 en délai dépassé, MP au membre 8 reçu et mis à jour. Pour l’annonce PC 42, `completer` renvoie vrai malgré l’absence de message dans le salon. | Renvoyer faux pour permettre l’envoi de secours au salon. Mémoriser séparément le salon demandé et le message effectivement reçu. |

## Annonces et brouillons

| Gravité et test | Fichier et lignes | Cas et résultat observé | Attendu et correction proposée |
|---|---|---|---|
| Critique · `surchauffe` | ventes_discord.py 149–156 et annonce.py 52–58 | Le titre du portable se termine par « en surchauffe, s'éteint tout seul ». Le texte prêt à copier omet le danger et conseille d’afficher 204 € et d’accepter 185 €. | Suspendre la rédaction et le prix jusqu’à résolution du danger. Contrôler le texte d’origine avant de le réduire aux caractéristiques, conformément à `recherche/regles_vinted.md`. |
| Élevée · `defaut_en_fin_de_notes` | brouillons_pc.py 40–44 et brouillons.py 114–121 | Le formulaire PC accepte 375 répétitions de « Détail. » avec espace final, suivies de « La batterie gonfle. ». Les 3 000 premiers caractères sont enregistrés, le défaut disparaît. | Conserver les notes intégrales ou demander de les raccourcir avant création. Valider la longueur dans la fonction commune de création. |
| Élevée · `barrettes_differentes` | ram.py 169–170 et annonce.py 26–32 | « RAM DDR5 8 Go + 16 Go DIMM » devient « 24 Go (2x12 Go) » dans le titre et la description. | Annoncer 8 Go et 16 Go. Conserver les capacités individuelles à la lecture ou laisser la composition à confirmer. |
| Élevée · `ecran_intact` | crm_conseil.py 399–410, 419–426 | Travaux « Batterie remplacée, écran d'origine intact ». Titre produit « iPhone 13 · écran remplacé ». | Omettre cette affirmation. Demander une mention positive du remplacement dans le passage qui concerne l’écran. |

## Tri, veille et sauvegarde

| Gravité et test | Fichier et lignes | Cas et résultat observé | Attendu et correction proposée |
|---|---|---|---|
| Élevée · `tri_icloud` | tri.py 30–35 et tri_regles.json 68–70 | « iPhone 13 bloqué iCloud », bon état, description « Envoi rapide et soigné dans un carton solide. » La fonction `trop_flou` ne donne aucun avertissement. | Maintenir l’avertissement iCloud quelle que soit la longueur du texte. Limiter l’exception aux informations manquantes réellement complétées. |
| Élevée · `verification_apres_corruption` | sauvegarde.py 133–141, 257–261 | Après sauvegarde, le contenu de la photo externe passe de « photo A » à « photo B », de même taille. `verifier` valide encore la copie. | Lever `Abimee` au contrôle. Vérifier l’empreinte du contenu comme à la restauration, une fois par photo distincte. |
| Moyenne · `neuf_mysteres` | veille.py 63–68 | Neuf annonces RAM numérotées de 0 à 8, espacées d’une seconde, vieilles de 30 minutes. Deux lectures successives renvoient uniquement les numéros 1 à 8. | Restituer les neuf une fois chacune. Prendre les huit plus anciennes et avancer le repère jusqu’à la dernière réellement retournée. |

## Vérification

Les trois suites précédentes comptent 95 tests réussis, dont les cas voisins ajoutés aux 88 signalements. C9 donne 25 échecs attendus avec les marqueurs `@unittest.expectedFailure`. En retirant les marqueurs en mémoire, les 25 assertions échouent sans erreur d’exécution.

Exécution ciblée avec le garde réseau du projet, une boucle Python sans sockets, SQLite temporaire, des pages inventées et des interactions Discord simulées. Node exécute le formulaire avec des champs fictifs. Aucun service lancé, aucun scan, aucune fenêtre et aucune communication externe. Le contrôle global qui invoque Git reste à la relance.
