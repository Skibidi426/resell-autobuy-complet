"""
Le tri avant de dire « fonce » : ce qui rend une annonce trop floue ou sûrement fausse.

Règles trouvées par ChatGPT sur 148 vraies alertes (tri_regles.json), contrôlées par Claude : aucune ne touchait une bonne annonce.
Elles ne suppriment pas l'alerte : elles l'empêchent seulement d'être verte.
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

REGLES = [(re.compile(r["motif"]), r["raison"], r["s_applique_a"]) for r in json.loads((Path(__file__).parent / "tri_regles.json").read_text(encoding="utf-8"))]


# Ce que la description peut compléter. Un « iPhone bloqué iCloud » reste bloqué, même avec une longue description.
MANQUE = re.compile(r"\babsente\b|\bsans (?:aucune référence|génération)")


def propre(titre: str) -> str:
    """Minuscules, sans accents ni ponctuation : la forme pour laquelle les règles ont été écrites."""
    t = unicodedata.normalize("NFKD", (titre or "").lower().replace("×", "x")).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", t).split())


def famille(ev) -> str:
    return "ram" if getattr(ev, "ram", None) is not None else "ssd" if getattr(ev, "ssd", None) is not None else "pc" if getattr(ev, "specs", None) is not None else \
        "vet" if getattr(ev, "piece", None) is not None else "iphone"


def trop_flou(ev) -> str:
    """Raison de ne pas dire « fonce », ou ""."""
    f, titre, repare = famille(ev), propre(getattr(ev, "titre", "")), bool(getattr(ev, "reparations", None))
    s, fiche = getattr(ev, "specs", None), getattr(ev, "fiche", None)
    texte_long = len(propre(getattr(fiche, "description", "") or "")) > 25   # la description peut dire ce que le titre oublie
    for motif, raison, ou in REGLES:
        if ou in ("tous", f) and motif.search(titre) and not (texte_long and MANQUE.search(raison)):
            return raison[0].lower() + raison[1:]
    if f in ("iphone", "pc") and not repare and str(getattr(ev, "etat", "")).lower().startswith("satisfaisant"):
        return "état « Satisfaisant » sans dire pourquoi"
    if f == "pc" and s is not None:
        if not getattr(s, "cpu", ""):
            return "processeur pas écrit"
        if getattr(s, "serie", "") and not getattr(s, "gpu", ""):
            return "PC gamer sans sa carte graphique"
        revente = getattr(ev, "revente", None) or getattr(ev, "valeur", None)
        if revente and not repare and ev.prix < revente * 0.40:
            return "beaucoup trop bas pour un PC sans défaut annoncé"
    return ""
