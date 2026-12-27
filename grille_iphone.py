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
PRIX_DEFAUT = {'iPhone 11': {'parfait': 57, 'batterie': 32, 'face_id': 0, 'ecran': 12, 'vitre_arriere': 27, 'camera': 19, 'charge_autre': 29, 'bloque_icloud': 0}, 'iPhone 11 Pro': {'parfait': 81, 'batterie': 51, 'face_id': 6, 'ecran': 3, 'vitre_arriere': 43, 'camera': 26, 'charge_autre': 49, 'bloque_icloud': 0}, 'iPhone 11 Pro Max': {'parfait': 99, 'batterie': 67, 'face_id': 24, 'ecran': 7, 'vitre_arriere': 57, 'camera': 37, 'charge_autre': 65, 'bloque_icloud': 0}, 'iPhone 12': {'parfait': 75, 'batterie': 47, 'face_id': 0, 'ecran': 11, 'vitre_arriere': 41, 'camera': 27, 'charge_autre': 45, 'bloque_icloud': 0}, 'iPhone 12 mini': {'parfait': 60, 'batterie': 34, 'face_id': 0, 'ecran': 2, 'vitre_arriere': 28, 'camera': 15, 'charge_autre': 30, 'bloque_icloud': 0}, 'iPhone 12 Pro': {'parfait': 99, 'batterie': 67, 'face_id': 24, 'ecran': 11, 'vitre_arriere': 59, 'camera': 37, 'charge_autre': 65, 'bloque_icloud': 0}, 'iPhone 12 Pro Max': {'parfait': 120, 'batterie': 86, 'face_id': 45, 'ecran': 15, 'vitre_arriere': 76, 'camera': 50, 'charge_autre': 84, 'bloque_icloud': 0}, 'iPhone 13': {'parfait': 108, 'batterie': 78, 'face_id': 33, 'ecran': 36, 'vitre_arriere': 72, 'camera': 56, 'charge_autre': 76, 'bloque_icloud': 0}, 'iPhone 13 mini': {'parfait': 102, 'batterie': 74, 'face_id': 27, 'ecran': 36, 'vitre_arriere': 68, 'camera': 54, 'charge_autre': 70, 'bloque_icloud': 0}, 'iPhone 13 Pro': {'parfait': 162, 'batterie': 126, 'face_id': 87, 'ecran': 52, 'vitre_arriere': 118, 'camera': 90, 'charge_autre': 126, 'bloque_icloud': 0}, 'iPhone 13 Pro Max': {'parfait': 192, 'batterie': 154, 'face_id': 117, 'ecran': 64, 'vitre_arriere': 144, 'camera': 112, 'charge_autre': 154, 'bloque_icloud': 0}, 'iPhone 14': {'parfait': 135, 'batterie': 103, 'face_id': 60, 'ecran': 49, 'vitre_arriere': 95, 'camera': 77, 'charge_autre': 101, 'bloque_icloud': 0}, 'iPhone 14 Plus': {'parfait': 147, 'batterie': 113, 'face_id': 72, 'ecran': 49, 'vitre_arriere': 103, 'camera': 83, 'charge_autre': 111, 'bloque_icloud': 0}, 'iPhone 14 Pro': {'parfait': 222, 'batterie': 182, 'face_id': 147, 'ecran': 84, 'vitre_arriere': 170, 'camera': 137, 'charge_autre': 182, 'bloque_icloud': 0}, 'iPhone 14 Pro Max': {'parfait': 252, 'batterie': 210, 'face_id': 177, 'ecran': 94, 'vitre_arriere': 196, 'camera': 157, 'charge_autre': 210, 'bloque_icloud': 0}, 'iPhone 15': {'parfait': 186, 'batterie': 150, 'face_id': 111, 'ecran': 81, 'vitre_arriere': 140, 'camera': 118, 'charge_autre': 148, 'bloque_icloud': 0}, 'iPhone 15 Plus': {'parfait': 204, 'batterie': 166, 'face_id': 129, 'ecran': 86, 'vitre_arriere': 154, 'camera': 130, 'charge_autre': 164, 'bloque_icloud': 0}, 'iPhone 15 Pro': {'parfait': 282, 'batterie': 238, 'face_id': 207, 'ecran': 114, 'vitre_arriere': 222, 'camera': 187, 'charge_autre': 238, 'bloque_icloud': 0}, 'iPhone 15 Pro Max': {'parfait': 318, 'batterie': 272, 'face_id': 243, 'ecran': 123, 'vitre_arriere': 254, 'camera': 210, 'charge_autre': 272, 'bloque_icloud': 0}, 'iPhone 16': {'parfait': 222, 'batterie': 186, 'face_id': 147, 'ecran': 117, 'vitre_arriere': 176, 'camera': 154, 'charge_autre': 184, 'bloque_icloud': 0}, 'iPhone 16 Plus': {'parfait': 330, 'batterie': 285, 'face_id': 170, 'ecran': 200, 'vitre_arriere': 205, 'camera': 245, 'charge_autre': 285, 'bloque_icloud': 0}, 'iPhone 16 Pro': {'parfait': 380, 'batterie': 335, 'face_id': 210, 'ecran': 195, 'vitre_arriere': 235, 'camera': 275, 'charge_autre': 335, 'bloque_icloud': 0}, 'iPhone 16 Pro Max': {'parfait': 425, 'batterie': 370, 'face_id': 240, 'ecran': 200, 'vitre_arriere': 265, 'camera': 300, 'charge_autre': 370, 'bloque_icloud': 0}, 'iPhone 17': {'parfait': 410, 'batterie': 370, 'face_id': 230, 'ecran': 290, 'vitre_arriere': 275, 'camera': 335, 'charge_autre': 370, 'bloque_icloud': 0}, 'iPhone 17 Pro': {'parfait': 485, 'batterie': 430, 'face_id': 285, 'ecran': 280, 'vitre_arriere': 315, 'camera': 370, 'charge_autre': 430, 'bloque_icloud': 0}, 'iPhone 17 Pro Max': {'parfait': 530, 'batterie': 475, 'face_id': 320, 'ecran': 295, 'vitre_arriere': 345, 'camera': 400, 'charge_autre': 475, 'bloque_icloud': 0}}

FICHIER = "grille_iphone.json"


def _norm(texte):
    t = unicodedata.normalize("NFKD", str(texte or ""))
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    return t.replace("’", "'")


def grille_defaut():
    cellules = {}
    for modele in MODELES:
        cellules[modele] = {
            cond: {"acheter": False, "prix_max": PRIX_DEFAUT.get(modele, {}).get(cond, 0.0)} for cond in CONDITIONS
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
