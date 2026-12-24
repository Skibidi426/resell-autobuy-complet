"""Routes JSON du CRM local : santé système, scoring vendeurs, historique checkout.

Le serveur HTTP historique reste `assistant_ram.py`. Ce module construit
uniquement les payloads, sans secret et sans modifier le tableau HTML.

Les exports comptables (`/api/compta/export.csv`, `/api/compta/export.html`)
et la synthèse kanban (`/api/stock/kanban`) sont aussi exposés ici pour
``Handler.dispatch`` ; ils réutilisent ``self.reply`` et respectent donc
les en-têtes (CSP, cache…) déjà posés par ce dernier.

Le bilan nocturne (`/api/rapport/bilan`) et le manifeste PWA (`/manifest.json`)
suivent le même schéma.
"""
from __future__ import annotations

import json
from pathlib import Path

from horaires_scan import planning_actif
from journal_checkout import lister_checkouts, stats_latence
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


def payload_historique(root, cfg=None, limite=50):
    cfg = cfg or {}
    try:
        n = int(limite)
    except (TypeError, ValueError):
        n = 50
    rows = lister_checkouts(limite=n, root=root)
    return dict(
        ok=True,
        dry_run=bool(cfg.get("dry_run", True)),
        source_annonces=str(cfg.get("source_annonces", "dossier")),
        autocop=bool(cfg.get("autocop", False)),
        limite=n,
        checkouts=rows,
        stats=stats_latence(root=root),
    )


def payload_bilan(root, cfg=None, heures=12, depuis=None):
    from rapport_nuit import generer_bilan

    return generer_bilan(heures=heures, depuis=depuis, root=root, cfg=cfg or {})


def payload_manifeste():
    from rapport_nuit import manifeste_pwa

    return manifeste_pwa()


def traiter_get(chemin, root, cfg=None, limite=50, heures=12, depuis=None):
    """Retourne (payload, code) pour les routes CRM JSON connues, sinon None."""
    chemin = str(chemin or "").split("?", 1)[0]
    if chemin == "/api/systeme/sante":
        return payload_sante(root, cfg), 200
    if chemin == "/api/systeme/vendeurs":
        return payload_vendeurs(root, cfg), 200
    if chemin.startswith("/api/systeme/"):
        return {}, 404
    if chemin == "/api/checkouts/historique":
        return payload_historique(root, cfg, limite=limite), 200
    if chemin.startswith("/api/checkouts/"):
        return {}, 404
    if chemin == "/api/rapport/bilan":
        return payload_bilan(root, cfg, heures=heures, depuis=depuis), 200
    if chemin.startswith("/api/rapport/"):
        return {}, 404
    if chemin == "/manifest.json":
        return payload_manifeste(), 200
    return None


def get_export_csv(handler):
    """GET /api/compta/export.csv — CSV UTF-8 (BOM) séparateur « ; »."""
    import compta_export

    mois = handler._qs().get("mois")
    body = compta_export.export_csv(handler.server.root, mois)
    handler.reply(body, content_type="text/csv; charset=utf-8")


def get_export_html(handler):
    """GET /api/compta/export.html — synthèse imprimable style Stripe."""
    import compta_export

    mois = handler._qs().get("mois")
    handler.reply(
        compta_export.export_html(handler.server.root, mois).encode("utf-8"),
        content_type="text/html; charset=utf-8",
    )


def get_stock_kanban(handler):
    """GET /api/stock/kanban — stock par étape (JSON)."""
    import compta_export

    handler.reply(compta_export.synthese_kanban(handler.server.root))
