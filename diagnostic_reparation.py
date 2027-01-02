"""Détecteur de pannes iPhone et scoring « Pépite réparation » (centimes entiers).

Réutilise la grille unique de pièces (couts_reparation.py) et les cotes de
revente (filtre_iphone.py). Toutes les valeurs monétaires exposées sont en
centimes entiers (*_cts).
"""
from __future__ import annotations

import re
import unicodedata

from couts_reparation import (
    COUTS_PIECES,
    FRAIS_PORT,
    FRAIS_VINTED_FIXE,
    FRAIS_VINTED_PCT,
    normaliser_modele,
)
from filtre_iphone import (
    REVENTE_CONSEILLEE,
    description_vague,
    detecter_batterie,
    detecter_modele,
    detecter_stockage,
    prix_revente,
)

PLAFOND_TOTAL_DEFAUT_CTS = 23000  # 230,00 € tout compris
MARGE_MIN_PEPITE_DEFAUT_CTS = 5500  # 55,00 € net minimum

# Ordre canonique des pannes détectées.
PANNES_CANONIQUES = (
    "ecran",
    "vitre_arriere",
    "batterie",
    "chassis",
    "face_id",
    "camera",
    "connecteur_charge",
)

LIBELLES_PANNES = {
    "ecran": "Écran",
    "vitre_arriere": "Vitre arrière",
    "batterie": "Batterie",
    "chassis": "Châssis",
    "face_id": "Face ID (malus revente)",
    "camera": "Caméra",
    "connecteur_charge": "Connecteur de charge",
}

LIBELLES_EXCLUSIONS = {
    "icloud": "iCloud / compte Apple verrouillé",
    "operateur_imei": "Bloqué opérateur / IMEI / blacklisté",
    "carte_mere_hs": "Pour pièces / carte mère HS / oxydé",
    "ne_sallume_plus": "Ne s'allume plus (hors cause batterie explicite)",
    "mdm_vole": "MDM / volé / contrefaçon",
}

# Forfait pièces châssis en centimes (absent de COUTS_PIECES).
_COUT_CHASSIS_CTS = {
    "11": 3500,
    "12": 3800,
    "13": 4000,
    "14": 4500,
    "15": 5000,
}

# Malus fort sur la valeur de revente quand Face ID est HS (22 % ou 65 € min).
FACE_ID_MALUS_MIN_CTS = 6500
FACE_ID_MALUS_PCT = 0.22

_NEGATION_AVANT = re.compile(
    r"(?:sans|aucun(?:e)?|pas\s+de|jamais|zero|ni)\s+(?:\w+\s+){0,2}$"
)
_ETAT_POSITIF_APRES = re.compile(
    r"^\s*(?:est\s+|sont\s+|en\s+|tres\s+|parfaitement\s+)?"
    r"(?:ok|nickel|niquel|impeccable|parfait(?:e)?|intact(?:e)?|neuf|neuve|fonctionnel(?:le)?|"
    r"marche(?:\s+tres\s+bien|\s+bien)?|fonctionne(?:\s+tres\s+bien|\s+bien)?|"
    r"bon\s+etat|tres\s+bon\s+etat|sans\s+(?:defaut|fissure|rayure|probleme))"
)
_ETAT_POSITIF_AVANT = re.compile(
    r"(?:bon\s+etat|tres\s+bon\s+etat|parfait\s+etat|nickel|impeccable|intact(?:e)?)\s+(?:de\s+|du\s+|pour\s+|sur\s+)?$"
)

