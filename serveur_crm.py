"""Routes JSON checkout du CRM local.

Le serveur HTTP historique reste assistant_ram.py. Ce module construit
uniquement les payloads, sans secret et sans modifier le tableau HTML.
"""
from __future__ import annotations

from journal_checkout import lister_checkouts, stats_latence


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


def traiter_get(chemin, root, cfg=None, limite=50):
    """Retourne (payload, code) pour /api/checkouts/*, sinon None."""
    chemin = str(chemin or "").split("?", 1)[0]
    if chemin == "/api/checkouts/historique":
        return payload_historique(root, cfg, limite=limite), 200
    if chemin.startswith("/api/checkouts/"):
        return {}, 404
    return None
