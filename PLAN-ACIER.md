# Plan acier — AUTOBUY sur Chrome personnel + salon autocop

État : proposition, à valider. Aucun achat réel n'est déclenché par ce plan.
La règle reste : test Goofy d'abord (jusqu'à « Payer visible », sans cliquer Payer),
puis mise en œuvre par jalons avec tests hors ligne avant tout essai réel.

## Ce qui est déjà solide

- Chaîne Searcher (JSON → SQLite) → boucle Discord (100 ms) → MP privé + bouton AUTOBUY
  (90 s, usage unique, propriétaire vérifié) → `Achat.execute` → contrôles JS
  (`controles.py`) → un seul clic Payer si total livré ≤ plafond (`plafond_euros`).
- Verrou d'ordre unique (`Achat.lock`, `pending`), enregistrement `orders` avant paiement,
  fichier `STOP` d'urgence, journalisation des latences.
- 23 tests hors ligne OK (dont 7 nouveaux pour l'accès Discord et le format du jeton).
- Mode installé : `dry_run = false`, `autorisation_plateforme = true` (déclaratif).

## Autorisations données par le propriétaire (à intégrer)

1. Utiliser le PC et ouvrir le Chrome personnel du propriétaire.
2. Payer avec la carte bancaire enregistrée (déjà liée au compte Vinted / Mangopay).
3. Livraison : point relais Mondial Relay — Intermarché Le Val d'Hazey,
   19 rue Charles de Gaulle — et alentours proches (Vinted Go, Chronopost).

## 1. Navigateur : ouvrir le Chrome personnel

Constat mesuré : Chrome 159 installé, profil `Default` présent (1 compte Google).
Depuis Chrome 136, `--remote-debugging-port` et `--remote-debugging-pipe` sont ignorés
sur le répertoire de données par défaut. Playwright ne peut donc pas piloter directement
le profil `Default` réel.

Décision recommandée :
- Playwright `launch_persistent_context` avec `channel="chrome"`, `headless=False`, et un
  dossier de profil Chrome dédié au projet (ex. `%LOCALAPPDATA%\Resell-Autobuy\Chrome`).
  C'est le Chrome du propriétaire (même binaire, fenêtre visible), avec une session Vinted
  que l'utilisateur connecte lui-même une fois ; aucun cookie, mot de passe ni numéro de
  carte n'est copié ni exporté.
- Le lanceur vérifie que Chrome n'a pas déjà le profil ouvert (verrou) et affiche un
  message clair sinon.
- En mode réel, le Chrome reste ouvert entre les clics ; en simulation, Edge headless
  des tests reste inchangé.

Alternative à expérimenter en labo avant de trancher :
- Le consentement manuel `chrome://inspect/#remote-debugging` (Chrome 144+) permettrait
  de se connecter au Chrome `Default` réel via CDP (`connect_over_cdp`). Plus proche de
  l'idée « mon Chrome personnel », mais autorisation à refaire et surface plus large.

Changements concrets :
- `discord_achat.main()` : remplacer `pw.chromium.launch(channel="msedge")` par
  `launch_persistent_context(...)` ; une page de travail (`context.pages[0]` ou nouvelle
  page) ; fermeture propre dans `finally` ; refus si la page est déjà sur `/checkout`
  ou `/payment` (règle déjà présente).
- `latence.py` : même navigateur pour le test Goofy (ou garder Edge pour le diagnostic
  en cours, puis basculer).
- `config.toml` : clés `navigateur` / `profil_chrome` si le chemin doit être réglable.

## 2. Paiement : carte enregistrée, jamais saisie par le bot

- Le bot ne saisit, n'affiche et ne stocke aucun numéro de carte ni CVV. Le moyen de
  paiement doit être déjà sélectionné par Vinted dans le checkout.
- Contrôle final étendu : aucun champ de saisie de carte visible, sinon arrêt avant Payer.
- Si une authentification bancaire (3DS) apparaît : le bot s'arrête et l'utilisateur
  valide lui-même dans son application bancaire. Validation bancaire toujours manuelle.
- Le clic AUTOBUY reste l'autorisation ; l'autocop (section 5) n'achète que des produits
  prédéfinis et armés explicitement. Plafond dur : 50,00 € livré.

## 3. Livraison : point relais fixé

- `config.toml` : liste blanche ordonnée des points de retrait acceptés, ex.
  `point_relais = ["Intermarché Le Val d'Hazey — 19 rue Charles de Gaulle"]`
  (y ajouter les Vinted Go / Chronopost proches retenus).
- Sur le récapitulatif, le moteur vérifie que le point sélectionné correspond à la liste
  (nom + adresse) avant tout clic Payer ; s'il manque, diffère ou si le transporteur de
  l'annonce ne le propose pas : arrêt, aucun paiement, alerte dans le MP.
- Piste à valider en labo : définir ce point relais comme adresse de livraison préférée
  dans le compte Vinted pour qu'il soit présélectionné par le site. Sinon, ajouter la
  sélection automatisée du point relais dans le checkout, limitée à la liste blanche.

## 4. Bouton AUTOBUY

- La logique existe déjà (vérification propriétaire/salon/message/fraîcheur, fiche
  exacte, prix, récapitulatif stable, total ≤ plafond, clic unique).
- Seul le navigateur change (Chrome persistant). Garder le verrou, le « clic unique »,
  l'expiration 90 s, `orders` enregistré avant Payer, et l'absence de relance.
- Après un parcours, revenir à une page neutre (accueil Vinted) pour ne pas laisser une
  page checkout ouverte.

## 5. Salon « autocop » : achat seul de produits prédéfinis

- Produits prédéfinis = liste blanche de règles (format, capacité, prix max livré, état),
  ex. DDR5 16 Go DIMM/SO-DIMM ≤ 50 €. L'autocop ne peut acheter QUE cela.
- Source de détection autonome obligatoire (le Searcher actuel n'écoute que le dossier
  `entree`) : soit une veille Vinted via le Chrome (recherche avec filtres, rythme lent,
  aucun contournement de CAPTCHA), soit la réutilisation auditée des modules de veille de
  l'ancien projet — sans lancer l'ancien bot en parallèle. Décision à prendre avant J3.
- Sécurité : autocop désactivé par défaut ; armement explicite par l'utilisateur dans le
  salon ; arrêt immédiat par `Urgence.bat`/`STOP` ; un seul moteur d'achat (même verrou
  que l'AUTOBUY) ; plafond 50 € livré ; contrôles identiques (fiche, total, point relais,
  pas de saisie carte) ; chaque achat autonome journalisé et posté dans le salon autocop.
