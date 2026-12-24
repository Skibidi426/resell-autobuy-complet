"""Routes HTTP Argus / coûts de réparation, branchées dans assistant_ram.dispatch.

Contrôles Host/Origin et réponses restent gérés par le Handler existant.
"""
from __future__ import annotations

import couts_reparation
import argus_vinted


def _limite(brut, defaut=500):
    if brut in (None, ""):
        return defaut
    try:
        return max(0, min(int(brut), 5000))
    except (TypeError, ValueError) as exc:
        raise ValueError("Limite invalide") from exc


def routes_get(handler, chemin):
    """Traite un GET ; renvoie True si la route est prise en charge."""
    racine = handler.server.root
    q = handler._qs()
    if chemin == "/api/argus/resume":
        regles = q.get("regles")
        if regles in (None, ""):
            regles = None
        elif str(regles).lower() in ("1", "true", "oui"):
            import regles_autocop

            regles = regles_autocop.lister_regles(racine)
        else:
            regles = []
        handler.reply(argus_vinted.resume(racine, regles=regles, limite=_limite(q.get("limite"), 200)))
        return True
    if chemin == "/api/reparation/couts":
        handler.reply(couts_reparation.couts_publics())
        return True
    return False


def routes_post(handler, chemin, data):
    """Traite un POST ; renvoie True si la route est prise en charge."""
    if chemin != "/api/argus/backtest":
        return False
    if not isinstance(data, dict):
        raise ValueError("Corps JSON attendu")
    regles = data.get("regles")
    if regles is None:
        regles = []
    if not isinstance(regles, list):
        raise ValueError("regles doit être une liste")
    handler.reply(
        argus_vinted.simuler_backtest(
            handler.server.root, regles, limite=_limite(data.get("limite"))
        )
    )
    return True
