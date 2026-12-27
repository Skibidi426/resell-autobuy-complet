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
PRIX_DEFAUT = {'iPhone 11': {'parfait': 100, 'batterie': 75, 'face_id': 0, 'ecran': 55, 'vitre_arriere': 50, 'camera': 60, 'charge_autre': 70, 'bloque_icloud': 0}, 'iPhone 11 Pro': {'parfait': 130, 'batterie': 100, 'face_id': 20, 'ecran': 50, 'vitre_arriere': 65, 'camera': 75, 'charge_autre': 100, 'bloque_icloud': 0}, 'iPhone 11 Pro Max': {'parfait': 150, 'batterie': 115, 'face_id': 35, 'ecran': 55, 'vitre_arriere': 75, 'camera': 85, 'charge_autre': 115, 'bloque_icloud': 0}, 'iPhone 12': {'parfait': 125, 'batterie': 95, 'face_id': 15, 'ecran': 60, 'vitre_arriere': 65, 'camera': 75, 'charge_autre': 95, 'bloque_icloud': 0}, 'iPhone 12 mini': {'parfait': 105, 'batterie': 80, 'face_id': 0, 'ecran': 50, 'vitre_arriere': 50, 'camera': 60, 'charge_autre': 75, 'bloque_icloud': 0}, 'iPhone 12 Pro': {'parfait': 155, 'batterie': 120, 'face_id': 40, 'ecran': 65, 'vitre_arriere': 80, 'camera': 90, 'charge_autre': 120, 'bloque_icloud': 0}, 'iPhone 12 Pro Max': {'parfait': 170, 'batterie': 140, 'face_id': 50, 'ecran': 65, 'vitre_arriere': 90, 'camera': 100, 'charge_autre': 135, 'bloque_icloud': 0}, 'iPhone 13': {'parfait': 180, 'batterie': 150, 'face_id': 55, 'ecran': 105, 'vitre_arriere': 105, 'camera': 125, 'charge_autre': 145, 'bloque_icloud': 0}, 'iPhone 13 mini': {'parfait': 155, 'batterie': 125, 'face_id': 40, 'ecran': 90, 'vitre_arriere': 85, 'camera': 105, 'charge_autre': 120, 'bloque_icloud': 0}, 'iPhone 13 Pro': {'parfait': 245, 'batterie': 210, 'face_id': 105, 'ecran': 135, 'vitre_arriere': 150, 'camera': 170, 'charge_autre': 210, 'bloque_icloud': 0}, 'iPhone 13 Pro Max': {'parfait': 275, 'batterie': 235, 'face_id': 130, 'ecran': 145, 'vitre_arriere': 170, 'camera': 195, 'charge_autre': 235, 'bloque_icloud': 0}, 'iPhone 14': {'parfait': 220, 'batterie': 190, 'face_id': 90, 'ecran': 135, 'vitre_arriere': 135, 'camera': 160, 'charge_autre': 185, 'bloque_icloud': 0}, 'iPhone 14 Plus': {'parfait': 230, 'batterie': 200, 'face_id': 95, 'ecran': 135, 'vitre_arriere': 140, 'camera': 170, 'charge_autre': 195, 'bloque_icloud': 0}, 'iPhone 14 Pro': {'parfait': 305, 'batterie': 265, 'face_id': 150, 'ecran': 165, 'vitre_arriere': 190, 'camera': 220, 'charge_autre': 265, 'bloque_icloud': 0}, 'iPhone 14 Pro Max': {'parfait': 340, 'batterie': 300, 'face_id': 180, 'ecran': 180, 'vitre_arriere': 215, 'camera': 245, 'charge_autre': 300, 'bloque_icloud': 0}, 'iPhone 15': {'parfait': 290, 'batterie': 255, 'face_id': 140, 'ecran': 185, 'vitre_arriere': 185, 'camera': 225, 'charge_autre': 255, 'bloque_icloud': 0}, 'iPhone 15 Plus': {'parfait': 310, 'batterie': 270, 'face_id': 155, 'ecran': 190, 'vitre_arriere': 195, 'camera': 235, 'charge_autre': 270, 'bloque_icloud': 0}, 'iPhone 15 Pro': {'parfait': 400, 'batterie': 355, 'face_id': 225, 'ecran': 230, 'vitre_arriere': 260, 'camera': 305, 'charge_autre': 355, 'bloque_icloud': 0}, 'iPhone 15 Pro Max': {'parfait': 435, 'batterie': 390, 'face_id': 250, 'ecran': 240, 'vitre_arriere': 285, 'camera': 330, 'charge_autre': 390, 'bloque_icloud': 0}, 'iPhone 16': {'parfait': 305, 'batterie': 265, 'face_id': 150, 'ecran': 190, 'vitre_arriere': 190, 'camera': 230, 'charge_autre': 265, 'bloque_icloud': 0}, 'iPhone 16 Plus': {'parfait': 330, 'batterie': 285, 'face_id': 170, 'ecran': 200, 'vitre_arriere': 205, 'camera': 245, 'charge_autre': 285, 'bloque_icloud': 0}, 'iPhone 16 Pro': {'parfait': 380, 'batterie': 335, 'face_id': 210, 'ecran': 195, 'vitre_arriere': 235, 'camera': 275, 'charge_autre': 335, 'bloque_icloud': 0}, 'iPhone 16 Pro Max': {'parfait': 425, 'batterie': 370, 'face_id': 240, 'ecran': 200, 'vitre_arriere': 265, 'camera': 300, 'charge_autre': 370, 'bloque_icloud': 0}, 'iPhone 17': {'parfait': 410, 'batterie': 370, 'face_id': 230, 'ecran': 290, 'vitre_arriere': 275, 'camera': 335, 'charge_autre': 370, 'bloque_icloud': 0}, 'iPhone 17 Pro': {'parfait': 485, 'batterie': 430, 'face_id': 285, 'ecran': 280, 'vitre_arriere': 315, 'camera': 370, 'charge_autre': 430, 'bloque_icloud': 0}, 'iPhone 17 Pro Max': {'parfait': 530, 'batterie': 475, 'face_id': 320, 'ecran': 295, 'vitre_arriere': 345, 'camera': 400, 'charge_autre': 475, 'bloque_icloud': 0}}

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
