"""Deuxième sorte d'alerte : un iPhone qui fonctionne, vendu sous le prix.

Le moteur de rentabilité cherche des écrans cassés et refuse le reste. Ici, on repère les téléphones
sans défaut dont le prix laisse la marge du calibrage, une fois payés la batterie (si elle est sous
80 %), le port et la protection acheteurs.

Troisième sorte : « Sous le prix, état à demander ». Même prix maximum et mêmes filtres, mais le vendeur
écrit seulement « bon état » sans dire que le téléphone marche. Réglage ``alerte_etat_a_demander``, actif
par défaut ; ``niches`` le transmet avec l'annonce.

Alerte et achat manuel uniquement. Pour le moteur, l'annonce garde le statut « rejet » : tout code qui
achète la refuse donc d'office. Seuls Discord et le CRM lisent la clé ``alerte``.
"""
from __future__ import annotations

import math
import re

ALERTE = "fonctionne"
LIBELLE = "Fonctionne, sous le prix"
ALERTE_ETAT = "etat_a_demander"
LIBELLE_ETAT = "Sous le prix, état à demander"
REGLAGE_ETAT = "alerte_etat_a_demander"
LIBELLES = {ALERTE: LIBELLE, ALERTE_ETAT: LIBELLE_ETAT}
SEUIL_BATTERIE = 80
PLAFOND_LIVRE = 195.0  # prix + port, plafond fixé par Grok Bot (#176)

# Preuves de ``lecture_description`` qui parlent de l'aspect, du neuf ou d'une seule pièce, pas du téléphone.
_ASPECT = re.compile(r"etat|stato|condizion|estado|condicion|condition|blister|scelle|garantie|stable|memtest"
                     r"|jamais (?:utilise|servi|ouvert)|mai usat|nunca usad|never used"
                     r"|^(?:boutons?|camera|face id|micro|vibreur|wifi|son|reseau) ")
# « Detalle de la pantalla », « à revoir » : défaut annoncé à demi-mot, que la lecture ne compte pas.
_RESERVE = re.compile(r"\bdetalles? (?:de|en|sobre) (?:el |la )?(?:pantalla|camara|bateria|trasera)|\ba (?:revoir|reviser|verifier)\b"
                      r"|\b(?:non|pas|sans) (?:ete )?test|\bnon testat|\bnicht getestet|\bsin probar|\bnot tested|\buntested", re.I)
_BON = (r"(?:tres |super |vraiment )?bon(?:ne)?s?|excellente?|superbe|impeccable|(?:muy |molto |muito )?(?:buen|buon|bom)[oa]?|ottim[oaie]|eccellent[ei]|excelente"
        r"|(?:sehr |recht )?gut\w*|top|tadellos\w*|hervorragend\w*|(?:zeer |heel )?goede?|prima|nette|(?:very |really )?good|great|excellent|mint|pristine")
_BON_ETAT = re.compile(rf"\b(?:{_BON})[ -]+(?:etats?|stato|condizion[ei]|estado|condicion(?:es)?|zustand|staat|condition|shape)\b"
                       rf"|\b(?:etat|zustand|staat|condition|stato|estado|condizioni) ?(?:general\w* )?[:\-] ?(?:{_BON})\b|\btbe\b"
                       r"|\bcomme neuf|\bcome nuov[oa]|\bcomo (?:nuev[oa]|nov[oa])|\bwie neu|\bzo goed als nieuw|\blike new")
# « Pas en bon état », « bon état sauf l'arrière », « bon état mais… » : ce n'est plus un simple oubli du vendeur.
_BON_ETAT_NIE = re.compile(r"\b(?:pas|non|not|nicht|niet|no|nao|kein\w*|geen)(?: \w+){0,3}$")
_SAUF = re.compile(r"\b(?:sauf|hormis|excepte|a part?|ausser|bis auf|tranne|eccetto|salvo|excepto|menos|except|apart from|behalve)\b")
_MAIS = re.compile(r"[^.!?\n]*\b(?:mais|ma|pero|aber|maar|but|mas|however|jedoch)\b")
# « iPhone 13 hoesje », « Phone case iPhone 13 » : accessoire, sauf s'il est offert avec le téléphone.
_ACCESSOIRE = re.compile(r"(?<!avec )(?<!with )(?<!mit )(?<!met )(?<!con )(?<!com )(?<!et )(?<!und )(?<!and )(?<!en )(?<!\+ )"
                         r"\b(?:coques?|etuis?|housses?|pochettes?|case|cover|bumper|hulle\w*|schutzhulle\w*|handyhulle\w*|hoes\w*|funda|custodia|capa|capinha|"
                         r"boite|boitier|box|scatola|caja|caixa|schachtel\w*|verpackung|doos|sac|borsa|bolso|tasche|ecran|screen|display|vitre|chargeur|charger)\b")
