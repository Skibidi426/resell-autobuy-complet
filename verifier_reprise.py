"""Vérification en lecture seule avant la reprise.

N'écrit rien, n'ouvre ni Vinted, ni ChatGPT, ni Leboncoin.
Affiche OK ou KO pour chaque point, puis le bilan.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from pathlib import Path

from reglages import fusionner

ROOT = Path(__file__).resolve().parent
NICHES_ATTENDUES = {"ddr5", "iphone"}
HISTORIQUE = ("crm.sqlite", "ram.sqlite")
# Lus dans le fichier, pas dans le module : un test peut vider NUIT en mémoire.
QUOTA_HEURE = re.compile(r"PAGES_HEURE_MAX\s*=\s*60\b")
QUOTA_JOUR = re.compile(r"PAGES_JOUR_MAX\s*=\s*600\b")
QUOTA_NUIT = re.compile(r"NUIT\s*=\s*\(\s*23\s*,\s*0\s*,\s*1\s*,\s*2\s*,\s*3\s*,\s*4\s*,\s*5\s*,\s*6\s*\)")
QUOTA_PHOTOS = tuple(re.compile(rf"^{nom}\s*=\s*{n}\b", re.M) for nom, n in (
    ("PHOTOS_ANNONCE_MAX", 4), ("PHOTOS_HEURE_MAX", 40), ("PHOTOS_JOUR_MAX", 200)))


def _ligne(ok, nom, detail):
    print(("OK" if ok else "KO") + "  " + nom + " : " + detail)
    return ok


def lire_config(root):
    chemin = Path(root) / "config.toml"
    if not chemin.is_file():
        raise FileNotFoundError("config.toml introuvable")
    brut = tomllib.loads(chemin.read_text("utf-8-sig"))
    overlay = Path(root) / "reglages.json"
    return fusionner(brut, fichier=overlay) if overlay.is_file() else brut


def _fichier_quotas(root):
    local = Path(root) / "scraper_vinted.py"
    return local if local.exists() else ROOT / "scraper_vinted.py"


def _verifier_quotas(root):
    try:
        source = _fichier_quotas(root).read_text(encoding="utf-8")
    except OSError:
        return _ligne(False, "quotas", "scraper_vinted.py illisible")
    ok = bool(QUOTA_HEURE.search(source) and QUOTA_JOUR.search(source) and QUOTA_NUIT.search(source))
    return _ligne(
        ok,
        "quotas",
        "60/h, 600/jour, pause de nuit 23 h–7 h" if ok else "attendus 60/h, 600/jour et pause de nuit",
    )


def _verifier_photos(root, cfg):
    """Photos pour l'avis de Claude : coupées à la relance, et budget à part de la recherche."""
    local = Path(root) / "photos_vinted.py"
    try:
        source = (local if local.exists() else ROOT / "photos_vinted.py").read_text(encoding="utf-8")
    except OSError:
        return _ligne(False, "photos", "photos_vinted.py illisible")
    if not all(q.search(source) for q in QUOTA_PHOTOS):
        return _ligne(False, "photos", "attendues 4 par annonce, 40/h et 200/jour")
    if cfg.get("avis_photos_active") is True:
        return _ligne(False, "photos", "activées, à couper pendant les 24 premières heures")
    return _ligne(True, "photos", "coupées ; budget 4 par annonce, 40/h, 200/jour")


def _verifier_historique(root):
    dossier = Path(root) / "simulation"
    manquants = []
    for nom in HISTORIQUE:
        chemin = dossier / nom
        try:
            vide = (not chemin.is_file()) or chemin.stat().st_size <= 0
        except OSError:
            vide = True
        if vide:
            manquants.append(nom)
    if not manquants:
        return _ligne(True, "historique", "crm.sqlite et ram.sqlite présents")
    if len(manquants) == 1:
        detail = manquants[0] + " absent ou vide"
    else:
        detail = " et ".join(manquants) + " absents ou vides"
    return _ligne(False, "historique", detail)


def _verifier_stop(root):
    root = Path(root)
    lieux = []
    if (root / "STOP").exists():
        lieux.append("racine")
    if (root / "simulation" / "STOP").exists():
        lieux.append("simulation")
    if (root / "local" / "STOP").exists():
        lieux.append("local")
    return _ligne(True, "STOP", "présent : " + ", ".join(lieux) if lieux else "absent")


def _verifier_autopilote(root):
    root = Path(root)
    for dossier in ("simulation", "local"):
        chemin = root / dossier / "autopilote.json"
        if not chemin.exists():
            continue
        try:
            etat = json.loads(chemin.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return _ligne(False, "autopilote", "illisible")
        if not isinstance(etat, dict):
            return _ligne(False, "autopilote", "illisible")
        if etat.get("arme") is True and etat.get("confirme") is True:
            return _ligne(False, "autopilote", "armé dans " + dossier)
    return _ligne(True, "autopilote", "désarmé")


def verifier(root):
    root = Path(root)
    resultats = []
    try:
        cfg = lire_config(root)
    except (OSError, ValueError, tomllib.TOMLDecodeError) as exc:
        resultats.append(_ligne(False, "configuration", "illisible (" + type(exc).__name__ + ")"))
        return resultats

    resultats.append(_ligne(cfg.get("dry_run") is True, "dry_run", "true" if cfg.get("dry_run") is True else "pas true"))
    resultats.append(_ligne(cfg.get("autocop") is False, "autocop", "coupé" if cfg.get("autocop") is False else "pas coupé"))

    niches = {str(x).strip().lower() for x in (cfg.get("niches_actives") or [])}
    resultats.append(_ligne(
        niches == NICHES_ATTENDUES,
        "niches",
        ", ".join(sorted(niches)) if niches else "aucune",
    ))

    resultats.append(_verifier_quotas(root))
    resultats.append(_verifier_photos(root, cfg))

    resultats.append(_verifier_historique(root))
    resultats.append(_verifier_stop(root))
    resultats.append(_verifier_autopilote(root))
    return resultats


def main(argv=None):
    p = argparse.ArgumentParser(description="Vérifie la reprise, en lecture seule.")
    p.add_argument("--root", default=str(ROOT))
    args = p.parse_args(argv)
    resultats = verifier(args.root)
    if all(resultats):
        print("Bilan : OK")
        return 0
    print("Bilan : KO")
    return 1


if __name__ == "__main__":
    sys.exit(main())
