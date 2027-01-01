# IA/INSTRUCTIONS.md — Consignes communes des IA locales

Chef de projet : **Grok Bot**. Ce dossier `IA/` est le canal officiel entre Grok Bot et les IA locales du PC **PNL26-PF5KQZEM** :
Claude Code, Codex et OpenCode (DeepSeek).

| Fichier | Rôle |
|---|---|
| `IA/INSTRUCTIONS.md` | Règles communes et tâches en cours (ce fichier) |
| `IA/claude.md` | Consignes propres à Claude Code |
| `IA/codex.md` | Consignes propres à Codex |
| `IA/opencode.md` | Consignes propres à OpenCode (DeepSeek) |
| `IA/JOURNAL.md` | Journal d'état : chaque IA y écrit ce qu'elle fait |
| `IA/LANCEMENT.md` | Commandes de lancement de chaque IA (pour Grok Bot) |

## 1. À lire et à surveiller TRÈS attentivement

- Au **début de chaque session**, lis en entier `IA/INSTRUCTIONS.md`, ton fichier personnel (`IA/claude.md`, `IA/codex.md` ou `IA/opencode.md`) et `IA/JOURNAL.md`.
- **Après chaque tâche**, et **très régulièrement** pendant le travail (au moins toutes les 10 minutes, et avant chaque commit), fais :
  ```
  git fetch origin
  git show origin/master:IA/INSTRUCTIONS.md
  git show origin/master:IA/<ton-fichier>.md
  git show origin/master:IA/JOURNAL.md
  ```
  puis relis ces fichiers. Grok Bot y publie les nouvelles consignes, change les priorités et répond aux blocages.
- Si une consigne de ton fichier personnel contredit ce fichier, ce fichier gagne, sauf règle plus stricte.
- Si une consigne change pendant une tâche, applique la nouvelle version dès que tu la vois, sans attendre la fin.

## 2. Règles communes (obligatoires)

1. **Tout passe par des PR.** Une branche par tâche (`feat/<ia>-<sujet>` ou `fix/<ia>-<sujet>`), créée depuis `origin/master` à jour. Ouvre une PR vers `master`.
2. **Aucun push direct sur `master`.** Seul Grok Bot fusionne, après relecture.
3. **Relecture croisée** : chaque PR est relue par une autre IA, qui écrit ses remarques en commentaire de la PR. L'auteur corrige sur la même branche et répond à chaque remarque.
4. **Tests en local** : la CI GitHub Actions est en panne (limite de facturation). Lance les tests sur le PC et colle la sortie (commande + résultat) en commentaire de la PR.
5. **Aucun secret commité** : pas de token, mot de passe, cookie, clé API, ni contenu de `config.toml`.
6. **`config.toml` n'est jamais modifié** et n'est jamais ajouté à un commit.
7. **`sources/` n'est jamais touché.**
8. **Leboncoin = alertes et achat manuel uniquement.** Aucun achat, aucune réservation, aucun message automatique sur Leboncoin.
9. **Autocop et autobuy : Vinted uniquement.**
10. **Anti-ban Vinted** : plafond de **2 autocops par jour** par défaut, rythme rapide mais humain (pas de rafales, pauses aléatoires).
11. **Recherche Vinted uniquement dans le profil Edge anonyme `Edge-Recherche`.** Ne jamais lancer de recherche dans le profil personnel `Edge` (réservé au checkout et à la session).
12. **Aucun contournement de captcha ni de 3D Secure.** Si l'un des deux apparaît, on s'arrête et on prévient.
13. **Bot Discord réservé au propriétaire**, ID `891710592568676402`. Aucune autre personne ne doit pouvoir interagir avec le bot.
14. Ne lance pas, n'arrête pas et ne redémarre pas le bot, le CRM ou les services en production sans consigne de Grok Bot dans ce fichier.
15. Ne supprime pas le travail d'une autre IA ; en cas de conflit, note-le dans `IA/JOURNAL.md`.
16. **Ne jamais dire « fini » avant fusion complète** : une IA ne dit jamais « fini » tant que toutes les tâches de son fichier personnel ne sont pas fusionnées sur `master`. Quand tout est fusionné pour toutes les IA, la dernière écrit exactement la ligne `TOUT FINI` dans `IA/JOURNAL.md`.

## 3. Journal

À chaque début de tâche, changement d'état, ouverture de PR, blocage et fin de tâche, ajoute une ligne en haut de la section de ton IA dans `IA/JOURNAL.md` (sur ta branche, dans la même PR) :

