# AUTOBUY Discord · DDR5

Bot local pour surveiller des barrettes DDR5, alerter le propriétaire et, seulement hors simulation, tenter un achat sous plafonds.

## Installation

1. Extraire le projet et n’utiliser que les lanceurs de la racine. Le dossier `sources/` est une référence en lecture seule.
2. Python 3.11+ et Edge. Installer les dépendances :

```bat
python -m pip install -r requirements.txt
```

Sous Windows, le bot pilote l’Edge déjà installé : `python -m playwright install` n’est utile que sur un autre système.

3. `Tester.bat` ou `python -m pytest` lance tous les scénarios hors ligne (ajouter `-k "not edge"` sans Edge). Aucune clé requise, les réglages enregistrés ne sont ni lus ni modifiés. `test_demarrage_discord.py` démarre les deux bots sur un faux Discord local.

## Modes

- `dry_run = true` (défaut) : simulation, aucun achat.
- `source_annonces = "dossier"` : le Searcher lit les JSON déposés dans `simulation/entree` ou `local/entree`.
- `source_annonces = "vinted"` : le producteur `vinted_searcher.py` tourne à côté du Searcher et dépose les fiches dans le même dossier d’entrée. Il utilise son propre profil Edge (`Edge-Recherche`), car celui du moteur d’achat reste occupé. Les requêtes `requetes_vinted` tournent avec `order=newest_first`. Les IDs déjà vus restent en SQLite après redémarrage ; une baisse de prix peut relancer l’annonce. En cas de 403, 429 ou captcha, alerte urgente puis pause avec backoff. Aucun contournement.
- Les alertes indiquent `prix_par_go` et `score_affaire` (`EXCELLENTE` / `BONNE` / `CORRECTE`). Les filtres vendeur (`avis_vendeur_min`, `note_vendeur_min`, `vendeurs_bloques`) restent permissifs à 0.
- Le moteur conserve la page Edge ouverte entre deux annonces et journalise `detection_ms`, `checkout_ms` et `total_ms`.
- Le tableau local (`port 47832`) est un CRM : vue d'ensemble, flux, inventaire P&L, niches DDR5 / iPhone, règles Autocop & simulateur, studio revente & brouillons, alertes, export CSV. Les routes historiques `/`, `/etat`, `/stop`, `/ajout`, `/controle` restent en place. Les règles vivent dans `regles_autocop.json` (API `/api/autocop/*`). Studio : `/api/revente/*` (dont `/api/revente/courbe-prix` et `/api/revente/optimiser-photo`, photos uniquement sous `brouillons_vinted/`). Statut IA : `/api/ia/statut`. Santé système : `/api/systeme/sante`. Scoring vendeurs : `/api/systeme/vendeurs`. Bilan nocturne : `/api/rapport/bilan?heures=12`. Manifeste PWA : `/manifest.json` (« Resell Studio »). Cockpit multi-compte : `/multicompte-nego`.
- Studio revente : l'annonce ne reprend que ce que tu as écrit (état, test, pièce changée). Ce qui manque s'affiche dans « À confirmer avant de publier », et une vente à perte est signalée. Tes photos (JPG, PNG, WebP, 5,9 Mo max) sont redressées, mises au propre et jointes au brouillon quand tu le sauves ; tes originaux ne changent pas.
- « Remplir dans Edge », sur un brouillon sauvé : ouvre le formulaire de vente Vinted dans l'Edge du projet, écrit titre, description et prix, joint les photos, puis s'arrête. Le bot ne clique sur aucun bouton : tu relis, tu choisis catégorie, marque et état, et tu cliques toi-même sur « Enregistrer le brouillon ». Connexion ou captcha : c'est toi qui les fais. Un champ non reconnu ou déjà rempli est listé « À remplir à la main ». L'Edge du projet ne sert qu'à une chose à la fois : ferme cette fenêtre avant de lancer l'autobuy.
- Interface : `tableau.html` (structure) + `static/stripe.css`, `static/app.js`, `static/charts.js`, `static/theme.js`, servis par `/static/<fichier>` (nom strict, extensions en liste blanche, aucun sous-dossier). Aucun CDN, aucun script inline : la CSP n'autorise que `script-src 'self'`. Vues : Cockpit live (veille + KPIs + santé + pipeline), Journal des décisions, Bilan nocturne, Stock & P&L (kanban glisser-déposer, gain par heure, étiquettes à code-barres), Studio revente (courbe de prix, calendrier de publication), Argus & réparation (calculateur `/api/reparation/marge`, contrôle qualité iPhone en 14 points, pièces détachées), Croissance (objectifs du mois, répartition du capital, radar des prix), Compta & export, Règles Autocop (simulateur + backtest), Checkouts, Niches, Santé & alertes, Vendeurs. Raccourcis : `Ctrl K` ou `/` (palette de commandes), `1`–`9` (vues). Thème clair/sombre mémorisé.
- `niches_actives = ["ddr5"]` par défaut. `seuil_autocop_euros = "0.00"` conserve l'Autocop historique. `backoff_base_s` règle la pause après un refus Vinted. `scan_adaptatif = true` cadence Edge-Recherche selon l'heure Europe/Paris. Un vendeur suspect (`score < 35` ou paiement hors Vinted) bloque l'achat auto, sans changer les filtres vendeur permissifs.

