# AUTOBUY Discord · DDR5

Bot local pour surveiller des barrettes DDR5, alerter le propriétaire et, seulement hors simulation, tenter un achat sous plafonds.

## Raccourci Windows Resell

1. Fermer la fenêtre Resell et arrêter la V1 déjà ouverte avant la mise à jour. Conserver le dossier complet `Resell-V1.0` à côté du dossier de compilation ou dans Documents. Le lanceur dépend de Python, des modules du projet et de Microsoft Edge WebView2.
2. Depuis le dossier de compilation, exécuter `python -m pip install --target build\outils pyinstaller pywebview` si les outils manquent. Double-cliquer sur `Installer-Resell.bat`. Le script appelle `build_exe.bat`, copie uniquement `Resell.exe` dans la V1 et crée ou met à jour le raccourci **Resell** sur le Bureau de l’utilisateur. Aucun droit administrateur requis. Relancer le script pour mettre à jour le binaire et le même raccourci.
3. Double-cliquer sur **Resell**. Si le port est occupé, fermer le service existant avant de réessayer. Le lanceur ne ferme pas de processus tiers. Pour une session sans collecte externe ni Discord, lancer `Resell.exe --local` depuis le dossier de la V1.

Le dossier contenant l’exécutable et les fichiers `resell_v1.py` et `config.toml` est prioritaire. Dans `dist`, le lanceur essaie aussi le répertoire parent. À défaut, il cherche `Resell-V1.0` à côté de son dossier, puis dans Documents. La variable `RESELL_APP_BASE` impose une autre destination à l’installation et au démarrage. Si elle pointe sur un dossier incomplet, l’opération s’arrête. Le raccourci utilise le dossier installé comme répertoire de travail.

## Installation

1. Extraire le projet et n’utiliser que les lanceurs de la racine. Le dossier `sources/` est une référence en lecture seule.
2. Python 3.11+ et Edge. Installer les dépendances :

```bat
python -m pip install -r requirements.txt
```

Avec un dossier `.venv` à la racine, `Tester.bat`, `Lancer-Panneaux.bat`, `Configurer-Discord.bat` et `Connecter-Discord.bat` prennent son Python (y installer aussi les dépendances). `Lancer-Autobuy.bat` et `Test-Goofy.bat` prennent toujours le `python` du système. En cas d’échec, la fenêtre reste ouverte et dit s’il manque Python ou un module.

Sous Windows, le bot pilote l’Edge déjà installé : `python -m playwright install` n’est utile que sur un autre système.

3. `Tester.bat` ou `python -m pytest`, avec les mêmes options, lance tous les scénarios hors ligne (ajouter `-k "not edge"` sans Edge). Aucune clé requise, les réglages enregistrés ne sont ni lus ni modifiés. `test_demarrage_discord.py` démarre les deux bots sur un faux Discord local.

## Modes

