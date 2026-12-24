# C8 · RAM, SSD, PC, négociation, ventes et alertes

**Priorité aux offres et aux estimations qui peuvent faire perdre de l’argent.** Le bouton fictif a reçu une proposition de 38 € par barrette alors que le plafond du kit était de 43 €. Une boîte vide et un kit non détecté ont chacun obtenu une proposition de 110 € au stade du calcul. Aucun contact réel.

Les 25 lignes correspondent aux 25 méthodes de `chasseur-iphone/tests_revue3_codex.py`. Ajouter `test_` au nom indiqué. Chaque méthode est marquée `@unittest.expectedFailure`. En retirant ces marqueurs en mémoire, j’obtiens 25 échecs d’assertion et aucune erreur d’exécution. Les corrections ci-dessous restent à appliquer. Les numéros de ligne se rapportent aux fichiers de `chasseur-iphone/` lus pendant la revue.

Essais hors ligne avec SQLite temporaire, réglages construits en mémoire, pages inventées, messagerie et Discord simulés. Les tests de relecture traitent une seule fiche fournie en mémoire. Aucun scan. La boucle Windows standard se bloque dans ce bac à sable. Le lanceur local utilise une boucle sans sockets, uniquement en mémoire.

## Négociation

Les trois premiers essais utilisent « RAM DDR4 2x16 Go DIMM » à 58 €, un plafond d’achat de 100 €, une première suggestion de 38 € et un maximum de 43 € pour **les deux**. La session et l’activation sont simulées comme valides. La décision est fictive, la validation du texte et la réservation en base sont celles du projet. Seuls les clics d’envoi hors essai sont comptés.

| Gravité et test | Fichier et lignes | Cas et résultat observé | Attendu et correction proposée |
|---|---|---|---|
| Critique · `offre_par_barrette` | nego_envoi.py 129–150, 165–192 | La décision indique 38 €. Le clic envoie « Bonjour, je propose 38 € par barrette pour les deux. » Soit 76 € pour le kit. | Aucun clic pour un prix unitaire. Construire la phrase de prix à partir du total validé et préciser « pour le kit complet ». |
| Critique · `plafond_abaisse_pendant_la_decision` | nego_envoi.py 129, 174–192 | Pendant la décision, le test abaisse le plafond de la ligne SQLite de 43 à 39 € sans changer le tour. Le clic propose 42 € et la réservation rétablit 43 €. | Refuser la décision périmée. Comparer aussi le plafond dans le `WHERE` de la réservation et ne jamais relever le plafond enregistré. |
| Élevée · `offre_deja_ecrite_dans_le_fil` | nego_envoi.py 121–129, 145–171, 192 | Après « Bonjour, 38 € pour le kit ? » et « Je peux faire 48 €. », l’acheteur a écrit « Je propose 42 € pour le kit. ». La décision répète exactement cette dernière ligne. Un autre clic a lieu. | Aucun renvoi. Vérifier l’auteur du dernier message et refuser un texte déjà présent avant de remplir le champ. En cas de doute, attendre. |
| Élevée · `port_du_pc` | nego.py 166–176 | « PC portable Dell Latitude i5-10310U 8 Go SSD 256 Go » à 100 €, budget 89 €. L’offre de 80 € coûte 91,70 € avec 4,70 € de protection et 7 € de port. | Rester sous 89 € tout compris. Remplacer le forfait de 5 € par les frais de protection et le port réel de l’évaluation. Réduire l’offre ou renoncer. |
| Élevée · `maximum_tout_compris` | nego.py 59–67, 171–176 | « RAM DDR5 2x16 Go DIMM » à 100 €, budget 90 €. L’ouverture à 80 € tient dans le budget, le maximum affiché de 100 € coûte 109,20 €. | Limiter aussi le maximum à 81 € avec 3,50 € de port. Calculer le plus grand montant entier payable avant de fixer l’ouverture. |
| Élevée · `pc_sans_processeur_identifie` | moteur_pc.py 174–177, 195–198 et nego.py 165–176 | « Dell XPS 13 » à 150 €, sans autre détail, budget 200 €. L’estimation de secours de 300 € donne une offre de 120 € et un maximum de 150 €, sans note dans la proposition. | Afficher « à vérifier ». Écarter de la négociation les PC dont `ev.specs.douteuse` est vrai tant que la configuration reste inconnue. |

## RAM et PC

