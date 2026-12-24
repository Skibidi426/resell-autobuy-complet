"""Planning adaptatif des scans Edge-Recherche (heure locale Europe/Paris).

Module pur : aucun I/O, aucun secret. Les plages sont inclusives à gauche
et exclusives à droite, pour coller aux bornes 07h, 09h, 12h, 14h, 18h, 23h.
"""
from __future__ import annotations

import random
from datetime import datetime

try:
    from zoneinfo import ZoneInfo

    PARIS = ZoneInfo("Europe/Paris")
except Exception:  # pragma: no cover - tzdata absent
    PARIS = None

FUSEAU = "Europe/Paris"

# (début inclus, fin exclusive, nom, min_s, max_s)
PLAGES = (
    (7.0, 9.0, "chaud", 8.0, 12.0),
    (9.0, 12.0, "normal", 15.0, 22.0),
    (12.0, 14.0, "chaud", 8.0, 12.0),
    (14.0, 18.0, "normal", 15.0, 22.0),
    (18.0, 23.0, "chaud", 8.0, 12.0),
)
PLAGE_NUIT = ("nuit", 35.0, 50.0)


def maintenant_paris(maintenant=None):
    """Datetime aware Europe/Paris. `maintenant` peut être datetime, heure float, ou struct_time."""
    if maintenant is None:
        if PARIS is not None:
            return datetime.now(PARIS)
        return datetime.now()
    if isinstance(maintenant, datetime):
        if PARIS is None:
            return maintenant
        if maintenant.tzinfo is None:
            return maintenant.replace(tzinfo=PARIS)
        return maintenant.astimezone(PARIS)
    return None


def heure_locale(maintenant=None):
    """Heure décimale 0..24 en Europe/Paris."""
    if maintenant is None:
        dt = maintenant_paris()
        return dt.hour + dt.minute / 60.0 + dt.second / 3600.0
    if isinstance(maintenant, datetime):
        dt = maintenant_paris(maintenant)
        return dt.hour + dt.minute / 60.0 + dt.second / 3600.0
    if hasattr(maintenant, "tm_hour"):
        return float(maintenant.tm_hour) + float(getattr(maintenant, "tm_min", 0)) / 60.0
    try:
        heure = float(maintenant)
    except (TypeError, ValueError):
        dt = maintenant_paris()
        return dt.hour + dt.minute / 60.0
    # 13.0 = 13h ; 13.5 = 13h30. Au-delà de 24, on ramène dans la journée.
    if heure >= 24:
        heure = heure % 24
    if heure < 0:
        heure = 0.0
    return heure


def plage_horaire(maintenant=None):
    """Nom de plage : chaud, normal ou nuit."""
    heure = heure_locale(maintenant)
    for debut, fin, nom, _mini, _maxi in PLAGES:
        if debut <= heure < fin:
            return nom
    return PLAGE_NUIT[0]


def bornes_intervalle(maintenant=None):
    heure = heure_locale(maintenant)
    for debut, fin, nom, mini, maxi in PLAGES:
        if debut <= heure < fin:
            return nom, mini, maxi
    nom, mini, maxi = PLAGE_NUIT
    return nom, mini, maxi


def intervalle_scan(maintenant=None, jitter=True, rng=None):
    """Intervalle recommandé entre deux scans Edge-Recherche, en secondes."""
    nom, mini, maxi = bornes_intervalle(maintenant)
    if not jitter:
        return round((mini + maxi) / 2.0, 3)
    tireur = rng.uniform if rng is not None else random.uniform
    valeur = float(tireur(mini, maxi))
    return round(max(mini, min(maxi, valeur)), 3)


def planning_actif(cfg=None, maintenant=None, jitter=False, rng=None):
    """État lisible du planning pour l'API santé."""
    cfg = cfg or {}
    adaptatif = bool(cfg.get("scan_adaptatif", True))
    nom, mini, maxi = bornes_intervalle(maintenant)
    intervalle = (
        intervalle_scan(maintenant, jitter=jitter, rng=rng)
        if adaptatif
        else float(cfg.get("intervalle_recherche_s", 25) or 25)
    )
    dt = maintenant_paris(maintenant if isinstance(maintenant, datetime) else None)
    return dict(
        scan_adaptatif=adaptatif,
        fuseau=FUSEAU,
        heure_locale=round(heure_locale(maintenant), 3),
        plage=nom if adaptatif else "fixe",
        intervalle_s=intervalle,
        bornes_s=[mini, maxi] if adaptatif else None,
        horodatage=dt.isoformat() if dt is not None else "",
        cadence_adaptative=bool(cfg.get("cadence_adaptative", False)),
        intervalle_recherche_s=float(cfg.get("intervalle_recherche_s", 25) or 25),
    )