- `dry_run = true` (défaut) : simulation, aucun achat.
- `source_annonces = "dossier"` : le Searcher lit les JSON déposés dans `simulation/entree` ou `local/entree`.
- `source_annonces = "vinted"` : le producteur `scraper_vinted.py` tourne à côté du Searcher et dépose les fiches dans le même dossier d’entrée. Il utilise son propre profil Edge (`Edge-Recherche`), car celui du moteur d’achat reste occupé. Les requêtes `requetes_vinted` tournent avec `order=newest_first`. Les IDs déjà vus restent en SQLite après redémarrage ; une baisse de prix peut relancer l’annonce. En cas de 403, 429 ou captcha, alerte urgente puis pause d’au moins 24 h, gardée après un redémarrage. Aucun contournement.
- Les alertes indiquent `prix_par_go` et `score_affaire` (`EXCELLENTE` / `BONNE` / `CORRECTE`). Les filtres vendeur (`avis_vendeur_min`, `note_vendeur_min`, `vendeurs_bloques`) restent permissifs à 0.
- Le moteur conserve la page Edge ouverte entre deux annonces et journalise `detection_ms`, `checkout_ms` et `total_ms`.
- Le tableau local (`port 47832`) est un CRM : vue d'ensemble, flux, inventaire P&L, niches DDR5 / iPhone, règles Autocop & simulateur, studio revente & brouillons, alertes, export CSV. Les routes historiques `/`, `/etat`, `/stop`, `/ajout`, `/controle` restent en place. Les règles vivent dans `regles_autocop.json` (API `/api/autocop/*`). Studio : `/api/revente/*` (dont `/api/revente/courbe-prix` et `/api/revente/optimiser-photo`, photos uniquement sous `brouillons_vinted/`). Statut IA : `/api/ia/statut`. Santé système : `/api/systeme/sante`. Scoring vendeurs : `/api/systeme/vendeurs`. Bilan nocturne : `/api/rapport/bilan?heures=12`. Manifeste PWA : `/manifest.json` (« Resell Studio »). Cockpit multi-compte : `/multicompte-nego`.
- Studio revente : l'annonce ne reprend que ce que tu as écrit (état, test, pièce changée). Ce qui manque s'affiche dans « À confirmer avant de publier », et une vente à perte est signalée. Tes photos (JPG, PNG, WebP, 5,9 Mo max) sont redressées, mises au propre et jointes au brouillon quand tu le sauves ; tes originaux ne changent pas.
- « Remplir dans Edge », sur un brouillon sauvé : ouvre le formulaire de vente Vinted dans l'Edge du projet, écrit titre, description et prix, joint les photos, puis s'arrête. Le bot ne clique sur aucun bouton : tu relis, tu choisis catégorie, marque et état, et tu cliques toi-même sur « Enregistrer le brouillon ». Connexion ou captcha : c'est toi qui les fais. Un champ non reconnu ou déjà rempli est listé « À remplir à la main ». L'Edge du projet ne sert qu'à une chose à la fois : ferme cette fenêtre avant de lancer l'autobuy.
- Interface : `tableau.html` (structure) + `static/stripe.css`, `static/app.js`, `static/charts.js`, `static/theme.js`, servis par `/static/<fichier>` (nom strict, extensions en liste blanche, aucun sous-dossier). Aucun CDN, aucun script inline : la CSP n'autorise que `script-src 'self'`. Vues : Cockpit live (veille + KPIs + santé + pipeline), Journal des décisions, Bilan nocturne, Stock & P&L (kanban glisser-déposer, gain par heure, étiquettes à code-barres, filtre « À réparer uniquement »), Studio revente (courbe de prix, calendrier de publication), Argus & réparation (calculateur `/api/reparation/marge`, contrôle qualité iPhone en 14 points, pièces détachées), Réparation (téléphones à réparer, coût / temps / risque / bénéfice net, calculateur `/api/reparations/simuler`), Croissance (objectifs du mois, répartition du capital, radar des prix), Compta & export, Règles Autocop (simulateur + backtest), Checkouts, Niches, Santé & alertes, Vendeurs. Raccourcis : `Ctrl K` ou `/` (palette de commandes), `1`–`9` (vues). Thème clair/sombre mémorisé.
- `niches_actives = ["ddr5"]` par défaut. `seuil_autocop_euros = "0.00"` conserve l'Autocop historique. `backoff_base_s` règle la pause après un refus Vinted. `scan_adaptatif = true` cadence Edge-Recherche selon l'heure Europe/Paris. Un vendeur suspect (`score < 35` ou paiement hors Vinted) bloque l'achat auto, sans changer les filtres vendeur permissifs.

Le mode achat réel exige aussi `autorisation_plateforme = true` et `dry_run = false`. Les plafonds `plafond_euros` (article) et `plafond_livre_euros` (total livré) s’appliquent ensemble. `budget_jour` fixe le budget de départ des achats automatiques ; ensuite, c’est la valeur choisie dans Discord qui s’applique, et `/statut` l’affiche.

