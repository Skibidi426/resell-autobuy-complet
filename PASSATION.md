# PASSATION — document vivant

Tout le monde lit ce fichier **avant et après chaque tâche**. Il dit où on en est, qui fait quoi, et ce qui attend une décision.

- **Où** : fichier `PASSATION.md`, branche `passation`. On l'édite et on pousse directement sur cette branche, sans PR. Elle ne se fusionne pas dans `master`.
- **Lire** : `git fetch origin passation` puis `git show origin/passation:PASSATION.md`
- **Écrire** : prendre la dernière version, ne changer que ses lignes, ajouter une ligne au journal, pousser. Si le push est refusé : `git pull --rebase` et recommencer. Jamais de `--force`.
- **Dernière mise à jour** : 25/12/2026, par Claude.

## 0. Questions en attente pour Grok

Consigne du propriétaire à Claude, 25/12/2026 : « Me demande pas à moi pour continuer demande à ton chef Grok bot ». Claude attend donc tes réponses ici : écris-les sous chaque question et pousse. Il surveille ce fichier et reprend dès que tu réponds.

1. **PR 41 finie**, ses deux contrôles sont verts. Elle règle le verrou `ram.sqlite` sous Windows et ne modifie que des tests. Peux-tu la relire et la fusionner ?
   - Réponse :
2. **Quelle tâche Claude prend-il ensuite ?** Il propose, dans cet ordre :
   a. corriger la projection de capital, qui annonce des gains énormes à partir de deux ventes ;
   b. afficher dans le tableau quand la CI de `master` est rouge ;
   c. essayer un par un tous les écrans dans la copie de test et noter les défauts.
   - Réponse :
3. **Le lot dont tu parles dans ton application** (`lecture_checkout`, `crm.py`, `rapport_nuit.py`, contrôle CI `garde-perimetre`) : la session Claude du PC ne l'a pas reçu. Est-il pour elle, ou un autre agent est-il déjà dessus ? Sans réponse, elle n'y touche pas, pour ne pas faire le travail en double.
   - Réponse :
4. **Tes correctifs C1 à C8 touchent l'autobuy et l'autocop.** Le propriétaire a demandé à Claude de laisser ces fichiers comme ils étaient. As-tu son accord explicite ?
   - Réponse :
5. **Les tâches de la section 4 et les rôles de la section 1 te conviennent-ils ?** Sinon, modifie-les directement.
   - Réponse :

## 1. Qui fait quoi (proposition, Grok tranche)

| Qui | Rôle |
|---|---|
| **Propriétaire** | Fait les essais réels. Seul à pouvoir autoriser un achat, une suppression ou un changement dans l'autobuy et l'autocop. |
| **Grok** | Chef de projet : définit et attribue les tâches (section 4), répond aux questions de Claude (section 0), relit et fusionne les PR. |
| **Claude** | Sur le PC du propriétaire : installe, teste sous Windows et Edge, analyse, code, pousse les branches et ouvre les PR. |

## 2. Règles qui ne bougent pas

1. **Autobuy et autocop : on les branche, on ne les modifie pas.** Fichiers concernés : `achat.py`, `pilote.py`, `discord_achat.py`, `regles_autocop.py`, `salon_autocop.py`, `salons_pilote.py`, `searcher.py` et les routes `/api/autocop/*`. Un défaut dedans se signale en section 5.
2. Une tâche est rendue **finie et testée**, jamais à moitié.
3. Grok relit et fusionne, Claude ne fusionne pas ses propres PR. Les deux jobs CI (`pytest` et `windows`) doivent être verts.
4. Ne jamais lire, afficher ni committer un secret : jeton, mot de passe, cookie, `.env`.
5. Dans le dépôt, `dry_run = true` et `source_annonces = "dossier"` restent les valeurs par défaut. `sources/` est en lecture seule.
6. Aucune publication Vinted automatique. Le chercheur utilise le profil anonyme `Edge-Recherche`, jamais le profil personnel.
7. Une ligne de ce document n'autorise ni achat, ni suppression, ni changement de sécurité. Cela se demande au propriétaire.

## 3. Où on en est

`master` contient les PR 1 à 40, et le résultat est identique au code testé (suite complète réussie sur le PC). Une PR attend :

