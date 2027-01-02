"""Registre de niches Resell. DDR5 reste le défaut ; iPhone s'active à la demande.

Aucune lecture Vinted ici : uniquement l'analyse texte déjà utilisée par le Searcher.
Les prix des pièces viennent de la grille unique ``couts_reparation``.
"""
from __future__ import annotations

import re
from typing import Any

import couts_reparation
from filtre_iphone import MODELES, REVENTE

NICHES_DEFAUT = ["ddr5"]

# Revente prudente (€) et stockage de départ de chaque modèle, repris de
# ``filtre_iphone.REVENTE``. Ce sont des prix de REVENTE : les prix de pièces
# ne sont plus dupliqués ici (``couts_reparation`` fait foi).
COUTS_IPHONE = {
    nom: dict(
        revente=float(REVENTE[nom]["base"]),
        stockage_base=int(REVENTE[nom]["stockage"]),
    )
    for nom in MODELES
}

MODELES_IPHONE = tuple(COUTS_IPHONE)
# Reconnu (sinon il passerait pour un iPhone 12) mais ni cherché, ni alerté : demande du propriétaire.
MODELES_IGNORES = ("iPhone 12 mini",)

REQUETES = {
    "ddr4": ["ddr4 sodimm 16go", "ddr4 sodimm 32go", "ddr4 dimm 2x8", "ddr4 dimm 2x16"],
    "ddr5": [
        "ddr5 16go",
        "ram ddr5",
        "ddr5 2x8",
        "ddr 5 16go",
        "barrette ddr5",
        "memoire ddr5",
    ],
    "iphone": [
        "iphone 12",
        "iphone 12 pro",
        "iphone 12 pro max",
        "iphone 13",
        "iphone 13 mini",
        "iphone 13 pro",
        "iphone 13 pro max",
        "iphone 14",
        "iphone 14 plus",
        "iphone 14 pro",
        "iphone 14 pro max",
        "iphone écran cassé",
    ],
}

# Grille de revente RAM (centimes entiers), par capacité totale en Go.
# Référence unique pour l'assistant de négociation (assistant_nego.py) :
# DDR5 16 Go = 55 € et 32 Go = 90 € (mêmes cotes que les règles de revente RAM),
# DDR4 calibrée marché FR décembre 2026. Un kit absent de la grille n'a pas de
# cote : l'appelant garde alors son propre repli.
GRILLE_REVENTE_RAM_CTS = {
    "ddr4": {8: 1500, 16: 2800, 32: 5000, 64: 9000},
    "ddr5": {16: 5500, 32: 9000, 64: 17000},
}


def revente_ram_cts(generation, go):
    """Cote de revente RAM en centimes depuis la grille, ou 0 si kit absent."""
    try:
        go = int(go or 0)
    except (TypeError, ValueError):
        return 0
    grille = GRILLE_REVENTE_RAM_CTS.get(str(generation or "").strip().lower()) or {}
    valeur = grille.get(go, 0)
    return int(valeur) if isinstance(valeur, int) and not isinstance(valeur, bool) and valeur > 0 else 0

# Variante la plus longue d'abord : « Pro Max » n'est jamais lu comme « Pro »,
# ni « Pro » comme le modèle de base. « max » seul reste écarté (ambigu).
RE_MODELE = re.compile(
    r"\bi\s*phone\s*(11|12|13|14|15)\s*(pro\s*max|pro|plus|mini|max)?\b",
    re.I,
)
# Générations qui existent vraiment dans la liste (filtre_iphone.MODELES).
VARIANTES_AUTORISEES = {"mini": ("12", "13"), "plus": ("14", "15")}
# « Apple 13 » sans le mot iPhone : le nombre doit suivre « Apple » directement.
_APPLE_NU = re.compile(
    r"\bapple\s*(?=1[1-5](?!\w|[.,]\d|[ -]?(?:[\"”']|pouces?\b|inch|(?:e|eme|ème|th)\b)))", re.I
)
# Un autre appareil Apple dans l'annonce : on ne devine rien.
_AUTRE_APPLE = re.compile(r"\b(?:mac|macbook|imac|ipad|ipod|watch|airpods|tv|pencil)\b", re.I)


