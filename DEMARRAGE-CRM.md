# Resell V1.0 sous Windows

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