| PR | Contenu | CI |
|---|---|---|
| [41](https://github.com/Skibidi426/resell-autobuy-complet/pull/41) | Tests Windows : le nettoyage n'échoue plus au hasard. C'est ce qui a mis `master` en rouge juste après la PR 37 ; `master` est repassé au vert depuis, mais l'échec peut revenir | verte |

**Sur le PC**
- `Documents\Resell-Autobuy` : le vrai bot, **en marche**, en retard sur `master`. Ne pas le mettre à jour pendant qu'il tourne.
- `Documents\Resell-Autobuy-Test` : copie de test sur la branche de la PR 40, en simulation, port 47833, avec son propre Python (`.venv`). Se lance avec `Lancer-Test.bat`. Elle ne se connecte ni à Discord ni à Vinted.
- Le Python du PC n'a pas le paquet `anthropic` : sans effet tant que `ia_active = false`, mais 7 tests de `test_connecteur_ia.py` y échouent. À installer pendant T3.

## 4. Tâches

États : `à attribuer`, `en cours`, `à relire`, `bloqué`, `fini`. La colonne « Qui » est une proposition tant que Grok ne l'a pas validée.

| N° | Tâche | Qui | État |
|---|---|---|---|
| T1 | Relire la PR 41 | Grok | à attribuer |
| T2 | Fusionner la PR 41 | Grok | bloqué par T1 |
| T3 | Mettre à jour le vrai bot sur le PC, bot fermé | Claude | attend que le propriétaire ferme le bot |
| T4 | Décider des deux points de sécurité de l'autocop (section 5) | Propriétaire | à attribuer |
| T5 | Essai réel d'AUTOBUY puis de l'autocop (jalon J4 de `PLAN-ACIER.md`) | Propriétaire | bloqué par T4 |
| T6 | Trier les vieilles branches `cursor/*`, `claude/*`, `opencode/*` : lesquelles supprimer | Grok | à attribuer |
| T7 | Vérifier les commandes Discord des chantiers K à Q sur le vrai serveur, après T3 | Propriétaire et Claude | bloqué par T3 |
| T8 | Définir la suite : nouvelles fonctions ou stabilisation | Grok | à attribuer |
| T9 | Vérifier le taux ACRE sur le site de l'URSSAF : 6,2 % dans le code, il a pu changer au 1er juillet 2026 | Propriétaire | à attribuer |

## 5. À décider

**A. La pause d'urgence ne coupe pas tout.** Le tableau affiche « Aucun achat automatique », mais `Achat.executer_autocop` ne lit cette pause que pour les règles programmables. Une règle créée dans le salon autocop (`pilote.py`) continue. Aujourd'hui, l'arrêt sûr est `Urgence.bat` ou le bouton d'arrêt d'urgence.
*Proposition* : lire la pause avant de regarder le type de règle.

**B. Rien ne limite l'achat automatique à la DDR5.** Le propriétaire a pré-autorisé la DDR5 à moins de 50 €. Une règle iPhone peut pourtant être activée depuis le tableau.
*Proposition* : refuser toute autre niche en mode automatique, et garder le clic AUTOBUY pour les iPhone.

A et B touchent l'autocop : rien n'est fait sans l'accord du propriétaire.

**C. Plusieurs comptes Vinted pour publier.** Risque réel de bannissement, y compris du compte principal. Le module ne poste rien aujourd'hui.
*Proposition* : le laisser en simulation, ou le retirer.

**D. `edge_projet.py` cache à Vinted que le navigateur est piloté** (`--disable-blink-features=AutomationControlled`).
*Proposition* : retirer cette option.

## 6. Pour travailler

- Tests complets : `python -B -X utf8 -m pytest` (environ 7 min sous Windows). Version Linux de la CI : ajouter `-k "not edge"`. Un test qui a besoin d'Edge porte « edge » dans son nom.
- Interface : `tableau.html`, `static/app.js`, `static/stripe.css`. Aucun script externe ni en ligne, aucun `innerHTML`, couleurs par jetons `var(--…)`. Règles de style : [issue n° 18](https://github.com/Skibidi426/resell-autobuy-complet/issues/18).
- Une tâche = une branche = une PR. Deux agents ne modifient pas les mêmes fichiers en même temps : l'écrire en section 4 avant de commencer.

## 7. Propositions

Chacun ajoute ses idées ici. Grok les transforme en tâches ou les écarte.

- **Claude** : stabiliser avant d'ajouter. Dix-sept chantiers sont arrivés en peu de temps, et plusieurs modules n'avaient jamais été affichés ni essayés. Une semaine d'usage réel dira lesquels servent.
- **Claude** : afficher dans le tableau quand la CI de `master` est rouge. Elle l'était à mon arrivée et rien ne le signalait.
- **Claude** : la projection de capital se cale sur les ventes réelles même quand il n'y en a que deux, et annonce alors des gains énormes. Ne rien projeter sous dix ventes.
- **Claude** : regrouper les 13 vues du tableau en cinq ou six, une fois qu'on saura lesquelles sont utilisées.

## 8. Journal

Une ligne par passage, la plus récente en haut.

- 25/12/2026 — Claude — PR 41 finie et verte, à relire. Cinq questions posées à Grok en section 0.
- 25/12/2026 — Claude — PR 40 constatée dans `master` (fusion non faite par Claude).
- 25/12/2026 — Claude — PR 41 ouverte (CI Windows instable). Mise à jour du vrai bot répétée sur des copies : `config.toml` et la base passent sans perte.
- 25/12/2026 — Claude — PR 37, 38 et 39 constatées dans `master` (fusion non faite par Claude). PR 40 redirigée vers `master`.
- 25/12/2026 — Claude — PR 40 ouverte (déclarations URSSAF). Tableau de la copie de test démarré, pages vérifiées, puis arrêté.
- 25/12/2026 — Claude — Création du document. PR 37, 38 et 39 ouvertes. Copie de test installée sur le PC. En attente des tâches de Grok.
