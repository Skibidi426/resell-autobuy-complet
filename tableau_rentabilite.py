"""Tableau de bord de rentabilité : ce que chaque vente a vraiment rapporté.

Lecture seule, montants en centimes entiers. Le coût d'un article, les cotisations et la période
viennent de la trésorerie et de la fiscalité : les écrans donnent donc les mêmes chiffres.
"""
from __future__ import annotations

from datetime import datetime

import atelier_crm
import crm
from fiscalite_resell import _dans_periode, _mois_de, maintenant_paris, resoudre_periode, resoudre_taux_urssaf
from recap_reparation import mention_marge_urssaf
from securite_vinted import FUSEAU
from tresorerie_resell import _charger, _cotisations, _cout_stock_cts, _vendu_clos

MOIS_AFFICHES = 12
A_SUIVRE_MAX = 20


def _pct(part, total):
    return round(100 * part / total, 1) if total else None


def _reparation_cts(deal, pieces):
    """Pièces du carnet, port compris et remboursements déduits ; sinon le montant saisi sur la fiche."""
    return sum(crm.cout_net_cts(p) for p in pieces) if pieces else int(deal.get("cout_reparation_cts") or 0)


def _vente(deal, pieces, taux):
    vente = int(deal["prix_revente_reel_cts"])
    cout = _cout_stock_cts(deal, pieces)
    cotis = _cotisations(vente, taux)
    net = vente - cout - cotis
    debut, fin = deal.get("created_at"), deal.get("vendu_at")
    prevu = deal.get("prix_revente_estime_cts")
    return dict(
        id=deal["id"], titre=deal.get("titre") or "Sans titre", niche=deal.get("niche") or "",
        vendu_at=fin or deal.get("updated_at"), mois=_mois_de(deal),
        plateforme=crm.libelle_plateforme_vente(deal.get("plateforme_vente") or ""),
        vente_cts=vente, achat_cts=int(deal.get("prix_achat_cts") or 0),
        frais_cts=int(deal.get("frais_vinted_cts") or 0), reparation_cts=_reparation_cts(deal, pieces),
        cotisations_cts=cotis, cout_cts=cout, net_cts=net,
        marge_pct=_pct(net, vente), roi_pct=_pct(net, cout),
        jours=round((fin - debut) / 86400, 1) if debut and fin and fin >= debut else None,
        ecart_prevu_cts=None if prevu in (None, "") else vente - int(prevu),
    )


def _totaux(ventes):
    total = {c: sum(v[c] for v in ventes)
             for c in ("vente_cts", "achat_cts", "frais_cts", "reparation_cts", "cotisations_cts", "cout_cts", "net_cts")}
    jours = [v["jours"] for v in ventes if v["jours"] is not None]
    nb = len(ventes)
    return dict(
        total, nb=nb, nb_pertes=sum(v["net_cts"] < 0 for v in ventes),
        net_moyen_cts=round(total["net_cts"] / nb) if nb else None,
        marge_pct=_pct(total["net_cts"], total["vente_cts"]), roi_pct=_pct(total["net_cts"], total["cout_cts"]),
        jours_moyens=round(sum(jours) / len(jours), 1) if jours else None,
    )


def _reparations(ventes, carnets):
    """Dépense de réparation des articles vendus, par type de pièce."""
    types, sans_detail = {}, 0
    repares = [v for v in ventes if v["reparation_cts"]]
    for v in repares:
        pieces = carnets.get(v["id"])
        if not pieces:
            sans_detail += v["reparation_cts"]
            continue
        for p in pieces:
            ligne = types.setdefault(p["type"], dict(nb=0, cout_cts=0))
            ligne["nb"] += 1
            ligne["cout_cts"] += crm.cout_net_cts(p)
    lignes = [dict(libelle=atelier_crm.TYPES_PIECES.get(t, "Autre"), **x) for t, x in types.items()]
    lignes.sort(key=lambda x: -x["cout_cts"])
    if sans_detail:
        lignes.append(dict(libelle="Sans détail au carnet", nb=None, cout_cts=sans_detail))
    total = sum(v["reparation_cts"] for v in repares)
    return dict(nb=len(repares), total_cts=total, moyenne_cts=round(total / len(repares)) if repares else None,
                part_pct=_pct(total, sum(v["vente_cts"] for v in repares)), par_type=lignes)


