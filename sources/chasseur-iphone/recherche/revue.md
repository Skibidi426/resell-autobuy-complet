# Revue : expert, CRM et atelier

Version du 23 décembre 2026, 23 h 18. Lecture seule : aucun de tes fichiers n'a été modifié. Le code a changé trois fois pendant la revue ; les essais ont été rejoués sur cette dernière version.

> **À lire d'abord :** le complément de 23 h 30, en fin de document. La plupart des points ci-dessous sont corrigés depuis.

**Verdict : à corriger avant usage réel.** Un défaut bloque tout le CRM et sept autres faussent une décision d'achat, le stock ou un bénéfice. La base est bonne : les formules sont cohérentes entre Discord, l'atelier et `/bilan`.

**Méthode :** copie temporaire du code, base jetable, données fictives, réglage sans jeton. Sauf mention « lu », chaque défaut a été reproduit. Tes 6 tests passent aussi sur cette version. Je n'ai ouvert ni `donnees.db`, ni les secrets, ni Vinted. `crm_flux.py` et `atelier_flux.js`, arrivés pendant la revue, ne sont pas couverts : le premier a été parcouru, le second non lu.

## Bloquant

**1. Une vente faite sur Discord peut rendre le CRM inutilisable** (`crm_stock.py:108`)
- Cas : fiche en stock avec 5 € de boost, puis vente à 200 € sans frais par Discord.
- Effet : les frais deviennent −5 €, `calcul()` refuse, et `/donnees` répond 400 « Montant invalide ». Plus aucune fiche ne s'affiche, et `/stock` appelle la même fonction.
- Correction : ne retirer boost et remboursement que si la vente vient du CRM, et ne jamais descendre sous 0. Une fiche invalide ne doit pas bloquer les autres.

## Marges

**2. Un iPhone 16e est évalué comme un iPhone 16** (`expert_mobile.py:160`)
- Un 16e à 200 € reçoit une revente de 380 € et l'avis « Objectif atteint ». Un « iPhone 17 Air » devient de même un iPhone 17.
- Correction : refuser la correspondance si le nom contient un suffixe non reconnu, et afficher « Modèle à vérifier ».

**3. Des réparations disparaissent du coût** (`expert_mobile.py:174-181`)
- iPhone 14 Pro Max avec écran, dos et batterie à changer : seuls 89,90 € d'écran sont comptés, et l'avis est « Objectif atteint ». Le 14 Pro, présent dans `config.toml`, compte bien 160 € pour les mêmes pannes.
- Concerne les 11 Pro, 11 Pro Max, 14 Pro Max et 16, connus seulement de `modeles_atelier.json`.
- Correction : utiliser les coûts généraux de `config.toml`. Sinon, ajouter la panne à `manque`.

**4. « Écran noir » est traité comme un simple écran cassé** (`expert_mobile.py:170`)
- `diag.notes` n'est jamais repris. L'avertissement « ça peut être plus grave » est perdu, et l'avis est « Objectif atteint ». Même perte pour une batterie gonflée.
- Correction : ajouter `diag.notes` aux alertes.

**5. Le calculateur transforme la réserve en vraie dépense** (`atelier.js:136`)
- « Détailler » met les 30 € « Frais, port et réserve » dans `frais`, avec une réserve à 0. Si la fiche est ensuite vendue sans retoucher ce champ, le bénéfice réalisé est de 18,30 € au lieu de 48,30 €.
- Correction : séparer frais réels et réserve en deux champs.

**6. L'objectif propre au modèle est ignoré** (`expert_mobile.py:200`)
- `config.toml` demande 90 € de marge sur le 14 Pro. L'expert applique 40 € partout et valide une marge de 42,30 €.
- Correction : `objectif = m.marge_min or 40`.

**7. Les cotisations ne sont pas comptées** (`expert_mobile.py:199`, lu)
- En micro-entreprise, 12,3 % du prix de vente partent en cotisations, soit environ 23 € sur un iPhone 13 revendu 190 €.
- Correction : un taux réglable, à 0 par défaut, affiché dans le détail. Le statut de l'utilisateur est à lui demander.

**Moins grave**
- Choisir un écran dans une fiche efface le diagnostic : « Écran, batterie 74 %, Face ID HS » devient « Écran · LCD · Horepa ». Cela remplace aussi le coût des autres pièces (`atelier.js:75`).
- Le port de l'écran, compté différemment selon l'onglet au début de la revue, est maintenant inclus partout. Corrigé.
- Export CSV : une perte devient le texte `'-12.5`, et les décimales utilisent un point. Les totaux risquent d'être faux dans un Excel français (Excel non testé).

