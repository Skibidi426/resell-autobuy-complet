"""Pose une question à ChatGPT avec le bon niveau de réflexion.

Sa règle (23/12/2026) : très élevé tant que moins de 70 % des 5 heures du forfait sont utilisés, moyen ensuite.

    python parler.py consigne.txt contexte.md sortie.json [--sans-web] [--limite 900]
"""
import json
import sys
from pathlib import Path

import pont
import quota

SEUIL, HAUT, BAS = 70, "xhigh", "medium"
NOMS = {"xhigh": "très élevée", "medium": "moyenne"}


def choisir(q: dict) -> str:
    """Quota illisible : on reste en moyen, pour ne pas vider le forfait sans le voir."""
    return HAUT if q.get("ok") and q["pourcent"] < SEUIL else BAS


def etat(q: dict, effort: str) -> dict:
    return {"chatgpt": "ok", "modele": "GPT-6.3 Astra", "pourcent": q.get("pourcent"), "semaine": q.get("semaine"), "retour": q.get("retour"), "reflexion": NOMS[effort]}


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    consigne, contexte, sortie = (Path(x) for x in sys.argv[1:4])
    limite = int(sys.argv[sys.argv.index("--limite") + 1]) if "--limite" in sys.argv else 900
    effort = choisir(quota.lire())
    r = pont.demander(consigne.read_text(encoding="utf-8"), contexte.read_text(encoding="utf-8"), effort=effort, web="--sans-web" not in sys.argv, limite_s=limite)
    apres = quota.lire()
    d = {"ok": r.ok, "texte": r.texte or r.erreur, "secondes": r.secondes, "effort": NOMS[effort], "reflexion": r.raisonnement, "recherches": r.recherches, "etat": etat(apres, choisir(apres))}
    sortie.resolve().write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(d, ensure_ascii=False, indent=1))
    sys.exit(0 if r.ok else 1)
