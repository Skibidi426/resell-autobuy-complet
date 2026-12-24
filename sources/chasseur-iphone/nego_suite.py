"""
La suite d'une négociation : quel message envoyer selon ce que le vendeur répond. Le bot prépare, c'est toujours toi qui envoies.

Messages écrits par ChatGPT (nego_scripts.json), prix calculés ici : jamais au-dessus du maximum, une seule relance.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from moteur import Base

SCRIPTS = json.loads((Path(__file__).parent / "nego_scripts.json").read_text(encoding="utf-8"))
RELANCE = 24 * 3600
# etape : ouverte (rien envoyé) -> envoyee -> contre -> dernier -> accord | fini


def texte(situation: str, langue: str, prix: float | None = None) -> str:
    modele = SCRIPTS[situation].get(langue) or SCRIPTS[situation]["fr"]
    return modele.replace("{p}", f"{prix:g}".replace(".", ",") if prix is not None else "")


def suite(derniere: float, maximum: float, vendeur: float | None, etape: str) -> tuple[str, float | None]:
    """(situation, prix à proposer) quand le vendeur demande `vendeur` €. None = il refuse sans donner de prix."""
    if vendeur is not None and vendeur <= maximum:
        return "accord", vendeur                       # il est dans nos prix : on ne risque pas de le perdre pour 2 €
    if etape == "dernier" or derniere >= maximum:
        return "merci", None                           # le maximum a déjà été proposé : on ne renchérit jamais
    if vendeur is None or etape == "contre":
        return "dernier", maximum
    milieu = int(min(maximum, (derniere + vendeur) / 2))
    return ("dernier", maximum) if milieu <= derniere or milieu >= maximum else ("contre", milieu)


def preparer(base: Base):
    with base.cnx() as db:
        presentes = {r[1] for r in db.execute("PRAGMA table_info(nego)")}
        for colonne, type_ in (("maximum", "REAL"), ("langue", "TEXT"), ("etape", "TEXT DEFAULT 'ouverte'"), ("derniere", "REAL"), ("relance_le", "REAL")):
            if colonne not in presentes:
                db.execute(f"ALTER TABLE nego ADD COLUMN {colonne} {type_}")


def lire(base: Base, id_: int) -> dict | None:
    with base.cnx() as db:
        r = db.execute("SELECT * FROM nego WHERE id=?", (id_,)).fetchone()
    return dict(r) if r and r["maximum"] is not None else None


def ecrire(base: Base, id_: int, **valeurs):
    with base.cnx() as db:
        db.execute(f"UPDATE nego SET {', '.join(k + '=?' for k in valeurs)} WHERE id=?", (*valeurs.values(), id_))


def envoyee(base: Base, id_: int) -> bool:
    """Première offre envoyée. Faux si la négociation est déjà plus loin : le même bouton ne la remet pas au début."""
    n = lire(base, id_)
    if (n["etape"] or "ouverte") not in ("ouverte", "envoyee"):
        return False
    ecrire(base, id_, etape="envoyee", derniere=n["offre"], relance_le=time.time() + RELANCE)
    return True


def repondre(base: Base, id_: int, vendeur: float | None) -> tuple[str, float | None, str]:
    """Le vendeur a répondu : (situation, prix, message à envoyer). Enregistre la nouvelle étape."""
    n = lire(base, id_)
    situation, prix = suite(n["derniere"] or n["offre"], n["maximum"], vendeur, n["etape"] or "ouverte")
    ecrire(base, id_, etape={"merci": "fini"}.get(situation, situation), derniere=prix if prix is not None else n["derniere"], relance_le=None)
    return situation, prix, texte(situation, n["langue"] or "fr", prix)


def a_relancer(base: Base) -> list[dict]:
    """Offres envoyées depuis un jour, sans réponse. Une seule relance."""
    with base.cnx() as db:
        l = [dict(r) for r in db.execute("SELECT * FROM nego WHERE statut='ouverte' AND etape='envoyee' AND relance_le IS NOT NULL AND relance_le<?", (time.time(),))]
        db.executemany("UPDATE nego SET relance_le=NULL WHERE id=?", [(r["id"],) for r in l])
    return l