- Le salon est réservé au propriétaire (permissions Discord + vérification du bot) ;
  le bot n'écrit que dans le MP et ce salon.

## Jalons et critères d'acceptation

- J0 (en cours) : diagnostic ValueError corrigé (traceback + étapes dans
  `latence-test.log`) ; jeton Discord neuf saisi par l'utilisateur dans le coffre ;
  test Goofy réel jusqu'à « Payer visible » sans clic Payer.
- J1 : Chrome persistant (profil dédié) branché ; test Goofy dans Chrome, sans paiement.
  Critère : « Payer visible » atteint, aucun clic Payer.
- J2 : contrôles point relais + absence de carte + détection 3DS ; tests hors ligne avec
  pages fictives (point autorisé, point absent, champ carte, 3DS).
- J3 : salon autocop + veille + armement/désarmement ; tests hors ligne de bout en bout,
  aucun achat réel.
- J4 : validation terrain : essai réel par clic AUTOBUY puis autocop armé, sous plafond.

## Garde-fous non négociables

- Aucun contournement de CAPTCHA, protection ou validation bancaire.
- Aucun secret dans le chat ni dans le dépôt ; jeton Discord à régénérer (compromis)
  et à stocker dans le coffre Windows (`Resell-Autobuy/Discord`).
- Aucun export/copie de cookies, mots de passe ou données de carte.
- Ordre déjà envoyé non annulable : toujours vérifier Chrome/Vinted et la banque.
- `autorisation_plateforme` reste déclaratif : ne le laisser à `true` que si Vinted a
  effectivement autorisé cet usage.
