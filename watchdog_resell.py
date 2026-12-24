"""Watchdog 24/7 et santé système.

Persiste un état structuré dans <racine>/sante_systeme.json
(simulation/ par défaut). Aucun secret, cookie ou jeton n'est lu ni écrit.
Les défis captcha / 3DS sont seulement journalisés : aucun contournement.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

from fichiers import ecrire_json, lire_json

FICHIER = "sante_systeme.json"
ALERTES_CONNUES = ("captcha", "3ds", "expiration_session")
BACKOFF_BASE_S = 2.0
BACKOFF_PLAFOND_S = 300.0

_PROCESSUS = {
    "demarre_a": time.time(),
    "redemarrages": 0,
}


def racine_defaut(cfg=None):
    from searcher import ROOT

    dry = True if cfg is None else bool(cfg.get("dry_run", True))
    return ROOT / ("simulation" if dry else "local")


def chemin_sante(root=None, cfg=None):
    base = Path(root) if root is not None else racine_defaut(cfg)
    return base / FICHIER


def etat_vide():
    maintenant = time.time()
    return dict(
        demarre_a=_PROCESSUS["demarre_a"],
        maj_a=maintenant,
        uptime_s=0.0,
        dernier_scan_edge_recherche=None,
        dernier_scan_iso="",
        latence_moyenne_detection_ms=0.0,
        latences_detection_ms=[],
        session_checkout_perso=dict(
            etat="inconnu",
            detail="Session checkout perso : lecture d'état uniquement, aucune donnée de session.",
        ),
        erreurs_consecutives=0,
        alertes=dict(captcha=0, **{"3ds": 0}, expiration_session=0),
        dernieres_alertes=[],
        watchdog=dict(
            scans=0,
            erreurs=0,
            redemarrages=int(_PROCESSUS["redemarrages"]),
            dernier_backoff_s=0.0,
        ),
    )


def _charger(root=None, cfg=None):
    chemin = chemin_sante(root, cfg)
    try:
        data = lire_json(chemin)
        if not isinstance(data, dict):
            raise ValueError
        base = etat_vide()
        base.update(data)
        base.setdefault("alertes", dict(captcha=0, **{"3ds": 0}, expiration_session=0))
        base.setdefault("watchdog", etat_vide()["watchdog"])
        base.setdefault("latences_detection_ms", [])
        base.setdefault("dernieres_alertes", [])
        return base
    except (OSError, ValueError, FileNotFoundError):
        return etat_vide()


def _sauver(etat, root=None, cfg=None):
    chemin = chemin_sante(root, cfg)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    propre = dict(etat)
    # Fenêtre courte : on ne grossit pas le fichier.
    latences = [float(x) for x in (propre.get("latences_detection_ms") or [])][-40:]
    propre["latences_detection_ms"] = latences
    propre["dernieres_alertes"] = list(propre.get("dernieres_alertes") or [])[-20:]
    propre["maj_a"] = time.time()
    propre["uptime_s"] = round(max(0.0, time.time() - float(propre.get("demarre_a") or _PROCESSUS["demarre_a"])), 1)
    ecrire_json(chemin, propre, indent=1)
    return propre


def demarrer(root=None, cfg=None):
    etat = _charger(root, cfg)
    if not etat.get("demarre_a"):
        etat["demarre_a"] = _PROCESSUS["demarre_a"]
    etat["session_checkout_perso"] = lire_session_checkout(root)
    return _sauver(etat, root, cfg)


def lire_session_checkout(root=None):
    """État de session checkout perso, sans lire cookies ni jetons."""
    local = os.environ.get("LOCALAPPDATA")
    if local:
        profil = Path(local) / "Resell-Autobuy" / "Edge"
    else:
        profil = Path.home() / ".local" / "share" / "Resell-Autobuy" / "Edge"
    present = profil.is_dir()
    extra = {}
    if root is not None:
        try:
            import crm

            sante = crm.lire_sante(root)
            edge = sante.get("edge") or sante.get("checkout") or {}
            if edge:
                extra = dict(
                    statut_crm=edge.get("statut"),
                    heartbeat=edge.get("heartbeat"),
                )
        except Exception:
            extra = {}
    return dict(
        etat="profil_present" if present else "absent",
        profil="Edge",
        detail="Présence du profil dédié uniquement. Aucune donnée de session n'est exportée.",
        **extra,
    )


def noter_scan(root=None, cfg=None, latence_ms=None, source="edge_recherche"):
    etat = _charger(root, cfg)
    maintenant = time.time()
    etat["dernier_scan_edge_recherche"] = maintenant
    etat["dernier_scan_iso"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(maintenant))
    etat["watchdog"]["scans"] = int(etat["watchdog"].get("scans") or 0) + 1
    etat["erreurs_consecutives"] = 0
    if latence_ms is not None:
        try:
            ms = float(latence_ms)
        except (TypeError, ValueError):
            ms = None
        if ms is not None and ms >= 0:
            fenetre = list(etat.get("latences_detection_ms") or [])
            fenetre.append(round(ms, 2))
            etat["latences_detection_ms"] = fenetre[-40:]
            etat["latence_moyenne_detection_ms"] = round(
                sum(etat["latences_detection_ms"]) / len(etat["latences_detection_ms"]),
                2,
            )
    etat["session_checkout_perso"] = lire_session_checkout(root)
    etat["dernier_source_scan"] = str(source or "edge_recherche")
    return _sauver(etat, root, cfg)


def noter_detection(root=None, cfg=None, latence_ms=None):
    """Latence d'analyse Searcher, distincte du scan Edge-Recherche."""
    etat = _charger(root, cfg)
    if latence_ms is not None:
        try:
            ms = float(latence_ms)
        except (TypeError, ValueError):
            ms = None
        if ms is not None and ms >= 0:
            fenetre = list(etat.get("latences_detection_ms") or [])
            fenetre.append(round(ms, 2))
            etat["latences_detection_ms"] = fenetre[-40:]
            etat["latence_moyenne_detection_ms"] = round(
                sum(etat["latences_detection_ms"]) / len(etat["latences_detection_ms"]),
                2,
            )
    return _sauver(etat, root, cfg)