## Discord

- `Lancer-Panneaux.bat` ouvre les salons privés sans moteur de paiement. `Arreter-Panneaux.bat` le ferme.
- `Lancer-Autobuy.bat` démarre le moteur, le Searcher et les salons.
- `Connecter-Discord.bat` lance exactement le même programme que `Lancer-Autobuy.bat`, moteur d’achat compris.
- Le jeton se saisit uniquement dans la console masquée (`Configurer-Discord.bat`). Ne jamais le coller dans un message. Une fois le jeton enregistré, la fenêtre propose l’essai de latence Goofy, sans paiement : Entrée sans rien écrire l’arrête là.
- Salon **#reglages** : panneau interactif pour plafonds, budget jour, format RAM, mots-clés, `dry_run`, source, pause / reprise.
- Salon **#reglages-autocop** : formulaire guidé en 5 étapes (produit, modèles, défauts, prix max conseillé ou libre, mode), presets 1-clic, simulateur, liste des règles, pause d'urgence, commandes `/autocop` (`lister`, `preset`, `prix`, `mode`, `activer`, `desactiver`, `supprimer`, `ajouter`, `simuler`). Le prix max conseillé suit revente estimée − réparation − marge cible. Activer une règle en autocop live demande une confirmation en MP. La **limite autocop / jour** (défaut 2, bornée 0–10) ne change qu'après confirmation en MP (Valider / Annuler, 10 min, jeton unique).
- Toutes les interactions Discord (slash, boutons, menus, modales, MP) sont réservées au propriétaire (`proprietaire_discord_id` / `proprietaire_id` / `DISCORD_OWNER_ID`). Sans identifiant configuré, le bot refuse tout le monde. Quota et protection anti-ban : `GET /api/securite/vinted`.
- Commandes slash réservées au propriétaire, à taper sur le serveur : `/statut` et `/reglages` (`voir`, `plafond`, `livre`, `budget`, `format`, `filtre`, `dry_run`, `source`, `pause`, `reprendre`). `/revente brouillon` prépare un brouillon Vinted local. `/serveur styliser` organise catégories et guide sans supprimer ni renommer de salon critique. `/bilan` (option `heures`, défaut 12) résume scans, affaires, blocages et santé. `/negociation simuler` et `/negociation statut` simulent une réponse acheteur (modèle `gpt-6.2-instant`, repli local). `/multicompte liste` et `/multicompte file` affichent les comptes de publication et la file anti-ban. `/urssaf` résume CA encaissé, cotisations micro-BIC, bénéfice net-net et plafonds. `/colis` liste les colis actifs et les alertes de retard. `/pieces` affiche le stock de pièces iPhone, la valeur immobilisée, les alertes de réassort et la capacité de réparation. `/tendances` résume les prix DDR5/iPhone et les heures d'or Vinted. `/litige` résume les dossiers de preuve (incomplets < 100 % et litiges ouverts). `/backup` crée un snapshot SHA-256 vérifié du CRM, hors secrets. `/objectifs` affiche la progression du mois, la projection de fin de mois et les flips restants. `/etiquette` résume la fiche atelier d'un lot CRM et donne le lien local de l'étiquette Code 128. `/capital` affiche la trésorerie libre vs immobilisée, l'indice de liquidité, la répartition optimale et le plan d'achat du jour. `/diagnostic` résume les iPhone contrôlés (prêts à publier vs à reprendre). `/taux-horaire` classe le €/h net-net par niche (RAM DDR5 vs iPhone). `/planning` liste les prochains créneaux optimaux de publication / republication Vinted sur 48 h.
- Fiscalité locale : `GET /api/fiscalite/resume` (`periode`, `acre=0|1`, `vl=0|1`) et `GET /api/fiscalite/declaration.csv`. Le taux URSSAF est configurable (`config.toml` : `taux_urssaf = 0.0`, défaut 0 %, ou `POST /api/fiscalite/taux` depuis Compta & export) ; les calculs et exports suivent ce taux. Suivi colis : `GET /api/colis/suivi` et `POST /api/colis/enregistrer`. Pièces : `GET /api/pieces/stock` et `POST /api/pieces/mouvement`. Radar marché : `GET /api/marche/tendances`. Litiges : `GET /api/litiges/dossiers`, `POST /api/litiges/enregistrer`, `GET /api/litiges/export?id=`. Sauvegardes : `GET /api/systeme/backups` et `POST /api/systeme/backups/creer`. Objectifs : `GET /api/objectifs/progression` et `POST /api/objectifs/definir`. Étiquettes : `GET /api/stock/etiquette.svg?code=` et `GET /api/stock/etiquette.html?id=`. Capital : `GET /api/capital/allocation` (`budget_libre`, `capital_total` optionnels). Diagnostics iPhone : `GET /api/reparation/diagnostics`, `POST /api/reparation/diagnostics/enregistrer`, `GET /api/reparation/diagnostics/fiche.html?id=`. Réparation CRM : `GET /api/reparations/opportunites` (`source`, `modele`, `risque_max`, `benefice_net_min`, `temps_max`, `tri`, `historique`) et `POST /api/reparations/simuler`. Rentabilité horaire : `GET /api/rentabilite/horaire` et `POST /api/rentabilite/temps`. Calendrier Vinted : `GET /api/revente/calendrier`.
- Toutes les commandes slash (`/statut`, `/reglages`, `/autocop`, `/revente`, `/serveur`, `/bilan`, `/negociation`, `/multicompte`, `/urssaf`, `/colis`, `/pieces`, `/tendances`, `/litige`, `/backup`, `/objectifs`, `/etiquette`, `/capital`, `/diagnostic`, `/taux-horaire`, `/planning`) sont publiées en une synchro d'arrière-plan (jusqu'à 45 s, un nouvel essai après 5 s), sans bloquer le démarrage.
- Cockpit local Multi-compte & négociation : `GET /multicompte-nego` (comptes de publication isolés, file anti-ban, simulateur d'offre). Rien n'est posté ni envoyé tant que `dry_run` reste actif.
- `ia_active = false` par défaut. Une clé éventuelle se lit uniquement via `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `OLLAMA_URL` ou le coffre Windows, jamais dans `config.toml`. Pour le coffre : `python -m keyring set "Resell-Autobuy/IA" anthropic` (ou `openai`), la clé se tape sans s'afficher. `ia_fournisseur` choisit le service ; `ANTHROPIC_MODEL`, `OPENAI_MODEL` et `OLLAMA_MODEL` changent le modèle.
- ChatGPT gratuit (sans tokens Codex ni clé API) : dans le Studio revente, coche **Utiliser ChatGPT gratuit**, puis **Ouvrir ChatGPT dans Edge**. Connecte-toi une fois au compte ChatGPT gratuit dans le profil dédié `Edge-ChatGPT` (distinct des profils Vinted). L'état s'affiche en français : désactivé, connexion requise, prêt, limite, captcha. Rythme humain (pause, quotas horaires). Captcha, blocage ou limite du palier gratuit : aucun contournement, repli local. Aucun cookie ni jeton interne n'est lu.
- Avec l'IA active, le texte de l'annonce part chez le fournisseur choisi (rien ne sort du PC avec Ollama) et chaque appel est facturé par lui, sauf ChatGPT gratuit qui passe par l'interface web. Le modèle Claude par défaut (`claude-opus-5-6`) conserve les données 30 jours. L'IA reformule sans rien ajouter : une promesse, un chiffre ou un défaut oublié fait garder le texte local. Son prix est une indication à part.
- Second avis IA : envoyé après une alerte ambiguë (description courte, confiance basse), au plus 20 par heure. Il n'achète rien, ne bloque rien, et l'alerte ne l'attend jamais.
- **Mots exclus** : une annonce qui en contient un est rejetée. **Mots obligatoires** : l’annonce doit en contenir au moins un pour déclencher une alerte RAM ou un achat automatique. Le tableau local, lui, continue de l’afficher. Liste vide : aucun filtre.
- Montants, mode réel, source Vinted et reprise en mode réel demandent une confirmation privée : « avant → après », 60 secondes, un seul usage. Le reste s’applique tout de suite.
- Toute modification, sauf Pause et Reprendre, arrête Autocop : le réactiver dans **#autocop**.
- Un bot lancé en simulation y reste jusqu’au prochain `Lancer-Autobuy.bat`, même si le mode réel est choisi entre-temps. Le retour en simulation est immédiat.
- `/statut` montre le mode actif, le budget restant et les cinq dernières alertes. Un `reglages.json` abîmé est signalé ; au démarrage, il arrête le bot au lieu de remettre les limites de `config.toml`.
- Les commandes sont publiées sur le serveur seulement. Le bot iPhone utilise la même application Discord : une publication globale effacerait les siennes.
- Un 3DS ou un captcha envoie tout de suite une alerte au propriétaire en MP et dans **#autocop**, avec titre, prix et lien. La validation reste manuelle.

Dans **#autocop**, **Plafond et budget** règle encore le pilote automatique. Dans **#autop**, les filtres d’articles restent des alertes sans paiement.

## Changer de PC

`Exporter-Donnees.bat` copie les données et les réglages sur une clé USB, `Importer-Donnees.bat` les remet sur le nouveau PC, en alertes seules. Aucun jeton, mot de passe ni profil Edge n'est copié. Étapes complètes : `MIGRATION-PC.md`.

## Après un redémarrage du PC

Rien ne se relance tout seul, y compris après une coupure : le projet n’installe aucun démarrage automatique.

1. Relancer un seul des deux, à la main : `Lancer-Panneaux.bat` (salons et alertes, sans achat) ou `Lancer-Autobuy.bat`. En mode réel, ce dernier attend la touche Entrée dans sa console avant de démarrer.
2. Aucun fichier à supprimer. Windows libère `discord.lock` à l’arrêt du programme, même brutal, et le lancement efface `STOP` et `STOP_PANNEAUX`. Une Pause, elle, reste active jusqu’à `/reglages reprendre`.
3. Les réglages enregistrés s’appliquent au lancement : vérifier mode, pause et Autocop avec `/statut`. Si un achat était en cours à la coupure, regarder d’abord les commandes sur Vinted.

« Un service Discord est déjà actif » : l’autre fenêtre tourne encore. Fermer les panneaux avec `Arreter-Panneaux.bat` (l’autobuy avec Ctrl+C), attendre quelques secondes, puis relancer.

## Application Resell V1

Pour le CRM V1 : `Lancer-Resell.bat` démarre le CRM, les chercheurs et Discord ; `Statut-Resell.bat` et `Diagnostic-Resell.bat` vérifient le service ; `Redemarrer-Resell.bat` relance l’ensemble ; `Arreter-Resell.bat` arrête tous les composants. Détails dans `DEMARRAGE-CRM.md`.

`Resell.exe` (construit par `build_exe.bat` dans `dist\`) ouvre le CRM dans une vraie fenêtre d’application et démarre ces mêmes services ; sa fermeture arrête tout proprement. Voir `DEMARRAGE-CRM.md`.

## Arrêt

`Urgence.bat`, le bouton Pause, le fichier `STOP` ou Ctrl+C. Un ordre déjà envoyé ne s’annule pas : vérifier Edge et Vinted.

Les conditions de Vinted imposent une autorisation pour les outils externes. `autorisation_plateforme` ne fournit aucune autorisation.
