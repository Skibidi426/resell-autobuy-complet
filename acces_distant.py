"""Accès distant sécurisé du CRM (préparation de l'app iPhone).

Tout est désactivé par défaut : sans réglage explicite, le CRM écoute
uniquement 127.0.0.1 et aucune requête n'est contrôlée ici.

Réglages (config.toml, tous facultatifs, valeurs sûres par défaut) :
- `crm_acces_distant = false` : authentification par jeton désactivée.
- `crm_ecoute = "127.0.0.1"` : adresse d'écoute. Une autre adresse n'est
  acceptée que si l'authentification est active.
- `crm_hotes_autorises = []` : noms d'hôte (en-tête Host) acceptés en plus
  de 127.0.0.1 / localhost, par exemple le nom Tailscale du PC.
- `crm_distant_lecture_seule = true` : depuis le réseau, seules les lectures
  (GET / HEAD) passent. Les actions sensibles restent bloquées même si ce
  réglage passe à false.

Le jeton n'est jamais dans git : il est lu dans `crm_acces_jeton` à la racine
du projet (fichier ignoré par git), ou dans la variable d'environnement
`CRM_ACCES_JETON`. S'il manque alors que l'accès distant est actif, un jeton
est tiré au hasard et écrit dans ce fichier.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path

FICHIER_JETON = "crm_acces_jeton"
VARIABLE_JETON = "CRM_ACCES_JETON"
LONGUEUR_MIN_JETON = 32
BOUCLE_LOCALE = "127.0.0.1"

# Limitation des échecs d'authentification, par adresse cliente.
MAX_ECHECS = 5
FENETRE_ECHECS_S = 300.0
BLOCAGE_S = 300.0
MAX_ADRESSES_SUIVIES = 4096

_ENTETES_PROXY = ("Forwarded", "X-Forwarded-For", "X-Forwarded-Host", "X-Real-IP")
_HOTE_VALIDE = re.compile(r"^[A-Za-z0-9.\-]{1,253}$")
_JETON_VALIDE = re.compile(r"^[A-Za-z0-9._~+/=\-]{%d,512}$" % LONGUEUR_MIN_JETON)

# Routes qui arment l'autocop, lancent un achat ou touchent au paiement.
ROUTES_SENSIBLES = (
    "/api/crm/autobuy",
    "/api/crm/reglages",
    "/api/autocop/",
    "/controle",
    "/ajout",
    "/api/securite/",
    "/api/multicompte/",
    "/api/negociation/",
    "/api/nego/",
    "/api/leboncoin/",
)


def _racine_projet():
    from searcher import ROOT

    return Path(ROOT)


def actif(cfg):
    return isinstance(cfg, dict) and cfg.get("crm_acces_distant") is True


def lecture_seule_distante(cfg):
    if not isinstance(cfg, dict):
        return True
    return cfg.get("crm_distant_lecture_seule") is not False


def _ip(adresse):
    try:
        ip = ipaddress.ip_address(str(adresse).split("%", 1)[0])
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip


def est_boucle_locale(adresse):
    ip = _ip(adresse)
    return bool(ip is not None and ip.is_loopback)


def adresse_ecoute(cfg):
    """Adresse d'écoute du CRM : 127.0.0.1 sauf réglage explicite valide.

    Une adresse hors boucle locale n'est acceptée que si l'authentification
    par jeton est active et que l'adresse est une IP littérale précise
    (jamais 0.0.0.0 ni ::). Sinon on reste sur 127.0.0.1.
    """
    valeur = cfg.get("crm_ecoute", BOUCLE_LOCALE) if isinstance(cfg, dict) else BOUCLE_LOCALE
    if not isinstance(valeur, str) or not valeur.strip():
        return BOUCLE_LOCALE
    valeur = valeur.strip()
    ip = _ip(valeur)
    if ip is None:
        logging.warning("crm_ecoute invalide : écoute limitée à 127.0.0.1")
        return BOUCLE_LOCALE
    if ip.is_loopback:
        return str(ip)
    if ip.is_unspecified or ip.is_multicast:
        logging.warning("crm_ecoute refuse %s : écoute limitée à 127.0.0.1", valeur)
        return BOUCLE_LOCALE
    if not actif(cfg):
        logging.warning(
            "crm_ecoute=%s ignoré : crm_acces_distant doit être actif. Écoute limitée à 127.0.0.1",
            valeur,
        )
        return BOUCLE_LOCALE
    return str(ip)


def hotes_autorises(cfg, port):
    hotes = {f"127.0.0.1:{port}", f"localhost:{port}"}
    ecoute = adresse_ecoute(cfg)
    if ecoute != BOUCLE_LOCALE:
        hotes.add(f"[{ecoute}]:{port}" if ":" in ecoute else f"{ecoute}:{port}")
    liste = cfg.get("crm_hotes_autorises", []) if isinstance(cfg, dict) else []
    if isinstance(liste, (list, tuple)):
        for nom in liste:
            if not isinstance(nom, str):
                continue
            nom = nom.strip().lower().rstrip(".")
            if not nom:
                continue
            if ":" in nom and _HOTE_VALIDE.match(nom.rsplit(":", 1)[0]):
                hotes.add(nom)
            elif _HOTE_VALIDE.match(nom):
                hotes.add(f"{nom}:{port}")
                hotes.add(nom)
    return hotes


def requete_locale_directe(handler):
    """Vraie seulement pour un client de la boucle locale sans en-tête de proxy.

    Un reverse proxy ou `tailscale serve` installé sur le PC se connecte
    depuis 127.0.0.1 : ses en-têtes de transfert trahissent une requête venue
    du réseau, qui doit donc présenter le jeton.
    """
    client = handler.client_address[0] if handler.client_address else ""
    if not est_boucle_locale(client):
        return False
    return not any(handler.headers.get(nom) for nom in _ENTETES_PROXY)


def chemin_jeton(racine_projet=None):
    return Path(racine_projet or _racine_projet()) / FICHIER_JETON


def _lire_fichier_jeton(chemin):
    try:
        brut = Path(chemin).read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeError):
        return None
    return brut or None


def charger_jeton(racine_projet=None, creer=True):
    """Jeton attendu, ou None s'il est absent / trop faible (refus de tout accès distant)."""
    env = (os.environ.get(VARIABLE_JETON) or "").strip()
    if env:
        return env if _JETON_VALIDE.match(env) else None
    chemin = chemin_jeton(racine_projet)
    existant = _lire_fichier_jeton(chemin)
    if existant is not None:
        return existant if _JETON_VALIDE.match(existant) else None
    if not creer or chemin.exists():
        return None
    nouveau = secrets.token_urlsafe(32)
    try:
        fd = os.open(str(chemin), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(nouveau + "\n")
    except FileExistsError:
        existant = _lire_fichier_jeton(chemin)
        return existant if existant and _JETON_VALIDE.match(existant) else None
    except OSError:
        logging.warning("Impossible d'écrire le fichier du jeton d'accès distant")
        return None
    logging.warning("Jeton d'accès distant créé dans %s (ne jamais le partager)", FICHIER_JETON)
    return nouveau


def jeton_egal(fourni, attendu):
    """Comparaison en temps constant, sur les empreintes pour masquer la longueur."""
    if not isinstance(fourni, str) or not isinstance(attendu, str) or not attendu:
        return False
    a = hashlib.sha256(fourni.encode("utf-8", "surrogatepass")).digest()
    b = hashlib.sha256(attendu.encode("utf-8", "surrogatepass")).digest()
    return hmac.compare_digest(a, b)


def jeton_bearer(entetes):
    if hasattr(entetes, "get_all"):
        valeurs = entetes.get_all("Authorization")
    else:
        valeurs = [entetes.get("Authorization")]
    valeurs = [v for v in (valeurs or []) if v]
    if len(valeurs) != 1:
        return None
    morceaux = valeurs[0].strip().split(None, 1)
    if len(morceaux) != 2 or morceaux[0].lower() != "bearer":
        return None
    return morceaux[1].strip() or None


class LimiteurEchecs:
    def __init__(self, max_echecs=MAX_ECHECS, fenetre_s=FENETRE_ECHECS_S, blocage_s=BLOCAGE_S,
                 horloge=time.monotonic):
        self.max_echecs = max_echecs
        self.fenetre_s = fenetre_s
        self.blocage_s = blocage_s
        self.horloge = horloge
        self._verrou = threading.Lock()
        self._echecs = {}
        self._bloques = {}

    def _purger(self, maintenant):
        if len(self._echecs) + len(self._bloques) <= MAX_ADRESSES_SUIVIES:
            return
        for cle in [c for c, v in self._echecs.items() if not v or maintenant - v[-1] > self.fenetre_s]:
            self._echecs.pop(cle, None)
        for cle in [c for c, fin in self._bloques.items() if fin <= maintenant]:
            self._bloques.pop(cle, None)

    def bloque(self, cle):
        maintenant = self.horloge()
        with self._verrou:
            fin = self._bloques.get(cle)
            if fin is None:
                return 0
            if fin <= maintenant:
                self._bloques.pop(cle, None)
                return 0
            return max(1, int(fin - maintenant) + 1)

    def echec(self, cle):
        maintenant = self.horloge()
        with self._verrou:
            self._purger(maintenant)
            recents = [t for t in self._echecs.get(cle, []) if maintenant - t < self.fenetre_s]
            recents.append(maintenant)
            if len(recents) >= self.max_echecs:
                self._echecs.pop(cle, None)
                self._bloques[cle] = maintenant + self.blocage_s
            else:
                self._echecs[cle] = recents

    def succes(self, cle):
        with self._verrou:
            self._echecs.pop(cle, None)


LIMITEUR = LimiteurEchecs()


def action_sensible(methode, chemin):
    if methode in ("GET", "HEAD"):
        return False
    return chemin.startswith(ROUTES_SENSIBLES)


def controler(handler, cfg, limiteur=None, racine_projet=None):
    """Contrôle une requête avant le routage.

    Renvoie None si la requête peut continuer, sinon `(code, payload, entetes)`.
    Pose `handler._acces_distant` à True quand la requête vient du réseau.
    """
    handler._acces_distant = False
    if not actif(cfg):
        return None
    limiteur = limiteur or LIMITEUR
    port = handler.server.server_port
    hote = (handler.headers.get("Host") or "").strip().lower()
    if requete_locale_directe(handler):
        # Comportement local inchangé : le contrôle Host historique suit.
        return None
    handler._acces_distant = True
    client = handler.client_address[0] if handler.client_address else "?"
    attente = limiteur.bloque(client)
    if attente:
        return 429, {"error": "Trop d'échecs d'authentification, réessayer plus tard"}, {
            "Retry-After": str(attente)
        }
    attendu = charger_jeton(racine_projet)
    fourni = jeton_bearer(handler.headers)
    if attendu is None or fourni is None or not jeton_egal(fourni, attendu):
        limiteur.echec(client)
        return 401, {"error": "Jeton d'accès requis"}, {"WWW-Authenticate": 'Bearer realm="crm"'}
    limiteur.succes(client)
    if hote not in hotes_autorises(cfg, port):
        return 403, {"error": "Hôte refusé"}, None
    chemin = handler.path.split("?", 1)[0]
    methode = handler.command
    if action_sensible(methode, chemin):
        return 403, {"error": "Action sensible impossible depuis l'accès distant"}, None
    if methode not in ("GET", "HEAD") and lecture_seule_distante(cfg):
        return 403, {"error": "Accès distant en lecture seule"}, None
    return None


# ---------------------------------------------------------------- statut mobile


def _heartbeat_composants(root):
    chemin = Path(root) / "crm.sqlite"
    if not chemin.is_file():
        return {}
    try:
        uri = chemin.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=2)) as db:
            lignes = db.execute("SELECT composant, statut, heartbeat FROM sante").fetchall()
    except sqlite3.Error:
        return {}
    maintenant = time.time()
    out = {}
    for composant, statut, heartbeat in lignes:
        try:
            age = round(maintenant - float(heartbeat), 1) if heartbeat else None
        except (TypeError, ValueError):
            age = None
        etat = str(statut or "inconnu")
        if etat == "ok" and age is not None and age > 180:
            etat = "stale"
        out[str(composant)] = dict(statut=etat, heartbeat=heartbeat, age_s=age)
    return out


