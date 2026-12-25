"""Lecture seule du journal des checkouts pour le CRM, le bilan et les sauvegardes.

Seul `journal_checkout.enregistrer_checkout` (appelé par le moteur d'achat)
écrit `journal_checkouts.jsonl`. Ce module ne crée aucun dossier et n'écrit
jamais dans la racine : il lit le fichier tel qu'il est, ignore les lignes
illisibles et la dernière ligne si elle est en cours d'écriture.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from journal_checkout import JOURNAL_NOM, _racine, _stats_serie

_LIMITE_MAX = 500


def chemin_journal(root=None):
    """Chemin du journal, sans le créer (contrairement à `journal_checkout._journal`)."""
    return _racine(root) / JOURNAL_NOM


def _octets_complets(chemin):
    """Contenu jusqu'au dernier saut de ligne : une ligne en cours d'ajout est ignorée."""
    try:
        brut = Path(chemin).read_bytes()
    except OSError:
        return b""
    fin = brut.rfind(b"\n")
    return brut[: fin + 1] if fin >= 0 else b""


def lire_checkouts(root=None):
    """Toutes les lignes valides, dans l'ordre du fichier. [] si absent."""
    chemin = chemin_journal(root)
    if not chemin.is_file():
        return []
    rows = []
    texte = _octets_complets(chemin).decode("utf-8", errors="replace")
    for ligne in texte.splitlines():
        ligne = ligne.strip()
        if not ligne:
            continue
        try:
            item = json.loads(ligne)
        except (TypeError, ValueError):
            continue
        if isinstance(item, dict):
            rows.append(item)
    return rows


def _limite(valeur, defaut=50):
    try:
        n = int(valeur)
    except (TypeError, ValueError):
        n = defaut
    return max(1, min(n, _LIMITE_MAX))


def lister(root=None, limite=50, rows=None):
    """Dernières tentatives, plus récentes d'abord."""
    rows = list(lire_checkouts(root) if rows is None else rows)
    rows.reverse()
    return rows[: _limite(limite)]


def _nombre(valeur):
    try:
        return float(valeur)
    except (TypeError, ValueError):
        return 0.0


def stats(root=None, rows=None):
    """Mêmes agrégats que `journal_checkout.stats_latence`, sans rien créer."""
    rows = lire_checkouts(root) if rows is None else list(rows)
    checkouts = [_nombre(r.get("checkout_ms")) for r in rows]
    sous = sum(1 for v in checkouts if v < 1000.0)
    n = len(rows)
    return dict(
        n=n,
        detection_ms=_stats_serie([_nombre(r.get("detection_ms")) for r in rows]),
        checkout_ms=_stats_serie(checkouts),
        sous_seconde=sous,
        taux_sous_seconde=round(sous / n, 3) if n else 0.0,
        dernier_statut=(str(rows[-1].get("statut") or "") if rows else ""),
    )


def resume_journal(root=None):
    """Présence, taille, nombre de lignes et empreinte des lignes complètes."""
    chemin = chemin_journal(root)
    if not chemin.is_file():
        return dict(present=False, lignes=0, taille=0, sha256="", dernier_horodatage=0.0)
    complet = _octets_complets(chemin)
    rows = lire_checkouts(root)
    dernier = max((_nombre(r.get("horodatage")) for r in rows), default=0.0)
    return dict(
        present=True,
        lignes=len(rows),
        taille=len(complet),
        sha256=hashlib.sha256(complet).hexdigest(),
        dernier_horodatage=dernier,
    )


def copier_lignes_completes(source, destination):
    """Copie le journal sans une éventuelle dernière ligne tronquée. Ne touche pas la source."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(_octets_complets(source))
    return destination