def noter_erreur(root=None, cfg=None, detail=""):
    etat = _charger(root, cfg)
    etat["erreurs_consecutives"] = int(etat.get("erreurs_consecutives") or 0) + 1
    etat["watchdog"]["erreurs"] = int(etat["watchdog"].get("erreurs") or 0) + 1
    if detail:
        etat["dernier_erreur"] = str(detail)[:200]
    return _sauver(etat, root, cfg)


def noter_alerte(root=None, cfg=None, type_="captcha", detail=""):
    """Journalise captcha / 3DS / expiration de session. Aucun contournement."""
    cle = str(type_ or "").strip().lower().replace("-", "_")
    if cle in ("3ds", "alerte_bancaire", "banque"):
        cle = "3ds"
    elif cle in ("session", "session_expiree", "expiration", "deconnecte"):
        cle = "expiration_session"
    elif cle not in ALERTES_CONNUES:
        if "captcha" in cle or "verif" in cle:
            cle = "captcha"
        else:
            cle = "captcha" if "captcha" in str(detail).lower() else cle
    etat = _charger(root, cfg)
    alertes = dict(etat.get("alertes") or {})
    if cle in ALERTES_CONNUES:
        alertes[cle] = int(alertes.get(cle) or 0) + 1
    etat["alertes"] = alertes
    historique = list(etat.get("dernieres_alertes") or [])
    historique.append(
        dict(
            type=cle,
            detail=str(detail or "")[:200],
            ts=time.time(),
        )
    )
    etat["dernieres_alertes"] = historique[-20:]
    etat["erreurs_consecutives"] = int(etat.get("erreurs_consecutives") or 0) + 1
    return _sauver(etat, root, cfg)


def delai_redemarrage(tentatives, base=BACKOFF_BASE_S, plafond=BACKOFF_PLAFOND_S, jitter=False, rng=None):
    """Backoff exponentiel pour un redémarrage watchdog (secondes)."""
    n = max(0, int(tentatives or 0))
    delai = min(float(plafond), float(base) * (2 ** n))
    if jitter:
        tireur = rng.uniform if rng is not None else __import__("random").uniform
        delai += float(tireur(0, max(0.2, delai * 0.15)))
        delai = min(float(plafond), delai)
    return round(delai, 3)


def noter_redemarrage(root=None, cfg=None, tentatives=None):
    etat = _charger(root, cfg)
    n = int(tentatives if tentatives is not None else etat.get("erreurs_consecutives") or 0)
    delai = delai_redemarrage(n)
    _PROCESSUS["redemarrages"] = int(_PROCESSUS["redemarrages"]) + 1
    etat["watchdog"]["redemarrages"] = int(etat["watchdog"].get("redemarrages") or 0) + 1
    etat["watchdog"]["dernier_backoff_s"] = delai
    etat["watchdog"]["prochain_redemarrage_dans_s"] = delai
    return _sauver(etat, root, cfg)


def snapshot(root=None, cfg=None):
    """État live complet, sans secret."""
    etat = _charger(root, cfg)
    etat["uptime_s"] = round(
        max(0.0, time.time() - float(etat.get("demarre_a") or _PROCESSUS["demarre_a"])),
        1,
    )
    etat["session_checkout_perso"] = lire_session_checkout(root)
    etat["fichier"] = str(chemin_sante(root, cfg).name)
    # Copie publique : on n'expose pas la fenêtre brute trop longue.
    public = dict(etat)
    public["latences_detection_ms"] = list(etat.get("latences_detection_ms") or [])[-10:]
    return public
