# Sécurité de l'accès distant au CRM (app iPhone)

Ce document décrit la couche de sécurité ajoutée au CRM pour préparer l'app iPhone.
Tout est **désactivé par défaut** : sans réglage explicite, le CRM n'écoute que
`http://127.0.0.1:47832` et se comporte exactement comme avant.

## Réglages

Dans `config.toml` (les clés sont commentées dans la version git, avec des valeurs sûres) :

| Clé | Défaut | Rôle |
| --- | --- | --- |
| `crm_acces_distant` | `false` | Active l'authentification par jeton pour les requêtes qui ne viennent pas du PC lui-même. |
| `crm_ecoute` | `"127.0.0.1"` | Adresse d'écoute. Une autre adresse n'est prise en compte que si `crm_acces_distant = true`. `0.0.0.0` et `::` sont toujours refusés. |
| `crm_hotes_autorises` | `[]` | Noms d'hôte (en-tête `Host`) acceptés pour les requêtes distantes, par exemple `"pnl26.tailnet.ts.net"`. |
| `crm_distant_lecture_seule` | `true` | Depuis le réseau, seules les lectures (GET) passent. |

## Jeton

- Le jeton est lu dans le fichier `crm_acces_jeton` à la racine du projet, **ignoré par git**, ou dans la variable d'environnement `CRM_ACCES_JETON`.
- Si l'accès distant est activé et qu'aucun jeton n'existe, un jeton aléatoire (43 caractères) est créé dans `crm_acces_jeton` au démarrage du CRM.
- Un jeton de moins de 32 caractères est refusé : tout accès distant est alors bloqué.
- L'app envoie `Authorization: Bearer <jeton>`. La comparaison se fait en temps constant (`hmac.compare_digest` sur les empreintes SHA-256).
- Ne jamais mettre le jeton dans une URL, un commit, un message Discord ou une capture.

## Ce qui est considéré comme « distant »

Une requête est distante si :

- elle vient d'une adresse autre que la boucle locale (127.0.0.1, ::1) ; ou
- elle vient de la boucle locale mais porte un en-tête de proxy (`X-Forwarded-For`, `X-Forwarded-Host`, `X-Real-IP` ou `Forwarded`). C'est le cas d'un reverse proxy ou de `tailscale serve` installé sur le PC.

Une requête locale directe (le navigateur du PC) n'a pas besoin du jeton, même quand l'accès distant est actif.

## Règles appliquées aux requêtes distantes

1. Après 5 jetons faux ou absents en 5 minutes depuis une même adresse, cette adresse est bloquée 5 minutes (réponse 429 avec `Retry-After`). Le CRM local n'est pas affecté.
2. Sans jeton valide : 401.
3. En-tête `Host` hors de la liste autorisée : 403.
4. Actions sensibles toujours refusées depuis le réseau (403), même si `crm_distant_lecture_seule = false` : `/api/crm/autobuy`, `/api/crm/reglages`, tout `/api/autocop/`, `/controle`, `/ajout`, `/api/securite/`, `/api/leboncoin/` et les routes multicompte / négociation, dès qu'il ne s'agit pas d'une lecture.
5. Toute autre écriture distante est refusée tant que la lecture seule est active.

## Statut mobile

`GET /api/mobile/statut` renvoie, en lecture seule et sans secret :

- `bot` : processus actif, parent actif, fichiers STOP / PAUSE, mode simulation, état du chercheur ;
- `autocop` : armé ou non, et `actions_distantes_autorisees: false` ;
- `veille` : veille ChatGPT × Leboncoin active, dernier heartbeat, redémarrages ;
- `heartbeat` : état et âge du dernier signal de chaque composant.

L'appel n'écrit rien et ne démarre rien.

## Exposer le CRM sans risque

**Ne jamais exposer le CRM directement sur Internet** (pas de redirection de port sur la box, pas d'écoute sur `0.0.0.0`).

Recommandé : **Tailscale**.

1. Installer Tailscale sur le PC et sur l'iPhone, connectés au même compte.
2. Dans `config.toml` : `crm_acces_distant = true` et `crm_hotes_autorises = ["<nom-du-pc>.<tailnet>.ts.net"]`.
3. Garder `crm_ecoute = "127.0.0.1"` et publier le CRM dans le tailnet avec `tailscale serve --bg 47832`. Tailscale fournit le HTTPS et ajoute `X-Forwarded-For`, donc le jeton est exigé.
4. Ne pas utiliser `tailscale funnel`, qui publierait le service sur Internet.
5. Lire le jeton dans `crm_acces_jeton` et le saisir dans l'app.

Autre possibilité : un reverse proxy HTTPS (Caddy, nginx) qui transmet `X-Forwarded-For` et ne réécrit pas `Host` en `127.0.0.1`, accessible uniquement via un VPN.

Limite connue : un proxy local qui supprimerait tous les en-têtes de transfert **et** réécrirait `Host` en `127.0.0.1:<port>` ferait passer une requête distante pour une requête locale. Les configurations ci-dessus ne le font pas.

## Pour la suite

Le démarrage et l'arrêt du bot, de l'autocop et de la veille, ainsi que l'envoi de prompts à ChatGPT depuis l'app, demanderont des routes d'écriture distantes dédiées. Elles devront être ajoutées une par une, avec confirmation, et l'armement de l'autocop comme les achats réels devront rester impossibles à distance.
