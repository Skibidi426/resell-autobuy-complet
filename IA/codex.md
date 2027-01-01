## TÂCHE PRIORITAIRE (01/01, 01:26)

Périmètre :
- Worktree séparé, branche `feat/veille-lbc-watchdog` depuis master à jour.
- Nouveau module `veille_watchdog.py` : fait tourner l'import ChatGPT (dossier `inbox_chatgpt_lbc/` et passerelle Discord) dans un processus indépendant du CRM et du bot. Lancer ou relancer l'app (`Lancer-Resell.bat`, le CRM) ne doit jamais l'arrêter.
- Verrou d'instance unique : jamais deux veilles en parallèle.
- Heartbeat écrit régulièrement. En cas de blocage ou de plantage : redémarrage automatique avec backoff, et alerte Discord au propriétaire seulement (`891710592568676402`), au maximum une par incident.
- État exposé dans `GET /api/leboncoin/statut` : `veille_active`, `dernier_heartbeat`, `redemarrages`.
- Démarrage intégré au lanceur sans casser l'existant.

Critères de validation :
- Tests pytest : verrou unique, redémarrage après un crash simulé, alerte envoyée une seule fois, survie au relancement du CRM, statut exposé. Les suites existantes (`test_chatgpt_lbc`, `test_import_lbc`, `test_routes_leboncoin`, `test_passerelle_chatgpt_lbc`, `test_securite_api_crm`) restent vertes.
- CI GitHub en panne : coller en commentaire de la PR la sortie complète de pytest lancé en local.
- Interdits : modifier `config.toml`, toucher à `sources/`, commiter un secret, pousser directement sur master, tout achat Leboncoin automatique.
- Tant que la migration n'est pas finie, ne pas toucher aux processus du bot ou du CRM en cours.
- Ouvrir la PR vers master et tenir `IA/JOURNAL.md` à jour. Grok Bot relit puis fusionne.

---

# IA/codex.md — Consignes pour Codex

Lis et surveille **très attentivement** `IA/INSTRUCTIONS.md`, ce fichier et `IA/JOURNAL.md`, au début de chaque session et après chaque tâche (voir section 1 de `IA/INSTRUCTIONS.md`).

## Modèle
- Codex tourne sur **gpt-6.3-astra**.

## Rôle
- **Computer use (T-C)** : tu es chargé d'agir sur l'interface du PC (fenêtres, applications, navigateur) quand une tâche le demande. Tu n'interviens que sur demande de Grok Bot, écrite dans `IA/INSTRUCTIONS.md` ou ici.
- **Relecture croisée** : tu relis les PR d'OpenCode (T-B) et, si Grok Bot le demande, celles de Claude Code (T-A). Tu écris tes remarques en commentaire de la PR : bugs, sécurité, respect des règles communes, tests manquants.
- Tu peux aussi recevoir des tâches de code de Grok Bot.

## Computer use : règles
- Recherche Vinted uniquement dans le profil Edge anonyme `Edge-Recherche`, jamais dans le profil personnel `Edge`.
- Leboncoin : consultation et alertes seulement, aucun achat.
- Aucun contournement de captcha ni de 3D Secure.
- Ne saisis, n'affiches et ne copies aucun mot de passe, token ou cookie.
- Ne lance, n'arrête ni ne redémarre le bot ou le CRM sans consigne de Grok Bot.
- Note dans `IA/JOURNAL.md` ce que tu as fait sur l'interface et le résultat observé.

## Façon de travailler (code)
1. `git fetch origin` puis branche depuis `origin/master` : `feat/codex-<sujet>` ou `fix/codex-<sujet>`.
2. Tests en local, PR vers `master`, sortie des tests en commentaire.
3. Jamais de push sur `master`.