_EXCLUSIONS_MOTIFS = (
    (
        "icloud",
        re.compile(
            r"\b(?:"
            r"icloud(?:\s+(?:bloque|verrouille|actif|lock|oublie|lie|demande))?|"
            r"bloque\s+icloud|verrouille\s+icloud|compte\s+icloud|"
            r"activation\s+lock|fmi\s+on|find\s+my\s+(?:iphone|on)|"
            r"code\s+(?:oublie|perdu|inconnu|verrouillage)|"
            r"bloque\s+apple|compte\s+apple\s+(?:bloque|verrouille|lie)"
            r")\b"
        ),
    ),
    (
        "operateur_imei",
        re.compile(
            r"\b(?:"
            r"bloque\s+(?:operateur|sfr|orange|bouygues|free|reseau|sim|imei)|"
            r"sim\s*lock(?:e)?|desimlock(?:age)?\s+(?:impossible|a\s+faire)|"
            r"imei\s+(?:bloque|blacklist|liste\s+noire|invalide|hs)|"
            r"blacklist(?:e|ee)?|liste\s+noire"
            r")\b"
        ),
    ),
    (
        "carte_mere_hs",
        re.compile(
            r"\b(?:"
            r"carte\s+mere\s+(?:hs|morte|cassee|grille|grillee|defaillante|a\s+changer|en\s+panne|oxydee)|"
            r"pour\s+pieces\s+(?:carte\s+mere|cm)\s+hs|"
            r"cm\s+hs|oxyd(?:e|ee|ation)|tombe\s+dans\s+l\s*eau|degat\s+des\s+eaux|"
            r"court\s*-?\s*circuit|bootloop\s+carte\s+mere"
            r")\b"
        ),
    ),
    (
        "mdm_vole",
        re.compile(
            r"\b(?:"
            r"mdm|profil\s+(?:entreprise|gestion|mdm)|gestion\s+a\s+distance|"
            r"vole(?:e)?|trouve\s+(?:dans\s+la\s+rue|par\s+terre)|"
            r"contrefacon|replique|clone|faux\s+iphone"
            r")\b"
        ),
    ),
)

_ICLOUD_SAFE = re.compile(
    r"\b(?:sans\s+icloud|pas\s+de\s+icloud|icloud\s+(?:libre|off|desactive|debloque|retire|propre|ok|vierge)|"
    r"debloque\s+(?:icloud|tout\s+operateur|tous\s+operateurs)|fmi\s+off)\b"
)

_NE_SALLUME_PLUS = re.compile(
    r"\b(?:"
    r"(?:ne\s+)?s\s*allume\s+plus|ne\s+s\s*allume\s+pas|"
    r"(?:ne\s+)?demarre\s+plus|ne\s+demarre\s+pas|"
    r"plus\s+d\s*allumage|ne\s+repond\s+plus"
    r")\b"
)

_CAUSE_BATTERIE_EXPLICITE = re.compile(
    r"\b(?:"
    r"(?:car|parce\s+que|a\s+cause\s+de|cause|juste|seulement|uniquement)\s+(?:la\s+|sa\s+)?batterie|"
    r"batterie\s+(?:hs|morte|a\s+changer|a\s+remplacer|vide|gonflee|dechargee|defectueuse|ko|fatiguee)|"
    r"(?:changer|remplacer|prevoir)\s+(?:juste\s+|seulement\s+)?(?:la\s+|une\s+)?batterie"
    r")\b"
)