AUTRE_TELEPHONE = re.compile(
    r"\b(?:xiaomi|redmi|poco|samsung|galaxy|huawei|honor|oppo|realme|pixel|one ?plus|vivo)\b", re.I
)
# « 13 Pro Max écran HS iPhone » : la variante est exigée, « 14 jours iPhone » n'est pas un modèle.
_NUMERO_NOMME = re.compile(r"(?<![\w.,/-])(1[1-5])\s*(?:pro\s*max|pro|mini)\b", re.I)
# Même motif que _NUMERO_NOMME, lu sans être consommé : « iPhone » est ajouté juste avant le numéro.
_NUMERO_AVANT = re.compile(
    _NUMERO_NOMME.pattern.replace("(1[1-5])", "(?=1[1-5]") +
    r"(?:\s*\b(?:64|128|256|512)\s*(?:go|gb|g)\b"
    r"|(?!\b(?:pour|contre|[ée]change|comme|ou|et|vs)\b)[^\d\n.;:!?/+]){0,40}?"
    r"\bi\s*phone\b(?!\s*(?:\d|x[rs]?\b|se\b)))", re.I
)


def lire_apple(texte):
    """« Apple 13 Pro » et « 13 Pro … iPhone » sont lus « iPhone 13 Pro » ; le reste ne change pas."""
    texte = texte or ""
    if _AUTRE_APPLE.search(texte):
        return texte
    lu = _APPLE_NU.sub("iPhone ", texte)
    if RE_MODELE.search(lu) or AUTRE_TELEPHONE.search(lu) or len(set(_NUMERO_NOMME.findall(lu))) != 1:
        return lu
    return _NUMERO_AVANT.sub("iPhone ", lu, count=1)


RE_STOCKAGE = re.compile(r"\b(64|128|256|512)\s*(?:go|gb|g)\b", re.I)

HARD_IPHONE = re.compile(
    r"\b(?:"
    r"face ?id (?:hs|casse|ko|ne (?:fonctionne|marche) (?:pas|plus))|sans face ?id|"
    r"contrefacon|replique|clone|faux iphone|"
    r"compte apple bloque|apple id bloque|"
    r"mdm|imei(?:\s+)?(?:blackliste|bloque)|liste noire|"
    r"carte mere(?:\s+)?(?:hs|morte|hs\b)|motherboard|"
    r"degat des eaux|water damage|no power|ne s.?allume plus"
    r")\b",
    re.I,
)
# Ces mots-là se nient : « pas oxydé », « jamais tombé dans l'eau », « non simlocké ».
HARD_NIABLE = re.compile(
    r"\b(?:bloque (?:chez |sur )?(?:operateur|orange|sfr|bouygues|free)|simlocke|"
    r"(?<!not )(?<!isn t )(?<!never )locked to (?:3|three|ee|o2|voda\w*|giffgaff|tesco|sky|virgin|t mobile|verizon|network|(?:one|a) network)|"
    r"oxyde|oxidation|tombe dans l.?eau|tombee dans l.?eau)\b",
    re.I,
)
# « ne s'allume pas, oxydé » ou « ne marche pas oxydé » ne sont pas des négations.
NEGATION_COLLEE = re.compile(
    r"(?<!allume )(?<!marche )(?<!fonctionne )(?<!charge )(?<!demarre )"
    r"\b(?:pas|non|jamais|jamais ete|aucunement) $"
)


def _blocage_dur(t):
    return bool(HARD_IPHONE.search(t)) or any(
        not NEGATION_COLLEE.search(t[:m.start()]) for m in HARD_NIABLE.finditer(t)
    )