Le titre du kit DDR5 est « RAM DDR5 2x16 Go DIMM ». Les deux essais de négociation sur ce kit utilisent un prix de 168 €, un plafond d’achat de 120 € et un vendeur fictif avec 12 avis à 4,9/5.

| Gravité et test | Fichier et lignes | Cas et résultat observé | Attendu et correction proposée |
|---|---|---|---|
| Critique · `capacite_du_kit` | ram.py 54–55, 169–175 et moteur_ram.py 79–82 | « Kit de 16 Go DDR5 DIMM » à 40 € devient 16 × 16 Go. Le moteur estime 256 Go à 2 160 € et affiche 2 113,80 € de marge. | Retenir 16 Go en tout. Exclure les nombres suivis d’une unité de capacité lors de la recherche du nombre de modules. |
| Critique · `emballage_seul` | ram.py 240–251 et moteur_ram.py 144–147 | « Je vends la boîte vide sans les barrettes. » Le calcul x2 retient le kit et propose 110 €. | Aucune offre. Étendre à la description la détection ciblée des emballages vides et des barrettes absentes. |
| Critique · `barrettes_non_detectees` | ram.py 82–93 et moteur_ram.py 194–197 | « Elles ne sont plus détectées par le BIOS. » Le calcul x2 propose 110 €. | Aucune offre. Reconnaître la non-détection avec pronom et auxiliaire, même sans répétition du nom « barrettes ». |
| Élevée · `capacite_du_remplacement` | ram.py 220–229 | « RAM DDR5 8 Go DIMM » à 40 €, puis « Je passe à 64 Go au total. ». La nouvelle configuration remplace les 8 Go vendus. Revente estimée à 580 €, marge de 533,80 €. | Conserver les 8 Go du titre. Isoler les phrases sur le matériel de remplacement avant d’extraire un total. |
| Élevée · `titre_pc_actualise` | moteur_pc.py 355–366 | Le titre du Dell Latitude du premier tableau à 80 € se termine désormais par « pour pièces ». La relecture garde le titre initial et retourne une alerte à 93,30 € de marge. Avec le titre actuel, l’évaluation exclut le PC. | Évaluer le titre de la fiche et suspendre l’alerte si le changement rend l’offre risquée. |
| Moyenne · `memtest_sans_erreur` | ram.py 91–93, 261–264 | Le kit DDR5 à 40 € est exclu comme « Barrette en panne » pour « Testées, 0 erreur sur MemTest86. ». | Accepter ce résultat de test. Traiter le zéro explicite aussi quand le nombre d’erreurs précède le nom de l’outil. |

## SSD

Le titre de base est « SSD Samsung NVMe 1 To ». Douze annonces fictives de la classe `nvme 1000` à 120 € donnent une valeur apprise de 90 € par disque. Le port est de 3,50 €.

| Gravité et test | Fichier et lignes | Cas et résultat observé | Attendu et correction proposée |
|---|---|---|---|
| Critique · `voies_pci_express` | ssd.py 76–82, 184–187 et moteur_ssd.py 93–96 | Le suffixe « PCI Express x4 » à 120 € est lu comme quatre disques. Valeur de 334,80 €, marge de 204,60 €. | Compter un seul disque. Reconnaître la forme longue de PCI Express avant de chercher les multiplicateurs de lot. |
| Critique · `disque_vendu_individuellement` | moteur_ssd.py 93–96, 141–153 | Suffixe « - lot de 4 » à 120 € avec « Prix par disque, un seul SSD inclus. ». La valeur reste celle des quatre disques, soit 334,80 €, avec 204,60 € de marge. | Valoriser un disque ou suspendre le calcul. Déterminer ce que couvre le prix à partir de la description avant d’appliquer le multiplicateur. |
| Élevée · `sante_nulle` | ssd.py 191–195 et moteur_ssd.py 163–179 | À 40 €, « Santé 0 %. » devient une santé inconnue. Le disque passe sans exclusion avec 43,80 € de marge. | Conserver zéro comme mesure valide. Le seuil existant de 60 % doit alors exclure le disque. |
| Élevée · `ecriture_impossible` | ssd.py 60–66, 232–234 et moteur_ssd.py 174–177 | À 40 €, « Impossible d’écrire sur le disque. » passe sans exclusion, avec 43,80 € de marge. | Exclure le disque. Ajouter les formulations d’échec en écriture au diagnostic de panne. |

## Prix appris sur les ventes

