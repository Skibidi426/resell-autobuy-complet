"""Cause de chaque arrêt du bot et du CRM, dans `erreurs.log`."""

import time
from pathlib import Path


def noter_arret(root, motif):
    """Ajoute une ligne horodatée. N'empêche jamais l'arrêt."""
    motif = " ".join("".join(c if c.isprintable() else " " for c in str(motif)).split())[:300]
    try:
        with (Path(root) / "erreurs.log").open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} ARRÊT : {motif}\n")
    except OSError:
        pass


def cause(exc):
    """Erreur lisible dans le journal."""
    return f"{type(exc).__name__} : {exc}" if str(exc) else type(exc).__name__