PRIX_MIN_IPHONE = {
    "iPhone 11": 2000, "iPhone 11 Pro": 2000, "iPhone 11 Pro Max": 2000,
    "iPhone 12": 2000, "iPhone 12 mini": 2000, "iPhone 12 Pro": 2000, "iPhone 12 Pro Max": 2000,
    "iPhone 13": 2000, "iPhone 13 mini": 2000, "iPhone 13 Pro": 2000, "iPhone 13 Pro Max": 2000,
    "iPhone 14": 2000, "iPhone 14 Plus": 2000, "iPhone 14 Pro": 2000, "iPhone 14 Pro Max": 2000,
    "iPhone 15": 2000, "iPhone 15 Plus": 2000, "iPhone 15 Pro": 2000, "iPhone 15 Pro Max": 2000,
}

ACCESSOIRE = re.compile(
    r"\b(?:coques?|etuis?|housses?|verres? trempes?|protections?(?: d ecran| ecran)?|"
    r"proteges?[- ]?ecrans?|screen protections?|films?(?: de protection| protection)?|"
    r"chargeurs?|cables?|adaptateurs?|adapters?|kartenetui|handschlaufe|fundas?|hulles?|hullen|handyhulles?|capas?|covers?|cases?|peliculas?|protectors?|protector de pantalla|boites?(?: vide)?|supports?|stickers?|"
    r"pieces? detachees?|ecrans? seuls?|vitres? arrieres?|lots? d accessoires?|displays?|reparatur|vr)\b",
    re.I,
)
ACCESSOIRE_DESCRIPTION = re.compile(
    r"\b(?:coque|etui|verre trempe|protection ecran|film protection|"
    r"chargeur seul|cable seul|boite seule)\b",
    re.I,
)
PANNES = (
    ("lentille", re.compile(r"\b(?:lentille (?:de (?:la )?)?(?:camera |photo )?|vitre (?:de (?:la )?)?camera )(?:cassee|fissuree)\b", re.I)),
    ("ecran", re.compile(r"\b(?:ecran(?:\s+)?(?:casse|hs|fissure)|vitre avant cassee|screen cracked)\b", re.I)),
    ("dos", re.compile(r"\b(?:vitre arriere|dos(?:\s+)?(?:casse|hs|fissure)|back glass)\b", re.I)),
    # Le qualificatif est obligatoire : « batterie 91% » n'est pas une panne.
    ("batterie", re.compile(
        r"\b(?:batterie(?:\s+)?(?:hs|a changer|faible|a remplacer)|battery(?:\s+)?(?:hs|weak|replace)|"
        r"batterie\s+(?:a|à)\s+(?:changer|remplacer))\b",
        re.I,
    )),
)


def _regles_iphone_actives(cfg):
    """Presets / règles iPhone actives, si le fichier local est lisible."""
    root = (cfg or {}).get("_root") or (cfg or {}).get("root")
    if not root:
        return []
    try:
        from pathlib import Path

        from regles_autocop import charger

        etat = charger(Path(root), amorcer=False)
        return [
            r
            for r in (etat.get("regles") or [])
            if isinstance(r, dict) and r.get("actif") and r.get("niche") == "iphone"
        ]
    except Exception:
        return []


def preset_iphone_propre_actif(cfg):
    return any(r.get("exiger_zero_defaut") for r in _regles_iphone_actives(cfg))


def preset_iphone_reparable_actif(cfg):
    return any(not r.get("exiger_zero_defaut") for r in _regles_iphone_actives(cfg))


def niches_actives(cfg=None):
    brut = (cfg or {}).get("niches_actives", NICHES_DEFAUT)
    if isinstance(brut, str):
        brut = [brut]
    propres = []
    for nom in brut or NICHES_DEFAUT:
        cle = str(nom).strip().lower()
        if cle in REGISTRE and cle not in propres:
            propres.append(cle)
    return propres or list(NICHES_DEFAUT)


def definition(nom):
    return REGISTRE[str(nom).strip().lower()]


