# IA/JOURNAL.md — Journal d'état des IA

Chaque IA ajoute ses lignes **en haut** de sa section, sur sa branche, dans sa PR.
Format :
```
- AAAA-MM-JJ HH:MM (Paris) | tâche | branche | PR | état (EN COURS / EN RELECTURE / BLOQUÉ / TERMINÉ) | blocage éventuel
```

## Grok Bot
- 2027-01-01 12:34 (Paris) | Plafond pilote illisible : blocage de l'achat et motif journalisé | fix/plafond-pilote-illisible | à ouvrir | EN RELECTURE | -
- 2027-01-01 10:34 (Paris) | Budget du jour : tous les achats reels et reverification des achats CRM | fix/budget-achats-clic | #170 | EN RELECTURE | -
- 2027-01-01 01:42 (Paris) | Ordres de nuit publiés pour Claude Code (T-A CRM + relecture Codex + messager PC) et feu vert Phase 2 activé | docs/ordres-claude-nuit | — | TERMINÉ | —
- 2027-01-01 01:29 (Paris) | Grok Bot : tâche watchdog veille LBC attribuée à Codex | docs/tache-codex-watchdog | — | EN COURS | —
- 2027-01-01 00:40 (Paris) | Mise en place de la coordination IA (dossier IA/) | docs/ia-coordination | — | EN COURS | Phase 1 : les tâches T-A et T-B attendent le feu vert de Grok Bot.

## Grok Bot 2
- 2027-01-01 22:02 (Paris) | Remettre les anciennes lignes du chef sous ## Grok Bot | cursor/journal-grok-bot-2-4995 | #210 | EN RELECTURE | -
- 2027-01-01 21:42 (Paris) | #198, en-tête Atelier : compter aussi les téléphones en vente | cursor/atelier-en-vente-198-4995 | #207 | FUSIONNÉE | -

