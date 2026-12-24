"""Livre des ventes et livre des achats d'une année, à ouvrir dans Excel.

Les chiffres viennent de crm_stock.liste : ce sont ceux de l'écran. Aucun nom d'acheteur ni de vendeur.
Les dates sont à l'heure du PC, comme dans l'interface.
"""

import csv
import io
import re
from datetime import datetime

import crm_depenses
import crm_stock
from expert_mobile import montant


def _jour(t):
    return datetime.fromtimestamp(t) if t else None


def _texte(v):
    """Excel exécute une cellule qui commence par = + - ou @ : une apostrophe la garde en texte."""
    v = " ".join(str(v or "").split())
    return "'" + v if re.match(r"[=+\-@]", v) else v


def _euros(centimes):
    return f"{centimes / 100:.2f}".replace(".", ",")


def _centimes(f, *cles):
    return sum(montant(f.get(k) or 0) for k in cles)


def _csv(entete, lignes):
    sortie = io.StringIO()
    ecrire = csv.writer(sortie, delimiter=";", lineterminator="\r\n")
    ecrire.writerow(entete)
    ecrire.writerows(lignes)
    return "\ufeff" + sortie.getvalue()


def _de_l_annee(base, proprio, annee, cle):
    """Lignes de l'année, de la plus ancienne à la plus récente. Une piste n'est pas un achat."""
    lignes = []
    for f in crm_stock.liste(base, proprio):
        if "empreinte" not in f:
            continue
        le = _jour(f["date"] if cle == "achat" else f["dateVente"] or f["date"])
        if le and le.year == annee and (cle == "achat" or f["statut"] == "Vendu"):
            lignes.append((le, f))
    return sorted(lignes, key=lambda x: x[0])


def annees(fiches, depenses=()):
    """Années qui ont au moins un achat, une vente ou une dépense, la plus récente d'abord."""
    dates = [d for f in fiches if "empreinte" in f for d in (f["date"], f.get("dateVente"))]
    utiles = {_jour(d).year for d in dates if d}
    return sorted(utiles | {int(d["jour"][:4]) for d in depenses if not d["supprimee"]}, reverse=True)


def ventes(base, proprio, annee):
    lignes, totaux = [], [0] * 7
    for le, f in _de_l_annee(base, proprio, annee, "vente"):
        achat = _centimes(f, "achat", "port", "protection") - _centimes(f, "recu_vendeur")
        sommes = [
            _centimes(f, "vente"),
            achat,
            _centimes(f, "pieces"),
            _centimes(f, "frais", "boost"),
            montant(f["calcul"]["cotisation"]),
            _centimes(f, "remboursement"),
        ]
        sommes.append(sommes[0] - sum(sommes[1:]))
        totaux = [a + b for a, b in zip(totaux, sommes)]
        lignes.append(
            [f"{le:%d/%m/%Y}", _texte(f["modele"]), _texte(f["stockage"]), f["quantite"], *map(_euros, sommes)]
        )
    lignes.append(["Total", "", "", sum(x[3] for x in lignes), *map(_euros, totaux)])
    with base.cnx() as db:
        generales = sum(
            montant(d["montant"])
            for d in crm_depenses.liste(db, proprio)
            if not d["supprimee"] and d["jour"].startswith(f"{annee}-")
        )
    if generales:
        vide = [""] * 9
        lignes.append(["Dépenses générales", *vide, _euros(-generales)])
        lignes.append(["Bénéfice net", *vide, _euros(totaux[-1] - generales)])
    return _csv(
        ["Date", "Article", "Stockage (Go)", "Quantité", "Prix encaissé", "Coût d’achat", "Pièces", "Frais", "Cotisations estimées", "Remboursé à l’acheteur", "Bénéfice"],
        lignes,
    )


def achats(base, proprio, annee):
    lignes, totaux = [], [0] * 6
    for le, f in _de_l_annee(base, proprio, annee, "achat"):
        sommes = [_centimes(f, k) for k in ("achat", "port", "protection", "recu_vendeur", "pieces")]
        sommes.append(sum(sommes) - 2 * sommes[3])
        totaux = [a + b for a, b in zip(totaux, sommes)]
        lignes.append(
            [f"{le:%d/%m/%Y}", _texte(f["modele"]), _texte(f["stockage"]), f["quantite"], *map(_euros, sommes), f["statut"]]
        )
    lignes.append(["Total", "", "", sum(x[3] for x in lignes), *map(_euros, totaux), ""])
    return _csv(
        ["Date", "Article", "Stockage (Go)", "Quantité", "Prix d’achat", "Port", "Protection acheteur", "Remboursé par le vendeur", "Pièces", "Coût total", "Étape actuelle"],
        lignes,
    )


LIVRES = {"ventes": ventes, "achats": achats}


def livre(base, proprio, sens, annee):
    if sens not in LIVRES or not re.fullmatch(r"20\d\d", str(annee)):
        raise ValueError("Livre inconnu")
    return LIVRES[sens](base, proprio, int(annee))
