"""Routes JSON système du CRM local : santé watchdog et scoring vendeurs.

Le serveur HTTP historique reste `assistant_ram.py`. Ce module construit
uniquement les payloads, sans secret et sans modifier le tableau HTML.
"""
from __future__ import annotations

import json
from pathlib import Path

from horaires_scan import planning_actif
from score_vendeur import stats_vendeurs
from watchdog_resell import demarrer, snapshot


def _annonces_recentes(root, limite=80):
    root = Path(root)
    rows = []
    try:
        from searcher import database

        with database(root) as db:
            data = db.execute(
                "SELECT data FROM events ORDER BY id DESC LIMIT ?",
                (int(limite),),
            ).fetchall()
        for (brut,) in data:
            try:
                item = json.loads(brut)
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
            if isinstance(item, dict):
                rows.append(item)
    except Exception:
        rows = []
    if rows:
        return rows
    try:
        import crm

        for flux in crm.lister_flux(root, limite=limite) or []:
            rows.append(flux)
    except Exception:
        pass
    return rows


def payload_sante(root, cfg=None):
    cfg = cfg or {}
    try:
        demarrer(root, cfg)
    except Exception:
        pass
    live = snapshot(root, cfg)
    horaire = planning_actif(cfg)
    stats = dict(live.get("watchdog") or {})
    return dict(
        ok=True,
        dry_run=bool(cfg.get("dry_run", True)),
        source_annonces=str(cfg.get("source_annonces", "dossier")),
        autocop=bool(cfg.get("autocop", False)),
        uptime_s=live.get("uptime_s"),
        dernier_scan_edge_recherche=live.get("dernier_scan_edge_recherche"),
        dernier_scan_iso=live.get("dernier_scan_iso") or "",
        latence_moyenne_detection_ms=live.get("latence_moyenne_detection_ms") or 0.0,
        session_checkout_perso=live.get("session_checkout_perso") or {},
        erreurs_consecutives=int(live.get("erreurs_consecutives") or 0),
        alertes=live.get("alertes") or {},
        dernieres_alertes=live.get("dernieres_alertes") or [],
        horaire_adaptatif=horaire,
        watchdog=stats,
        sante=live,
    )


def payload_vendeurs(root, cfg=None, limite=80):
    annonces = _annonces_recentes(root, limite=limite)
    stats = stats_vendeurs(annonces)
    stats["ok"] = True
    stats["limite"] = int(limite)
    return stats


def traiter_get(chemin, root, cfg=None):
    """Retourne (payload, code) pour les routes /api/systeme/*, sinon None."""
    if chemin == "/api/systeme/sante":
        return payload_sante(root, cfg), 200
    if chemin == "/api/systeme/vendeurs":
        return payload_vendeurs(root, cfg), 200
    if str(chemin or "").startswith("/api/systeme/"):
        return {}, 404
    return None