_PANNES_MOTIFS = (
    (
        "ecran",
        re.compile(
            r"\b(?:"
            r"ecran\s+(?:casse|fissure|fele|brise|hs|mort|noir|blanc|vert|rose|raye\s+profond|a\s+changer|a\s+remplacer|abime|decolle|non\s+fonctionnel)|"
            r"vitre\s+(?:avant\s+)?(?:cassee|fissuree|felee|brisee)|"
            r"tactile\s+(?:hs|ne\s+repond\s+plus|ne\s+marche\s+plus|bloque|bug|defectueux|mort)|"
            r"ligne(?:s)?\s+(?:verte|blanche|rose|noire)(?:s)?|"
            r"tache(?:s)?\s+(?:noire|verte|encre)(?:s)?\s+(?:sur\s+l\s*ecran|ecran)?|"
            r"oled\s+(?:hs|casse|mort|fissure)|lcd\s+(?:hs|casse|mort)|"
            r"affichage\s+(?:hs|casse|noir|defectueux|bug)|"
            r"pixels?\s+morts?"
            r")\b"
        ),
    ),
    (
        "vitre_arriere",
        re.compile(
            r"\b(?:"
            r"(?:vitre|face|coque)\s+arriere\s+(?:cassee|fissuree|felee|brisee|abimee|a\s+changer|hs)|"
            r"dos\s+(?:casse|fissure|fele|brise|abime|a\s+changer|hs)|"
            r"arriere\s+(?:casse|fissure|fele|brise)|"
            r"back\s*glass\s+(?:broken|cracked|hs|cassee)"
            r")\b"
        ),
    ),
    (
        "batterie",
        re.compile(
            r"\b(?:"
            r"batterie\s+(?:hs|morte|faible|fatiguee|usee|gonflee|service|a\s+changer|a\s+remplacer|defectueuse|ko|reparation|entretien)|"
            r"batterie\s+ne\s+tient\s+(?:plus|pas)|"
            r"tient\s+plus\s+la\s+charge|autonomie\s+(?:faible|hs|reduite)|"
            r"etat\s+(?:de\s+la\s+)?batterie\s+(?:reparation|service|faible)"
            r")\b"
        ),
    ),
    (
        "chassis",
        re.compile(
            r"\b(?:"
            r"chassis\s+(?:plie|tordu|abime|casse|fissure|deforme|enfonce|a\s+changer)|"
            r"cadre\s+(?:plie|tordu|fissure|casse|deforme|abime)|"
            r"coque\s+(?:pliee|tordue|deformee|enfoncee)|"
            r"telephone\s+(?:plie|tordu)"
            r")\b"
        ),
    ),
    (
        "face_id",
        re.compile(
            r"\b(?:"
            r"face\s*id\s+(?:hs|ko|desactive|indisponible|ne\s+fonctionne\s+plus|ne\s+marche\s+plus|en\s+panne|casse|mort|off|non\s+fonctionnel)|"
            r"(?:sans|pas\s+de)\s+face\s*id|"
            r"reconnaissance\s+faciale\s+(?:hs|indisponible|ne\s+fonctionne\s+plus)"
            r")\b"
        ),
    ),
    (
        "camera",
        re.compile(
            r"\b(?:"
            r"(?:camera|appareil\s+photo|objectif|lentille)(?:\s+(?:avant|arriere|principal(?:e)?|grand\s+angle))?\s+"
            r"(?:hs|casse|cassee|fissure|fissuree|flou|floue|tremble|noir|noire|ne\s+fonctionne\s+plus|ne\s+marche\s+plus|a\s+changer|mort|morte)|"
            r"photo(?:s)?\s+(?:floue(?:s)?|noire(?:s)?)"
            r")\b"
        ),
    ),
    (
        "connecteur_charge",
        re.compile(
            r"\b(?:"
            r"(?:connecteur|port)\s+(?:de\s+)?(?:charge|lightning|usb\s*-?\s*c)\s+"
            r"(?:hs|casse|abime|defectueux|a\s+changer|ne\s+fonctionne\s+plus|faux\s+contact)|"
            r"ne\s+charge\s+(?:plus|pas)|charge\s+(?:plus|difficilement|uniquement\s+par\s+induction|que\s+en\s+magsafe|que\s+sans\s+fil)|"
            r"faux\s+contact\s+(?:de\s+|a\s+la\s+)?charge"
            r")\b"
        ),
    ),
)


def _normaliser(texte: str) -> str:
    brut = unicodedata.normalize("NFKD", str(texte or ""))
    sans_accents = "".join(c for c in brut if not unicodedata.combining(c))
    sans_accents = sans_accents.lower().replace("'", " ").replace("’", " ")
    return re.sub(r"\s+", " ", sans_accents).strip()


