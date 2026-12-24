# Démarrer Resell bot

**Paiement réel possible.** Le bot ouvre Google Chrome réduit. Utilise Alt+Tab pour te connecter à Vinted dans cette fenêtre. Dès la connexion, AUTOCOP peut payer automatiquement la DDR5 admissible sous 50 € tout compris, une fois par jour. Pour suspendre cette règle, utilise `/autocop pause`. AUTOBUY clique sur « Acheter » sans payer. Le bouton AUTOCOP manuel peut payer jusqu'à 100 € par achat. Voir `chasseur-iphone/LISEZMOI.md`.

Le projet est dans `Documents\Resell bot`. Les commandes se collent dans **PowerShell** (menu Démarrer, tape « PowerShell »).

**Le bot marche seulement si ce PC est allumé, pas en veille et connecté à Internet.** Après un redémarrage du PC, il faut le relancer.

## Ce qu'il y a dedans

- `chasseur-iphone` : le bot Discord, ses réglages, sa mémoire (`donnees.db`) et l'extension AUTOBUY. Le mode d'emploi complet est dans `LISEZMOI.md`.
- `atelier` : le pont vers ChatGPT. Il lui faut l'application Codex d'OpenAI, installée et connectée sur ce PC.
- `page_atelier` : la page commune avec Claude et ChatGPT, et ses notes.
- `essais_autobuy` : les bancs d'essai de l'extension.
- `pour_ton_obsidian` : les notes pour Obsidian et le ZIP du code.

## Lancer

Double-clique sur `lancer.bat` dans `chasseur-iphone`, ou :

```powershell
& "$HOME\Documents\Resell bot\chasseur-iphone\lancer.bat"
```

Pour vérifier, la fin du journal doit dire « Connecté en tant que » :

```powershell
Get-Content "$HOME\Documents\Resell bot\chasseur-iphone\bot.log" -Encoding UTF8 -Tail 5
```

## Seulement le CRM et l'expert Discord, sans Vinted

Double-clique sur `service.bat` dans `chasseur-iphone`. Il fait une sauvegarde, relance le service et vérifie qu'il répond. Il ne scanne rien, n'achète rien et n'écrit à personne. Le CRM s'ouvre ensuite sur ce PC : http://127.0.0.1:47726

Le parcours complet d'un téléphone, de l'annonce à la vente, est expliqué dans `MODE_EMPLOI_CRM.md`.

Pour essayer le CRM avec des données inventées, sans risque : `demo_crm.bat`. Pour ouvrir ton vrai CRM sans Discord : `ouvrir_crm.bat`. Le service et le bot complet ne tournent jamais en même temps.

## Arrêter

```powershell
& "$HOME\Documents\Resell bot\chasseur-iphone\arreter.bat"
```

## Mettre à jour

1. Arrête le bot, puis fais une sauvegarde :

```powershell
python "$HOME\Documents\Resell bot\chasseur-iphone\sauvegarde.py" "avant mise a jour"
```

2. Remplace les fichiers du code par les nouveaux. **Ne remplace jamais** `config.toml`, `donnees.db` ni `autobuy_extension\config.js`.
3. Installe ce qui manque, puis relance le bot :

```powershell
python -m pip install -r "$HOME\Documents\Resell bot\chasseur-iphone\requirements.txt"
```

## Revenir à une sauvegarde

Le CRM fait une copie par jour quand il tourne : la base, le code, les brouillons et leurs photos. Pour tout recréer dans un **dossier neuf**, sans toucher aux données en place :

```powershell
python "$HOME\Documents\Resell bot\chasseur-iphone\sauvegarde.py" restaurer derniere "$HOME\Desktop\Copie Resell bot"
```

S'il manquait déjà des fichiers le jour de la copie, il te le dit et s'arrête : ajoute `partiel` à la fin de la commande pour reprendre le reste.

Tes codes secrets n'y sont pas : recopie ensuite `config.toml` et `autobuy_extension\config.js`.

## Jamais deux copies en même temps

Sur ce PC, la deuxième copie refuse de démarrer (« Le bot tourne déjà »). **Sur deux PC différents, rien ne l'empêche** : tu recevrais tout en double et les deux mémoires ne seraient plus d'accord.

## Tes clés

Elles sont dans `chasseur-iphone` : `config.toml`, `donnees.db`, `autobuy_extension\config.js` et `Autobuy_extension.zip`.

**Ne partage jamais le dossier entier et ne le mets pas en ligne** : avec tes clés, quelqu'un peut prendre le contrôle de ton bot.

Pour montrer le projet, donne `pour_ton_obsidian\06 Resell bot\Resell_bot_code.zip` : c'est le code sans aucune clé. `Obsidian_Resell_bot.zip` (les notes et le code) n'en contient pas non plus. `Autobuy_extension.zip`, lui, contient ton code secret : garde-le pour tes propres PC.
