# C7 · Argent et données

**Priorité immédiate** — AUTOCOP a inscrit un ordre de 46,20 € et demandé le paiement simulé malgré un blocage en cours. La sauvegarde a validé une copie impossible à restaurer. Le service a demandé l’arrêt de trois programmes étrangers.

Les 36 cas ci-dessous correspondent aux méthodes de `chasseur-iphone/tests_revue2_codex.py`. Ajouter `test_` devant les noms indiqués. Chaque test porte `@unittest.expectedFailure`. Sans ce marqueur en mémoire, les 36 assertions échouent, sans erreur d’exécution. Les numéros de ligne désignent les fichiers de `chasseur-iphone/` lus pendant la revue.

Les essais utilisent des bases et des dossiers jetables. Le navigateur, Discord et les processus sont simulés. Aucune connexion, aucun paiement réel, aucun lancement de service. Sous Windows, la boucle standard d’asyncio se bloque dans la création de sa paire de sockets. Pour les essais locaux, le lanceur en mémoire utilise une boucle sans sockets.

## AUTOCOP

L’annonce 42 a pour titre « Kit RAM DDR5 32 Go 2x16 Go DIMM ». Prix 40 €, total protégé 42,70 €, port 3,50 €, bon état, 12 avis à 4,9/5. Les deux premiers tests simulent le parcours de commande avec « Fonctionnent parfaitement. ». Les cinq suivants mesurent la décision `admissible` sur l’évaluation RAM.

| Gravité et test | Fichier et lignes | Cas et résultat observé | Attendu et correction proposée |
|---|---|---|---|
| Critique · `session_bloquee_pendant_la_lecture` | autocop.py 439–440, 546–564, 597–603 | Le signal global de blocage passe à vrai pendant la lecture de la fiche. Le simulateur reçoit « Acheter », puis 4 620 centimes. Le verrou est inscrit. | Aucun clic ni ordre. Relire le signal avant « Acheter », avant le verrou et avant le paiement. |
| Critique · `mode_calme_pendant_le_recapitulatif` | autocop.py 455–456, 585–603 | Le mode calme est activé pour dix minutes au premier contrôle du total. Ordre enregistré et paiement demandé pour 46,20 €. | S’arrêter au récapitulatif. Refaire le contrôle du mode calme avant de réserver le quota et de payer. |
| Critique · `kit_remplace_par_une_autre_ram` | autocop.py 161–163, 546–552 | La fiche dit « RAM DDR5 16 Go SO-DIMM », « Fonctionne parfaitement. ». Les deux titres passent séparément malgré le changement de capacité et de format. | Exiger la concordance du type, du format, du nombre et de la capacité entre l’alerte et la fiche. Sinon passer en manuel. |
| Critique · `une_des_deux` | autocop.py 70–74, 133–135 | « Une des 2 barrettes fonctionne. » est admissible. | Refuser l’automatisme dès qu’une partie du lot est seule déclarée fonctionnelle. Reconnaître « une des … ». |
| Critique · `capacite_partiellement_utilisable` | autocop.py 73, 137–143 | « 16 Go fonctionnels sur les 32 Go » est admissible. | Détecter la fraction malgré l’adjectif et l’article entre les capacités. Exiger une vérification manuelle. |
| Élevée · `nombre_contradictoire` | autocop.py 76–79, 136–143 | « Neuves, 4 barrettes de 16 Go » passe pour le kit de deux. | Comparer aussi « 4 barrettes de 16 Go » avec le nombre d’unités et le total du titre. |
| Élevée · `pc_neuf_ne_prouve_rien_sur_la_ram` | autocop.py 81, 90–98 | « Achetées pour un PC neuf » suffit à autoriser l’automatisme. | Exiger une preuve portant sur les barrettes. Écarter « neuf » quand il qualifie le PC. |

## Sauvegarde et restauration

La photo fictive `Brouillons/42/photo.jpg` contient initialement `photo A`. Pour les deux essais de rotation, la limite est ramenée à une copie.

