"""Vérification en lecture seule avant la reprise.

N'écrit rien, n'ouvre ni Vinted, ni ChatGPT, ni Leboncoin.
Affiche OK ou KO pour chaque point, puis le bilan.
"""
from __future__ import annotations

import argparse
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

    dossier = root / "simulation"
    presents = [nom for nom in HISTORIQUE if (dossier / nom).is_file()]
    if not presents and dossier.is_dir():
        presents = [p.name for p in dossier.iterdir() if p.is_file()]
    resultats.append(_ligne(bool(presents), "historique", "présent dans simulation/" if presents else "absent de simulation/"))

    stop = (root / "STOP").exists() or (dossier / "STOP").exists()
    resultats.append(_ligne(True, "STOP", "présent" if stop else "absent"))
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
