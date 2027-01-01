# Changer de PC

Suis les étapes dans l'ordre. **Ne fais jamais tourner l'ancien et le nouveau PC en même temps** : deux bots Discord avec le même jeton se gênent, et tes données se séparent.

Conseil d'achat : 16 Go de RAM au minimum.

## 1. Avant, sur l'ancien PC

1. Regarde dans `Documents` quels dossiers tu as : `Resell-Autobuy`, et peut-être `Resell-V1.0`. Note leurs noms.
2. Mets le projet à jour (`git pull`) dans le dossier où tu vas lancer l'export.
3. Ferme Resell, puis lance `Arreter-Resell.bat` et `Arreter-Panneaux.bat`.
4. Double-clique sur `Exporter-Donnees.bat` et donne un dossier sur une clé USB (jamais dans le projet).
5. Si tu as un deuxième dossier, exporte-le aussi. Dans PowerShell, depuis le premier dossier :
   `python -X utf8 migration_pc.py exporter --destination E:\resell --racine "$HOME\Documents\Resell-V1.0"`
6. Note l'adresse du dépôt : `git remote get-url origin`.
7. Ne supprime rien sur l'ancien PC.

Le zip contient tes données (bases, réglages, photos). Ne l'envoie à personne.
Il ne contient ni jeton, ni mot de passe, ni cookies, ni profils Edge, ni journaux.

## 2. Installer, sur le nouveau PC

1. Vérifie que Microsoft Edge est là.
2. Installe Git (git-scm.com).
3. Installe Python 3.13 (python.org) en cochant « Add python.exe to PATH ».
4. Dans PowerShell, clone sous le nom `Resell-V1.0` (c'est là que `Resell.exe` s'installe) :
   `cd $HOME\Documents` puis `git clone <adresse du dépôt> Resell-V1.0`
5. Dans ce dossier, installe les modules deux fois (certains `.bat` prennent `.venv`, d'autres le Python du PC) :
   1. `python -m pip install -r requirements.txt pyinstaller pywebview`
   2. `python -m venv .venv`
   3. `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`
6. Double-clique sur `Installer-Resell.bat`. Il fabrique `Resell.exe`, le garde dans `Documents\Resell-V1.0` et crée le raccourci **Resell** sur le Bureau.
7. Si tu avais aussi `Resell-Autobuy`, clone-le de la même façon sous ce nom.
8. Ne lance pas encore Resell.

## 3. Importer tes données

1. Glisse chaque zip sur `Importer-Donnees.bat` du dossier de même nom (le nom est dans le nom du zip). Si tu n'avais que `Resell-Autobuy`, importe son zip dans les deux dossiers.
2. S'il dit qu'il y a déjà des données (même seulement un `config.toml` différent), réponds `O`. Les anciennes vont dans `sauvegardes\avant-import-...`.
3. Après l'import, tu es en **alertes seules** : simulation, pilote désarmé, fichier `STOP` posé. Lancer Resell toi-même retire le `STOP`.
4. Si Vinted avait demandé une pause sur l'ancien PC, elle continue sur le nouveau : c'est voulu.
5. Le fichier `simulation\collecte-autorisee` n'est pas copié. Si tu l'avais et que tu veux la collecte Vinted et Leboncoin, recrée-le (fichier vide).
6. N'importe que des zips faits sur ton ancien PC, jamais un fichier reçu de quelqu'un.
7. Ne mets jamais le `config.toml` importé dans un commit : le dépôt est public.

## 4. Te reconnecter à la main

Les profils Edge ne sont pas copiés : tu dois te reconnecter.

1. Discord : lance `Configurer-Discord.bat`, colle le jeton du bot (saisie masquée), puis confirme ton compte.
2. Vinted : rien à faire en alertes seules. Pour les achats automatiques, plus tard : `.\.venv\Scripts\python.exe edge_projet.py` ouvre le Edge du projet. Connecte-toi par e-mail et mot de passe (Google refuse cette fenêtre), puis appuie sur Entrée.
3. Leboncoin : `.\.venv\Scripts\python.exe scraper_leboncoin.py --connexion`, puis fais ce que le site demande.
4. Si tu t'en servais : clé OpenAI ou Anthropic, ChatGPT dans Edge-ChatGPT, Grok.
5. Ne connecte jamais ton compte Vinted dans Edge-Recherche.

## 5. Démarrer avec Windows (si tu veux)

1. Fais `Win + R`, tape `shell:startup`, puis Entrée.
2. Copie dans ce dossier le raccourci **Resell** du Bureau.
3. Pour l'enlever, supprime ce raccourci.

## 6. Vérifier

1. Dans le dossier du projet : `python -X utf8 migration_pc.py verifier`
2. Chaque ligne dit `OK` ou `À FAIRE`. Le démarrage automatique reste `À FAIRE` si tu n'en veux pas.
3. Lance Resell, regarde que ton stock et tes ventes sont là, et qu'une alerte Discord arrive.

## 7. Revenir en arrière

1. Arrête tout sur le nouveau PC (et enlève le raccourci de démarrage).
2. Relance l'ancien PC : rien n'y a été modifié.
3. Ce que tu as saisi entre-temps sur le nouveau PC se rapporte en l'exportant, puis en l'important sur l'ancien (réponds `O`).
