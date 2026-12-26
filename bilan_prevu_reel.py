"""Prévu contre réel, une fois le téléphone vendu : la grille fixe avait-elle raison ?

Pour chaque téléphone vendu qui a un carnet d'atelier : pièces prévues par la grille de
``couts_reparation`` contre pièces réellement payées, port compris et remboursements déduits.
Puis le même écart par modèle et par type de panne.
Lecture seule : la base n'est ni créée ni migrée. Montants en centimes entiers.
"""
from __future__ import annotations

import sqlite3
import time
from contextlib import closing
from pathlib import Path

import atelier_crm
import couts_reparation
import crm
import reparation_crm
from diagnostic_reparation import detecter_pannes, estimer_cout_pieces_cts
from fiscalite_resell import resoudre_taux_urssaf
from fournisseurs_pieces import SEUIL_ECART_PCT, _verdict
from recap_reparation import _complet, _tables

VERDICTS = {"plus_cher": "Dépasse le prévu", "proche": "Conforme au prévu", "moins_cher": "Sous le prévu"}
VENTES_MIN = 3  # en dessous, un écart ne dit pas encore une tendance
EN_AVANT_MAX = 3
APPAREILS_MAX = 50


def _lire(root):
    """(téléphones vendus, {id du deal: pièces}) ; vide sans base ni carnet, sqlite3.Error si elle est illisible."""
    chemin = Path(root) / "crm.sqlite"
    if not chemin.is_file():
        return [], {}
    with closing(sqlite3.connect(chemin.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        if not {"inventaire", "pieces_posees"} <= _tables(db):
            return [], {}
        deals = [_complet(d, "inventaire") for d in db.execute("SELECT * FROM inventaire WHERE statut='vendu'")]
        carnets = {}
        for p in db.execute("SELECT * FROM pieces_posees ORDER BY id"):
            carnets.setdefault(p["deal_id"], []).append(_complet(p, "pieces_posees"))
    vendus = [d for d in deals if d["id"] in carnets and reparation_crm.est_telephone(d)]
    vendus.sort(key=lambda d: (-(d["vendu_at"] or d["updated_at"] or 0), -d["id"]))
    return vendus, carnets


def _appareil(item, pieces, taux, maintenant):
    """Prévu et réel d'un téléphone vendu, au total et par type de pièce (``types``).

    Prévu : les pannes lues dans le titre et les notes, au prix de la grille. Aucune panne lisible :
    la grille pour les types de pièces posés, chacun compté une fois.
    """
    vue = atelier_crm.fiche(item, pieces, taux, maintenant)
    modele = vue["modele"] if vue["modele"] in couts_reparation.COUTS_PIECES else ""
    reels = {}
    for p in pieces:
        reels[p["type"]] = reels.get(p["type"], 0) + crm.cout_net_cts(p)
    # Un Face ID en panne n'a pas de pièce : il baisse la revente, pas le coût des pièces.
    annoncees = [p for p in detecter_pannes(item["titre"] or "", item["notes"] or "") if p != "face_id"]
    prevus = estimer_cout_pieces_cts(modele, annoncees or list(reels))[1] if modele else {}
    types = {
        t: dict(prevu_cts=prevus.get(t, 0), reel_cts=reels.get(t, 0))
        for t in atelier_crm.TYPES_PIECES
        if t in prevus or t in reels
    }
    prevu, reel = sum(prevus.values()), sum(reels.values())
    marge = None
    if vue["vente_cts"] is not None:
        marge = vue["vente_cts"] - vue["achat_frais_cts"] - reel - vue["cotisations_cts"]
    return dict(
        id=item["id"],
        titre=vue["titre"],
        modele=modele,
        prevu_cts=prevu if modele else None,
        reel_cts=reel,
        ecart_cts=reel - prevu if modele else None,
        marge_nette_cts=marge,
        source_prevu="" if not modele else "annonce" if annoncees else "pieces_posees",
        # Panne prévue, aucune pièce de ce type au carnet : oubli ou réparation abandonnée.
        pannes_sans_piece=[atelier_crm.TYPES_PIECES[p] for p in annoncees if p not in reels],
        # Un remboursement encore attendu peut faire baisser le coût réel.
        sav_ouvert=any(atelier_crm.etat_sav(p) in atelier_crm.SAV_OUVERTS for p in pieces),
        types=types,
    )


def _moyenne(montants):
    """Moyenne arrondie au centime, None sans montant."""
    n = len(montants)
    return (2 * sum(montants) + n) // (2 * n) if n else None


def _ligne(cle, libelle, couts, marges):
    """Ligne agrégée. ``couts`` : un (prévu, réel) par téléphone."""
    prevu, reel = sum(p for p, _ in couts), sum(r for _, r in couts)
    ecart = reel - prevu
    return dict(
        cle=cle,
        libelle=libelle,
        nb=len(couts),
        prevu_cts=prevu,
        reel_cts=reel,
        ecart_cts=ecart,
        ecart_pct=round(100 * ecart / prevu, 1) if prevu else None,
        marge_moyenne_cts=_moyenne([m for m in marges if m is not None]),
        verdict=_verdict(ecart, prevu) if ecart else "proche",
        indicatif=len(couts) < VENTES_MIN,
    )


def _agreger(appareils):
    """(par modèle, par panne), les plus gros dépassements d'abord.

    La marge d'une panne est celle des téléphones concernés : un téléphone à deux pannes compte
    dans les deux lignes, elle ne s'additionne donc pas.
    """
    modeles, pannes = {}, {}
    for a in appareils:
        couts, marges = modeles.setdefault(a["modele"], ([], []))
        couts.append((a["prevu_cts"], a["reel_cts"]))
        marges.append(a["marge_nette_cts"])
        for type_, cout in a["types"].items():
            couts, marges = pannes.setdefault(type_, ([], []))
            couts.append((cout["prevu_cts"], cout["reel_cts"]))
            marges.append(a["marge_nette_cts"])
    par_modele = [_ligne(m, m, *lot) for m, lot in modeles.items()]
    par_panne = [_ligne(t, atelier_crm.TYPES_PIECES[t], *lot) for t, lot in pannes.items()]
    for lignes in (par_modele, par_panne):
        lignes.sort(key=lambda l: (-l["ecart_cts"], l["libelle"]))
    return par_modele, par_panne


def payload_prevu_reel(root, cfg=None, maintenant=None):
    """GET /api/reparations/atelier/prevu-reel. ``disponible`` faux : base illisible, pas « aucune vente ».

    Un téléphone sans modèle reconnu, ou dont une panne prévue n'a aucune pièce au carnet, est
    montré mais reste hors des totaux : un oubli passerait pour une bonne affaire.
    """
    maintenant = time.time() if maintenant is None else float(maintenant)
    taux = resoudre_taux_urssaf(root=root, cfg=cfg)
    disponible = True
    try:
        vendus, carnets = _lire(root)
    except (sqlite3.Error, OSError, LookupError):
        disponible, vendus, carnets = False, [], {}
    appareils = [_appareil(d, carnets[d["id"]], taux, maintenant) for d in vendus]
    compares = [a for a in appareils if a["modele"] and not a["pannes_sans_piece"]]
    par_modele, par_panne = _agreger(compares)
    marges = [a["marge_nette_cts"] for a in compares if a["marge_nette_cts"] is not None]
    lignes = [dict(l, famille=f) for f, liste in (("modele", par_modele), ("panne", par_panne)) for l in liste]
    pieges = sorted((l for l in lignes if l["verdict"] == "plus_cher"), key=lambda l: -l["ecart_cts"])
    # Moins cher que prévu mais vendu à perte n'est pas une bonne affaire.
    meilleures = sorted(
        (l for l in lignes if l["verdict"] == "moins_cher" and (l["marge_moyenne_cts"] or 0) > 0),
        key=lambda l: l["ecart_cts"],
    )
    prevu, reel = sum(a["prevu_cts"] for a in compares), sum(a["reel_cts"] for a in compares)
    return dict(
        ok=True,
        disponible=disponible,
        taux_urssaf=float(taux),
        seuil_pct=SEUIL_ECART_PCT,
        ventes_min=VENTES_MIN,
        verdicts=[dict(cle=c, libelle=l) for c, l in VERDICTS.items()],
        nb_vendus=len(appareils),
        nb_compares=len(compares),
        nb_sans_modele=sum(not a["modele"] for a in appareils),
        nb_carnets_incomplets=sum(bool(a["modele"] and a["pannes_sans_piece"]) for a in appareils),
        nb_sans_prix=len(compares) - len(marges),
        total=dict(prevu_cts=prevu, reel_cts=reel, ecart_cts=reel - prevu, marge_nette_cts=sum(marges)),
        par_modele=par_modele,
        par_panne=par_panne,
        pieges=pieges[:EN_AVANT_MAX],
        meilleures=meilleures[:EN_AVANT_MAX],
        appareils=[{c: v for c, v in a.items() if c != "types"} for a in appareils[:APPAREILS_MAX]],
        nb_appareils_masques=max(0, len(appareils) - APPAREILS_MAX),
    )