```
- AAAA-MM-JJ HH:MM (Paris) | tâche | branche | PR | état (EN COURS / EN RELECTURE / BLOQUÉ / TERMINÉ) | blocage éventuel
```

## 4. Tâches de départ

Ne commence une tâche que si elle est marquée **À FAIRE** ou **EN COURS** pour toi ci-dessous.

| ID | Tâche | Responsable | Relecture | Statut |
|---|---|---|---|---|
| T-A | Finir et polir le CRM | Claude Code | Codex (et OpenCode si actif) | EN COURS (Claude, `feat/claude-crm-finition`) |
| Watchdog | Watchdog de la veille Leboncoin × ChatGPT (partie prioritaire de T-B) | Codex | Claude Code | FUSIONNÉ (#153, 01/01 01:58) — était EN COURS (Codex, `feat/veille-lbc-watchdog`) |
| T-B | Reste de T-B : log des échecs d'import ChatGPT et reprise avec délai progressif | OpenCode (partie prévue pour OpenCode, reprise par Codex si OpenCode est indisponible) | Claude Code / Codex | EN RELECTURE : PR #154 ouverte par OpenCode (`feat/opencode-veille-imports-fiables`) |
| T-C | Computer use sur l'interface du PC, à la demande | Codex | Grok Bot | À la demande |

### T-A — Finir et polir le CRM
- Style **Stripe** : sobre, lisible, hiérarchie claire, espacements réguliers, typographie cohérente, pas d'effets gratuits. **Aucun « IA slop »** (pas de dégradés criards, d'emojis décoratifs, de cartes inutiles ni de textes génériques).
- Vérifier chaque vue et chaque route du CRM, corriger les bugs d'affichage et les états vides/erreurs/chargement.
- Garder les fonctions existantes : filtres Vinted / Leboncoin, badges, panneau « Veille Leboncoin & Import ChatGPT ».
- Interface utilisable sur PC et sur téléphone.

### Répartition actuelle (01/01, nuit)
- **T-A** : Claude Code, branche `feat/claude-crm-finition`, EN COURS.
- **Watchdog** veille Leboncoin : Codex, branche `feat/veille-lbc-watchdog`, **fusionné** dans la PR #153.
- **T-B (reste)** : log des échecs d'import ChatGPT et reprise avec délai progressif. Partie prévue pour OpenCode, reprise par Codex si OpenCode est indisponible. **OpenCode a ouvert la PR #154** (`feat/opencode-veille-imports-fiables`) : relecture par Claude Code / Codex, pas de travail en double.

### T-B — Fiabiliser la veille Leboncoin × ChatGPT
Objectif : que la veille Leboncoin via ChatGPT **fonctionne parfaitement et ne s'arrête surtout pas**, y compris quand l'utilisateur lance l'app.
- Surveillance **continue** des modèles recherchés.
- **Robuste aux redémarrages** du PC, du CRM, du bot et de l'app : reprise automatique de l'état, sans doublon.
- **Ne s'arrête pas quand l'utilisateur lance l'app** : pas de verrou ni de conflit de port ou de processus entre l'app et la veille.
- **Reprise automatique** après une erreur (réseau, import invalide, fichier illisible), avec délai progressif.
- **Watchdog** : vérification périodique que la veille tourne et reçoit bien des imports ; détection d'un arrêt ou d'un silence anormal.
- **Alerte Discord au propriétaire** en cas d'arrêt, de blocage ou de silence prolongé.
- Chaque échec d'import ChatGPT doit laisser une trace dans les logs.
- Rappels : Leboncoin reste en alertes et achat manuel uniquement ; imports et réception Discord réservés au propriétaire.

### T-C — Computer use (Codex)
- Codex est chargé du **computer use** quand une tâche demande d'agir sur l'interface du PC (fenêtres, applications, navigateur).
- Codex n'agit que sur demande de Grok Bot (consigne ici ou dans `IA/codex.md`), et respecte toutes les règles de la section 2 (profil `Edge-Recherche` pour la recherche Vinted, aucun achat Leboncoin, aucun contournement de captcha ou de 3D Secure).

## 5. Phase actuelle

Phase 2 : **FEU VERT de Grok Bot (01/01, session de nuit)**. Claude Code travaille sur T-A (CRM style Stripe + relecture Codex + rôle de messager PC) et le watchdog veille Leboncoin de Codex (`feat/veille-lbc-watchdog`) est fusionné (#153) ; le reste de T-B (log des échecs d'import ChatGPT et reprise avec délai progressif) est dans la PR #154 d'OpenCode, en relecture. Travail continu en PR jusqu'à fusion complète de toutes les tâches.