## Doublons

**8. Un même téléphone peut compter deux fois dans le stock**

| Cas testé | Résultat |
|---|---|
| Fiche web envoyée deux fois, par exemple après une réponse perdue | 2 achats, capital doublé |
| Achat saisi avec `/achat`, puis piste passée « À réparer » | 2 achats |
| Achat Discord lié à l'annonce 123, puis fiche `origine=article123` | 2 achats |
| Même capture analysée deux fois | 2 pistes |
| Double clic sur « Garder comme piste » | 1 piste, correct |
| Deux pistes avec la même `origine` | Refusé, correct |

- Correction : envoyer un identifiant unique créé à l'ouverture du formulaire. Dans `lier()`, vérifier aussi `suivi.annonce_id`. Avant de créer un achat, proposer de le rattacher à un achat récent du même modèle.

**9. Une page restée ouverte écrase une vente Discord** (`crm_stock.py:166`)
- Vente à 200 € sur Discord, puis enregistrement « Vendu » à 150 € depuis l'ancienne page : 150 € remplace 200 €. La version de la fiche ne change pas quand Discord modifie `suivi`.
- Correction : comparer aussi prix d'achat, pièces et vente avec ce que la page avait chargé.

## Confidentialité

**10. Supprimer un achat sur Discord laisse ses données dans la base.** La fiche disparaît de l'écran, mais le contact du vendeur reste dans `crm_fiche`. Les photos ne sont pas supprimées non plus (lu). Aucun écran ne permet d'effacer une fiche. Correction : supprimer fiche, photos, liens et journal ensemble, et ajouter un bouton de suppression.

**11. Les photos du CRM gardent leur position GPS** (`crm_stock.py:144-153`). Elles sont stockées telles quelles, puis copiées dans les ZIP de `sauvegarde.py`. Correction : réenregistrer l'image sans métadonnées, comme le fait déjà `brouillons.demander`.

**12. « Données sur ce PC » est incomplet** (`atelier.html`, lu). Les captures de l'expert partent chez Codex. Le salon Discord le dit, l'atelier non.

**Points solides :** serveur limité à 127.0.0.1, requêtes d'un autre site ou d'un autre hôte refusées (403), écriture sans clé refusée, `config.toml` inaccessible, réponses Discord visibles du seul propriétaire, journaux sans contenu. Aucun appel Vinted dans les cinq fichiers. Limite acceptable : un autre programme lancé sur ce PC peut lire `/donnees`, contacts compris.

## Catalogue

- **Complet :** les 19 modèles d'`ecrans.json` sont tous dans le catalogue. Seul l'iPhone 16 n'y a pas d'offre relevée par moi.
- **Deux prix de revente différents :** avec une revente fixée à 150 € pour l'iPhone 13, l'expert utilise 150 € mais l'atelier affiche 190 € (`expert_mobile.py:121`). Correction : `base.estimer_revente` dans les deux.
- **Sauvegarde incomplète :** `sauvegarde.py` n'inclut ni `modeles_atelier.json`, ni `atelier.*`, ni `recherche/`. Sans `modeles_atelier.json`, `ecrans()` plante (`expert_mobile.py:83`).

Barème de `config.toml` à revoir, face aux prix du jour :

| Modèle | Écran au barème | OLED hard relevé | Conséquence |
|---|---:|---:|---|
| iPhone 15 Pro Max | 110 € | 54,90 € | Plafond d'achat trop bas |
| iPhone 14 Pro | 100 € | 44,90 € | Plafond d'achat trop bas |
| iPhone 13 Pro Max | 100 € | 54,90 € | Plafond d'achat trop bas |
| iPhone 13 Pro | 90 € | 43,44 € | Plafond d'achat trop bas |
| iPhone 12 mini | 45 € | 64,90 € | Marge surestimée |
| iPhone 13 mini | 55 € | Rupture | Seuls LCD (dès 32,90 €) ou reconditionné (dès 139,90 €) |

Trois reventes du barème dépassent mon estimation prudente : 15 Pro Max (480 € contre 447 €), 14 Plus (280 € contre 258 €) et 13 Pro Max (300 € contre 281 €). La mienne repose sur une décote supposée, voir `analyse.md`.