def _autocop_arme(root, cfg):
    """État d'armement lu sans rien écrire (contrairement à regles_autocop.charger qui amorce)."""
    root = Path(root)
    try:
        data = json.loads((root / "reglages_crm.json").read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("autocop"), bool):
            return data["autocop"]
    except (OSError, ValueError):
        pass
    try:
        etat = json.loads((root / "regles_autocop.json").read_text(encoding="utf-8"))
        if isinstance(etat, dict) and etat.get("pause_urgence"):
            return False
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        return False  # règles illisibles : pause forcée, comme le CRM
    return bool(cfg.get("autocop", False))


def payload_statut_mobile(root, cfg=None, worker=None, parent=None):
    """GET /api/mobile/statut : lecture seule, sans secret, sans rien démarrer."""
    cfg = dict(cfg or {})
    root = Path(root)
    composants = _heartbeat_composants(root)
    try:
        from veille_watchdog import lire as lire_veille
        from veille_watchdog import statut as statut_veille

        veille = dict(statut_veille(root))
        brut = lire_veille(root)
        hb = brut.get("heartbeat")
        veille["heartbeat"] = hb if isinstance(hb, (int, float)) and not isinstance(hb, bool) else None
    except Exception:
        veille = dict(veille_active=False, dernier_heartbeat=None, redemarrages=0, heartbeat=None)
    try:
        vivant = bool(worker.is_alive()) if worker is not None else None
    except Exception:
        vivant = None
    searcher = composants.get("searcher") or {}
    return dict(
        ok=True,
        lecture_seule=True,
        horodatage=round(time.time(), 3),
        bot=dict(
            actif=vivant,
            parent_actif=parent,
            arret=(root / "STOP").exists(),
            pause=(root / "PAUSE").exists(),
            dry_run=bool(cfg.get("dry_run", True)),
            searcher=searcher.get("statut", "inconnu"),
        ),
        autocop=dict(
            arme=_autocop_arme(root, cfg),
            actions_distantes_autorisees=False,
        ),
        veille=dict(
            active=bool(veille.get("veille_active")),
            dernier_heartbeat=veille.get("dernier_heartbeat"),
            heartbeat=veille.get("heartbeat"),
            redemarrages=veille.get("redemarrages", 0),
        ),
        heartbeat=composants,
    )
