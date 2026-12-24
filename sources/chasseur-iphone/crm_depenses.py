"""Dépenses qui ne concernent aucune fiche : outils, colle, emballages, abonnements, pièces d'avance.

Sans elles, le bénéfice affiché serait trop beau."""

import re
import time
import uuid
from datetime import date, timedelta

import crm_flux
from expert_mobile import euros, montant

JOURS = 30


def preparer(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS crm_depense(id INTEGER PRIMARY KEY AUTOINCREMENT, proprietaire INTEGER NOT NULL,"
        " jour TEXT NOT NULL, motif TEXT NOT NULL, centimes INTEGER NOT NULL, supprime REAL)"
    )
    if "nonce" not in {r[1] for r in db.execute("PRAGMA table_info(crm_depense)")}:
        db.execute("ALTER TABLE crm_depense ADD COLUMN nonce TEXT")
    db.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS crm_depense_nonce ON crm_depense(proprietaire,nonce)"
    )
    db.execute(
        "DELETE FROM crm_depense WHERE supprime<?", (time.time() - JOURS * 86400,)
    )


def _jour(texte):
    texte = str(texte or "")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", texte):
        raise ValueError("Date de la dépense invalide")
    try:
        jour = date.fromisoformat(texte)
    except ValueError:
        raise ValueError("Date de la dépense invalide") from None
    if not date(2015, 1, 1) <= jour <= date.today() + timedelta(days=1):
        raise ValueError("La date de la dépense doit être passée")
    return texte


def ajouter(base, proprio, d):
    motif = " ".join(str(d.get("motif") or "").split())
    if not 1 <= len(motif) <= 120:
        raise ValueError("Indique ce que tu as acheté, en 120 caractères au plus")
    centimes = montant(d.get("montant") or 0)
    if not centimes:
        raise ValueError("Indique le montant de la dépense")
    jour = _jour(d.get("jour"))
    nonce = uuid.UUID(d["nonce"]).hex if d.get("nonce") else None
    with base.cnx() as db:
        db.execute("BEGIN IMMEDIATE")
        # Réponse perdue puis nouvel essai : la même dépense ne compte qu'une fois.
        deja = nonce and db.execute(
            "SELECT * FROM crm_depense WHERE proprietaire=? AND nonce=?", (proprio, nonce)
        ).fetchone()
        if deja:
            if (deja["jour"], deja["motif"], deja["centimes"]) != (jour, motif, centimes):
                raise ValueError("Cette dépense est déjà enregistrée, avec d’autres valeurs. Actualise le CRM.")
            return deja["id"]
        ident = db.execute(
            "INSERT INTO crm_depense(proprietaire,jour,motif,centimes,nonce) VALUES(?,?,?,?,?)",
            (proprio, jour, motif, centimes, nonce),
        ).lastrowid
        crm_flux.noter(
            db, proprio, f"depense{ident}", motif, f"Dépense ajoutée · {euros(centimes / 100)}"
        )
    return ident


def basculer(base, proprio, ident, garder):
    """Supprime une dépense, ou la remet : rien n'est effacé avant 30 jours."""
    if type(ident) is not int:
        raise TypeError("Dépense attendue")
    with base.cnx() as db:
        db.execute("BEGIN IMMEDIATE")
        r = db.execute(
            "SELECT * FROM crm_depense WHERE id=? AND proprietaire=?", (ident, proprio)
        ).fetchone()
        if not r or (r["supprime"] is None) == garder:
            raise ValueError("Cette dépense a déjà changé. Actualise le CRM.")
        db.execute(
            "UPDATE crm_depense SET supprime=? WHERE id=?",
            (None if garder else time.time(), ident),
        )
        crm_flux.noter(
            db,
            proprio,
            f"depense{ident}",
            r["motif"],
            f"Dépense {'remise' if garder else 'supprimée'} · {euros(r['centimes'] / 100)}",
        )


def total(base, proprio):
    """À retirer du bénéfice des ventes, pour que Discord et le CRM donnent le même chiffre."""
    with base.cnx() as db:
        preparer(db)
        r = db.execute(
            "SELECT coalesce(sum(centimes),0) FROM crm_depense WHERE proprietaire=? AND supprime IS NULL",
            (proprio,),
        ).fetchone()
    return r[0] / 100


def liste(db, proprio):
    return [
        {
            "id": r["id"],
            "jour": r["jour"],
            "motif": r["motif"],
            "montant": r["centimes"] / 100,
            "supprimee": r["supprime"] is not None,
        }
        for r in db.execute(
            "SELECT * FROM crm_depense WHERE proprietaire=? ORDER BY jour DESC, id DESC",
            (proprio,),
        )
    ]