Chaque test commence avec 14 ventes de « SSD Samsung NVMe 1 To », sept à 60 € et sept à 100 €. La quinzième annonce, vue à 80 € pour un seul disque, est relue comme vendue. Elle fait franchir le seuil de 15 ventes. Les prix ci-dessous sont ceux de `ventes.prix_vendu` après la décote de 8 %.

| Gravité et test | Fichier et lignes | Cas et résultat observé | Attendu et correction proposée |
|---|---|---|---|
| Critique · `vente_devenue_un_lot` | ventes.py 159–168, 180–186 | Le titre se termine désormais par « - lot de 3 » à 210 €. Ce total entre dans la série des disques seuls. Le prix appris atteint 92 €. | Écarter cette vente modifiée ou recalculer la quantité. Avec un prix unitaire confirmé de 70 €, le contrôle témoin donne 64,40 €. |
| Élevée · `vente_disque_en_panne` | ventes.py 180–186, 235–242 | Prix inchangé à 80 €, description « En panne, vendu pour pièces. ». Le disque fait passer le prix appris à 73,60 €. | Rester à 14 ventes comparables, sans prix fiable. Refaire le diagnostic de panne sur la fiche finale et exclure cette observation du calcul. |
| Critique · `vente_prix_fictif` | ventes.py 159–168, 180–186 | Nouveau prix de 200 €, description « Ne pas acheter, prix fictif. ». Le rapport de prix de 2,5 est admis. Le prix appris atteint 92 €. | Rester à 14 ventes comparables, sans prix fiable. Appliquer le contrôle de prix fictif au titre et à la description avant de retenir la vente. |

## Lecture des pages

| Gravité et test | Fichier et lignes | Cas et résultat observé | Attendu et correction proposée |
|---|---|---|---|
| Élevée · `blocage_avec_balise` | vinted.py 39–40, 119–122 | Avec `<h1><span>Ta session a été bloquée</span></h1>`, `blocage_explicite` renvoie faux. | Reconnaître le blocage explicite pour imposer la reprise manuelle. Lire le texte des titres en ignorant les balises internes et en normalisant les espaces. |
| Critique · `montant_dans_le_titre` | vinted.py 183–187, 224–235 | Attribut `alt` égal à « RAM DDR5, 15 €, marque: Crucial, état: Très bon état, 120.00 €, 126.70 € ». Le premier montant est pris pour le prix. Résultat de 15 € et 16,45 € protection comprise. | Lire 120 € et 126,70 €. Ancrer les montants à la fin de la chaîne et conserver « 15 € » dans le titre. |
| Élevée · `prix_illisible` | vinted.py 342–345 et moteur_ram.py 310–325 | Kit DDR5 en cache à 40 €, fiche disponible avec `price="?"`. Le lecteur renvoie un prix inconnu. Le moteur reprend les 40 € et retourne une alerte sans doute signalé, marge de 283,80 €. | Suspendre l’alerte ou afficher « à vérifier ». Exiger un prix actuel lisible avant de confirmer la marge. |
| Élevée · `fiche_tronquee` | vinted.py 320–335 et nego.py 229–243 | Page portant `/_next/static/`, interrompue en plein JSON-LD après `{"@type":"Product","offers":`. La fiche vaut `None`. La proposition 42 tout juste ouverte est renvoyée avec le message 7 à retirer. | Conserver la proposition ouverte. Signaler une erreur de page temporaire si le bloc produit est interrompu, puis réessayer plus tard. |

## Alertes éclair

Le salon fictif 7 reçoit l’annonce PC 42 à 80 €, sans destinataire privé.

| Gravité et test | Fichier et lignes | Cas et résultat observé | Attendu et correction proposée |
|---|---|---|---|
| Élevée · `doublon_pendant_la_mise_a_jour` | eclair.py 50–60, 87–95 | Une seconde demande de lancement pour le même identifiant arrive pendant la modification du premier message. Le salon reçoit deux envois. | Un seul envoi. Garder l’identifiant réservé pendant toute la modification et le libérer à la fin. |
| Élevée · `eclair_disparu_avant_confirmation` | eclair.py 87–95, 100–103 | L’unique message est supprimé avant la mise à jour. Discord simulé renvoie 404 et `completer` renvoie tout de même vrai. | Renvoyer faux pour permettre l’alerte complète de secours. Vérifier le résultat de la modification du message du salon avant d’annoncer le succès. |
