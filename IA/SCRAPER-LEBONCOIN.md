# Scraper Leboncoin direct — iPhone 13 & 14 (6 modèles)

Ce module (`scraper_leboncoin.py`) complète la veille ChatGPT × Leboncoin en surveillant directement **6 modèles uniquement** :
- **iPhone 13**, **iPhone 13 Pro**, **iPhone 13 Pro Max**
- **iPhone 14**, **iPhone 14 Pro**, **iPhone 14 Pro Max**

Toute autre référence (`mini`, `Plus`, `11`, `12`, `15`, `16`, accessoires, coques, boîtes vides) est écartée.
**Achat manuel uniquement** : aucun chemin d'autobuy n'existe pour Leboncoin.

> **Conseil sécurité** : utilise un **compte Leboncoin secondaire** (jamais ton compte principal). Aucun mot de passe ni cookie n'est stocké dans git ; la session reste uniquement en local dans le profil Edge dédié `Edge-Leboncoin` (strictement isolé de `Edge` et `Edge-Recherche`).

## 1. Connexion manuelle (une seule fois)

Depuis PowerShell à la racine du dépôt :
```powershell
python scraper_leboncoin.py --connexion
```
Ou depuis le CRM via l'endpoint `POST /api/leboncoin/connexion`.

Une fenêtre Edge dédiée (`Edge-Leboncoin`) s'ouvre sur Leboncoin :
1. Connecte-toi manuellement avec ton compte secondaire.
2. Ferme la fenêtre Edge une fois connecté : la session est conservée localement.

## 2. Activation dans `config.toml`

Par défaut, `lbc_scraper_actif = false`. Pour l'activer sur ton PC, passe à `true` dans ton `config.toml` local :
```toml
lbc_scraper_actif = true
```
Une fois activé, le watchdog (`veille_watchdog.py`) démarre et relance automatiquement le scraper avec l'application, et son heartbeat apparaît dans `GET /api/leboncoin/statut` (clé `scraper_leboncoin`).

### Cadence humaine par défaut (modifiable dans `config.toml`)
| Paramètre | Défaut | Rôle |
|---|---|---|
| `lbc_intervalle_modele_min_s` | `600` (10 min) | Délai minimum entre deux recherches d'un même modèle |
| `lbc_intervalle_modele_max_s` | `1200` (20 min) | Délai maximum par modèle (avec jitter aléatoire) |
| `lbc_max_pages_par_modele` | `1` | Nombre maximum de pages lues par modèle |
| `lbc_max_requetes_jour` | `120` | Plafond quotidien de requêtes (journée Europe/Paris) |
| `lbc_pause_nuit` | `true` | Pause nocturne automatique (23h00 → 07h00 heure de Paris) |
| `lbc_backoff_base_s` / `max_s` | `120` / `3600` | Backoff exponentiel sur erreur réseau |
| `lbc_pause_blocage_s` | `7200` (2 h) | Pause longue persistée sur CAPTCHA / DataDome / mur de connexion |

En cas de CAPTCHA, DataDome ou mur de connexion, le scraper **s'arrête immédiatement**, ne contourne rien, et t'envoie **un seul MP Discord**. Pour lever la pause après reconnexion manuelle : `python scraper_leboncoin.py --reprendre`.

## 3. Arrêt propre

- **Arrêt définitif** : remettre `lbc_scraper_actif = false` dans `config.toml`.
- **Arrêt immédiat sans modifier la config** : créer un fichier vide `lbc_scraper.stop` (ou `veille.stop`) dans le dossier de données du bot.