def lister(cfg=None):
    actives = set(niches_actives(cfg))
    out = []
    for nom, spec in REGISTRE.items():
        out.append(
            dict(
                id=nom,
                nom=spec["nom"],
                actif=nom in actives,
                description=spec["description"],
                requetes=list(spec["requetes"]),
                modeles=list(spec.get("modeles") or []),
            )
        )
    return out


def requetes_niche(nom):
    spec = REGISTRE.get(str(nom).strip().lower())
    return list(spec["requetes"]) if spec else []


def modele_iphone(texte):
    """Nom du modèle dans la liste des 19, sinon None (hors liste 11–15)."""
    m = RE_MODELE.search(lire_apple(texte))
    if not m:
        return None
    base = f"iPhone {m.group(1)}"
    variante = (m.group(2) or "").replace(" ", "").lower()
    if variante == "promax":
        nom = base + " Pro Max"
    elif variante == "pro":
        nom = base + " Pro"
    elif variante in VARIANTES_AUTORISEES:
        if m.group(1) not in VARIANTES_AUTORISEES[variante]:
            return None
        nom = base + (" Plus" if variante == "plus" else " mini")
    elif variante:
        return None
    else:
        nom = base
    return nom if nom in COUTS_IPHONE else None


def pannes_reparables(texte):
    t = texte or ""
    trouvees = []
    for cle, motif in PANNES:
        if motif.search(t) and cle not in trouvees:
            trouvees.append(cle)
    return trouvees


# Noms de pannes de la niche -> défauts de la grille unique.
PANNE_VERS_DEFAUT = {
    "ecran": "ecran_casse",
    "dos": "dos_casse",
    "batterie": "batterie_faible",
    "lentille": "camera_hs",
}


def cout_pieces(modele, pannes):
    """Coût des pièces (€) et détail ``[(panne, prix), ...]``, lu dans ``couts_reparation``."""
    total = 0.0
    detail = []
    for panne in pannes or []:
        defaut = PANNE_VERS_DEFAUT.get(str(panne or "").strip().lower())
        if not defaut:
            continue
        try:
            prix = couts_reparation.prix_piece(modele, defaut)
        except ValueError:
            continue
        if prix:
            total += prix
            detail.append((panne, prix))
    return round(total, 2), detail


def marge_nette(revente, prix_livre, cout_piece):
    return round(float(revente) - (float(prix_livre) + float(cout_piece)), 2)


def defauts_acceptes(cfg):
    """Défauts qu'au moins une règle iPhone active accepte de réparer."""
    acceptes = {"ecran_casse", "dos_casse", "batterie_faible"}
    for regle in _regles_iphone_actives(cfg):
        if not regle.get("exiger_zero_defaut"):
            acceptes.update(regle.get("defauts_autorises") or [])
    return acceptes


def _juger_description(item, fiche, cfg):
    """La description a le dernier mot : une annonce « propre » doit le prouver."""
    lecture = fiche.get("lecture") or {}
    defauts = list(fiche.get("defauts") or [])
    item["lecture"] = dict(verdict=lecture.get("verdict", ""), resume=lecture.get("resume", ""))
    if item["motif"]:
        return
    if fiche.get("red_flags"):
        detail = lecture.get("resume") if "description" in fiche["red_flags"] else ""
        item["motif"] = "Red flag iPhone : " + ", ".join(fiche["red_flags"]) + (f" ({detail})" if detail else "")
        return
    imprevus = [x for x in defauts if x not in defauts_acceptes(cfg) and x not in ("cosmetique", "ecran_non_officiel", "pour_pieces")]
    if imprevus:
        item["motif"] = "Panne lue dans la description : " + ", ".join(imprevus)
        return
    if defauts and item.get("profil_iphone") == "propre":
        cout = float(fiche.get("cout_reparation") or 0)
        marge = marge_nette(item["revente_estimee_cts"] / 100, item["prix"] / 100, cout)
        item.update(
            profil_iphone="reparable",
            cout_piece_cts=int(round(cout * 100)),
            marge_cts=int(round(marge * 100)),
            score_affaire="EXCELLENTE" if marge >= 70 else ("BONNE" if marge >= 40 else "CORRECTE"),
        )
        if marge <= 0:
            item["motif"] = "Marge nette insuffisante"
            return
    if item.get("profil_iphone") == "propre" and lecture.get("verdict") != "ok":
        item["motif"] = "Description à vérifier : " + (lecture.get("resume") or "rien ne dit que ça marche")
        return
    if lecture.get("a_lire") or lecture.get("verdict") == "doute":
        passages = lecture.get("a_lire") or [x["extrait"] for x in lecture.get("doutes") or []]
        item["raison_downgrade"] = "À lire : " + " / ".join(f"« {p} »" for p in passages[:2])