PART_MIN_REVENTE = 1 / 3  # en dessous, un téléphone « en bon état » est un accessoire ou un piège
_BATTERIE = re.compile(r"\b(?:batt?er\w*|akku\w*|accu\w*)")


def est_fonctionne(rent):
    return isinstance(rent, dict) and rent.get("alerte") == ALERTE


def est_etat_a_demander(rent):
    return isinstance(rent, dict) and rent.get("alerte") == ALERTE_ETAT


def libelle(rent):
    """Nom de l'alerte à achat manuel, ou "" pour toute autre annonce."""
    return LIBELLES.get(rent.get("alerte"), "") if isinstance(rent, dict) else ""


def a_signaler(rent):
    """Vrai pour une bonne affaire à réparer confirmée, ou une alerte à achat manuel sous le prix."""
    return isinstance(rent, dict) and (rent.get("statut") == "confirmee" or bool(libelle(rent)))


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


def _etat_a_demander(titre, texte, modele, fiche):
    """Un seul manque : le vendeur écrit « bon état » et oublie de dire que le téléphone marche."""
    from filtre_iphone import detecter_modele

    lecture = fiche.get("lecture") or {}
    if fiche.get("red_flags") or lecture.get("graves"):
        return False
    if (set(fiche.get("defauts") or []) | set(lecture.get("defauts") or [])) - {"batterie_faible"}:
        return False
    if {d.get("raison") for d in lecture.get("doutes") or []} - {"rien ne dit que ça marche"}:
        return False
    # Boîte, coque ou lot : le titre doit nommer ce téléphone, et lui seul.
    if not re.search(r"\bi ?phone", titre) or _ACCESSOIRE.search(titre) or str(detecter_modele(titre)).lower() != modele.lower():
        return False
    if _SAUF.search(texte):
        return False
    trouves = list(_BON_ETAT.finditer(texte))
    return bool(trouves) and not any(
        _BON_ETAT_NIE.search(texte[max(0, m.start() - 30):m.start()].rstrip()) or _MAIS.match(texte, m.end()) for m in trouves)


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
    texte = normaliser(f"{titre}\n{description}")
    if _RESERVE.search(texte):
        return False
    alerte = ALERTE
    if not _marche(fiche):
        if not (annonce.get(REGLAGE_ETAT) and _etat_a_demander(normaliser(titre), texte, modele, fiche)):
            return False
        alerte = ALERTE_ETAT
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
    if alerte == ALERTE_ETAT and pct is None and _BATTERIE.search(texte):
        faible = True  # le vendeur parle de la batterie sans donner sa santé : son remplacement est compté
    batterie = float(couts.prix_piece(couts.modele_ou_defaut(modele), "batterie_faible")) if faible else 0.0
    taux, fixe = couts.FRAIS_VINTED_PCT / 100, couts.FRAIS_PORT + couts.FRAIS_VINTED_FIXE
    frais = round(max(float(cal["frais_achat_euros"]), prix * taux + fixe), 2)
    marge = calibrage.marge_cible(modele, cal)
    reste = revente - batterie - marge
    prix_max = math.floor(min(reste - float(cal["frais_achat_euros"]), (reste - fixe) / (1 + taux),
                              PLAFOND_LIVRE - couts.FRAIS_PORT))
    if prix > prix_max or (alerte == ALERTE_ETAT and prix < PART_MIN_REVENTE * revente):
        return False

    profit = round(revente - prix - batterie - frais, 2)
    investi = round(prix + batterie + frais, 2)
    c["pannes"] = ["batterie"] if faible else []
    risques = []
    if alerte == ALERTE_ETAT:
        risques.append("le vendeur ne dit pas que le téléphone fonctionne : demande-lui avant d'acheter")
    if pct is None and not faible:
        risques.append("santé de la batterie non écrite : demande-la au vendeur")
    if not res["stockage_go"]:
        risques.append("capacité non écrite : revente du plus petit modèle")
    res.update(
        alerte=alerte, motifs=[LIBELLES[alerte] + " : achat manuel uniquement"], revente=revente, reparations=batterie,
        detail_pieces=[{"piece": "batterie", "cout": batterie}] if faible else [], frais=frais, charges=0.0, reserve=0.0,
        profit=profit, roi=round(100 * profit / investi, 1), prix_max=prix_max, investissement=investi, risques=risques,
        suspect=prix < float(cfg.get("fraction_prix_suspect", 0.60)) * revente)
    return True
