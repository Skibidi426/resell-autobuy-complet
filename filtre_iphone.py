"""Filtre anti-pièges iPhone 11–15 : modèle, stockage, batterie, red flags, défauts.

Aucune lecture Vinted, aucun secret. Les négations (« pas bloqué iCloud »,
« Face ID OK », « batterie neuve ») ne doivent jamais déclencher de faux positif.
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

MODELES = (
    "iPhone 11",
    "iPhone 11 Pro",
    "iPhone 11 Pro Max",
    "iPhone 12",
    "iPhone 12 mini",
    "iPhone 12 Pro",
    "iPhone 12 Pro Max",
    "iPhone 13",
    "iPhone 13 mini",
    "iPhone 13 Pro",
    "iPhone 13 Pro Max",
    "iPhone 14",
    "iPhone 14 Plus",
    "iPhone 14 Pro",
    "iPhone 14 Pro Max",
    "iPhone 15",
    "iPhone 15 Plus",
    "iPhone 15 Pro",
    "iPhone 15 Pro Max",
)

# Revente de départ (€) pour un exemplaire propre, stockage de base.
REVENTE = {
    "iPhone 11": dict(base=105.0, stockage=64),
    "iPhone 11 Pro": dict(base=145.0, stockage=64),
    "iPhone 11 Pro Max": dict(base=175.0, stockage=64),
    "iPhone 12": dict(base=135.0, stockage=64),
    "iPhone 12 mini": dict(base=110.0, stockage=64),
    "iPhone 12 Pro": dict(base=175.0, stockage=128),
    "iPhone 12 Pro Max": dict(base=210.0, stockage=128),
    "iPhone 13": dict(base=190.0, stockage=128),
    "iPhone 13 mini": dict(base=180.0, stockage=128),
    "iPhone 13 Pro": dict(base=280.0, stockage=128),
    "iPhone 13 Pro Max": dict(base=330.0, stockage=128),
    "iPhone 14": dict(base=235.0, stockage=128),
    "iPhone 14 Plus": dict(base=255.0, stockage=128),
    "iPhone 14 Pro": dict(base=380.0, stockage=128),
    "iPhone 14 Pro Max": dict(base=430.0, stockage=128),
    "iPhone 15": dict(base=320.0, stockage=128),
    "iPhone 15 Plus": dict(base=350.0, stockage=128),
    "iPhone 15 Pro": dict(base=480.0, stockage=128),
    "iPhone 15 Pro Max": dict(base=540.0, stockage=128),
}

BONUS_STOCKAGE = {128: 15.0, 256: 35.0, 512: 60.0, 1024: 90.0}

# Grille de revente marché pour le prix max conseillé du formulaire guidé.
# Distincte de REVENTE (analyse prudente des annonces). iPhone 13 propre ≈ 310 €.
REVENTE_CONSEILLEE = {
    "iPhone 11": 180.0,
    "iPhone 11 Pro": 230.0,
    "iPhone 11 Pro Max": 260.0,
    "iPhone 12": 220.0,
    "iPhone 12 mini": 190.0,
    "iPhone 12 Pro": 270.0,
    "iPhone 12 Pro Max": 300.0,
    "iPhone 13": 310.0,
    "iPhone 13 mini": 270.0,
    "iPhone 13 Pro": 420.0,
    "iPhone 13 Pro Max": 470.0,
    "iPhone 14": 380.0,
    "iPhone 14 Plus": 400.0,
    "iPhone 14 Pro": 520.0,
    "iPhone 14 Pro Max": 580.0,
    "iPhone 15": 500.0,
    "iPhone 15 Plus": 530.0,
    "iPhone 15 Pro": 680.0,
    "iPhone 15 Pro Max": 740.0,
}

# Groupes du sélecteur Discord « défauts autorisés ».
GROUPES_DEFAUTS_FORMULAIRE = {
    "zero": (),
    "batterie_faible": ("batterie_faible",),
    "ecran_casse": ("ecran_casse",),
    "dos_casse": ("dos_casse",),
    "camera_micro_connecteur": ("camera_hs", "micro_hp_hs", "connecteur_charge"),
    "cosmetique": ("cosmetique",),
}

LIBELLES_DEFAUTS_FORMULAIRE = {
    "zero": "0 défaut (Propre + garde-fou anti-vague)",
    "batterie_faible": "Batterie à changer (< 80% / service)",
    "ecran_casse": "Écran cassé / fissuré",
    "dos_casse": "Vitre arrière cassée",
    "camera_micro_connecteur": "Caméra / micro / connecteur",
    "cosmetique": "Cosmétique / rayures",
}

RAPPEL_RED_FLAGS = (
    "Les red flags durs (iCloud, simlock, blacklist, carte mère HS, oxydé, clone, coque) "
    "restent TOUJOURS bloqués."
)

# Coûts de réparation (€) par famille de modèle. Valeurs prudentes.
_ECRAN = {
    "11": 45.0,
    "11p": 55.0,
    "12": 50.0,
    "12m": 45.0,
    "12p": 70.0,
    "13": 65.0,
    "13m": 55.0,
    "13p": 85.0,
    "14": 75.0,
    "14p": 80.0,
    "14r": 95.0,
    "15": 80.0,
    "15p": 85.0,
    "15r": 110.0,
}
_FAMILLE = {
    "iPhone 11": "11",
    "iPhone 11 Pro": "11p",
    "iPhone 11 Pro Max": "11p",
    "iPhone 12": "12",
    "iPhone 12 mini": "12m",
    "iPhone 12 Pro": "12p",
    "iPhone 12 Pro Max": "12p",
    "iPhone 13": "13",
    "iPhone 13 mini": "13m",
    "iPhone 13 Pro": "13p",
    "iPhone 13 Pro Max": "13p",
    "iPhone 14": "14",
    "iPhone 14 Plus": "14p",
    "iPhone 14 Pro": "14r",
    "iPhone 14 Pro Max": "14r",
    "iPhone 15": "15",
    "iPhone 15 Plus": "15p",
    "iPhone 15 Pro": "15r",
    "iPhone 15 Pro Max": "15r",
}

DEFAUTS = (
    "batterie_faible",
    "ecran_casse",
    "dos_casse",
    "face_id_hs",
    "camera_hs",
    "micro_hp_hs",
    "connecteur_charge",
    "ecran_non_officiel",
    "cosmetique",
    "pour_pieces",
)

COUT_FIXE = {
    "batterie_faible": 25.0,
    "dos_casse": 35.0,
    "face_id_hs": 80.0,
    "camera_hs": 45.0,
    "micro_hp_hs": 30.0,
    "connecteur_charge": 35.0,
    "ecran_non_officiel": 40.0,
    "cosmetique": 15.0,
    "pour_pieces": 50.0,
}

RED_FLAGS = (
    "accessoire",
    "icloud",
    "activation",
    "compte_apple",
    "simlock",
    "blacklist",
    "vole",
    "code_oublie",
    "mdm",
    "carte_mere",
    "bootloop",
    "ne_demarre_plus",
    "oxyde",
    "court_circuit",
    "clone",
    "description",
)

# Plus long d'abord pour Pro Max / Plus / mini.
_MODELE_RE = re.compile(
    r"\bi\s*phone\s*"
    r"(11|12|13|14|15)\s*"
    r"(pro\s*max|pro|plus|mini)?\b",
    re.I,
)
_STOCKAGE_RE = re.compile(
    r"\b(64|128|256|512)\s*(?:go|gb|g)\b|\b1\s*(?:to|tb)\b",
    re.I,
)
_BATTERIE_RE = re.compile(
    r"(?:(?:etat|sante|health)\s+(?:de\s+(?:la\s+)?)?)?"
    r"batterie\s*(?:a|:|de)?\s*(\d{2,3})\s*%"
    r"|(\d{2,3})\s*%\s*(?:de\s+)?batterie",
    re.I,
)

_NEG_AVANT = re.compile(
    r"(?:\b(?:pas|sans|non|aucun|aucune|jamais|ni|hors)\b(?:\s+\w+){0,4}\s*)$"
)
_POS_APRES = re.compile(
    r"^\s*(?:ok|debloque|deverrouille|fonctionnel|fonctionne|neuf|neuve|"
    r"intact|bon|bonne|parfait|changee?|remplacee?)\b"
)
_POSITIFS = re.compile(
    r"\b(?:"
    r"pas bloque(?:e)?(?:\s+icloud)?|sans icloud|icloud debloque|icloud ok|"
    r"pas fissure|sans rayure|face id ok|face id fonctionnel|"
    r"batterie neuve|batterie changee|batterie remplacee|aucun defaut|"
    r"pas de defaut|rien a signaler cote defaut"
    r")\b"
)

_ACCESSOIRE_FORT = re.compile(
    r"\b(?:"
    r"coque|etui|housse|verre trempe|film protection|protection ecran|"
    r"boite vide|boite seule|boite uniquement|cable seul|chargeur seul|"
    r"support telephone|ecran seul|batterie seule|chassis seul|"
    r"camera seule|nappe"
    r")\b"
)
_ACCESSOIRE_FAIBLE = re.compile(r"\b(?:cable|chargeur|support)\b")

_HARD = (
    ("icloud", re.compile(r"\b(?:icloud(?:\s+bloque)?|bloque(?:e)?\s+icloud|compte icloud)\b")),
    ("activation", re.compile(r"\b(?:verrouillage d.?activation|activation lock)\b")),
    ("compte_apple", re.compile(r"\b(?:compte apple bloque|apple id bloque|identifiant apple bloque)\b")),
    ("simlock", re.compile(r"\b(?:bloque(?:e)? operateur|simlock|sim lock|desimlock refuse)\b")),
    ("blacklist", re.compile(r"\b(?:blacklist(?:e|ee)?|liste noire|imei(?:\s+)?(?:bloque|blackliste))\b")),
    ("vole", re.compile(r"\b(?:vole|volee|trouve|trouvee|perdu|perdue)\b")),
    ("code_oublie", re.compile(r"\b(?:code(?:\s+)?oublie|mot de passe oublie|code pin oublie)\b")),
    ("mdm", re.compile(r"\b(?:mdm|supervise|supervision)\b")),
    ("carte_mere", re.compile(r"\b(?:carte mere(?:\s+)?(?:hs|morte)|motherboard)\b")),
    ("bootloop", re.compile(r"\b(?:bootloop|logo apple en boucle|redemarre en boucle)\b")),
    ("ne_demarre_plus", re.compile(r"\b(?:ne s.?allume plus|ne demarre plus|no power)\b")),
    ("oxyde", re.compile(r"\b(?:oxyde|oxidation|tombe[e]? dans l.?eau|degat des eaux|water damage)\b")),
    ("court_circuit", re.compile(r"\bcourt[- ]circuit\b")),
    ("clone", re.compile(r"\b(?:clone|copie|replique|faux|factice|dummy)\b")),
)

_DEFAUT_MOTIFS = (
    ("batterie_faible", re.compile(
        r"\b(?:batterie(?:\s+)?(?:faible|a changer|a remplacer|service|hs)|"
        r"autonomie faible|batterie\s*<\s*80)\b"
    )),
    ("ecran_casse", re.compile(
        r"\b(?:ecran(?:\s+)?(?:casse|fissure|hs)|vitre(?:\s+avant)? cassee|"
        r"tactile hs|ligne verte|tache noire|pixel mort|screen cracked)\b"
    )),
    ("dos_casse", re.compile(
        r"\b(?:vitre arriere(?:\s+)?(?:casse|cassee|fissure|fissuree)|"
        r"dos(?:\s+)?(?:casse|fissure)|back glass)\b"
    )),
    ("face_id_hs", re.compile(
        r"\bface id(?:\s+)?(?:hs|ne fonctionne plus|indisponible|casse)\b"
    )),
    ("camera_hs", re.compile(
        r"\b(?:camera(?:\s+)?hs|appareil photo flou|lentille cassee|objectif fissure)\b"
    )),
    ("micro_hp_hs", re.compile(
        r"\b(?:micro(?:\s+)?hs|haut[- ]parleur(?:\s+)?hs|ecouteur(?:\s+)?hs)\b"
    )),
    ("connecteur_charge", re.compile(
        r"\b(?:port de charge(?:\s+)?hs|ne charge plus|faux contact charge)\b"
    )),
    ("ecran_non_officiel", re.compile(
        r"\b(?:ecran change|piece inconnue|message ecran|true tone absent|ecran lcd)\b"
    )),
    ("cosmetique", re.compile(
        r"\b(?:rayures profondes|chocs|coups|chassis abime)\b"
    )),
    ("pour_pieces", re.compile(
        r"\b(?:pour pieces|en l.?etat|non teste|vendu hs)\b"
    )),
)

_VAGUE = re.compile(
    r"^(?:bon etat|voir photos?|ras|ok|correct|nickel|a voir)?[\s.]*$",
    re.I,
)
_ETAT_UTILE = re.compile(
    r"\b(?:batterie|ecran|face id|fonctionn|allume|charge|defaut|rayure|"
    r"fissure|test[eé]|sante|health|%)\b"
)


def normaliser(texte):
    return _normaliser(str(texte or ""))


@lru_cache(maxsize=512)
def _normaliser(texte):
    """Chaque détecteur repart du même texte : il n'est nettoyé qu'une fois."""
    s = unicodedata.normalize("NFKD", texte)
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return s.replace("\u00a0", " ").replace("\u202f", " ").replace("'", " ").strip()


def _nie(texte, debut, fin):
    avant = texte[max(0, debut - 48) : debut]
    apres = texte[fin : fin + 28]
    if _NEG_AVANT.search(avant):
        return True
    if _POS_APRES.search(apres):
        return True
    # « iCloud débloqué », « Face ID OK » : le mot-clé est suivi d'un état sain.
    autour = texte[max(0, debut - 12) : min(len(texte), fin + 20)]
    if _POSITIFS.search(autour):
        return True
    return False


def _matches_non_nies(texte, motif):
    trouves = []
    for m in motif.finditer(texte):
        if not _nie(texte, m.start(), m.end()):
            trouves.append(m)
    return trouves


def detecter_modele(texte):
    t = normaliser(texte)
    m = _MODELE_RE.search(t)
    if not m:
        return ""
    gen, variante = m.group(1), (m.group(2) or "").replace(" ", "")
    if variante == "promax":
        nom = f"iPhone {gen} Pro Max"
    elif variante == "pro":
        nom = f"iPhone {gen} Pro"
    elif variante == "plus":
        if gen not in ("14", "15"):
            return ""
        nom = f"iPhone {gen} Plus"
    elif variante == "mini":
        if gen not in ("12", "13"):
            return ""
        nom = f"iPhone {gen} mini"
    else:
        nom = f"iPhone {gen}"
    return nom if nom in REVENTE else ""


def detecter_stockage(texte):
    t = normaliser(texte)
    m = _STOCKAGE_RE.search(t)
    if not m:
        return 0
    if m.group(1):
        return int(m.group(1))
    return 1024


def detecter_batterie(texte):
    t = normaliser(texte)
    m = _BATTERIE_RE.search(t)
    if not m:
        return None
    brut = m.group(1) or m.group(2)
    try:
        pct = int(brut)
    except (TypeError, ValueError):
        return None
    if 1 <= pct <= 100:
        return pct
    return None


def red_flags(texte):
    t = normaliser(texte)
    flags = []
    modele = detecter_modele(t)
    stockage = detecter_stockage(t)
    acc = _ACCESSOIRE_FORT.search(t)
    if acc and not _nie(t, acc.start(), acc.end()):
        # Un iPhone vendu « avec coque » reste un téléphone si modèle + stockage.
        vendu_avec = bool(re.search(r"\b(?:avec|fourni|inclus)\b", t[max(0, acc.start() - 16) : acc.start()]))
        accessoire_seul = (not modele) or (not stockage and not vendu_avec)
        if accessoire_seul:
            flags.append("accessoire")
    elif _ACCESSOIRE_FAIBLE.search(t) and not modele:
        flags.append("accessoire")
    for nom, motif in _HARD:
        if nom == "icloud":
            hits = list(motif.finditer(t))
            bloque = False
            for h in hits:
                if _nie(t, h.start(), h.end()):
                    continue
                fenetre = t[max(0, h.start() - 24) : h.end() + 24]
                if re.search(r"\b(?:bloque|verrouill|lock)\b", fenetre) or h.group(0).startswith("bloque"):
                    bloque = True
                    break
                # « icloud » seul, sans mention de déblocage, reste un piège.
                if "icloud" in h.group(0) and not re.search(
                    r"\b(?:debloque|ok|clean|propre)\b", fenetre
                ):
                    bloque = True
                    break
            if bloque:
                flags.append("icloud")
            continue
        if _matches_non_nies(t, motif):
            flags.append(nom)
    # Déduplique en conservant l'ordre.
    vus = []
    for f in flags:
        if f not in vus:
            vus.append(f)
    return vus


def defauts_reparables(texte, batterie_pct=None):
    t = normaliser(texte)
    if batterie_pct is None:
        batterie_pct = detecter_batterie(t)
    trouves = []
    for nom, motif in _DEFAUT_MOTIFS:
        if _matches_non_nies(t, motif) and nom not in trouves:
            trouves.append(nom)
    if batterie_pct is not None and batterie_pct < 80:
        if "batterie neuve" not in t and "batterie_faible" not in trouves:
            trouves.append("batterie_faible")
    # « batterie neuve » / « aucun défaut » / « Face ID OK » n'inventent pas de défaut.
    if re.search(r"\b(?:batterie neuve|batterie changee|batterie remplacee)\b", t):
        trouves = [d for d in trouves if d != "batterie_faible"]
    if re.search(r"\baucun defaut\b", t):
        trouves = []
    return trouves


def description_vague(titre, description):
    desc = (description or "").strip()
    titre_n = normaliser(titre)
    desc_n = normaliser(desc)
    if len(desc) < 35:
        return True
    if desc_n in ("bon etat", "voir photos", "voir photo", "ras", "ok"):
        return True
    if re.search(r"\b(?:bon etat|voir photos?|\bras\b)\b", desc_n) and not _ETAT_UTILE.search(desc_n):
        return True
    if not _ETAT_UTILE.search(desc_n) and not _ETAT_UTILE.search(titre_n):
        return True
    return False


def cout_reparation(modele, defauts):
    fam = _FAMILLE.get(modele, "13")
    total = 0.0
    detail = []
    for d in defauts or []:
        if d == "ecran_casse":
            prix = _ECRAN.get(fam, 65.0)
        else:
            prix = float(COUT_FIXE.get(d) or 0)
        if prix:
            total += prix
            detail.append((d, prix))
    return round(total, 2), detail


def prix_revente(modele, stockage=0):
    table = REVENTE.get(modele) or {}
    base = float(table.get("base") or 0)
    plancher = int(table.get("stockage") or 64)
    bonus = 0.0
    if stockage and stockage > plancher:
        bonus = BONUS_STOCKAGE.get(int(stockage), 0.0)
        if stockage == 128 and plancher == 64:
            bonus = 15.0
    return round(base + bonus, 2)


def prix_revente_conseille(modele, stockage=0):
    """Revente marché utilisée par le formulaire guidé (prix max conseillé)."""
    base = float(REVENTE_CONSEILLEE.get(modele) or 0)
    plancher = int((REVENTE.get(modele) or {}).get("stockage") or 64)
    bonus = 0.0
    if stockage and stockage > plancher:
        bonus = BONUS_STOCKAGE.get(int(stockage), 0.0)
        if stockage == 128 and plancher == 64:
            bonus = 15.0
    return round(base + bonus, 2)


def cotes_revente(modele, stockage=0):
    """Les deux cotes d'un iPhone, pour l'affichage seulement, en centimes.

    La prudente sert à toutes les décisions ; la marché montre l'écart possible.
    """
    if modele not in REVENTE:
        return dict(cote_prudente_cts=None, cote_marche_cts=None)
    return dict(
        cote_prudente_cts=round(prix_revente(modele, stockage) * 100),
        cote_marche_cts=round(prix_revente_conseille(modele, stockage) * 100) or None,
    )


def etendre_defauts_formulaire(groupes):
    """Transforme les groupes du sélecteur en clés de défauts du filtre."""
    vus = []
    for brut in groupes or []:
        cle = str(brut or "").strip()
        if cle in ("zero", "0", "propre"):
            continue
        for d in GROUPES_DEFAUTS_FORMULAIRE.get(cle, (cle,) if cle in DEFAUTS else ()):
            if d not in vus:
                vus.append(d)
    return vus


def score_confiance(analyse):
    score = 70
    if analyse.get("modele"):
        score += 8
    if analyse.get("stockage_go"):
        score += 6
    if analyse.get("batterie_pct") is not None:
        score += 6
    if analyse.get("red_flags"):
        score -= 50
    if analyse.get("vague"):
        score -= 25
    score -= 6 * len(analyse.get("defauts") or [])
    if analyse.get("pour_pieces"):
        score -= 10
    return max(0, min(100, int(score)))


def _completer_par_lecture(titre, description, flags, defauts):
    """Ajoute ce que la lecture complète a trouvé en plus. N'enlève jamais rien."""
    from lecture_description import lire

    lecture = lire(titre, description, "iphone")
    trouves = [d for d in lecture["defauts"] if d in DEFAUTS and d not in defauts]
    # Panne sans pièce connue, eau, compte, arnaque… : rien ne permet de chiffrer, on refuse.
    if lecture["verdict"] == "refus" and (
        lecture["graves"] or "autre_panne" in lecture["defauts"] or not (trouves or defauts)
    ):
        flags = flags + ["description"]
    return lecture, flags, [] if flags else defauts + trouves