def analyse_ddr4(d, cfg):
    from searcher import analyser_ram

    return analyser_ram(d, cfg, "ddr4")


def analyse_ddr5(d, cfg):
    from searcher import analyse as analyse_ram

    item = analyse_ram(d, cfg)
    item["niche"] = "ddr5"
    return item


def _est_accessoire_iphone(titre, description=""):
    """Porte la règle Claude : accessoire au début du titre / boîte vide / service, pas un vrai iPhone avec coque."""
    from analyse_claude import pas_un_telephone

    return pas_un_telephone(titre, description)


def analyse_iphone(d, cfg):
    from analyse_claude import icloud_sain
    from plateformes import canonical_annonce, verrouiller_leboncoin
    from searcher import cents, clean, filtre_vendeur, _meta_vendeur

    if not isinstance(d, dict) or any(
        not isinstance(d.get(k), str) or not d[k].strip() or len(d[k]) > n
        for k, n in (("titre", 250), ("description", 5000))
    ):
        raise ValueError("Titre et description requis")
    item = dict(
        url=canonical_annonce(d.get("url")),
        titre=d["titre"].strip(),
        description=d["description"].strip(),
        prix=cents(d.get("prix")),
        disponible=d.get("disponible"),
        format="",
        go=0,
        motif="",
        kit="",
        prix_par_go=None,
        score_affaire="",
        niche="iphone",
        modele="",
        pannes=[],
        cout_piece_cts=0,
        revente_estimee_cts=0,
        marge_cts=0,
    )
    if type(item["disponible"]) is not bool:
        raise ValueError("Disponibilité requise")
    brut = item["titre"] + " " + item["description"]
    t = clean(brut)
    # Les filtres suivants cherchent le mot « iPhone » : ils lisent « Apple 13 » de la même façon.
    titre, description = item["titre"], item["description"]
    if lire_apple(brut) != brut:
        titre, description = lire_apple(titre), lire_apple(description)
    from lecture_description import sans_carte_saine

    description = sans_carte_saine(titre, description)
    vendeur_motif = filtre_vendeur(d, cfg)
    from searcher import plafond_iphone_centimes

    plafond = plafond_iphone_centimes(cfg)
    modele = modele_iphone(brut) or modele_iphone(t)
    if not item["disponible"]:
        item["motif"] = "Indisponible"
    elif item["prix"] <= 0:
        item["motif"] = "Prix nul ou négatif"
    elif modele in MODELES_IGNORES:
        item["motif"] = modele + " ignoré"
    elif vendeur_motif:
        item["motif"] = vendeur_motif
    elif _est_accessoire_iphone(titre, description):
        item["motif"] = "Accessoire hors cible"
    elif _blocage_dur(t) or not icloud_sain(titre + ". " + description):
        item["motif"] = "iPhone bloqué, HS carte mère ou oxydé"
    elif modele and item["prix"] < PRIX_MIN_IPHONE.get(modele, 2500):
        item["motif"] = "Prix trop bas pour un téléphone"
    elif not modele:
        item["motif"] = "Modèle iPhone hors liste 11–15"
    else:
        pannes = pannes_reparables(t)
        cout, _detail = cout_pieces(modele, pannes)
        table = COUTS_IPHONE[modele]
        stockage = None
        m_stock = RE_STOCKAGE.search(t)
        if m_stock:
            stockage = int(m_stock.group(1))
        bonus = 0.0
        if stockage and stockage > table["stockage_base"]:
            bonus = {128: 15, 256: 35, 512: 60}.get(stockage, 0)
        revente = table["revente"] + bonus
        prix_livre = item["prix"] / 100
        marge = marge_nette(revente, prix_livre, cout)
        item.update(
            modele=modele,
            pannes=pannes,
            go=stockage or 0,
            cout_piece_cts=int(round(cout * 100)),
            revente_estimee_cts=int(round(revente * 100)),
            marge_cts=int(round(marge * 100)),
            score_affaire="EXCELLENTE" if marge >= 70 else ("BONNE" if marge >= 40 else "CORRECTE"),
        )
        if pannes:
            # Provision de départ pour le port et les frais, à confirmer sur la fiche.
            provision = max(0, int(cfg.get("provision_iphone_cts", 1500)))
            item["budget_reparation_cts"] = item["prix"] + item["cout_piece_cts"] + provision
        if item["prix"] > plafond:
            item["motif"] = "Prix hors budget"
        elif not pannes:
            # iPhone propre : plus de rejet niche. Les presets « propre » scorent
            # l'annonce ; les presets réparables l'écartent plus tard. iCloud / HS
            # restent bloqués plus haut.
            item["profil_iphone"] = "propre"
        elif item["budget_reparation_cts"] > int(cfg.get("budget_reparation_cts", 23000)):
            item["motif"] = "Hors budget avec pièces et provision de frais"
        elif marge <= 0:
            item["motif"] = "Marge nette insuffisante"
        else:
            item["profil_iphone"] = "reparable"
    try:
        from filtre_iphone import analyser_iphone as _filtre

        fiche = _filtre(titre, description, prix=item["prix"] / 100)
        item["score_confiance"] = fiche.get("score_confiance")
        item["red_flags"] = fiche.get("red_flags") or []
        item["defauts_detectes"] = fiche.get("defauts") or []
        item["batterie_pct"] = fiche.get("batterie_pct")
        item["modele_filtre"] = fiche.get("modele") or item.get("modele")
        _juger_description(item, fiche, cfg)
    except Exception:
        if not item["motif"]:
            item["motif"] = "Description illisible par le filtre, annonce écartée"
    vendeur, avis, note = _meta_vendeur(d)
    if vendeur:
        item["vendeur"] = vendeur
    if avis is not None and avis != "":
        item["avis_vendeur"] = avis
    if note is not None and note != "":
        item["note_vendeur"] = note
    try:
        from searcher import attacher_photos

        attacher_photos(item, d)
    except Exception:
        pass
    try:
        from score_vendeur import attacher_evaluation

        attacher_evaluation(item, d)
    except Exception:
        pass
    try:
        from diagnostic_reparation import attacher_diagnostic_reparation

        attacher_diagnostic_reparation(
            item,
            plafond_total_cts=int(cfg.get("budget_reparation_cts", 23000)),
        )
    except Exception:
        pass
    try:
        from alerte_fonctionne import REGLAGE_ETAT, est_etat_a_demander
        from moteur_rentabilite import evaluer as _evaluer_rent
        prix_e = (item.get("prix") or 0) / 100.0
        rent = _evaluer_rent(
            {"titre": titre, "description": description, "prix": prix_e, "url": item.get("url"),
             REGLAGE_ETAT: not isinstance(cfg, dict) or cfg.get(REGLAGE_ETAT, True) is True},
            root=cfg.get("_root") if isinstance(cfg, dict) else None,
            prix_euros=prix_e,
        )
        item["rentabilite"] = rent
        if est_etat_a_demander(rent) and item["motif"].startswith("Description à vérifier : "):
            item["motif"] = ""  # alerte à part, achat manuel : la question est posée dans le message
        item["statut_rentabilite"] = rent.get("statut")
        st_rent = rent.get("statut")
        if st_rent == "confirmee":
            prof = float(rent.get("profit") or 0)
            item["pepite"] = bool(rent.get("pepite"))
            item["score_affaire"] = "PEPITE" if rent.get("pepite") else ("EXCELLENTE" if prof >= 70 else ("BONNE" if prof >= 40 else "CORRECTE"))
        elif st_rent == "rejet":
            item["score_affaire"] = ""
            rejets_cls = (rent.get("classification") or {}).get("rejet") or []
            motifs_r = " ".join(str(m) for m in (rent.get("motifs") or []))
            if not item.get("motif") and (rejets_cls or "hors perimetre" in motifs_r):
                if "accessoire" in rejets_cls:
                    item["motif"] = "Accessoire hors cible"
                else:
                    item["motif"] = "Rejet rentabilite : " + "; ".join(rent.get("motifs") or [])
        elif st_rent == "revue":
            item["score_affaire"] = ""
    except Exception:
        if not item.get("motif"):
            item["motif"] = "Moteur de rentabilite indisponible, annonce ecartee"
    return verrouiller_leboncoin(item, d)