Le mode achat réel exige aussi `autorisation_plateforme = true` et `dry_run = false`. Les plafonds `plafond_euros` (article) et `plafond_livre_euros` (total livré) s’appliquent ensemble. `budget_jour` fixe le budget de départ des achats automatiques ; ensuite, c’est la valeur choisie dans Discord qui s’applique, et `/statut` l’affiche.

## Discord

- `Lancer-Panneaux.bat` ouvre les salons privés sans moteur de paiement. `Arreter-Panneaux.bat` le ferme.
- `Lancer-Autobuy.bat` démarre le moteur, le Searcher et les salons.
- Le jeton se saisit uniquement dans la console masquée (`Configurer-Discord.bat`). Ne jamais le coller dans un message.
- Salon **#reglages** : panneau interactif pour plafonds, budget jour, format RAM, mots-clés, `dry_run`, source, pause / reprise.
- Salon **#reglages-autocop** : formulaire guidé en 5 étapes (produit, modèles, défauts, prix max conseillé ou libre, mode), presets 1-clic, simulateur, liste des règles, pause d'urgence, commandes `/autocop` (`lister`, `preset`, `prix`, `mode`, `activer`, `desactiver`, `supprimer`, `ajouter`, `simuler`). Le prix max conseillé suit revente estimée − réparation − marge cible. Activer une règle en autocop live demande une confirmation en MP. La **limite autocop / jour** (défaut 2, bornée 0–10) ne change qu'après confirmation en MP (Valider / Annuler, 10 min, jeton unique).
- Toutes les interactions Discord (slash, boutons, menus, modales, MP) sont réservées au propriétaire (`proprietaire_discord_id` / `proprietaire_id` / `DISCORD_OWNER_ID`). Sans identifiant configuré, le bot refuse tout le monde. Quota et protection anti-ban : `GET /api/securite/vinted`.
- Commandes slash réservées au propriétaire, à taper sur le serveur : `/statut` et `/reglages` (`voir`, `plafond`, `livre`, `budget`, `format`, `filtre`, `dry_run`, `source`, `pause`, `reprendre`). `/revente brouillon` prépare un brouillon Vinted local. `/serveur styliser` organise catégories et guide sans supprimer ni renommer de salon critique. `/bilan` (option `heures`, défaut 12) résume scans, affaires, blocages et santé. `/negociation simuler` et `/negociation statut` simulent une réponse acheteur (modèle `gpt-6.2-instant`, repli local). `/multicompte liste` et `/multicompte file` affichent les comptes de publication et la file anti-ban. `/urssaf` résume CA encaissé, cotisations micro-BIC, bénéfice net-net et plafonds. `/colis` liste les colis actifs et les alertes de retard. `/pieces` affiche le stock de pièces iPhone, la valeur immobilisée, les alertes de réassort et la capacité de réparation. `/tendances` résume les prix DDR5/iPhone et les heures d'or Vinted. `/litige` résume les dossiers de preuve (incomplets < 100 % et litiges ouverts). `/backup` crée un snapshot SHA-256 vérifié du CRM, hors secrets. `/objectifs` affiche la progression du mois, la projection de fin de mois et les flips restants. `/etiquette` résume la fiche atelier d'un lot CRM et donne le lien local de l'étiquette Code 128. `/capital` affiche la trésorerie libre vs immobilisée, l'indice de liquidité, la répartition optimale et le plan d'achat du jour. `/diagnostic` résume les iPhone contrôlés (prêts à publier vs à reprendre). `/taux-horaire` classe le €/h net-net par niche (RAM DDR5 vs iPhone). `/planning` liste les prochains créneaux optimaux de publication / republication Vinted sur 48 h.
- Fiscalité locale : `GET /api/fiscalite/resume` (`periode`, `acre=0|1`, `vl=0|1`) et `GET /api/fiscalite/declaration.csv`. Suivi colis : `GET /api/colis/suivi` et `POST /api/colis/enregistrer`. Pièces : `GET /api/pieces/stock` et `POST /api/pieces/mouvement`. Radar marché : `GET /api/marche/tendances`. Litiges : `GET /api/litiges/dossiers`, `POST /api/litiges/enregistrer`, `GET /api/litiges/export?id=`. Sauvegardes : `GET /api/systeme/backups` et `POST /api/systeme/backups/creer`. Objectifs : `GET /api/objectifs/progression` et `POST /api/objectifs/definir`. Étiquettes : `GET /api/stock/etiquette.svg?code=` et `GET /api/stock/etiquette.html?id=`. Capital : `GET /api/capital/allocation` (`budget_libre`, `capital_total` optionnels). Diagnostics iPhone : `GET /api/reparation/diagnostics`, `POST /api/reparation/diagnostics/enregistrer`, `GET /api/reparation/diagnostics/fiche.html?id=`. Rentabilité horaire : `GET /api/rentabilite/horaire` et `POST /api/rentabilite/temps`. Calendrier Vinted : `GET /api/revente/calendrier`.
- Toutes les commandes slash (`/statut`, `/reglages`, `/autocop`, `/revente`, `/serveur`, `/bilan`, `/negociation`, `/multicompte`, `/urssaf`, `/colis`, `/pieces`, `/tendances`, `/litige`, `/backup`, `/objectifs`, `/etiquette`, `/capital`, `/diagnostic`, `/taux-horaire`, `/planning`) sont publiées en une synchro d'arrière-plan (jusqu'à 45 s, un nouvel essai après 5 s), sans bloquer le démarrage.
- Cockpit local Multi-compte & négociation : `GET /multicompte-nego` (comptes de publication isolés, file anti-ban, simulateur d'offre). Rien n'est posté ni envoyé tant que `dry_run` reste actif.
- `ia_active = false` par défaut. Une clé éventuelle se lit uniquement via `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `OLLAMA_URL` ou le coffre Windows, jamais dans `config.toml`. Pour le coffre : `python -m keyring set "Resell-Autobuy/IA" anthropic` (ou `openai`), la clé se tape sans s'afficher. `ia_fournisseur` choisit le service ; `ANTHROPIC_MODEL`, `OPENAI_MODEL` et `OLLAMA_MODEL` changent le modèle.
- Avec l'IA active, le texte de l'annonce part chez le fournisseur choisi (rien ne sort du PC avec Ollama) et chaque appel est facturé par lui. Le modèle Claude par défaut (`claude-opus-5-6`) conserve les données 30 jours. L'IA reformule sans rien ajouter : une promesse, un chiffre ou un défaut oublié fait garder le texte local. Son prix est une indication à part.
- Second avis IA : envoyé après une alerte ambiguë (description courte, confiance basse), au plus 20 par heure. Il n'achète rien, ne bloque rien, et l'alerte ne l'attend jamais.
- **Mots exclus** : une annonce qui en contient un est rejetée. **Mots obligatoires** : l’annonce doit en contenir au moins un pour déclencher une alerte RAM ou un achat automatique. Le tableau local, lui, continue de l’afficher. Liste vide : aucun filtre.
- Montants, mode réel, source Vinted et reprise en mode réel demandent une confirmation privée : « avant → après », 60 secondes, un seul usage. Le reste s’applique tout de suite.
- Toute modification, sauf Pause et Reprendre, arrête Autocop : le réactiver dans **#autocop**.
- Un bot lancé en simulation y reste jusqu’au prochain `Lancer-Autobuy.bat`, même si le mode réel est choisi entre-temps. Le retour en simulation est immédiat.
- `/statut` montre le mode actif, le budget restant et les cinq dernières alertes. Un `reglages.json` abîmé est signalé ; au démarrage, il arrête le bot au lieu de remettre les limites de `config.toml`.
- Les commandes sont publiées sur le serveur seulement. Le bot iPhone utilise la même application Discord : une publication globale effacerait les siennes.
- Un 3DS ou un captcha envoie tout de suite une alerte au propriétaire en MP et dans **#autocop**, avec titre, prix et lien. La validation reste manuelle.

Dans **#autocop**, **Plafond et budget** règle encore le pilote automatique. Dans **#autop**, les filtres d’articles restent des alertes sans paiement.

## Arrêt

`Urgence.bat`, le bouton Pause, le fichier `STOP` ou Ctrl+C. Un ordre déjà envoyé ne s’annule pas : vérifier Edge et Vinted.

Les conditions de Vinted imposent une autorisation pour les outils externes. `autorisation_plateforme` ne fournit aucune autorisation.
