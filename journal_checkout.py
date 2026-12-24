"""Journal local des tentatives d'achat : latence et captures avant/après.

Fichiers : <root>/journal_checkouts.jsonl et <root>/captures_achats/.
En simulation, root = simulation/ donc les traces restent hors Git.
Aucun secret, aucune capture de champ carte, aucun contournement 3DS.
"""
from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path

JOURNAL_NOM = "journal_checkouts.jsonl"
CAPTURES_NOM = "captures_achats"
_ID_OK = re.compile(r"[^A-Za-z0-9._-]+")


def _racine(root=None):
    if root is not None:
        return Path(root)
    try:
        from searcher import ROOT, config

        cfg = config()
        return ROOT / ("simulation" if cfg.get("dry_run", True) else "local")
    except Exception:
        return Path(__file__).resolve().parent / "simulation"


def _journal(root=None):
    base = _racine(root)
    base.mkdir(parents=True, exist_ok=True)
    return base / JOURNAL_NOM


def _dossier_captures(root=None):
    dossier = _racine(root) / CAPTURES_NOM
    dossier.mkdir(parents=True, exist_ok=True)
    return dossier


def _texte(valeur, maxi=180):
    return " ".join(str(valeur or "").split())[:maxi]


def _nombre(valeur, defaut=0.0):
    if valeur in (None, ""):
        return defaut
    try:
        return float(valeur)
    except (TypeError, ValueError):
        return defaut


def _id_sur(valeur):
    brut = _ID_OK.sub("-", str(valeur or "annonce")).strip("-._")
    return (brut or "annonce")[:64]


def _sauver_capture(source, root, prefixe, annonce_id, horodatage):
    if source in (None, "", b""):
        return ""
    dossier = _dossier_captures(root)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(horodatage))
    nom = f"{stamp}-{_id_sur(annonce_id)}-{prefixe}"
    if isinstance(source, (bytes, bytearray, memoryview)):
        dest = dossier / f"{nom}.png"
        dest.write_bytes(bytes(source))
        return str(dest)
    if hasattr(source, "save") and hasattr(source, "size"):
        dest = dossier / f"{nom}.png"
        source.save(dest)
        return str(dest)
    chemin = Path(str(source))
    if chemin.is_file():
        suffixe = chemin.suffix.lower() if chemin.suffix else ".png"
        dest = dossier / f"{nom}{suffixe}"
        if chemin.resolve() != dest.resolve():
            shutil.copyfile(chemin, dest)
        return str(dest)
    # Chemin déjà relatif / libellé : on le conserve tel quel, sans inventer de fichier.
    return _texte(source, 260)


def enregistrer_checkout(
    annonce_id="",
    titre="",
    prix=0,
    niche="ddr5",
    detection_ms=0,
    checkout_ms=0,
    statut="",
    capture_avant=None,
    capture_apres=None,
    horodatage=None,
    root=None,
    **extra,
):
    """Ajoute une ligne JSONL et copie les captures éventuelles."""
    ts = float(horodatage if horodatage is not None else time.time())
    avant = _sauver_capture(capture_avant, root, "avant", annonce_id, ts)
    apres = _sauver_capture(capture_apres, root, "apres", annonce_id, ts)
    ligne = dict(
        annonce_id=_texte(annonce_id, 80),
        titre=_texte(titre, 160),
        prix=prix if isinstance(prix, (int, float)) and not isinstance(prix, bool) else _texte(prix, 32),
        niche=_texte(niche or "ddr5", 32) or "ddr5",
        detection_ms=round(_nombre(detection_ms), 1),
        checkout_ms=round(_nombre(checkout_ms), 1),
        statut=_texte(statut or "inconnu", 80) or "inconnu",
        capture_avant=avant,
        capture_apres=apres,
        horodatage=ts,
    )
    for cle, valeur in extra.items():
        if cle in ligne or valeur is None:
            continue
        if isinstance(valeur, (str, int, float, bool)):
            ligne[cle] = valeur
    chemin = _journal(root)
    with chemin.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(ligne, ensure_ascii=False) + "\n")
    return ligne


def _lire_lignes(root=None):
    chemin = _journal(root)
    if not chemin.is_file():
        return []
    rows = []
    try:
        brut = chemin.read_text(encoding="utf-8")
    except OSError:
        return []
    for ligne in brut.splitlines():
        ligne = ligne.strip()
        if not ligne:
            continue
        try:
            item = json.loads(ligne)
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        if isinstance(item, dict):
            rows.append(item)
    return rows


def lister_checkouts(limite=50, root=None):
    """Dernières tentatives, plus récentes d'abord."""
    try:
        n = int(limite)
    except (TypeError, ValueError):
        n = 50
    n = max(1, min(n, 500))
    rows = _lire_lignes(root)
    rows.reverse()
    return rows[:n]


def _stats_serie(valeurs):
    if not valeurs:
        return dict(n=0, moyenne=0.0, p50=0.0, p95=0.0, min=0.0, max=0.0)
    ordonnees = sorted(float(v) for v in valeurs)
    n = len(ordonnees)

    def pct(p):
        idx = int(round((n - 1) * p))
        return round(ordonnees[max(0, min(n - 1, idx))], 1)

    return dict(
        n=n,
        moyenne=round(sum(ordonnees) / n, 1),
        p50=pct(0.50),
        p95=pct(0.95),
        min=round(ordonnees[0], 1),
        max=round(ordonnees[-1], 1),
    )


def stats_latence(root=None):
    """Agrège detection_ms / checkout_ms et le taux sous la seconde."""
    rows = _lire_lignes(root)
    detections = [_nombre(r.get("detection_ms")) for r in rows]
    checkouts = [_nombre(r.get("checkout_ms")) for r in rows]
    sous = sum(1 for v in checkouts if v < 1000.0)
    n = len(rows)
    return dict(
        n=n,
        detection_ms=_stats_serie(detections),
        checkout_ms=_stats_serie(checkouts),
        sous_seconde=sous,
        taux_sous_seconde=round((sous / n), 3) if n else 0.0,
        dernier_statut=(rows[-1].get("statut") if rows else ""),
    )