def analyser(d, cfg, ddr5=None):
    """Essaie les niches actives. DDR5 seul : résultat historique inchangé."""
    actives = niches_actives(cfg)
    if actives == ["ddr5"]:
        item = ddr5 if ddr5 is not None else analyse_ddr5(d, cfg)
        item.setdefault("niche", "ddr5")
        return item
    if "ddr4" in actives and re.search(r"\bddr[ -]?4\b", str(d.get("titre")) + " " + str(d.get("description")), re.I):
        return analyse_ddr4(d, cfg)
    candidats = []
    if "ddr4" in actives:
        candidats.append(analyse_ddr4(d, cfg))
    if "ddr5" in actives:
        candidats.append(ddr5 if ddr5 is not None else analyse_ddr5(d, cfg))
    iphone = None
    # Aucun modèle d'iPhone dans le texte : cette niche refuserait toujours, inutile de payer toute son analyse.
    if "iphone" in actives and (not candidats or _modele_cite(d)):
        iphone = analyse_iphone(d, cfg)
        candidats.append(iphone)
    for item in candidats:
        if not item.get("motif"):
            return item
    if iphone is not None and _annonce_iphone(d):
        # Refus d'un iPhone : il garde sa niche pour l'onglet Réparation.
        return iphone
    for item in candidats:
        if item.get("capacite_a_verifier"):
            return item
    return candidats[0] if candidats else analyse_ddr5(d, cfg)


