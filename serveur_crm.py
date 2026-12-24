"""Routes comptables additionnelles pour assistant_ram.Handler.

Ce module n'expose que trois fonctions simples à appeler depuis
``Handler.dispatch`` ; elles réutilisent ``self.reply`` et respectent donc
les en-têtes (CSP, cache…) déjà posés par ce dernier.
"""
from __future__ import annotations

import compta_export


def get_export_csv(handler):
    """GET /api/compta/export.csv — CSV UTF-8 (BOM) séparateur « ; »."""
    mois = handler._qs().get("mois")
    body = compta_export.export_csv(handler.server.root, mois)
    handler.reply(body, content_type="text/csv; charset=utf-8")


def get_export_html(handler):
    """GET /api/compta/export.html — synthèse imprimable style Stripe."""
    mois = handler._qs().get("mois")
    handler.reply(
        compta_export.export_html(handler.server.root, mois).encode("utf-8"),
        content_type="text/html; charset=utf-8",
    )


def get_stock_kanban(handler):
    """GET /api/stock/kanban — stock par étape (JSON)."""
    handler.reply(compta_export.synthese_kanban(handler.server.root))