def _est_nie_ou_positif(texte: str, debut: int, fin: int) -> bool:
    avant = texte[max(0, debut - 40) : debut]
    apres = texte[fin : min(len(texte), fin + 40)]
    if _NEGATION_AVANT.search(avant) or _ETAT_POSITIF_AVANT.search(avant):
        return True
    if _ETAT_POSITIF_APRES.search(apres):
        return True
    return False


def detecter_exclusions(titre: str, description: str = "") -> list[str]:
    """Détecte les exclusions bloquantes sur une annonce iPhone."""
    norm = _normaliser(f"{titre or ''} {description or ''}")
    if not norm:
        return []
    raisons: list[str] = []

    for code, motif in _EXCLUSIONS_MOTIFS:
        if code == "icloud":
            nettoye = _ICLOUD_SAFE.sub(" ", norm)
            trouves = [m.group(0) for m in motif.finditer(nettoye)]
            if trouves and all("icloud" in x for x in trouves):
                from analyse_claude import icloud_sain

                # « iCloud déconnecté », « compte iCloud retiré » : vendeur honnête, même règle que les alertes.
                if icloud_sain(f"{titre or ''}. {description or ''}"):
                    continue
            if trouves:
                raisons.append(code)
            continue
        m = motif.search(norm)
        if m and not _est_nie_ou_positif(norm, m.start(), m.end()):
            raisons.append(code)

    if _NE_SALLUME_PLUS.search(norm):
        if not _CAUSE_BATTERIE_EXPLICITE.search(norm):
            raisons.append("ne_sallume_plus")

    return raisons


def detecter_pannes(titre: str, description: str = "", batterie_pct: int | None = None) -> list[str]:
    """Détecte les pannes réparables normalisées (sans doublons, ordre canonique)."""
    brut = f"{titre or ''} {description or ''}"
    norm = _normaliser(brut)
    if batterie_pct is None:
        batterie_pct = detecter_batterie(brut)

    trouvees: set[str] = set()
    for code, motif in _PANNES_MOTIFS:
        for m in motif.finditer(norm):
            if code == "face_id" and norm[m.start() : m.end()].startswith(("sans ", "pas de ")):
                trouvees.add(code)
                break
            if not _est_nie_ou_positif(norm, m.start(), m.end()):
                trouvees.add(code)
                break

    if batterie_pct is not None and batterie_pct < 80:
        trouvees.add("batterie")

    return [p for p in PANNES_CANONIQUES if p in trouvees]


def estimer_frais_cts(prix_annonce_cts: int, plateforme: str = "vinted") -> int:
    """Estime les frais protection + port en centimes entiers."""
    prix_cts = max(0, int(prix_annonce_cts or 0))
    plat = str(plateforme or "vinted").strip().lower()
    if plat == "leboncoin":
        protection_cts = int(round(prix_cts * 0.04))
        port_cts = int(round(FRAIS_PORT * 100))
        return protection_cts + port_cts
    protection_cts = int(round(prix_cts * (FRAIS_VINTED_PCT / 100.0))) + int(round(FRAIS_VINTED_FIXE * 100))
    port_cts = int(round(FRAIS_PORT * 100))
    return protection_cts + port_cts


def _cout_chassis_cts(modele: str) -> int:
    m = re.search(r"\b(1[1-5])\b", modele)
    gen = m.group(1) if m else "13"
    return _COUT_CHASSIS_CTS.get(gen, 4000)


SOURCE_FOURNISSEUR = "Tarif fournisseur réel"
SOURCE_FOURNISSEUR_ANCIEN = SOURCE_FOURNISSEUR + " — à rafraîchir"
SOURCE_GRILLE = "Grille fixe"