def _modele_cite(d):
    from searcher import clean

    brut = str(d.get("titre") or "").strip() + " " + str(d.get("description") or "").strip()
    return modele_iphone(brut) or modele_iphone(clean(brut))


def _annonce_iphone(d):
    """iPhone 11–15 nommé, sans mention DDR5 : l'annonce relève de la niche iPhone."""
    from searcher import clean

    if re.search(r"\bddr[ -]?5\b", clean(str(d.get("titre") or "") + " " + str(d.get("description") or ""))):
        return False
    return bool(_modele_cite(d))


REGISTRE: dict[str, dict[str, Any]] = {
    "ddr5": dict(
        nom="DDR5",
        description="Barrettes DDR5 de 16 ou 32 Go.",
        requetes=REQUETES["ddr5"],
        analyser=analyse_ddr5,
        modeles=[],
    ),
    "ddr4": dict(
        nom="DDR4",
        description="SO-DIMM 16 ou 32 Go, DIMM 2×8 ou 2×16 Go. À vérifier à la main.",
        requetes=REQUETES["ddr4"],
        analyser=analyse_ddr4,
        modeles=[],
    ),
    "iphone": dict(
        nom="iPhone 11–15",
        description="iPhone 11 à 15 cassés mais réparables, toutes versions.",
        requetes=REQUETES["iphone"],
        analyser=analyse_iphone,
        modeles=[m for m in MODELES_IPHONE if m not in MODELES_IGNORES],
        couts=COUTS_IPHONE,
    ),
}
