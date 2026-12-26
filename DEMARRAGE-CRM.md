# Resell V1.0 sous Windows

## Raccourci Windows Resell

1. Fermer la fenêtre Resell et arrêter la V1 déjà ouverte avant la mise à jour. Conserver le dossier complet `Resell-V1.0` à côté du dossier de compilation ou dans Documents. Le lanceur dépend de Python, des modules du projet et de Microsoft Edge WebView2.
2. Depuis le dossier de compilation, exécuter `python -m pip install --target build\outils pyinstaller pywebview` si les outils manquent. Double-cliquer sur `Installer-Resell.bat`. Le script appelle `build_exe.bat`, copie uniquement `Resell.exe` dans la V1 et crée ou met à jour le raccourci **Resell** sur le Bureau de l’utilisateur. Aucun droit administrateur requis. Relancer le script pour mettre à jour le binaire et le même raccourci.
3. Double-cliquer sur **Resell**. Si le port est occupé, fermer le service existant avant de réessayer. Le lanceur ne ferme pas de processus tiers. Pour une session sans collecte externe ni Discord, lancer `Resell.exe --local` depuis le dossier de la V1.

Le dossier contenant l’exécutable et les fichiers `resell_v1.py` et `config.toml` est prioritaire. Dans `dist`, le lanceur essaie aussi le répertoire parent. À défaut, il cherche `Resell-V1.0` à côté de son dossier, puis dans Documents. La variable `RESELL_APP_BASE` impose une autre destination à l’installation et au démarrage. Si elle pointe sur un dossier incomplet, l’opération s’arrête. Le raccourci utilise le dossier installé comme répertoire de travail.

## Application Windows Resell.exe

Avec Python du PATH et les dépendances V1 déjà installées, exécuter
`python -m pip install pyinstaller pywebview` puis `.\build_exe.bat`.
Le runtime Microsoft Edge WebView2 doit être installé.
Double-cliquer sur `dist\Resell.exe` ou créer un raccourci vers ce fichier.
Conserver le dossier du projet à sa place. L’exécutable utilise le Python
du PATH pour lancer `resell_v1.py service` dans le projet.

Le CRM s’ouvre sur 127.0.0.1:47832 dans une fenêtre unique. Fermer cette
fenêtre demande l’arrêt de V1 et attend la fin des processus. Arrêter au
préalable toute instance lancée par batch. Les paiements restent en simulation.
La collecte et les alertes Discord suivent les règles du démarrage standard.
Pour éviter tout envoi Discord et toute collecte externe, lancer
`.\dist\Resell.exe --local`. L’option `--test-local` ajoute une fermeture
automatique trois secondes après chargement et écrit les erreurs dans
`test-local.log`. Ces deux options utilisent le dossier `simulation` du projet.
La variable `RESELL_APP_BASE` désigne un autre dossier projet : l’exe y lance
`resell_v1.py` et ses données vont dans `<dossier>\simulation`. Le port lu est
celui de `<dossier>\config.toml`. Si ce port est déjà occupé, l’exe affiche un
message et ne démarre rien, sans arrêter l’instance existante. Si `pyinstaller`
et `pywebview` ne sont pas installés dans le Python du PATH, `build_exe.bat`
utilise `build\outils` (`python -m pip install --target build\outils pyinstaller pywebview`).

Installation locale : `C:\Users\rocke\Documents\Resell-V1.0`. Les cinq fichiers batch existent aussi dans `Resell-Autobuy` et ciblent cette installation. Utiliser Python du PATH avec les dépendances du projet.

- `Lancer-Resell.bat` ouvre http://127.0.0.1:47832 après démarrage du CRM, du worker dossier et de Discord. `Lancer-Resell.bat --local` démarre sans Discord si le service est arrêté.
- `Statut-Resell.bat` et `Diagnostic-Resell.bat` vérifient le service et les bases.
- `Arreter-Resell.bat` demande l'arrêt de tous les composants V1. `Redemarrer-Resell.bat` attend la fermeture puis relance.

Le démarrage standard garde les paiements en simulation. Sur ce poste, le fichier local `simulation\collecte-autorisee` permet la collecte réelle Vinted et Leboncoin. En cas de refus, respecter la pause du site. Stock, offres et comptabilité du mode alertes restent dans `Resell-V1.0\simulation`. Les identifiants Discord restent dans le coffre Windows.

### AutoCop réel sur ce poste

`Lancer-Resell.bat --reel` depuis PowerShell (`.\Lancer-Resell.bat --reel`) ouvre le parcours interactif. Confirmer le propriétaire Discord, se connecter soi-même à Vinted dans Edge puis valider dans la console. **Des achats sans clic sont alors possibles.** Laisser la console ouverte. La bascule arrête les alertes isolées et utilise `Resell-Autobuy\local` pour le journal de dépenses, les règles et le stock existants. La collecte Leboncoin reste suspendue pendant ce mode après son refus HTTP.

