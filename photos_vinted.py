"""Photos des annonces déjà signalées, pour l'avis de Claude. Coupé par défaut (``avis_photos_active``).

Téléchargement anonyme : ni cookie, ni session, ni navigateur, donc jamais le profil Edge du propriétaire.
4 photos par annonce, 40 par heure, 200 par jour, rien de 23 h à 7 h, et jamais en même temps qu'un autre
accès à Vinted. Au premier 403 ou 429, les photos et la recherche s'arrêtent avec la même pause (24, 48, 72 h).
"""
from __future__ import annotations

import logging
import random
import time
from datetime import datetime
from pathlib import Path

import acces_vinted
from fichiers import ecrire_json, lire_json

LOG = logging.getLogger(__name__)
REGLAGE = "avis_photos_active"
FICHIER = "photos_vinted.json"  # heure, photos_heure, jour, photos_jour : lu aussi par le suivi de la relance
PHOTOS_ANNONCE_MAX = 4
PHOTOS_HEURE_MAX = 40
PHOTOS_JOUR_MAX = 200
DELAI_PHOTO_S = (2.0, 6.0)


class Coupees(Exception):
    """Aucune photo de plus. Le message dit pourquoi."""


def active(cfg):
    return (cfg or {}).get(REGLAGE) is True


def compteurs(root, ts=None):
    """Photos demandées dans l'heure et la journée en cours. Un fichier abîmé compte comme un budget épuisé."""
    from securite_vinted import FUSEAU

    heure = datetime.fromtimestamp(time.time() if ts is None else ts, FUSEAU).strftime("%Y-%m-%d %H")
    plein = dict(heure=heure, photos_heure=PHOTOS_HEURE_MAX, jour=heure[:10], photos_jour=PHOTOS_JOUR_MAX)
    try:
        e = lire_json(Path(root) / FICHIER)
    except FileNotFoundError:
        e = dict(plein, photos_heure=0, photos_jour=0)
    except (OSError, ValueError):
        return plein
    if not isinstance(e, dict) or any(type(e.get(c)) is not int or e[c] < 0 for c in ("photos_heure", "photos_jour")):
        return plein
    return dict(heure=heure, photos_heure=e["photos_heure"] if e.get("heure") == heure else 0,
                jour=heure[:10], photos_jour=e["photos_jour"] if e.get("jour") == heure[:10] else 0)


def controler(root, cfg, ts=None):
    """Lève Coupees si aucune photo ne doit être demandée maintenant."""
    from scraper_vinted import NUIT, lire_etat

    ts = time.time() if ts is None else ts
    if not active(cfg):
        raise Coupees("coupées dans les réglages")
    if any((Path(root) / n).exists() for n in ("STOP", "PAUSE")):
        raise Coupees("bot arrêté ou en pause")
    if lire_etat(root)["reprise_ts"] > ts:
        raise Coupees("Vinted nous a mis en pause")
    e = compteurs(root, ts)
    if int(e["heure"][-2:]) in NUIT:
        raise Coupees("pause de nuit")
    if e["photos_heure"] >= PHOTOS_HEURE_MAX or e["photos_jour"] >= PHOTOS_JOUR_MAX:
        raise Coupees("budget de photos atteint")


def _compter(root):
    e = compteurs(root)
    ecrire_json(Path(root) / FICHIER, dict(e, photos_heure=e["photos_heure"] + 1, photos_jour=e["photos_jour"] + 1), indent=1)


def _bloquer(root, cfg, code):
    """Même pause que la recherche, enregistrée dans son état : elle s'arrête aussi."""
    import scraper_vinted
    from vinted_searcher import BlocageVinted

    scraper_vinted.enregistrer_blocage(root, cfg, scraper_vinted.lire_etat(root), BlocageVinted(f"photo refusée, code {code}"))


def charger(root, cfg, urls, lire, vinted=True):
    """(photos en octets, raison de l'arrêt ou ''). ``lire`` télécharge une adresse."""
    photos, urls = [], list(urls or [])[:PHOTOS_ANNONCE_MAX]
    if not urls:
        return photos, ""
    try:
        controler(root, cfg)
        fin = time.monotonic() + acces_vinted.ATTENTE_S
        while True:
            with acces_vinted.essayer(root) as libre:
                if libre:
                    for i, url in enumerate(urls):
                        if i:
                            time.sleep(random.uniform(*DELAI_PHOTO_S))
                        controler(root, cfg)  # relu à chaque photo : pause, nuit ou budget
                        _compter(root)  # avant la demande : une photo ratée compte aussi
                        try:
                            photos.append(lire(url))
                        except Exception as exc:
                            code = getattr(exc, "code", None)
                            if code in (403, 429):
                                if vinted:
                                    _bloquer(root, cfg, code)
                                raise Coupees(f"photo refusée, code {code}") from None
                            LOG.warning("Photo illisible (%s)", type(exc).__name__)
                    return photos, ""
            if time.monotonic() >= fin:
                raise Coupees("un autre accès à Vinted est en cours")
            time.sleep(0.5)
    except Coupees as exc:
        return photos, str(exc)
    except OSError as exc:  # compteur impossible à écrire : on ne demande rien de plus
        LOG.warning("Photos arrêtées (%s)", type(exc).__name__)
        return photos, "compteur impossible à écrire"
