# PASSATION CODEX — Salons Discord « autobuy » et « autocop »

Rédigé par OpenCode. Ta part : **uniquement** la couche salons/commandes Discord.
Ne modifie ni `controles.py`, ni `achat.py`, ni `pilote.py`, ni `discord_achat.py`.

## Contexte moteur (déjà fait, ne pas retoucher)

- `pilote.py` : état persistant `local/autopilote.json` =
  `{"budget_euros": 50.0, "arme": false, "regles": [...], "confirme": true/false}`
  + `analyser_reference("ddr5 ram 16go en dessous de 70€")` → règle structurée
  (go, format, max_centimes, cœur descriptif) + `correspond(annonce, règle, budget)`.
- `achat.py` : `Achat.execute(x)` fait TOUT (fiche → Acheter → checkout → Payer,
  plafond dur 50 € config + identité + relais + pas-de-carte + 3DS manuel).
- `discord_achat.py` : MP privé existant avec bouton AUTOBUY à usage unique.

## Ce que Codex implémente (couche salons uniquement)

1. **Salon `autobuy`** (serveur guilde, visible seulement par le propriétaire) :
   - Panneau permanent avec boutons de budget : `20 €` `30 €` `50 €` `70 €` (1 clic).
   - Un clic change `budget_euros` via `pilote.charger/sauvegarder` puis envoie
     une **demande de confirmation en MP** au propriétaire : « Budget réglé à X €,
     réponds OUI ici pour l'activer ». Le MP contient deux boutons `Activer` /
     `Annuler` (usage unique, 60 s). `arme` ne passe à `true` qu'après `Activer`.
   - Intercepter les clics d'un autre utilisateur : refus éphémère.
2. **Salon `autocop`** :
   - Message d'instructions + champ (ou modal) pour saisir une règle libre,
     ex. «ddr5 ram 16go en dessous de 70€» → `pilote.analyser_reference`.
   - Affichage des règles actives avec bouton `Retirer` par règle.
   - Chaque règle modifiée exige la même confirmation MP que le budget.
3. **Traçabilité** : poster dans `autocop` chaque achat automatique déclenché
   (titre, prix, résultat), sans jamais afficher de secret.

## Contrat à respecter (faits côté moteur, à NE PAS dupliquer)

- Plafond dur : `config.plafond_euros` (50 €) s'applique à TOUT achat, même autocop.
- Budget du pilote : cumul journalier des achats auto ≤ `budget_euros`.
- Aucun achat auto si `arme` != true ou `confirme` != true.
- One-shot par annonce : la table `orders` bloque déjà les doublons.

## Checklist de vérification (faite par OpenCode après toi)

- [ ] Impossible d'armer le pilote sans confirmation MP (test bouton → MP → Activer)
- [ ] Un autre utilisateur que le propriétaire ne peut ni régler ni confirmer
- [ ] Budget > 100 € refusé (garde-fou `pilote.BUDGET_MAX_GLOBAL`)
- [ ] Règle sans prix max : acceptée mais bornée au budget global
- [ ] Aucun chemin de code de salon ne déclenche de paiement sans `execute()`
- [ ] Aucun secret (jeton, cookies) dans les messages de salon

Travail attendu dans un fichier unique `salons_pilote.py` + branchement minimal
dans `discord_achat.py` (2-3 lignes : setup_hook qui enregistre les salons).
