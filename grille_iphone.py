"""Grille AutoCop iPhone : modèle x état, case + prix max."""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

MODELES = (
    "iPhone 11", "iPhone 11 Pro", "iPhone 11 Pro Max",
    "iPhone 12", "iPhone 12 mini", "iPhone 12 Pro", "iPhone 12 Pro Max",
    "iPhone 13", "iPhone 13 mini", "iPhone 13 Pro", "iPhone 13 Pro Max",
    "iPhone 14", "iPhone 14 Plus", "iPhone 14 Pro", "iPhone 14 Pro Max",
    "iPhone 15", "iPhone 15 Plus", "iPhone 15 Pro", "iPhone 15 Pro Max",
    "iPhone 16", "iPhone 16 Plus", "iPhone 16 Pro", "iPhone 16 Pro Max",
    "iPhone 17", "iPhone 17 Pro", "iPhone 17 Pro Max",
)
CONDITIONS = (
    "parfait",
    "batterie",
    "face_id",
    "ecran",
    "vitre_arriere",
    "camera",
    "charge_autre",
    "bloque_icloud",
)
FICHIER = "grille_iphone.json"


def _norm(texte):
    t = unicodedata.normalize("NFKD", str(texte or ""))
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    return t.replace("’", "'")


def grille_defaut():
    cellules = {}
    for modele in MODELES:
        cellules[modele] = {
            cond: {"acheter": False, "prix_max": 0.0} for cond in CONDITIONS
        }
    return {"cellules": cellules}


def valider_grille(data):
    if not isinstance(data, dict) or not isinstance(data.get("cellules"), dict):
        raise ValueError("Grille invalide.")
    base = grille_defaut()
    for modele, ligne in data["cellules"].items():
        if modele not in base["cellules"] or not isinstance(ligne, dict):
            raise ValueError("Modèle inconnu.")
        for cond, cell in ligne.items():
            if cond not in CONDITIONS or not isinstance(cell, dict):
                raise ValueError("État inconnu.")
            acheter = cell.get("acheter", False)
            if not isinstance(acheter, bool):
                raise ValueError("La case doit être vraie ou fausse.")
            try:
                prix = float(str(cell.get("prix_max", 0)).replace(",", "."))
            except (TypeError, ValueError):
                raise ValueError("Prix max invalide.")
            if prix < 0 or prix > 5000:
                raise ValueError("Prix max hors bornes.")
            base["cellules"][modele][cond] = {"acheter": acheter, "prix_max": round(prix, 2)}
    return base


def charger(root):
    chemin = Path(root) / FICHIER
    if not chemin.exists():
        return grille_defaut()
    return valider_grille(json.loads(chemin.read_text(encoding="utf-8")))


def sauver(root, data):
    propre = valider_grille(data)
    chemin = Path(root) / FICHIER
    tmp = chemin.with_suffix(".tmp")
    tmp.write_text(json.dumps(propre, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(chemin)
    return propre


def detecter_modele(texte):
    t = _norm(texte)
    trouves = []
    for modele in sorted(MODELES, key=len, reverse=True):
        motif = r"\b" + re.escape(_norm(modele)).replace("\ ", r"\s*") + r"\b"
        if re.search(motif, t):
            trouves.append(modele)
            t = re.sub(motif, " ", t)
    if len(trouves) != 1:
        return None
    return trouves[0]


def _nie(t, motif):
    return re.search(r"(pas de |sans |aucun |non )" + motif, t) is not None


def detecter_condition(titre, description=""):
    t = _norm(f"{titre} {description}")
    hits = []
    if re.search(r"icloud|bloque|verrouille|simlock", t) and not re.search(r"pas (bloque|verrouille)|sans icloud|icloud (ok|off|desactive)", t):
        hits.append("bloque_icloud")
    if re.search(r"face\s*id", t) and re.search(r"face\s*id.{0,24}(hs|casse|marche pas|ne fonctionne|hors service|inactif)", t):
        hits.append("face_id")
    if re.search(r"batterie", t) and re.search(r"batterie.{0,30}(hs|a changer|a remplacer|faible|service|usee)|changer la batterie|remplacer la batterie", t):
        hits.append("batterie")
    if re.search(r"ecran", t) and re.search(r"ecran.{0,24}(casse|fissur|a remplacer|hs)|vitre avant", t) and not _nie(t, "ecran"):
        hits.append("ecran")
    if re.search(r"(vitre|verre) arriere|dos (casse|fissure)", t):
        hits.append("vitre_arriere")
    if re.search(r"camera|appareil photo", t) and re.search(r"(camera|appareil photo).{0,24}(hs|casse|ne fonctionne)", t):
        hits.append("camera")
    if re.search(r"connecteur|port de charge|charge", t) and re.search(r"(connecteur|port de charge|charge).{0,24}(hs|casse|ne fonctionne|ne charge)", t):
        hits.append("charge_autre")
    hits = list(dict.fromkeys(hits))
    if len(hits) > 1:
        return None
    if len(hits) == 1:
        return hits[0]
    if re.search(r"casse|fissur|hs|panne|defaut|probleme", t) and not re.search(r"aucun (defaut|probleme)|sans (defaut|probleme)|rien de casse", t):
        return None
    return "parfait"


def decision(annonce, grille, prix_euros=None):
    texte = f"{annonce.get('titre') or ''} {annonce.get('description') or ''}"
    modele = detecter_modele(texte)
    condition = detecter_condition(annonce.get("titre") or "", annonce.get("description") or "")
    if not modele or not condition:
        return False, "ambigu"
    cell = grille["cellules"][modele][condition]
    if not cell["acheter"]:
        return False, "case decochee"
    prix = prix_euros
    if prix is None:
        brut = annonce.get("prix")
        prix = float(brut) / 100.0 if isinstance(brut, int) else float(brut or 0)
    if prix > float(cell["prix_max"]):
        return False, "prix au-dessus du max"
    return True, "ok"
