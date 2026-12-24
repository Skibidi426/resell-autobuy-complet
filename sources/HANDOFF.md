# Passation entre Claude et Codex

Contexte commun, à lire avant chaque tâche. Les tâches sont dans `TASKS.md`, les priorités dans `ROADMAP.md`.

## Le projet

Achat de téléphones cassés, réparation et revente en France, pour un particulier francophone qui a peu de trésorerie. **Une estimation trop optimiste lui coûte de l'argent : dans le doute, afficher « à vérifier » plutôt qu'un bénéfice.**

| Partie | Fichiers (dans `chasseur-iphone/`) |
|---|---|
| CRM local, `http://127.0.0.1:47726` | `crm_local.py` (serveur), `crm_stock.py` (stock, ventes), `crm_flux.py` (annonces, offres, brouillons, journal) |
| Interface du CRM | `atelier.html`, `atelier.css`, `atelier.js`, `atelier_flux.js` (sans dépendance ni CDN) |
| Expert Discord par captures | `expert_mobile.py` (calculs), `expert_discord.py` (salon privé) |
| Brouillons d'annonces | `brouillons.py`, `brouillons_discord.py`, `brouillons_pc.py` |
| Moteur, prix, suivi | `moteur.py`, `analyse.py`, `modeles_atelier.json`, `recherche/ecrans.json` |
| Service Discord sûr | `discord_brouillons_seuls.py`, relancé par l'utilisateur avec `service.bat` (sauvegarde, démarrage, vérification dans `service.py`) |
| Sauvegarde | `sauvegarde.py` : ZIP vérifié + photos des brouillons rangées une fois dans `sauvegardes/photos` ; `python sauvegarde.py restaurer derniere <dossier nouveau>` |
| Livre de l'année | `crm_export.py`, route `/livre` : mêmes chiffres que `crm_stock.liste` |
| Envois Discord | `envoi.py` : toute alerte passe par là, elle survit à une coupure d'Internet |
| Dépenses générales | `crm_depenses.py`, déduites du bénéfice |
| Bot principal | `bot.py`, `discord_bot.py`, `vinted.py`, `autocop.py`… : **arrêté, ne pas le démarrer** |

## Interdits, sans exception

- Aucune requête à Vinted, aucun achat, paiement, message à un vendeur, publication ou déploiement.
- Ne pas démarrer `bot.py`, `lancer.bat`, `relancer.sh`, `service.bat`, `service.py`, `crm_seul.py`, `crm_demo.py` (il ouvre une fenêtre) ni un scan.
- Ne pas ouvrir ni copier `config.toml`, `donnees.db`, `autobuy_extension/config.js`, `Brouillons/` ou `sauvegardes/` du vrai dossier.
- Les tests utilisent une base jetable et des données fictives.
- Pas de suppression irréversible, pas de `git push`, pas de réécriture d'historique.
- Ne pas affaiblir un test pour le faire passer.

## Organisation

- `main` : version stable, dans `Documents\Resell bot`. Elle ne reçoit que des versions relues et entièrement testées de `claude/nuit`.
- `claude/nuit` dans `travaux/claude` : base commune, tests passés à chaque enregistrement. `codex/nuit` dans `travaux/codex` part de cette base. Chacun reste dans son dossier.
- Chaque tâche liste ses fichiers. Un fichier n'appartient qu'à un seul agent à la fois.
- Codex n'utilise pas git : `outils/relance_codex.py` enregistre son travail après les tests.

## Vérifier

```
python -X utf8 outils/verifier.py            # tout : syntaxe, secrets, tests hors ligne
python -X utf8 outils/verifier.py atelier    # seulement les tests dont le nom contient « atelier »
```

Le réseau est bloqué pendant les tests. Dans le bac à sable de Codex, les tests qui ouvrent Chrome (`tests_atelier`, `tests_autobuy`…) peuvent échouer faute d'accès : le signaler, la relance les refait en dehors.

## Règles de code

- Français partout, avec accents. Noms de fonctions et variables en français, comme l'existant.
- Pas de nouvelle dépendance. Code court, un commentaire seulement quand la raison n'est pas évidente.
- Montants : passer par `expert_mobile.montant` (centimes entiers). Python et JavaScript doivent donner le même calcul.
- Toute écriture du CRM vérifie `version` et `empreinte`, dans une transaction `BEGIN IMMEDIATE`.
- Toute valeur affichée dans l'interface passe par `esc()`.
- Un bug corrigé = un test qui échouait avant.

## Décisions prises

- L'utilisateur autorise Claude à **regarder** les écrans de Vinted (publier, message, offre) sur son compte pour comprendre leur fonctionnement. Aucune recherche d'article, aucun envoi, aucune publication. Codex ne va pas sur Vinted.
- Le CRM et `/bilan` doivent toujours donner le même bénéfice.
- Les fautes d'orthographe des vendeurs se corrigent dans `analyse.FAUTES`, avant toute lecture. Une nouvelle phrase piège s'ajoute dans `tests_langues.py`, avec une phrase saine voisine. `analyse.phrases_a_lire` recopie dans l'alerte les phrases inquiétantes non comprises.
- Le taux de cotisations est à 0 tant que l'utilisateur n'a pas confirmé son statut (question dans `BLOCKERS.md`).
- `nuit_crm.py`, lancé par Codex à 23 h 30, écrit des propositions dans `relais/nuit/`. Il ne modifie pas le code. Ses idées sont lues, jamais appliquées telles quelles.

## Ajouts utiles à connaître

- `chasseur-iphone/crm_seul.py` et `ouvrir_crm.bat` ouvrent le CRM sans Discord (même base, même adresse). Ne pas les lancer pendant la nuit : la vraie base est en service.
- `chasseur-iphone/recherche/regles_vinted.md` résume les règles publiées par Vinted. Les textes d'annonce et de négociation s'y conforment.