| Gravité et test | Fichier et lignes | Cas et résultat observé | Attendu et correction proposée |
|---|---|---|---|
| Critique · `photo_corrompue_de_meme_taille` | sauvegarde.py 80–86, 121–123, 211–213 | La photo mutualisée devient `photo B` sans changer de longueur. La source est intacte. La sauvegarde suivante réussit, puis sa restauration échoue avec « Photo abîmée ». | Vérifier l’empreinte avant réutilisation. Recopier depuis l’original intact ou refuser la nouvelle archive avant rotation. |
| Critique · `base_vide_acceptee` | sauvegarde.py 108–111, 197–208 | Un ZIP contenant seulement une entrée `donnees.db` de zéro octet est restauré avec succès. Le fichier obtenu est vide. | Refuser avant création du dossier final. Vérifier la taille et la présence de tables métier en plus de l’intégrité SQLite. |
| Élevée · `dossier_inaccessible_oublie` | sauvegarde.py 61–67, 164–175 | Accès refusé au parcours de `Brouillons/42`. La sauvegarde réussit avec `fichiers={}` et `manquants=[]`. | Fournir un gestionnaire `onerror` à `os.walk`. Arrêter la copie ou inscrire le dossier inaccessible dans le manifeste. |
| Élevée · `restauration_incomplete_sans_avertissement` | sauvegarde.py 172–180, 197–218 | Lecture de la photo refusée. La sauvegarde la signale dans `manquants`, puis la restauration rend un dossier sans photo et sans avertissement. | Refuser par défaut la restauration incomplète en listant les absents. Prévoir une option explicite de récupération partielle. |
| Élevée · `deux_copies_dans_la_meme_seconde` | sauvegarde.py 152–154, 176 | Deux copies « auto » le 24/12/2026 à 10 h 00 min 00 s. Restaurer la première rend `photo B` au lieu de `photo A`. | Réserver un nom unique par copie, y compris pour le fichier temporaire, et conserver l’ordre chronologique. |
| Élevée · `archive_etrangere_a_la_rotation` | sauvegarde.py 129–134 | Une copie manuelle efface `2024-factures.zip`, qui contient uniquement `facture.txt`. | Conserver ce fichier. Limiter la rotation aux archives reconnues du projet. |
| Élevée · `delai_apres_derniere_reference` | sauvegarde.py 32, 137–147 | Une photo datée de 61 jours disparaît dès que la dernière archive qui la cite sort de la rotation. | Accorder les 60 jours annoncés à partir de la perte de la dernière référence. Mémoriser cette date. |
| Moyenne · `photo_partielle_disque_plein` | sauvegarde.py 83–85, 177–178 | Disque plein après trois octets d’une nouvelle photo. La bonne copie reste restaurable, mais le fichier photo `.partiel` reste sur disque. | Supprimer le temporaire de la photo dans un bloc `finally`, y compris si l’écriture échoue. |

## Arrêt du service

Le fichier `bot.pid` jetable indique 4242. Pour chacune des trois commandes fictives, `arreter_ancien` a demandé `taskkill /F /PID 4242` au substitut de `subprocess`. Dans les trois cas, il faut laisser le processus tourner.

| Gravité et test | Fichier et lignes | Commande reproduite, chemins abrégés | Correction proposée |
|---|---|---|---|
| Critique · `script_cite_en_argument` | service.py 38–44 | `python.exe comparer.py "<projet>/discord_brouillons_seuls.py"` | Analyser les arguments Windows et vérifier le script effectivement exécuté. Ici, c’est `comparer.py`. |
| Critique · `autre_installation` | service.py 38–44 | `pythonw.exe -X utf8 "<autre>/discord_brouillons_seuls.py"` | Comparer le chemin absolu normalisé du script à celui de cette installation. |
| Critique · `editeur_dans_un_dossier_python` | service.py 38–44 | `"<racine>/Python/editeur.exe" "<projet>/discord_brouillons_seuls.py"` | Contrôler le nom de l’exécutable du processus. Un répertoire nommé Python suffit aujourd’hui à valider l’éditeur. |

## iPhone et moteur

Sauf indication contraire, l’iPhone 13 fictif coûte 80 €, avec 4,70 € de protection et 5 € de port. Les valeurs de revente fictives sont 200 € pour le 13 et 350 € pour le 13 Pro. Une annonce « acceptée » a un motif d’exclusion vide dans `evaluer`.