def _stock(deals, carnets, taux):
    """Argent encore en stock, marge attendue et fiches à corriger."""
    cout = attendue = sans_estimation = nb = 0
    suivre = []
    for d in deals:
        if d.get("statut") == "annule" or _vendu_clos(d):
            continue
        prix = _cout_stock_cts(d, carnets.get(d["id"]))
        fiche = dict(id=d["id"], titre=d.get("titre") or "Sans titre", cout_cts=prix, marge_cts=None)
        if d.get("statut") == "vendu":
            suivre.append(dict(fiche, motif="Vendu sans prix de vente"))
            continue
        nb += 1
        cout += prix
        estime = d.get("prix_revente_estime_cts")
        if estime in (None, ""):
            sans_estimation += 1
            continue
        marge = int(estime) - prix - _cotisations(estime, taux)
        attendue += marge
        if marge < 0:
            suivre.append(dict(fiche, marge_cts=marge, motif="Perte prévue au prix estimé"))
    suivre.sort(key=lambda x: (x["marge_cts"] is not None, x["marge_cts"] or 0))
    return dict(nb=nb, cout_cts=cout, marge_attendue_cts=attendue, sans_estimation=sans_estimation,
                a_suivre=suivre[:A_SUIVRE_MAX], nb_a_suivre=len(suivre))


def _derniers_mois(ventes, maintenant):
    """Les douze derniers mois, mois sans vente compris."""
    an, mois = maintenant.year, maintenant.month
    cles = []
    for _ in range(MOIS_AFFICHES):
        cles.append(f"{an:04d}-{mois:02d}")
        an, mois = (an, mois - 1) if mois > 1 else (an - 1, 12)
    return [dict(mois=c, **_totaux([v for v in ventes if v["mois"] == c])) for c in reversed(cles)]


def payload_tableau(root, query=None, cfg=None, maintenant=None):
    """GET /api/rentabilite/tableau?periode=mois|trimestre|annee|tout&niche=tous|iphone|ddr5|ddr4"""
    query = query or {}
    niche = str(query.get("niche") or "tous").strip().lower()
    if niche != "tous" and niche not in crm.NICHES_OK:
        raise ValueError("Niche inconnue.")
    maintenant = maintenant_paris(maintenant)
    debut, fin, label = resoudre_periode(query.get("periode") or "mois", maintenant=maintenant)
    taux = resoudre_taux_urssaf(root=root, cfg=cfg)
    deals, carnets = _charger(root)
    if niche != "tous":
        deals = [d for d in deals if d.get("niche") == niche]
    vendus = [d for d in deals if _vendu_clos(d)]
    toutes = {d["id"]: _vente(d, carnets.get(d["id"]), taux) for d in vendus}
    ventes = [toutes[d["id"]] for d in vendus if _dans_periode(d, debut, fin)]
    ventes.sort(key=lambda v: (-(v["vendu_at"] or 0), -v["id"]))
    return dict(
        ok=True, periode=label, niche=niche, total=_totaux(ventes), ventes=ventes,
        par_niche=[dict(niche=n, **_totaux([v for v in ventes if v["niche"] == n])) for n in sorted({v["niche"] for v in ventes})],
        reparations=_reparations(ventes, carnets), stock=_stock(deals, carnets, taux),
        par_mois=_derniers_mois(list(toutes.values()), maintenant),
        taux_urssaf_pct=round(taux * 100, 2), mention=mention_marge_urssaf(taux),
        genere_at=datetime.now(FUSEAU).isoformat(timespec="seconds"),
    )