Dans **Cockpit live → Réglages & Autocop**, modifier le plafond livré puis enregistrer. Les trois règles DDR5 Vinted sont plafonnées à 42 €, 50 € et 50 €. Limites cumulatives : 50 € par jour et 2 achats maximum. Un plafond inférieur prime. Les réglages du mode réel sont distincts après la première bascule. Les autres catégories et plateformes ne sont pas autorisées au paiement par ce lanceur.

`Arreter-Resell.bat` arrête les services en cours. Après redémarrage ordinaire les paiements sont de nouveau en simulation. Pour réactiver le mode réel, reprendre le parcours interactif.

Les annonces admissibles importées après connexion peuvent déclencher un **vrai message Discord** marqué simulation dans le salon privé `autop`. Pour tester sans message, arrêter puis lancer avec `--local`. Les commandes déjà publiées sont rattachées localement. Le lanceur ne réinstalle pas les anciens panneaux et n'envoie pas de MP. Ne pas lancer simultanément le bot historique.

Depuis `Resell-V1.0`, importer un fichier autorisé avec `python -X utf8 leboncoin_searcher.py --fichier "C:\chemin\page.html" --root .\simulation`. Les autres fiches JSON compatibles vont dans `simulation\entree`.

## Installation manuelle de test du CRM seul

Cette procédure utilise uniquement `simulation/`, avec des annonces de test. Elle ne lance ni Discord, ni moteur d'achat, ni producteur Vinted, ni le watchdog de relance `surveiller_resell.py`.

## Prérequis et installation

- Windows, Python **3.11 ou plus récent** et un navigateur.
- Une copie de test du projet. Ouvrir PowerShell dans sa racine, puis vérifier Python et créer l'environnement :

```powershell
python --version
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Edge n'est pas nécessaire à l'import manuel. Aucun jeton Discord ni compte marchand n'est requis.

## Démarrer en simulation, source dossier

Les réglages effectifs peuvent venir de `config.toml` et de `reglages.json`. Les vérifier sans les modifier :

```powershell
.\.venv\Scripts\python.exe -c "from searcher import config; c=config(); assert c['dry_run'] is True, 'dry_run doit être True'; assert c['source_annonces'] == 'dossier', 'source_annonces doit être dossier'; print('OK : simulation, source dossier')"
```

Si une assertion échoue, ne pas poursuivre dans cette copie : utiliser une copie de test correctement réglée. Ne pas changer les réglages pendant le fonctionnement.

Démarrer ensuite le tableau et son worker de dossier :

```powershell
.\.venv\Scripts\python.exe assistant_ram.py
```

Le worker lit `simulation\entree`. La source `dossier` empêche le démarrage du producteur Vinted. Ne pas lancer `connecter.py`, `Lancer-Autobuy.bat`, `service_panneaux.py` ou `surveiller_resell.py` pour ce scénario.

> `watchdog_resell`, appelé par le worker, ne lance ni ne relance aucun programme : il journalise seulement la santé dans `simulation\sante_systeme.json`. Le watchdog de relance externe reste arrêté.

## Importer une page Leboncoin enregistrée

Enregistrer manuellement une page de recherche de test en HTML, sans donnée personnelle. Avec le CRM dans le premier terminal, ouvrir un second PowerShell dans la même racine :

```powershell
.\.venv\Scripts\python.exe leboncoin_searcher.py --fichier ".\page-leboncoin.html" --root ".\simulation"
```

`--fichier` lit le HTML local, sans accès réseau. Les fiches retenues sont déposées dans `simulation\entree`, puis consommées par le worker du CRM. Le `--root` doit donc rester **`.\simulation`**, comme au démarrage. Une annonce déjà vue ou sans prix valide peut ne produire aucun dépôt. Ne pas utiliser `--once` ou `--loop` pour ce scénario hors ligne. Leboncoin reste en achat manuel.

Le format des pages Leboncoin est encore marqué « à confirmer » dans le code : valider l'import sur des fixtures enregistrées, sans contournement des restrictions d'accès.

## URL et arrêt

- Ouvrir l'URL affichée dans la console, par défaut **http://127.0.0.1:47832**. Le serveur n'écoute que sur `127.0.0.1`.
- Arrêter avec **Ctrl+C** dans le terminal du CRM. Le programme pose `simulation\STOP` et attend l'arrêt du worker.
- Si le port est occupé, ne pas empiler les instances : arrêter l'instance existante avant de recommencer.

Rester sur les fonctions locales du CRM. Les actions de publication, de connexion IA ou de réglages ne font pas partie de ce parcours isolé.

## Test de vérification

Depuis la racine, CRM arrêté :

```powershell
.\.venv\Scripts\python.exe -m pytest test_crm.py -q
```

Ce test utilise des dossiers temporaires et un serveur local sur un port libre ; il ne contacte aucun service externe.