| Gravité et test | Fichier et lignes | Cas et résultat observé | Attendu et correction proposée |
|---|---|---|---|
| Élevée · `blocage_dans_le_titre_actualise` | moteur.py 742–751, 1031–1033 | Titre initial « iPhone 13 », fiche « iPhone 13 bloqué iCloud », description « RAS ». Annonce acceptée à +110,30 €. | Exclure la fiche. Réanalyser aussi son titre actuel pour les risques et les blocages. |
| Élevée · `zero_avec_douze_avis` | moteur.py 723–730, 805–806 | « En parfait état », 12 avis, note 0/5. Annonce acceptée malgré le seuil de 2,5. | Appliquer le seuil à zéro dès qu’il existe des avis. Conserver le traitement distinct des vendeurs sans avis. |
| Élevée · `cotisations_avant_initialisation_du_crm` | moteur.py 577, 586–597 | Base sans table `crm_fiche`, taux fictif de 12,3 %, achat 50 €, vente entière 100 €, frais 2 €. La vente et le bilan donnent 48 €. | Les deux doivent donner 35,70 €. Utiliser les frais complets déjà calculés pour une vente entière sans CRM. |
| Élevée · `compte_impossible_a_retirer` | analyse.py 304–305, 329 | « Je ne peux plus déconnecter mon compte iCloud. » reste accepté, même avec la règle d’exclusion obligatoire des blocages. Le test désactive le filtre facultatif des risques. | Classer le compte comme bloqué. Reconnaître « ne peux plus » devant le verbe de retrait. |
| Élevée · `eau_apres_negation` | analyse.py 62–75, 257–259 | « Pas de boîte mais il a pris l’eau » est accepté sans risque. | Signaler le dégât des eaux. Arrêter la portée de la négation à la conjonction « mais ». |
| Élevée · `prix_fictif_suivi_du_vrai_prix` | analyse.py 528–531 | « Ne pas acheter. Le vrai prix est 300 euros. » est accepté à 80 €. | Exclure ce faux prix. Reconnaître la consigne autonome terminée par un point. |
| Élevée · `protection_ne_signifie_pas_pro` | analyse.py 16, 23–35 | « iPhone 13 protection offerte », description « RAS », devient un 13 Pro. Marge calculée de 260,30 € au lieu de 110,30 €. | Exiger une fin de variante valide après « Pro » pour garder le modèle 13. |
| Élevée · `stockage_icloud` | analyse.py 19–20, 48–52 | « iPhone 13 128 Go. iCloud 1 To offert » donne 1 024 Go. | Retenir les 128 Go du téléphone. Écarter les capacités rattachées à un forfait en ligne avant de privilégier les téraoctets. |
| Élevée · `batterie_sous_la_moitie` | analyse.py 559–568 | « Santé de la batterie : 47 % » donne une santé inconnue et zéro réparation. | Compter les 20 € de batterie du barème ou suspendre l’estimation. Traiter les valeurs explicites sous 50 % séparément du niveau de charge. |
| Moyenne · `garantie_encore_valable` | analyse.py 311, 313 | « iCloud déconnecté et encore sous garantie. » déclenche un blocage iCloud. | Accepter cette annonce. Rattacher « encore » à la garantie et respecter la déconnexion explicite. |

## Ordinateurs

Les portables sont des « Dell Latitude i5-10210U » à 80 €. Le moteur PC est évalué sur une base sans historique de prix.

| Gravité et test | Fichier et lignes | Cas et résultat observé | Attendu et correction proposée |
|---|---|---|---|
| Élevée · `carte_graphique_absente` | pc.py 335–337, 544–547 | « Tour gamer i5-10400F vendue sans RTX 3080 » à 180 €, description vide. Marge de +425,30 €. Le témoin « Tour gamer i5-10400F » donne −44,70 €. | Écarter la carte ou suspendre l’estimation. Reconnaître « sans » suivi directement de sa référence. |
| Élevée · `carte_mere_et_chargeur` | pc.py 451, 510–516 | « Carte mère en panne, vendu sans chargeur. » laisse seulement 16 € de chargeur et +77,30 € de marge. | Exclure pour panne de carte mère. Reconnaître « en panne » et conserver le risque générique quand seul un accessoire manque. |
| Élevée · `bios_protege` | pc.py 446–447 | « Le BIOS est protégé par un code que je ne connais pas. » passe à +93,30 €. | Exclure la machine. Reconnaître la protection du BIOS par un code inconnu. |
| Élevée · `batterie_gonflee` | pc.py 423–426, 440–461 | « Batterie gonflée, le pavé tactile se soulève. » passe sans réparation à +93,30 €. | Suspendre l’estimation et signaler le risque lié au gonflement de la batterie. |
| Moyenne · `bios_deverrouille` | pc.py 446–447 | « BIOS déverrouillé, tous les menus sont accessibles. » est exclu pour mot de passe BIOS. | Accepter la machine. Exiger un début de mot avant « verrou » pour ignorer « déverrouillé ». |
| Moyenne · `refroidissement_liquide` | pc.py 448 | « Tour gamer i5-10400F », « Fonctionne parfaitement, refroidissement liquide AIO neuf. » est exclue pour dégât des eaux. | Accepter la tour. Écarter la mention technique « refroidissement liquide » du motif de dégât des eaux. |

## Alertes Discord

Le salon fictif 7 reçoit « Annonce 42 ». Une seule relance est prévue, avec une attente ramenée à zéro.

| Gravité et test | Fichier et lignes | Cas et résultat observé | Attendu et correction proposée |
|---|---|---|---|
| Élevée · `accuse_de_reception_perdu` | envoi.py 18–25, 38–44 | Le salon enregistre le message puis la réponse expire. Le second appel crée une seconde livraison dans le simulateur qui déduplique par `nonce`. | Une seule livraison. Générer un `nonce` par alerte et par destinataire avant la boucle et le réutiliser à chaque tentative. |
| Élevée · `limitation_temporaire` | envoi.py 21–28 | Le premier envoi remonte une exception HTTP 429 avec `Retry-After: 0`. Le second aurait réussi. Résultat obtenu `[None]`, sans deuxième essai. | Réessayer dans la limite prévue en respectant le délai du 429. Conserver l’arrêt immédiat pour les refus définitifs. |
