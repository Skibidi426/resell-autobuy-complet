"""Offres locales Leboncoin. Aucun envoi réseau ni engagement de paiement."""
from contextlib import closing
import hashlib
import json
import re
import sqlite3
import time

from searcher import database

URL = re.compile(r"https://www\.leboncoin\.fr/ad/[a-z0-9][a-z0-9_-]{0,59}/([1-9][0-9]{0,17})")
SUITES = {
    "préparée": ("envoyée", "annulée"),
    "envoyée": ("contre-offre", "acceptée", "refusée"),
    "contre-offre": ("acceptée", "refusée"),
}


def annonces(root):
    with database(root) as db:
        lignes = db.execute("SELECT id,data FROM events ORDER BY id DESC LIMIT 500").fetchall()
    vues = set()
    for ident, brut in lignes:
        try:
            a = json.loads(brut)
        except (ValueError, TypeError):
            continue
        if not isinstance(a, dict) or a.get("plateforme") != "leboncoin":
            continue
        lien = URL.fullmatch(str(a.get("url")))
        if not lien or lien[1] in vues:
            continue
        vues.add(lien[1])
        vendeur = " ".join(str(a.get("vendeur") or "").casefold().split())
        if not vendeur or a.get("motif") or a.get("disponible") is not True:
            continue
        if type(a.get("prix")) is not int or not 0 < a["prix"] <= 10000000:
            continue
        yield dict(id=ident, annonce=lien[1], url=lien[0], prix=a["prix"],
                   titre=str(a.get("titre") or "")[:250], vendeur=vendeur[:80])


def montant(d, cle):
    n = d.get(cle)
    if type(n) is not int or not 0 <= n <= 10000000:
        raise ValueError("Montant en centimes incorrect")
    return n


def preparer(a, d):
    plafond = min(a["prix"], montant(d, "revente") - montant(d, "frais") - montant(d, "marge"))
    if plafond < 100:
        raise ValueError("Marge cible inaccessible")
    ouverture = max(100, plafond * 9 // 10)
    prix = f"{ouverture // 100},{ouverture % 100:02d}"
    return dict(a, plafond=plafond, ouverture=ouverture, etat="préparée", version=1,
                message=f"Bonjour, votre annonce m’intéresse. Accepteriez-vous {prix} € pour cet article ? Merci et bonne journée !")


def empreinte(texte):
    return hashlib.sha256(texte.encode()).hexdigest()


def suivi(root, demande=None):
    catalogue = list(annonces(root))
    with closing(sqlite3.connect(root / "offres.sqlite", timeout=3)) as db, db:
        if demande is not None:
            db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS offres(
            annonce TEXT PRIMARY KEY, vendeur TEXT, creation REAL, contenu TEXT)""")
        if demande is not None:
            if not isinstance(demande, dict) or type(demande.get("id")) is not int:
                raise ValueError("Identifiant invalide")
            if demande.get("etat") == "préparée":
                a = next((x for x in catalogue if x["id"] == demande["id"]), None)
                if not a:
                    raise ValueError("Annonce indisponible ou remplacée")
                maintenant = time.time()
                if db.execute("""SELECT 1 FROM offres WHERE annonce=? OR
                        (vendeur=? AND creation>?)""",
                        (a["annonce"], a["vendeur"], maintenant-86400)).fetchone():
                    raise ValueError("Annonce déjà traitée ou vendeur sollicité depuis moins de 24 h")
                if db.execute("SELECT COUNT(*) FROM offres WHERE creation>?", (maintenant-86400,)).fetchone()[0] >= 10:
                    raise ValueError("Limite de dix propositions en 24 h")
                db.execute("INSERT INTO offres VALUES (?,?,?,?)",
                           (a["annonce"], a["vendeur"], maintenant, json.dumps(preparer(a, demande))))
            else:
                if type(demande.get("version")) is not int:
                    raise ValueError("Version invalide")
                cle = str(demande.get("annonce"))
                ligne = db.execute("SELECT contenu FROM offres WHERE annonce=?", (cle,)).fetchone()
                if not ligne or empreinte(ligne[0]) != demande.get("empreinte"):
                    raise ValueError("Offre modifiée, rechargez le suivi")
                x = json.loads(ligne[0])
                etat = demande.get("etat")
                if (x["id"] != demande["id"] or x["version"] != demande.get("version")
                        or etat not in SUITES.get(x["etat"], ())):
                    raise ValueError("Transition impossible")
                if etat == "contre-offre":
                    x["contre"] = montant(demande, "contre")
                    if not x["contre"]:
                        raise ValueError("Contre-offre nulle")
                if etat == "acceptée" and x.get("contre", 0) > x["plafond"]:
                    raise ValueError("Contre-offre au-dessus du plafond")
                x.update(etat=etat, version=x["version"] + 1)
                db.execute("UPDATE offres SET contenu=? WHERE annonce=?", (json.dumps(x), cle))
        offres = []
        for (texte,) in db.execute("SELECT contenu FROM offres ORDER BY creation DESC"):
            x = json.loads(texte)
            offres.append(dict(x, empreinte=empreinte(texte), suites=SUITES.get(x["etat"], ())))
        prises = {x["annonce"] for x in offres}
        return dict(annonces=[a for a in catalogue if a["annonce"] not in prises], offres=offres)