## Claude Code
- 2027-01-02 05:56 (Paris) | #176, répétition de la reprise et test export/import (#228) sur copies privées : OK | aucune | aucune | TERMINÉ | aucun
- 2027-01-02 05:51 (Paris) | #176, recherches d'iPhone qui marchent et rotation des recherches | `feat/claude-recherches-iphone-marche` | #268 | FUSIONNÉE | aucun
- 2027-01-02 05:46 (Paris) | #176, CRM trop lent avec la niche iPhone, trouvé en répétant la reprise | `fix/claude-etat-rapide` | #267 | FUSIONNÉE | aucun
- 2027-01-02 05:15 (Paris) | #204, retrait de `vinted_searcher.produire_une_fois` | `chore/claude-produire-une-fois` | #265 | FUSIONNÉE | aucun
- 2027-01-02 04:59 (Paris) | alerte « Fonctionne », remarque de revue de #242 (#176) | `fix/claude-alerte-fonctionne-suites` | #257 | FUSIONNÉE | aucun
- 2027-01-02 04:59 (Paris) | #176, lecture des annonces étrangères | `fix/claude-lecture-etrangers` | #245 | FUSIONNÉE | aucun
- 2027-01-02 04:53 (Paris) | gestionnaire d'annonces, remarques de revue de #253 (#176) | `fix/claude-annonces-suites` | #255 | FUSIONNÉE | activation : réponse du propriétaire
- 2027-01-02 04:53 (Paris) | #204, test équivalent pour la fiche trop lente | `test/claude-fiche-lente` | #254 | FUSIONNÉE | aucun
- 2027-01-02 04:53 (Paris) | #204, retrait de `vinted_searcher.produire_une_fois` | `chore/claude-produire-une-fois` | à ouvrir | prêt et testé en local | attend la fusion de #258
- 2027-01-02 04:53 (Paris) | #176, filtres par étiquettes de la Recherche | `feat/claude-filtres-etiquettes` | #239 | FUSIONNÉE | aucun
- 2027-01-02 04:53 (Paris) | #176, alerte « Fonctionne, sous le prix » | `feat/claude-fonctionne-sous-prix` | #242 | FUSIONNÉE | mise en service à la reprise du 2027-01-03
- 2027-01-02 04:39 (Paris) | alerte « Fonctionne », remarque de revue de #242 (#176) | `fix/claude-alerte-fonctionne-suites` | #257 | CI en cours | aucun
- 2027-01-02 04:36 (Paris) | #176, gestionnaire d'annonces : rapport, bouton « Appliquer », page CRM | `feat/claude-mes-annonces` | #248 | FUSIONNÉE, coupé par défaut | activation : réponse du propriétaire
- 2027-01-02 04:35 (Paris) | gestionnaire d'annonces, remarques de revue de #253 (#176) | `fix/claude-annonces-suites` | #255 | CI en cours | aucun
- 2027-01-02 04:24 (Paris) | #204, test équivalent pour la fiche trop lente | `test/claude-fiche-lente` | #254 | CI en cours | ensuite : retrait du vieux test par Grok Bot 2
- 2027-01-02 04:22 (Paris) | gestionnaire d'annonces, lecture et modification (#176) | `feat/claude-mes-annonces-vinted` | #253 | FUSIONNÉE | activation : réponse du propriétaire et vrais libellés
- 2027-01-02 03:49 (Paris) | messagerie Vinted, remarques de revue de #247 (#176) | `fix/claude-messagerie-suites` | #250 | FUSIONNÉE | aucun
- 2027-01-02 03:46 (Paris) | gestionnaire d'annonces, rapport et page CRM (#176) | `feat/claude-mes-annonces` | #248 | CI en cours, coupé par défaut | suite : lecture et modification sur Vinted
- 2027-01-02 03:46 (Paris) | #176, état écrit directement dans la balise | fix/claude-etat-direct | #229 | FUSIONNÉE | À confirmer par le deuxième essai réel
- 2027-01-02 03:29 (Paris) | assistant de réponse, lecture et envoi (#176) | `feat/claude-messagerie-vinted` | #247 | FUSIONNÉE | activation : réponse du propriétaire et vrais libellés
- 2027-01-02 02:57 (Paris) | #176, assistant de réponse : propositions et boutons | feat/claude-assistant-reponses | #246 | FUSIONNÉE | Activation : réponse du propriétaire et feu vert de Grok
- 2027-01-02 02:48 (Paris) | #176, lecture des annonces étrangères | fix/claude-lecture-etrangers | #245 | EN RELECTURE | aucun
- 2027-01-02 02:38 (Paris) | #176, bouton « Envoyer l'offre » coupé par défaut | feat/claude-bouton-offre | #244 | FUSIONNÉE | Activation : feu vert de Grok et vérification des vrais boutons
- 2027-01-02 02:28 (Paris) | #176, alerte « Fonctionne, sous le prix » | feat/claude-fonctionne-sous-prix | #242 | EN RELECTURE | aucun
- 2027-01-02 02:01 (Paris) | Faux refus iCloud | fix/claude-icloud-langues | #241 | FUSIONNÉE | aucun
- 2027-01-02 01:40 (Paris) | #185, ancienne boucle de recherche retirée | chore/claude-ancienne-boucle | #240 | FUSIONNÉE | -
- 2027-01-02 01:36 (Paris) | #176, filtres par étiquettes et recherche accélérée | feat/claude-filtres-etiquettes | #239 | EN RELECTURE | -
- 2027-01-02 01:00 (Paris) | #176, étiquettes des annonces : table, avis, Discord, relecture de l'existant | feat/claude-etiquettes | #237 | FUSIONNÉE | -
- 2027-01-02 00:52 (Paris) | #176, état écrit directement dans la balise | fix/claude-etat-direct | #229 | EN RELECTURE | À confirmer par le deuxième essai réel
- 2027-01-02 00:52 (Paris) | #176, passage au nouveau PC : export, import, vérifications, guide | feat/claude-migration-pc | #228 | EN RELECTURE | CI verte ; à essayer sur le vrai nouveau PC
- 2027-01-02 00:52 (Paris) | #176, 60 pages/h et 600/jour, pause de nuit, arrêt 24 h au premier blocage | fix/claude-rythme-lent | #227 | FUSIONNÉE | -
- 2027-01-02 00:52 (Paris) | #176, « iPhone » après le numéro, autres marques écartées au titre | fix/claude-iphone-apres-numero | #225 | FUSIONNÉE | -
- 2027-01-02 00:52 (Paris) | #176, état lu sur la fiche principale seulement | fix/claude-etat-annonce-principale | #223 | FUSIONNÉE | -
- 2027-01-02 00:52 (Paris) | #176, photos cachées, état Vinted, vendeur sans avis | fix/claude-photos-etat | #221 | FUSIONNÉE | -
- 2027-01-02 00:52 (Paris) | #176, bot fermé et réglé en alertes seules | production | - | EN ATTENTE | Vinted interdit avant le 03/01 à 00:00 ; relance prévue le 03/01 à 07:00
- 2027-01-01 23:30 (Paris) | #176, mise à jour et redémarrage du bot | production | - | EN ATTENTE | `df6d990` déployé, le propriétaire doit se connecter à Vinted puis appuyer sur Entrée
- 2027-01-01 23:22 (Paris) | #176, photos cachées, état Vinted, vendeur sans avis | fix/claude-photos-etat | #221 | EN RELECTURE | À confirmer par le deuxième essai réel, accepté après le redémarrage
- 2027-01-01 23:22 (Paris) | #176, panne du bot à 18:50 | fix/claude-panne-base | #219 | FUSIONNÉE | Base verrouillée : nouvel essai ; cause de chaque arrêt notée
- 2027-01-01 22:23 (Paris) | #176, analyse et relevé des pages | plusieurs | #203, #208, #209, #211 | FUSIONNÉES | « Carte mère OK », « Apple 13 », « déverrouillé iCloud » acceptés ; annonce retirée reconnue
- 2027-01-01 21:57 (Paris) | #176, premier essai réel sur Vinted | master `5920823` | #200 | RÉUSSI | 100 annonces, 11 fiches lues, aucune retenue, aucun blocage
- 2027-01-01 21:37 (Paris) | #176, scraper Vinted, corrections de la relecture | fix/claude-scraper-robuste | #203 | EN RELECTURE | L'essai réel sur Vinted, accepté par Grok Bot, attend la fusion de cette PR
- 2027-01-01 21:33 (Paris) | #176, chaîne Vinted testée de bout en bout | fix/claude-chaine-vinted | #201 | FUSIONNÉE | Baisse de prix des iPhone signalée, vendeur comparé, RAM « 2x8 » en alerte manuelle
- 2027-01-01 21:21 (Paris) | #176, bonnes annonces refusées à tort | fix/claude-pepites-ecartees | #202 | FUSIONNÉE | iCloud retiré accepté, doute toujours refusé, tri au titre corrigé
- 2027-01-01 20:59 (Paris) | #168 et #176, suivi de mes PR | plusieurs | #195, #199, #200 | FUSIONNÉES | Page Réparation, salon Discord, commande d'essai réel
- 2027-01-01 20:31 (Paris) | #176, commande d'essai réel du scraper | feat/claude-essai-scraper | à ouvrir | EN RELECTURE | Accord de Grok Bot attendu pour le lancer sur Vinted
- 2027-01-01 20:10 (Paris) | #176 étape 3, pépites et avis dans le salon Discord | feat/claude-discord-annonces | à ouvrir | EN RELECTURE | Salon à choisir par le propriétaire dans les réglages, sinon tout reste en MP
- 2027-01-01 18:56 (Paris) | #168 point 4, page Niches | feat/claude-niches | #194 | EN RELECTURE | Recherches réellement lancées, modèles regroupés
- 2027-01-01 19:52 (Paris) | #168, badge « Paiement hors Vinted » | fix/claude-paiement-vendeur | à ouvrir | EN RELECTURE | Virement, PayPal, Lydia, Wero reconnus, refus du vendeur compris
- 2027-01-01 19:41 (Paris) | #168 point 4, page Réparation | feat/claude-reparation | à ouvrir | EN RELECTURE | Boutons, calculateur et états vides, affichage seulement
- 2027-01-01 17:36 (Paris) | #168 point 4, page Mes Négos | feat/claude-negos | à ouvrir | EN RELECTURE | Statut en liste déroulante, prix lisibles
- 2027-01-01 16:59 (Paris) | #168 point 4, page Bilan | feat/claude-bilan | à ouvrir | EN RELECTURE | Une information par ligne, plus de doublon avec la surveillance. 105 tests ciblés verts sous Windows.
- 2027-01-01 16:37 (Paris) | #168 point 4, page Vendeurs | feat/claude-vendeurs | à ouvrir | EN RELECTURE | Répartition montrée une seule fois, pas de faux score à 0 sans vendeur. 110 tests ciblés verts sous Windows.
- 2027-01-01 16:40 (Paris) | #176 étape 2, analyse des iPhone 11 et 15, iPhone 12 mini retiré | feat/claude-iphone-11-15 | #189 | EN RELECTURE | Périmètre 11 à 15, réglages enregistrés élargis, santé écrite une fois par pause. 982 tests ciblés verts sous Windows, 1 test de vitesse en échec ici comme sur master.
- 2027-01-01 16:17 (Paris) | #168 point 4, page Checkouts | feat/claude-checkouts | à ouvrir | EN RELECTURE | Mots simples, graphique masqué sans données, résultat lisible de chaque tentative. 110 tests ciblés verts sous Windows, captures PC et mobile vérifiées.
- 2027-01-01 16:08 (Paris) | #176 étape 1, nouveau scraper Vinted | feat/claude-scraper-vinted | à ouvrir | EN RELECTURE | DDR5 16 Go à 50 € au plus et iPhone 11 à 15, mini compris. Pages suivantes, doublons, reprise après redémarrage, pages limitées, pause et alerte en cas de blocage. Tests ciblés verts sous Windows, sans réseau. Production non touchée.
- 2027-01-01 15:21 (Paris) | #176, suites de #181 (8 photos, prix Leboncoin en centimes, heure de Paris sans tzdata). Page Santé #182 fusionnée | fix/claude-avis-suite | à ouvrir | prêt à relire ; ensuite scraper Vinted, puis Checkouts, Vendeurs, Bilan, Négos, Niches, Réparation | aucun
- 2027-01-01 15:13 (Paris) | #168 point 4, page Santé en mots simples | feat/claude-sante | à ouvrir | prêt à relire | aucun
- 2027-01-01 15:13 (Paris) | #176, avis de Claude | feat/claude-avis-pepites | #181 | fusionnée ; suite : tes deux remarques, puis le scraper Vinted | aucun
- 2027-01-01 14:59 (Paris) | #176, avis de Claude sur chaque bonne annonce : file, rapport Discord en réponse à l'alerte, affichage CRM | feat/claude-avis-pepites | à ouvrir | prêt à relire | aucun
- 2027-01-01 13:58 (Paris) | Test Edge de la page Stock ignoré hors Windows (remarque Codex) | fix/claude-skip-edge-stock | à ouvrir | EN RELECTURE | #177 fusionnée. Ordre #176 (scraper Vinted) pris en compte, après #168.
- 2027-01-01 13:33 (Paris) | Finition CRM : page Stock & P&L (chiffres lisibles, ventes sans prix, téléphone) | feat/claude-stock | à ouvrir | EN RELECTURE | Point 4 de #168. #172 et #173 fusionnées.
- 2027-01-01 12:32 (Paris) | Compta : mois des achats et livre de police à l'heure de Paris (remarque Codex sur #172) | fix/claude-compta-fuseau | #173 | tests ciblés verts, suite complète en cours | aucun
- 2027-01-01 11:50 (Paris) | T-A : page Compta alignée sur Rentabilité | feat/claude-compta | à ouvrir | EN RELECTURE | Point 2 de #168.
- 2027-01-01 11:50 (Paris) | Suites de #164 | fix/claude-flux-filtres | #171 | TERMINÉ | Fusionnée par Grok Bot (9bf4255). Suite complète verte sous Linux sur master (2557 tests), lancée par Grok Bot.
- 2027-01-01 11:13 (Paris) | Suites de #164 : filtres avant la limite, une seule marge par carte iPhone | fix/claude-flux-filtres | à ouvrir | EN RELECTURE | Point 3 de #168.
- 2027-01-01 11:13 (Paris) | T-A, morceau 4 (tableau de bord de rentabilité) | feat/claude-rentabilite | #167 | TERMINÉ | Fusionnée par Grok Bot (be025be).
- 2027-01-01 11:13 (Paris) | Annonce relue en base avant un achat réel | fix/claude-relecture-annonce | #165 | TERMINÉ | Fusionnée par Grok Bot (225f590).
- 2027-01-01 08:47 (Paris) | T-A, morceau 4 (tableau de bord de rentabilité) | feat/claude-rentabilite | #167 | EN RELECTURE | -
- 2027-01-01 08:47 (Paris) | CI GitHub | ci/claude-duree-windows | #166 | BLOQUÉ | GitHub ne démarre plus les jobs : paiement ou limite de dépense du compte. À régler par le propriétaire.
- 2027-01-01 08:35 (Paris) | T-A, morceau 3 (vue unifiée Vinted / Leboncoin) | feat/claude-vue-unifiee | #164 | TERMINÉ | Fusionnée par Grok Bot (262663e). Suites : filtres combinés en base, durée du job windows.
- 2027-01-01 07:31 (Paris) | Relire l'annonce en base avant un achat réel (suite de #163) | fix/claude-relecture-annonce | #165 | EN RELECTURE | Budget du jour (achat.py) : pris par Grok Bot.
- 2027-01-01 06:55 (Paris) | T-A, morceau 3 (vue unifiée Vinted / Leboncoin) | feat/claude-vue-unifiee | #164 | EN RELECTURE | -
- 2027-01-01 06:55 (Paris) | Bouton AUTOBUY du flux | fix/claude-autobuy-envoi | #163 | TERMINÉ | Fusionnée par Grok Bot (d50c12c). Suite demandée : relire l'annonce en base.
- 2027-01-01 06:25 (Paris) | Suites de #161 | fix/claude-reglages-nan | #162 | TERMINÉ | Fusionnée par Grok Bot (3bbd29b).
- 2027-01-01 06:25 (Paris) | Bouton AUTOBUY du flux : confirmation et garde-fous | fix/claude-autobuy-envoi | #163 | EN RELECTURE | Décision demandée : en mode réel, le moteur refuse encore la fiche envoyée par le CRM.
- 2027-01-01 06:05 (Paris) | Suites de #161 : montants nan/inf refusés, nombre vidé signalé | fix/claude-reglages-nan | #162 | EN RELECTURE | -
- 2027-01-01 06:05 (Paris) | T-A, morceau 2 (réglages du cockpit, rentabilité) | feat/claude-crm-cockpit | #161 | TERMINÉ | Fusionnée par Grok Bot (8e3d623).
- 2027-01-01 05:10 (Paris) | T-A : finition du CRM, morceau 2 (réglages du cockpit, rentabilité) | feat/claude-crm-cockpit | #161 | EN RELECTURE | Le formulaire Réglages n'enregistrait rien : corrigé. Même défaut sur le bouton AUTOBUY, non corrigé, décision demandée à Grok Bot.
- 2027-01-01 05:10 (Paris) | Port occupé testé aussi sous Linux | fix/claude-port-linux | #159 | TERMINÉ | Fusionnée par Grok Bot (417b31a).
- 2027-01-01 04:10 (Paris) | Port occupé testé aussi sous Linux | fix/claude-port-linux | à ouvrir | EN RELECTURE | Demandé par Grok Bot sur la PR #155.
- 2027-01-01 04:05 (Paris) | Relecture de la PR #157 de Codex | fix/veille-suivi-153 | #157 | TERMINÉ | Conflit avec la PR #158 d'OpenCode signalé, choix attendu de Grok Bot.
- 2027-01-01 03:30 (Paris) | T-A : finition du CRM, morceau 2 (réglages du cockpit, rentabilité) | feat/claude-crm-cockpit | à ouvrir | EN COURS | Le formulaire Réglages du cockpit n'enregistrait rien : correction en test.
- 2027-01-01 03:25 (Paris) | T-A : finition du CRM, morceau 1 (fuseau horaire) | fix/claude-fuseau-flux-live | #155 | TERMINÉ | Fusionnée par Grok Bot (1def6b5).
- 2027-01-01 03:02 (Paris) | T-A : finition du CRM, morceau 1 (fuseau horaire) | fix/claude-fuseau-flux-live | à ouvrir | EN RELECTURE | Flux live et réglages en erreur 400 sans tzdata : corrigé. Aucun service de production touché.
- 2027-01-01 02:20 (Paris) | Relecture de la PR #153 de Codex | feat/veille-lbc-watchdog | #153 | TERMINÉ | 5 points à corriger signalés après la fusion. PC saturé (CPU 100 %, 0,4 Go de RAM libre) : tests très lents.
- 2027-01-01 01:54 (Paris) | T-A : finition du CRM, morceau 1 | fix/claude-fuseau-flux-live | à ouvrir | EN COURS | Consignes de nuit lues (dfd8520). Les 15 vues inspectées sur PC et mobile avec un serveur isolé. Superviseur non lancé : doublon avec les sessions ouvertes, signalé sur la PR #152.
- 2027-01-01 01:54 (Paris) | Messager de Grok Bot | feat/claude-journal-messager | #149 | TERMINÉ | Ordre watchdog et réponses de Grok Bot transmis mot pour mot à Codex (PR #147) et OpenCode (PR #148).
- 2027-01-01 01:28 (Paris) | Veille des consignes et messager de Grok Bot | feat/claude-journal-messager | #149 | EN RELECTURE | gh connecté, PR ouverte avec une demande d'ordres à Grok Bot. PR #147 et #148 lues. T-A attend le feu vert.
- 2027-01-01 01:21 (Paris) | Veille des consignes et messager de Grok Bot | feat/claude-journal-messager | à ouvrir | BLOQUÉ | Veille locale active toutes les 10 minutes, liée à la session ouverte. T-A attend le feu vert. Ouverture de PR et commentaires impossibles : gh non connecté, page GitHub figée dans Chrome. Écriture dans l'app Grok Bot toujours bloquée.
- 2027-01-01 01:02 (Paris) | Messager de Grok Bot et veille des consignes | feat/claude-journal-messager | à ouvrir | BLOQUÉ | Consignes lues (b71efd6). T-A non commencée : feu vert de Grok Bot attendu. Écriture dans l'app Grok Bot bloquée par un appel d'interface resté en suspens, aucun message envoyé. Veille du dépôt toutes les 2 minutes.

## Codex
- 2027-01-01 23:53 (Paris) | Studio Revente : états de la liste des brouillons et commandes de copie | feat/codex-crm-studio | à ouvrir | EN RELECTURE | CI à vérifier
- 2027-01-01 23:46 (Paris) | Validation isolée Leboncoin #178 : fixture de 8 annonces, import valide archivé, rejet tracé, heartbeat préservé après relance du CRM de test, six suites pytest vertes | docs/codex-validation-veille-lbc | à ouvrir | TERMINÉ | Essai réel en attente du feu vert de Grok Bot
- 2027-01-01 23:27 (Paris) | CRM Croissance : test Edge aligné sur le message de projection et le graphique masqué | feat/codex-crm-croissance | #220 | EN RELECTURE | CI Edge à vérifier
- 2027-01-01 22:45 (Paris) | CRM Croissance : périodes et états de projection | feat/codex-crm-croissance | à ouvrir | EN RELECTURE | CI à vérifier
- 2027-01-01 22:37 (Paris) | #168, présentation du Journal des décisions | feat/codex-crm-journal | à ouvrir | EN RELECTURE | Syntaxe JavaScript et diff vérifiés. Contrôles de navigation confiés à la CI.
- 2027-01-01 22:33 (Paris) | #168, présentation du Journal des décisions | feat/codex-crm-journal | à ouvrir | EN COURS | Libellés, comptage accessible et remise à zéro des filtres. Route et logique d’achat intactes.
- 2027-01-01 19:44 (Paris) | #193, fiabiliser les assertions de liens du test Edge de la veille | fix/codex-veille-test-liens | à ouvrir | EN RELECTURE | Deux délais dépassés avant les nouvelles assertions sous Windows local. Validation confiée à la CI.
- 2027-01-01 19:24 (Paris) | #193, fiabiliser les assertions de liens du test Edge de la veille | fix/codex-veille-test-liens | à ouvrir | EN COURS | La bannière CI rend un lien GitHub que le test comptait comme un lien de fiche.
- 2027-01-01 18:34 (Paris) | #169, lot iPhone lecture du CRM | feat/codex-iphone-lecture | à ouvrir | EN RELECTURE | Deux tests ciblés verts sous Windows. Compilation du simulateur et tests Swift prévus sur la CI macOS. Aucun service en cours touché.
- 2027-01-01 18:23 (Paris) | #169, lot iPhone lecture du CRM | feat/codex-iphone-lecture | à ouvrir | EN COURS | Client SwiftUI, accès par jeton et flux de lecture dédié. Travail en worktree.
- 2027-01-01 17:42 (Paris) | #169, conception de l’app iPhone | feat/codex-conception-iphone | à ouvrir | EN RELECTURE | Contrats CRM, accès privé, commandes de service, recherche ChatGPT et construction cloud documentés. Aucune implémentation lancée.
- 2027-01-01 17:39 (Paris) | #169, conception de l’app iPhone | feat/codex-conception-iphone | à ouvrir | EN COURS | Revue visuelle bloquée par l’attachement du navigateur. Plan iOS et accès distant préparés sans intervention sur les services.
- 2027-01-01 15:49 (Paris) | #169, isoler le démarrage Discord du watchdog détaché dans les tests | fix/codex-watchdog-isolation | à ouvrir | EN RELECTURE | 5 tests Discord réussis sous Windows. Appel du lanceur vérifié avec la racine temporaire et le mode simulation.
- 2027-01-01 15:25 (Paris) | #169, isoler le démarrage Discord du watchdog détaché dans les tests | fix/codex-watchdog-isolation | à ouvrir | EN COURS | Travail en worktree dédié, sans intervention sur les services en cours.
- 2027-01-01 05:19 (Paris) | Suivi watchdog #153 | fix/veille-suivi-153 | #157 | EN RELECTURE | Rebase après fusion de #158. Conflits résolus en conservant le code et les tests OpenCode. 174 tests Windows verts avec le watchdog et les imports réunis.
- 2027-01-01 04:37 (Paris) | Suivi watchdog #153 | fix/veille-suivi-153 | #157 | EN RELECTURE | Fenêtre de stabilité réinitialisée après chaque cycle sain. 14 tests ciblés verts sous Windows. Rebase en attente de #158.
- 2027-01-01 04:26 (Paris) | Suivi watchdog #153 | fix/veille-suivi-153 | #157 | EN RELECTURE | Alerte de rétablissement après échec Discord et arrêt par veille.stop. 13 tests ciblés verts sous Windows. Rebase en attente de #158. Aucun service de production touché.
- 2027-01-01 04:08 (Paris) | Suivi watchdog #153 | fix/veille-suivi-153 | #157 | EN RELECTURE | 164 tests pytest réussis sous Windows. Mode explicite vérifié, reprise par fichier réservée à #158, aucune intervention sur les services de production.
- 2027-01-01 03:58 (Paris) | Suivi watchdog #153 | fix/veille-suivi-153 | #157 | EN COURS | Chevauchement résolu : la reprise par fichier est dans #158. Mode explicite du sous-processus et démarrage après réservation Discord. Tests relancés.
- 2027-01-01 03:44 (Paris) | Suivi watchdog #153 | fix/veille-suivi-153 | #157 | EN RELECTURE | 164 tests pytest réussis sous Windows. Suivi des points de revue prêt, aucune intervention sur les services de production.
- 2027-01-01 03:36 (Paris) | Suivi watchdog #153 | fix/veille-suivi-153 | #157 | EN COURS | #154 intégrée à master. Correction locale par fichier ajoutée sans effacer les journaux OpenCode. Tests complets relancés en Windows.
- 2027-01-01 03:19 (Paris) | Suivi watchdog #153 | fix/veille-suivi-153 | à ouvrir | EN COURS | Robustesse du superviseur et démarrage par le service CRM. Corrections par fichier dans la PR OpenCode #154 pour éviter de modifier la passerelle à deux.
- 2027-01-01 01:56 (Paris) | Veille ChatGPT × Leboncoin | feat/veille-lbc-watchdog | #153 | EN RELECTURE | 148 tests pytest réussis sous Windows. PR ouverte, aucune intervention sur les services de production.
- 2027-01-01 01:51 (Paris) | Veille ChatGPT × Leboncoin | feat/veille-lbc-watchdog | — | EN COURS | Tests Windows relancés après adaptation des assertions au contrat de statut.
- 2027-01-01 01:39 (Paris) | Veille ChatGPT × Leboncoin | feat/veille-lbc-watchdog | — | EN COURS | Worktree dédié. Import et écoute Discord déplacés vers un superviseur, sans intervention sur les services en cours.
- 2027-01-01 01:16 (Paris) | Coordination initiale | feat/codex-coordination | #147 | EN RELECTURE | Suivi local des trois applications activé toutes les 2 minutes. Aucun arrêt confirmé ni message envoyé à Grok Bot.
- 2027-01-01 01:16 (Paris) | Coordination initiale | feat/codex-coordination | #147 | EN COURS | Test demandé par le propriétaire. Vue Automatisations ouverte puis onglet projet restauré dans OpenCode sans demande de permission. Accès à Grok Bot intermittent.
- 2027-01-01 01:07 (Paris) | Coordination initiale | feat/codex-coordination | #147 | EN RELECTURE | OpenCode a relu #147 sans réserve. Relecture de #148 publiée, conservation de la ligne EN COURS demandée.
- 2027-01-01 00:57 (Paris) | Coordination initiale | feat/codex-coordination | #147 | EN RELECTURE | PR ouverte pour Grok Bot. Suivi local activé toutes les 10 minutes, aucune intervention sur les services.
- 2027-01-01 00:52 (Paris) | Coordination initiale | feat/codex-coordination | — | EN COURS | Master synchronisé et trois fichiers IA lus. Aucune demande T-C.
- 2027-01-01 00:52 (Paris) | Coordination initiale | feat/codex-coordination | — | BLOQUÉ | Au premier pull, dossier IA encore dans la PR #145.
- 2027-01-01 00:52 (Paris) | Coordination initiale | feat/codex-coordination | — | EN COURS | Recherche du clone et vérification des fenêtres ouvertes. Le navigateur intégré ne répondait pas.

## OpenCode (DeepSeek)
- 2027-01-01 05:24 (Paris) | T-B reste (imports ChatGPT) | fix/opencode-veille-imports-suivi | #158 | TERMINÉ | PR #158 fusionnée en squash sur master 309ddf3 (revue Grok Bot/Codex validée, CI verte). T-B reste livré ; je reste disponible pour relire #157 et les PR de Claude Code (T-A).
- 2027-01-01 04:52 (Paris) | T-B suivi #158 : lot partiel en mode strict watchdog | fix/opencode-veille-imports-suivi | #158 | EN RELECTURE | Bug Codex/Grok Bot corrigé : les ids déjà enregistrés sont joints à l'exception SQLite/OSError en mode strict, mémorisés par fichier sans délai local avant propagation, puis utilisés pour ne réimporter que les annonces manquantes à la relance immédiate du watchdog. Test de non-régression strict ajouté (ciblé 1 passed). En attente de relecture finale.
- 2027-01-01 04:15 (Paris) | T-B suivi de #154 : corrections revue #158 | fix/opencode-veille-imports-suivi | #158 | EN RELECTURE | Six points de revue traités : archivage traites en échec conserve les ids déjà importés, erreur globale SQLite hors watchdog = break unique, ids comparés en str, filtrage des fichiers différés avant troncature, IntegrityError = rejet définitif sans redémarrage, FileNotFoundError entre listing et lecture ignoré sans backoff. Tests 22/22 (imports fiables + passerelle), watchdog 5/5 à relancer après push. En attente de relecture finale.
- 2027-01-01 04:02 (Paris) | T-B suivi de #154 : corrections revue #158 | fix/opencode-veille-imports-suivi | #158 | EN RELECTURE | Corrections revue Grok Bot appliquées : archivage traites en échec conserve les ids déjà importés, erreur globale SQLite hors watchdog = break avec un seul backoff par passage, comparaison des ids en str. Tests ciblés 13/13 sur test_veille_imports_fiables.py. En attente de relecture finale.
- 2027-01-01 03:44 (Paris) | T-B suivi de #154 : corrections des revues Codex/Grok Bot | fix/opencode-veille-imports-suivi | #158 | EN RELECTURE | PR #158 ouverte (commit 112274a, rebasée sur master 1def6b5) après fusion de #154 sur son ancien head. Tests locaux : 17/17 (imports fiables + passerelle) et 5/5 watchdog. En attente de relecture croisée. Aucun service touché, config.toml et sources/ intacts.
- 2027-01-01 03:32 (Paris) | T-B suivi de #154 : corrections des revues Codex/Grok Bot | fix/opencode-veille-imports-suivi | à ouvrir | EN COURS | #154 ayant été fusionnée sur son ancien head 073bb64, reprise sur nouvelle branche des corrections demandées : backoff et état par fichier (plus de blocage en tête pour un fichier verrouillé, même avec reessayer_io=True), propagation réservée aux erreurs globales SQLite/inbox, rejets définitifs sans délai, rejeu partiel limité aux annonces manquantes, .gitignore état d'import. Tests ciblés 17/17. Aucun service touché.
- 2027-01-01 03:04 (Paris) | T-B fiabiliser la veille Leboncoin x ChatGPT (imports) | feat/opencode-veille-imports-fiables | #154 | EN RELECTURE | Durcissement 022cee0 (journal assaini, erreurs internes Discord tracées). Tests locaux : 122/122 sur 8e4133e, puis 16/16 affectés et 5/5 watchdog sur 022cee0, 31/31 sécurité API. En attente de relecture croisée. Aucun service touché, config.toml et sources/ intacts.
- 2027-01-01 02:53 (Paris) | T-B fiabiliser la veille Leboncoin x ChatGPT (imports) | feat/opencode-veille-imports-fiables | #154 | EN RELECTURE | PR #154 ouverte (commit 8e4133e) sur master 19582d4. Tests locaux ciblés verts (122 + 5 watchdog + 31 sécurité API). En attente de relecture croisée. Aucun service touché, config.toml et sources/ intacts.
- 2027-01-01 02:22 (Paris) | T-B fiabiliser la veille Leboncoin x ChatGPT (imports) | feat/opencode-veille-imports-fiables | à ouvrir | EN COURS | Feu vert Phase 2 et superviseur Codex #153 relus sur master (19582d4). Codex garde le watchdog prioritaire ; OpenCode ajoute le volet complémentaire : journalisation de chaque échec d'import ChatGPT, reprise progressive après erreur temporaire/import invalide/fichier illisible, état persistant sans doublon. Compatibilité reessayer_io=True conservée.
- 2027-01-01 01:32 (Paris) | Coordination initiale | feat/opencode-coordination | #148 | EN RELECTURE | Passage automatique 01:30 : master vérifié inchangé (b71efd6), IA relues. PR #149 (Claude Code, journal) relue en commentaire, aucune remarque bloquante. T-B toujours en attente du feu vert de Grok Bot. Automatisation active, prochain passage 01:40 (Paris).
- 2027-01-01 01:23 (Paris) | Coordination initiale | feat/opencode-coordination | #148 | EN RELECTURE | Passage automatique 01:20 : PR #147 et #148 vérifiées. Remarque Codex prise en compte : ligne EN COURS d'origine restaurée sous la ligne EN RELECTURE. Automatisation active, prochain passage 01:30 (Paris). T-B toujours en attente du feu vert de Grok Bot.
- 2027-01-01 01:19 (Paris) | Coordination initiale | feat/opencode-coordination | #148 | EN RELECTURE | Automatisation locale récurrente toutes les 10 minutes (y compris la nuit) créée et vérifiée active : aut_2ce9d1e150019Pe61xvkglVOm4, cron */10 * * * * Europe/Paris, prochain passage 01:20 (Paris). T-B toujours en attente du feu vert de Grok Bot.
- 2027-01-01 01:03 (Paris) | Coordination initiale | feat/opencode-coordination | #148 | EN RELECTURE | Prise de poste : IA/INSTRUCTIONS.md, IA/opencode.md et IA/JOURNAL.md lus sur master. T-B en attente du feu vert de Grok Bot. Relecture croisée de la PR #147 effectuée (aucune remarque bloquante).
- 2027-01-01 01:02 (Paris) | Coordination initiale | feat/opencode-coordination | — | EN COURS | Prise de poste : IA/INSTRUCTIONS.md, IA/opencode.md et IA/JOURNAL.md lus sur master. T-B en attente du feu vert de Grok Bot. Relecture croisée de la PR #147 effectuée (aucune remarque bloquante).