def resumer_sources(lignes) -> dict:
    """D'où vient le coût des pièces. ``lignes`` : (libellé, centimes, tarif réel ou None).

    ``source_pieces`` vaut ``fournisseur``, ``grille``, ``mixte``, ou '' sans pièce à changer.
    Un tarif de plus de 60 jours est signalé, il reste compté tel quel.
    Le port reste à part : au plus un envoi par fournisseur, jamais compté dans le coût.
    """
    detail, ports, anciens = [], {}, set()
    for libelle, cout_cts, tarif in lignes:
        nom = tarif["fournisseur"] if tarif else ""
        ancien = bool(tarif and tarif.get("ancien"))
        if tarif:
            ports[nom] = max(ports.get(nom, 0), int(tarif["port_seul_cts"]))
        if ancien:
            anciens.add(nom)
        detail.append(
            dict(libelle=libelle, cout_cts=int(cout_cts), source="fournisseur" if tarif else "grille",
                 fournisseur=nom, ancien=ancien)
        )
    sources = {d["source"] for d in detail}
    morceaux = []
    for source, noms in (
        (SOURCE_FOURNISSEUR, [nom for nom in ports if nom not in anciens]),
        (SOURCE_FOURNISSEUR_ANCIEN, [nom for nom in ports if nom in anciens]),
    ):
        if noms:
            morceaux.append(f"{source} ({', '.join(noms)})")
    if "grille" in sources:
        morceaux.append(SOURCE_GRILLE)
    return dict(
        source_pieces="mixte" if len(sources) > 1 else "".join(sources),
        source_pieces_libelle=" + ".join(morceaux),
        detail_cout_pieces=detail,
        port_pieces_max_cts=sum(ports.values()),
    )


def sources_pieces(modele: str | None, detail_cts: dict[str, int], couts_reels=None) -> dict:
    """``resumer_sources`` pour le détail rendu par ``estimer_cout_pieces_cts`` ; Face ID n'est pas une pièce."""
    couts_reels = couts_reels or {}
    return resumer_sources(
        (LIBELLES_PANNES[panne], cts, couts_reels.get((modele, panne)))
        for panne, cts in detail_cts.items()
        if panne != "face_id"
    )


def estimer_cout_pieces_cts(
    modele: str | None, pannes: list[str] | tuple[str, ...], couts_reels=None
) -> tuple[int, dict[str, int]]:
    """Calcule le coût estimé des pièces en centimes entiers.

    ``couts_reels`` (``fournisseurs_pieces.couts_reels``) remplace la grille COUTS_PIECES, pièce
    par pièce, quand un tarif fournisseur existe. Sans lui, la grille seule : aucune base lue.
    """
    if not modele:
        return 0, {}
    try:
        nom = normaliser_modele(modele)
    except ValueError:
        return 0, {}
    table = COUTS_PIECES[nom]
    detail: dict[str, int] = {}
    for panne in pannes or []:
        if panne in detail:
            continue
        reel = (couts_reels or {}).get((nom, panne))
        if reel:
            detail[panne] = int(reel["cout_cts"])
        elif panne in ("ecran", "vitre_arriere", "batterie", "camera", "connecteur_charge"):
            detail[panne] = int(round(float(table[panne]) * 100))
        elif panne == "chassis":
            detail[panne] = _cout_chassis_cts(nom)
        elif panne == "face_id":
            detail[panne] = 0
    return sum(detail.values()), detail


# Copie indépendante : une modification de filtre_iphone.REVENTE_CONSEILLEE
# (cote marché, affichage seulement) ne change pas le diagnostic réparation.
_REVENTE_REFERENCE_REPARATION = dict(REVENTE_CONSEILLEE)


def _prix_revente_reference_reparation(modele, stockage=0):
    """Même calcul que prix_revente_conseille, sur la copie de référence."""
    from filtre_iphone import BONUS_STOCKAGE, REVENTE

    base = float(_REVENTE_REFERENCE_REPARATION.get(modele) or 0)
    plancher = int((REVENTE.get(modele) or {}).get("stockage") or 64)
    bonus = 0.0
    if stockage and stockage > plancher:
        bonus = BONUS_STOCKAGE.get(int(stockage), 0.0)
        if stockage == 128 and plancher == 64:
            bonus = 15.0
    return round(base + bonus, 2)

