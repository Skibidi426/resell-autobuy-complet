"""Deuxième sorte d'alerte : un iPhone qui fonctionne, vendu sous le prix.

Le moteur de rentabilité cherche des écrans cassés et refuse le reste. Ici, on repère les téléphones
sans défaut dont le prix laisse la marge du calibrage, une fois payés la batterie (si elle est sous
80 %), le port et la protection acheteurs.

Alerte et achat manuel uniquement. Pour le moteur, l'annonce garde le statut « rejet » : tout code qui
achète la refuse donc d'office. Seuls Discord et le CRM lisent la clé ``alerte``.
"""
from __future__ import annotations

import math
import re

ALERTE = "fonctionne"
LIBELLE = "Fonctionne, sous le prix"
SEUIL_BATTERIE = 80
PLAFOND_LIVRE = 195.0  # prix + port, plafond fixé par Grok Bot (#176)

# Preuves de ``lecture_description`` qui parlent de l'aspect, du neuf ou d'une seule pièce, pas du téléphone.
_ASPECT = re.compile(r"etat|stato|condizion|estado|condicion|condition|blister|scelle|garantie|stable|memtest"
                     r"|jamais (?:utilise|servi|ouvert)|mai usat|nunca usad|never used"
                     r"|^(?:boutons?|camera|face id|micro|vibreur|wifi|son|reseau) ")
# « Detalle de la pantalla », « à revoir » : défaut annoncé à demi-mot, que la lecture ne compte pas.
_RESERVE = re.compile(r"\bdetalles? (?:de|en|sobre) (?:el |la )?(?:pantalla|camara|bateria|trasera)|\ba (?:revoir|reviser|verifier)\b"
                      r"|\b(?:non|pas|sans) (?:ete )?test|\bnon testat|\bnicht getestet|\bsin probar|\bnot tested|\buntested", re.I)


def est_fonctionne(rent):
    return isinstance(rent, dict) and rent.get("alerte") == ALERTE


def a_signaler(rent):
    """Vrai pour une bonne affaire à réparer confirmée, ou un téléphone qui marche sous le prix."""
    return isinstance(rent, dict) and (rent.get("statut") == "confirmee" or est_fonctionne(rent))


def _marche(fiche):
    """Le vendeur dit que le téléphone marche, et rien d'autre que la batterie n'est à reprendre."""
    lecture = fiche.get("lecture") or {}
    if fiche.get("red_flags") or set(fiche.get("defauts") or []) - {"batterie_faible"}:
        return False
    if lecture.get("graves") or lecture.get("doutes") or set(lecture.get("defauts") or []) - {"batterie_faible"}:
        return False
    if lecture.get("verdict") != "ok" and "batterie_faible" not in (fiche.get("defauts") or []):
        return False
    return any(not _ASPECT.search(p) or "etat de" in p for p in lecture.get("preuves") or [])


def juger(annonce, res, cfg, root=None):
    """Complète ``res`` (résultat du moteur) si l'annonce mérite cette alerte. Renvoie True dans ce cas."""
    import calibrage_autobuy as calibrage
    import couts_reparation as couts
    from filtre_iphone import analyser_iphone, normaliser

    c, modele, prix = res["classification"], res["modele"], float(res["prix"] or 0)
    # « Tout fonctionne, batterie 76 % » : le classement y voit une contradiction, ce n'en est pas une.
    contradictions = set(c["contradictions"]) - {"etat general"}
    if not modele or prix <= 0 or c["rejet"] or contradictions or set(c["pannes"]) - {"batterie"}:
        return False
    if c["pieces_non_originales"]:
        return False
    titre, description = str(annonce.get("titre") or ""), str(annonce.get("description") or "")
    fiche = analyser_iphone(titre, description, prix=prix)
    if _RESERVE.search(normaliser(f"{titre}\n{description}")) or not _marche(fiche):
        return False
    try:
        cal = calibrage.charger(root)
    except calibrage.CalibrageInvalide:
        return False
    revente = calibrage.revente_iphone(modele, res["stockage_go"], cal)
    if not revente:
        return False
    # Le prix de revente réglé dans le CRM compte aussi : on garde le plus prudent des deux.
    regle = (cfg.get("revente") or {}).get(f"{modele}|{res['stockage_go']}")
    if regle is not None:
        revente = min(revente, float(regle))

    pct = fiche.get("batterie_pct") if fiche.get("batterie_pct") is not None else c.get("batterie_pct")
    faible = "batterie_faible" in (fiche.get("defauts") or []) or (pct is not None and float(pct) < SEUIL_BATTERIE)
    batterie = float(couts.prix_piece(couts.modele_ou_defaut(modele), "batterie_faible")) if faible else 0.0
    taux, fixe = couts.FRAIS_VINTED_PCT / 100, couts.FRAIS_PORT + couts.FRAIS_VINTED_FIXE
    frais = round(max(float(cal["frais_achat_euros"]), prix * taux + fixe), 2)
    marge = calibrage.marge_cible(modele, cal)
    reste = revente - batterie - marge
    prix_max = math.floor(min(reste - float(cal["frais_achat_euros"]), (reste - fixe) / (1 + taux),
                              PLAFOND_LIVRE - couts.FRAIS_PORT))
    if prix > prix_max:
        return False

    profit = round(revente - prix - batterie - frais, 2)
    investi = round(prix + batterie + frais, 2)
    c["pannes"] = ["batterie"] if faible else []
    risques = []
    if pct is None and not faible:
        risques.append("santé de la batterie non écrite : demande-la au vendeur")
    if not res["stockage_go"]:
        risques.append("capacité non écrite : revente du plus petit modèle")
    res.update(
        alerte=ALERTE, motifs=[LIBELLE + " : achat manuel uniquement"], revente=revente, reparations=batterie,
        detail_pieces=[{"piece": "batterie", "cout": batterie}] if faible else [], frais=frais, charges=0.0, reserve=0.0,
        profit=profit, roi=round(100 * profit / investi, 1), prix_max=prix_max, investissement=investi, risques=risques,
        suspect=prix < float(cfg.get("fraction_prix_suspect", 0.60)) * revente)
    return True
