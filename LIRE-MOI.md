# AUTOBUY Discord · DDR5

Bot local pour surveiller des barrettes DDR5, alerter le propriétaire et, seulement hors simulation, tenter un achat sous plafonds.

## Installation

1. Extraire le projet et n’utiliser que les lanceurs de la racine. Le dossier `sources/` est une référence en lecture seule.
2. Python 3.11+ et Edge. Installer les dépendances :

```bat
python -m pip install -r requirements.txt
python -m playwright install
```

3. `Tester.bat` ou `python -m pytest -q -k "not edge"` lance les scénarios hors ligne. Aucune clé requise.

## Modes

- `dry_run = true` (défaut) : simulation, aucun achat.
- `source_annonces = "dossier"` : le Searcher lit les JSON déposés dans `simulation/entree` ou `local/entree`.
- `source_annonces = "vinted"` : le producteur `vinted_searcher.py` tourne à côté du Searcher et dépose les fiches dans le même dossier d’entrée. Les requêtes `requetes_vinted` tournent avec `order=newest_first`. Les IDs déjà vus restent en SQLite après redémarrage ; une baisse de prix peut relancer l’annonce. En cas de 403, 429 ou captcha, alerte urgente puis pause avec backoff. Aucun contournement.
- Les alertes indiquent `prix_par_go` et `score_affaire` (`EXCELLENTE` / `BONNE` / `CORRECTE`). Les filtres vendeur (`avis_vendeur_min`, `note_vendeur_min`, `vendeurs_bloques`) restent permissifs à 0.
- Le moteur conserve la page Edge ouverte entre deux annonces et journalise `detection_ms`, `checkout_ms` et `total_ms`.

Le mode achat réel exige aussi `autorisation_plateforme = true` et `dry_run = false`. Les plafonds `plafond_euros` (article) et `plafond_livre_euros` (total livré) s’appliquent ensemble. `budget_jour` borne les achats automatiques de la journée.

## Discord

- `Lancer-Panneaux.bat` ouvre les salons privés sans moteur de paiement. `Arreter-Panneaux.bat` le ferme.
- `Lancer-Autobuy.bat` démarre le moteur, le Searcher et les salons.
- Le jeton se saisit uniquement dans la console masquée (`Configurer-Discord.bat`). Ne jamais le coller dans un message.
- Salon **#reglages** : panneau interactif pour plafonds, budget jour, format RAM, mots exclus, `dry_run`, source, pause / reprise.
- Commandes slash réservées au propriétaire : `/reglage`, `/filtre`, `/statut`.
- Les bascules sensibles (`dry_run = false`, source Vinted, reprise en mode réel) demandent une confirmation privée.
- Un 3DS ou un captcha envoie tout de suite une alerte au propriétaire en MP et dans **#autocop**, avec titre, prix et lien. La validation reste manuelle.

Dans **#autocop**, **Plafond et budget** règle encore le pilote automatique. Dans **#autop**, les filtres d’articles restent des alertes sans paiement.

## Arrêt

`Urgence.bat`, le bouton Pause, le fichier `STOP` ou Ctrl+C. Un ordre déjà envoyé ne s’annule pas : vérifier Edge et Vinted.

Les conditions de Vinted imposent une autorisation pour les outils externes. `autorisation_plateforme` ne fournit aucune autorisation.
