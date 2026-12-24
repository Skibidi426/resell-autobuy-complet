"""Cadence et rentabilité des propositions x2. Horloge locale du PC."""

import random
import time
from datetime import datetime, timedelta
from decimal import ROUND_CEILING, Decimal
from math import isfinite

import moteur_ram
import nego
import ram
import vinted
from moteur import memoriser


def prochain(maintenant: datetime) -> datetime:
    debut = maintenant.replace(hour=9, minute=0, second=0, microsecond=0)
    fin = debut.replace(hour=19)
    instant = max(maintenant, debut) + timedelta(
        seconds=random.randint(17 * 60, 39 * 60)
    )
    if instant >= fin:
        instant = debut + timedelta(days=1, seconds=random.randint(17 * 60, 39 * 60))
    return instant


def echeance(base, maintenant):
    date = float(base.interne("nego_x2_prochain") or 0)
    if (
        not date
        or date
        < maintenant.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        or not 9 <= maintenant.hour < 19
    ):
        if date > maintenant.timestamp():
            return False
        base.interne("nego_x2_prochain", prochain(maintenant).timestamp())
        return False
    if date > maintenant.timestamp():
        return False
    base.interne("nego_x2_prochain", prochain(maintenant).timestamp())
    return True


def cout(prix, port):
    """Le modèle du projet, en euros, arrondi prudemment au centime supérieur."""
    return (
        Decimal(str(prix)) * Decimal("1.05") + Decimal("0.70") + Decimal(str(port))
    ).quantize(Decimal("0.01"), rounding=ROUND_CEILING)


def calculer(revente, prix, port, budget):
    if (
        not all(isfinite(x) and x > 0 for x in (revente, prix, budget))
        or not isfinite(port)
        or port < 0
    ):
        return None
    cible = Decimal(str(revente)) / 2
    if cout(prix, port) <= cible:
        return None
    limite = min(cible, Decimal(str(budget)))
    plafond = int((limite - Decimal(str(port)) - Decimal("0.70")) / Decimal("1.05"))
    minimum = max(
        1,
        int(
            (Decimal(str(prix)) * Decimal("0.65")).to_integral_value(
                rounding=ROUND_CEILING
            )
        ),
    )
    if plafond < minimum or cout(plafond, port) > limite:
        return None
    return max(minimum, plafond * 9 // 10), plafond


def eligible(r):
    return (
        r.type in (4, 5)
        and not r.type_deduit
        and r.total > 0
        and r.nb >= 2
        and not r.capacite_douteuse
        and not r.ecc
        and r.format != "serveur"
    )


def budget(base):
    return min(base.get("nego_budget"), base.get("plafond_achat") or float("inf"))


def choisir(base):
    """Sélection locale avant de vérifier une seule annonce."""
    maintenant = time.time()
    with base.cnx() as db:
        lignes = db.execute(
            """SELECT id,titre,prix FROM ram WHERE vu_le BETWEEN ? AND ?
          AND statut IN ('vu','analyse','releve') AND abime=0 AND prix>0
          AND NOT EXISTS (SELECT 1 FROM nego WHERE nego.id=ram.id)
          AND NOT EXISTS (SELECT 1 FROM nego_x2 WHERE nego_x2.id=ram.id)
          ORDER BY vu_le DESC LIMIT 500""",
            (maintenant - nego.AGE_MAX, maintenant - nego.AGE_MIN),
        ).fetchall()
    choix = []
    with memoriser():
        for ligne in lignes:
            titre = ligne["titre"] or ""
            r = ram.lire_ram(titre)
            if not eligible(r) or ram.pas_de_la_ram(titre):
                continue
            d = ram.diagnostiquer_ram(titre)
            if d.prix_unitaire or d.risques or d.arnaques:
                continue
            estimation = moteur_ram.estimer(base, r)
            if estimation and (
                offres := calculer(
                    estimation[0], ligne["prix"], base.get("ram_port"), budget(base)
                )
            ):
                choix.append((offres[1] / ligne["prix"], ligne["id"]))
    return max(choix)[1] if choix else None


def evaluer(base, identifiant, fiche):
    if (
        not fiche
        or not fiche.disponible
        or fiche.reserve
        or not fiche.prix
        or not fiche.vendeur
    ):
        return None
    url = vinted.url_annonce(identifiant)
    prix = fiche.prix
    ev = moteur_ram.evaluer_ram(
        base,
        annonce_id=identifiant,
        titre=fiche.titre,
        url=url,
        image=fiche.image,
        prix=prix,
        total=prix + vinted.frais_protection(prix),
        etat=fiche.etat,
        fiche=fiche,
    )
    if isinstance(ev, str) or ev.exclue or ev.douteuse or not eligible(ev.ram):
        return None
    offres = calculer(ev.valeur, prix, ev.port, budget(base))
    if not offres:
        return None
    offre, maximum = offres
    notes = [
        f"Objectif x2 · revente estimée {ev.valeur:.2f} € · {ev.source}",
        f"Au plafond, coût estimé {cout(maximum, ev.port)} € avec port de {ev.port:.2f} € et protection.",
    ]
    return nego.Nego(
        identifiant,
        "ram",
        ev.ram.nom,
        fiche.titre,
        url,
        fiche.image,
        prix,
        offre,
        maximum,
        ev.valeur - ev.port - ev.social,
        fiche,
        notes,
    )


def disponible(bot):
    base = bot.base
    return (
        9 <= datetime.now().hour < 19
        and base.get("nego_actif")
        and not base.get("pause")
        and not base.calme_jusqua()
        and not vinted.session_bloquee.is_set()
        and max(bot.bloque_jusqua, float(base.interne("ralenti") or 0)) <= time.time()
    )


def preparer(base):
    with base.cnx() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS nego_x2 (
            id INTEGER PRIMARY KEY, vendeur TEXT, fil TEXT, statut TEXT, tour INTEGER DEFAULT 0,
            plafond INTEGER, derniere INTEGER DEFAULT 0, message TEXT, controle REAL, debut REAL)""")


def reserver(base, n):
    with base.cnx() as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute(
            "SELECT 1 FROM nego_x2 WHERE vendeur=? AND (debut>? OR statut IN ('attente','envoi'))",
            (n.fiche.vendeur.casefold(), time.time() - 86400),
        ).fetchone():
            return False
        return (
            db.execute(
                """INSERT OR IGNORE INTO nego_x2(id,vendeur,statut,plafond,controle,debut)
            VALUES (?,?,'ouverte',?,?,?)""",
                (n.id, n.fiche.vendeur.casefold(), n.maximum, time.time(), time.time()),
            ).rowcount
            == 1
        )


def etat(base, identifiant):
    with base.cnx() as db:
        ligne = db.execute(
            "SELECT * FROM nego_x2 WHERE id=?", (identifiant,)
        ).fetchone()
        return dict(ligne) if ligne else None


def modifier(base, identifiant, statut, **champs):
    valeurs = dict(champs, statut=statut, controle=time.time())
    with base.cnx() as db:
        db.execute(
            "UPDATE nego_x2 SET " + ",".join(k + "=?" for k in valeurs) + " WHERE id=?",
            (*valeurs.values(), identifiant),
        )


def suivant(base):
    with base.cnx() as db:
        db.execute(
            "UPDATE nego_x2 SET statut='expirée' WHERE statut='attente' AND debut<?",
            (time.time() - 4 * 86400,),
        )
        ligne = db.execute(
            "SELECT id FROM nego_x2 WHERE statut='attente' AND controle<? ORDER BY controle LIMIT 1",
            (time.time() - 16 * 60,),
        ).fetchone()
    return ligne[0] if ligne else None