## Ordre conseillé

1. Point 1, puis 2, 3 et 4 : ils peuvent bloquer l'outil ou faire acheter à tort.
2. Points 8, 9 et 5 : ils faussent le stock et le bénéfice.
3. Points 10 et 11, avant d'enregistrer de vrais contacts et photos.
4. Points 6, 7, 12, le barème et la sauvegarde.

Un test par point 1 à 5, 8 et 9 éviterait leur retour : aucun n'est couvert par `tests_atelier.py`.

## Complément : CRM centralisé, 23 h 30

Relecture de `crm_flux.py`, `atelier_flux.js` et de leurs intégrations. Même méthode : copie temporaire, données fictives, serveur local, aucun accès extérieur. Tu as corrigé une partie des erreurs pendant la relecture ; tout a été rejoué sur la version de 23 h 30. Tes 7 tests passent.

**Verdict : une erreur peut encore faire acheter trop cher (18).** Le reste du CRM centralisé fonctionne, et les accès sont bien protégés.

### À corriger, par priorité

**18. Une annonce importée ne compte pas la réparation** (`atelier_flux.js:57`)
- Essai : « iPhone 13 128 Go écran cassé » à 80 €. Le champ des pièces reste vide. L'atelier annonce 90,30 € de marge et un achat possible jusqu'à 130,30 €.
- Avec les 60 € d'écran du barème, la marge tombe à 30,30 € et le plafond à 70,30 € : l'annonce est donc déjà trop chère.
- Correction : préremplir les pièces à partir du titre avec `analyse.diagnostiquer`, comme l'expert. À défaut, afficher « Réparation à chiffrer » au lieu d'une marge.

**8, reste. Un achat peut encore compter deux fois**
- Un achat saisi avec `/achat` sans annonce, puis une fiche web du même téléphone, donne 2 lignes de stock.
- Correction : proposer le rattachement quand un achat récent porte le même modèle.

**Deux prix de revente pour le même téléphone** (`expert_mobile.py:139`)
- Avec une revente réglée à 150 € pour l'iPhone 13, l'expert utilise 150 € et l'atelier 190 €. L'import d'annonce reprend maintenant ces 190 €.
- Correction : `base.estimer_revente` dans `catalogue()`.

### Moins urgent

- Journal : les achats Discord n'y sont pas, ni les ventes d'articles sans fiche. L'historique d'une fiche disparaît après 300 modifications ailleurs (`crm_flux.py:58`).
- `sauvegarde.py` n'inclut pas le dossier `Brouillons` (lu).
- Taux de cotisations à 0 par défaut : à régler si l'utilisateur vend en micro-entreprise.
- Un clic sur « Actualiser » efface la recherche en cours dans les archives.
- Barème des écrans de `config.toml` : non revérifié.

### Corrigé pendant la relecture

| Point | Erreur trouvée | Contrôle à 23 h 30 |
|---|---|---|
| 1 à 6, 9 à 12 | Première revue | Corrigés |
| 13 | Correction d'un brouillon perdue si la couverture était en cours | La correction est conservée |
| 14 | Remboursement du vendeur compté comme une dépense, retour client impossible | Deux champs séparés. « Retour en stock » annule la vente dans `/bilan` |
| 15 | Annonce importée sans modèle, stockage ni revente | Préremplis, mais voir le point 18 |
| 16 | Offre du radar absente des négociations | Montant et étape repris |
| 17 | Articles vendus et pistes d'achat dans « Mes annonces » | Ils n'y apparaissent plus |
| Autres | Bénéfice différent entre CRM et `/bilan` après une vente Discord, titre de brouillon trop long, export CSV | Corrigés (CSV : lu) |

Les points 13 à 18 n'ont pas encore de test dans `tests_atelier.py`.

### Points solides

- Aucun appel réseau dans les deux fichiers. Les chemins détournés vers d'autres fichiers sont refusés.
- Un titre contenant du code n'est pas exécuté, et les 11 onglets s'ouvrent sans erreur.
- Une même annonce ou un même brouillon ne peut pas être lié à deux fiches, et rien n'est créé en cas de refus.
- La suppression efface fiche, photos, liens et historique. Elle refuse les lots et les fiches modifiées entre-temps.
- La recherche dans 200 000 annonces fictives prend moins d'une seconde.