def estimer_malus_revente_cts(prix_revente_brut_cts: int, pannes: list[str] | tuple[str, ...]) -> int:
    """Calcule le malus sur le prix de revente en centimes (fort malus si Face ID HS)."""
    if not prix_revente_brut_cts or not pannes:
        return 0
    malus = 0
    if "face_id" in pannes:
        malus += max(FACE_ID_MALUS_MIN_CTS, int(round(prix_revente_brut_cts * FACE_ID_MALUS_PCT)))
    return min(prix_revente_brut_cts, malus)


def calculer_score_confiance(
    *,
    exclu: bool,
    modele: str | None,
    stockage_go: int | None,
    batterie_pct: int | None,
    pannes: list[str],
    vague: bool,
    marge_nette_estimee_cts: int,
) -> int:
    """Score de confiance 0–100 pour une opportunité iPhone réparable."""
    if exclu or not modele:
        return 0
    score = 72
    if modele:
        score += 8
    if stockage_go:
        score += 6
    if batterie_pct is not None:
        score += 6
    if vague:
        score -= 22
    score -= 6 * len(pannes)
    if "face_id" in pannes:
        score -= 18
    if "chassis" in pannes:
        score -= 6
    if marge_nette_estimee_cts >= 8000:
        score += 6
    elif marge_nette_estimee_cts < 3000:
        score -= 10
    return max(0, min(100, int(score)))


def diagnostiquer_annonce_iphone(
    titre: str,
    description: str = "",
    prix_annonce_cts: int = 0,
    *,
    frais_estimes_cts: int | None = None,
    plateforme: str = "vinted",
    plafond_total_cts: int = PLAFOND_TOTAL_DEFAUT_CTS,
    marge_min_cts: int = MARGE_MIN_PEPITE_DEFAUT_CTS,
    score_min: int = 0,
    couts_reels=None,
) -> dict:
    """Analyse une annonce iPhone et renvoie le diagnostic complet en centimes entiers.

    Avec ``couts_reels`` (même vide), le diagnostic dit aussi d'où vient le coût des pièces.
    """
    prix_cts = max(0, int(prix_annonce_cts or 0))
    brut = f"{titre or ''} {description or ''}"
    modele = detecter_modele(brut)
    stockage_go = detecter_stockage(brut) or 0
    batterie_pct = detecter_batterie(brut)
    raisons_exclusion = detecter_exclusions(titre, description)
    exclu = bool(raisons_exclusion)
    pannes = [] if exclu else detecter_pannes(titre, description, batterie_pct=batterie_pct)
    vague = description_vague(titre, description)

    frais_cts = (
        max(0, int(frais_estimes_cts))
        if frais_estimes_cts is not None
        else estimer_frais_cts(prix_cts, plateforme=plateforme)
    )
    cout_pieces_cts, detail_pieces_cts = estimer_cout_pieces_cts(modele, pannes, couts_reels)
    cout_total_cts = prix_cts + frais_cts + cout_pieces_cts

    # Cote de référence du diagnostic réparation : copie de la grille marché.
    # La cote marché reste un affichage : la modifier ne doit rien changer à
    # l'analyse d'une annonce (tests/test_deux_cotes.py).
    revente_brut_cts = int(round(_prix_revente_reference_reparation(modele, stockage_go) * 100)) if modele else 0
    revente_prudent_cts = int(round(prix_revente(modele, stockage_go) * 100)) if modele else 0
    malus_revente_cts = estimer_malus_revente_cts(revente_brut_cts, pannes)
    prix_revente_cts = max(0, revente_brut_cts - malus_revente_cts) if not exclu else 0
    marge_nette_cts = (prix_revente_cts - cout_total_cts) if (modele and not exclu) else 0
    roi_pct = round((marge_nette_cts / cout_total_cts) * 100.0, 2) if (cout_total_cts > 0 and modele and not exclu) else 0.0

    score = calculer_score_confiance(
        exclu=exclu,
        modele=modele,
        stockage_go=stockage_go or None,
        batterie_pct=batterie_pct,
        pannes=pannes,
        vague=vague,
        marge_nette_estimee_cts=marge_nette_cts,
    )

    est_pepite = (
        not exclu
        and modele is not None
        and cout_total_cts <= int(plafond_total_cts)
        and marge_nette_cts >= int(marge_min_cts)
        and score >= int(score_min)
    )

    resultat = {
        "modele": modele,
        "stockage_go": stockage_go,
        "batterie_pct": batterie_pct,
        "pannes": pannes,
        "pannes_libelles": [LIBELLES_PANNES[p] for p in pannes],
        "exclu": exclu,
        "raisons_exclusion": raisons_exclusion,
        "raisons_exclusion_libelles": [LIBELLES_EXCLUSIONS.get(r, r) for r in raisons_exclusion],
        "vague": vague,
        "prix_annonce_cts": prix_cts,
        "frais_estimes_cts": frais_cts,
        "cout_pieces_estime_cts": cout_pieces_cts,
        "detail_pieces_cts": detail_pieces_cts,
        "cout_total_estime_cts": cout_total_cts,
        "prix_revente_brut_cts": revente_brut_cts,
        "prix_revente_prudent_cts": revente_prudent_cts,
        "malus_revente_cts": malus_revente_cts,
        "prix_revente_estime_cts": prix_revente_cts,
        "marge_nette_estimee_cts": marge_nette_cts,
        "roi_pct": roi_pct,
        "score_confiance": score,
        "plafond_total_cts": int(plafond_total_cts),
        "marge_min_cts": int(marge_min_cts),
        "est_pepite_reparation": est_pepite,
        **({} if couts_reels is None else sources_pieces(modele, detail_pieces_cts, couts_reels)),
    }
    # Ajout : temps estimé, difficulté, rentabilité horaire et guide (ouverture mutualisée).
    from guides_reparation import enrichir as _enrichir_guide

    _enrichir_guide(resultat, pannes, marge_nette_cts)
    return resultat