def analyser_iphone(titre, description="", prix=0, port=0, protection=0):
    """Analyse complète d'une annonce iPhone. `prix` en euros."""
    brut = f"{titre or ''} {description or ''}"
    modele = detecter_modele(brut)
    stockage = detecter_stockage(brut)
    batterie = detecter_batterie(brut)
    flags = red_flags(brut)
    defauts = [] if flags else defauts_reparables(brut, batterie)
    lecture, flags, defauts = _completer_par_lecture(titre, description, flags, defauts)
    vague = description_vague(titre, description)
    cout, detail = cout_reparation(modele, defauts) if modele else (0.0, [])
    revente = prix_revente(modele, stockage) if modele else 0.0
    achat = float(prix or 0) + float(port or 0) + float(protection or 0)
    cout_total = round(achat + cout, 2)
    marge = round(revente - cout_total, 2) if revente else 0.0
    roi = round((marge / cout_total) * 100, 2) if cout_total else 0.0
    fiche = dict(
        modele=modele,
        stockage_go=stockage,
        batterie_pct=batterie,
        red_flags=flags,
        defauts=defauts,
        vague=vague,
        cout_reparation=cout,
        detail_reparation=detail,
        prix_revente=revente,
        cout_total=cout_total,
        marge_nette=marge,
        roi_pct=roi,
        pour_pieces="pour_pieces" in defauts,
        niche="iphone",
        lecture=lecture,
    )
    fiche["score_confiance"] = score_confiance(fiche)
    return fiche