def attacher_diagnostic_reparation(
    annonce: dict,
    *,
    plafond_total_cts: int = PLAFOND_TOTAL_DEFAUT_CTS,
    marge_min_cts: int = MARGE_MIN_PEPITE_DEFAUT_CTS,
) -> dict:
    """Enrichit un dictionnaire d'annonce iPhone avec son diagnostic réparation."""
    if not isinstance(annonce, dict):
        return annonce
    plateforme = "leboncoin" if "leboncoin" in str(annonce.get("url") or "").lower() else "vinted"
    prix_cts = int(annonce.get("prix_annonce_cts") or annonce.get("prix") or 0)
    diag = diagnostiquer_annonce_iphone(
        str(annonce.get("titre") or ""),
        str(annonce.get("description") or ""),
        prix_cts,
        plateforme=plateforme,
        plafond_total_cts=plafond_total_cts,
        marge_min_cts=marge_min_cts,
    )
    annonce["diagnostic_reparation"] = diag
    annonce["pannes_detectees"] = diag["pannes"]
    annonce["cout_pieces_estime_cts"] = diag["cout_pieces_estime_cts"]
    annonce["cout_total_estime_cts"] = diag["cout_total_estime_cts"]
    annonce["prix_revente_estime_cts"] = diag["prix_revente_estime_cts"]
    annonce["marge_nette_estimee_cts"] = diag["marge_nette_estimee_cts"]
    annonce["est_pepite_reparation"] = diag["est_pepite_reparation"]
    annonce["exclu_reparation"] = diag["exclu"]
    annonce["temps_estime_min"] = diag.get("temps_estime_min", 0)
    annonce["difficulte"] = diag.get("difficulte", "facile")
    annonce["rentabilite_horaire_cts"] = diag.get("rentabilite_horaire_cts", 0)
    annonce["guide"] = diag.get("guide") or {"outils": [], "vigilances": [], "resume_court": ""}
    return annonce
