"""Moteur central de rentabilite et de filtrage iPhone.

Partage par les chercheurs Vinted et Leboncoin (via niches.analyse_iphone),
le CRM et Discord. Reference de prix editable, historique des changements.
"""
import json
import logging
import math
import time
from pathlib import Path

import calibrage_autobuy as calibrage
import couts_reparation
from classification_annonce import classifier

FICHIER = "rentabilite.json"
HISTORIQUE = "rentabilite_historique.jsonl"

# Aucun prix écrit ici : revente, marge et prix max viennent de calibrage_autobuy, pièces de couts_reparation.
MODELES_SUIVIS = [
    "iPhone 11", "iPhone 11 Pro", "iPhone 11 Pro Max",
    "iPhone 12", "iPhone 12 Pro", "iPhone 12 Pro Max",
    "iPhone 13 Mini", "iPhone 13", "iPhone 13 Pro", "iPhone 13 Pro Max",
    "iPhone 14", "iPhone 14 Plus", "iPhone 14 Pro", "iPhone 14 Pro Max",
    "iPhone 15", "iPhone 15 Plus", "iPhone 15 Pro", "iPhone 15 Pro Max",
]
CAPACITE_REF = {"iPhone 11": 64, "iPhone 11 Pro": 64, "iPhone 11 Pro Max": 64, "iPhone 15 Pro Max": 256}

ANCIENS_MODELES_SUIVIS = [
    "iPhone 12",
    "iPhone 12 Mini",
    "iPhone 12 Pro",
    "iPhone 12 Pro Max",
    "iPhone 13",
    "iPhone 13 Mini",
    "iPhone 13 Pro",
    "iPhone 13 Pro Max",
    "iPhone 14",
    "iPhone 14 Plus",
    "iPhone 14 Pro",
    "iPhone 14 Pro Max",
]
RETIRE = "iPhone 12 Mini"  # demande du propriétaire : jamais analysé, même dans d'anciens réglages

RECHERCHES_IPHONE_DEFAUT = [
    {"requete": "iphone 12 écran cassé", "prix_max": 200, "prix_min": 40},
    {"requete": "iphone 12 pro écran cassé", "prix_max": 200, "prix_min": 40},
    {"requete": "iphone 12 pro max écran cassé", "prix_max": 104, "prix_min": 40},
    {"requete": "iphone 13 écran cassé", "prix_max": 100, "prix_min": 40},
    {"requete": "iphone 13 mini écran cassé", "prix_max": 280, "prix_min": 40},
    {"requete": "iphone 13 pro écran cassé", "prix_max": 146, "prix_min": 40},
    {"requete": "iphone 13 pro max écran cassé", "prix_max": 149, "prix_min": 40},
    {"requete": "iphone 14 écran cassé", "prix_max": 142, "prix_min": 40},
    {"requete": "iphone 14 plus écran cassé", "prix_max": 173, "prix_min": 40},
    {"requete": "iphone 14 pro écran cassé", "prix_max": 197, "prix_min": 40},
    {"requete": "iphone 14 pro max écran cassé", "prix_max": 259, "prix_min": 40},
    {"requete": "iphone écran cassé", "prix_max": 259, "prix_min": 40},
]

PANNE_PIECE = {
    "ecran": "ecran",
    "batterie": "batterie",
    "face_id": "face_id",
    "camera": "camera",
    "vitre_arriere": "vitre_arriere",
    "chassis": "chassis",
    "port_charge": "port_charge",
}


def _calibrage(root=None):
    """Calibrage du dossier, ou None s'il est illisible : l'annonce part alors en revue, sans prix inventé."""
    try:
        return calibrage.charger(root)
    except calibrage.CalibrageInvalide:
        return None


def defauts(root=None):
    cal = _calibrage(root) or calibrage.DEFAUTS_JSON
    revente = {}
    pieces = {}
    for modele in MODELES_SUIVIS:
        cap = CAPACITE_REF.get(modele, 128)
        revente[f"{modele}|{cap}"] = calibrage.revente_iphone(modele, cap, cal)
        pieces[modele] = {
            "ecran": couts_reparation.prix_piece(modele, "ecran_casse"),
            "batterie": couts_reparation.prix_piece(modele, "batterie_faible"),
            "face_id": None,
            "camera": None,
            "vitre_arriere": None,
            "chassis": None,
            "port_charge": None,
        }
    return {
        "revente": revente,
        "pieces": pieces,
        "modeles_suivis": list(MODELES_SUIVIS),
        "perimetre": "11-15",
        "recherches_iphone": [dict(r) for r in RECHERCHES_IPHONE_DEFAUT],
        "profit_min": calibrage.marge_cible("", cal),
        "seuil_pepite": 90.0,
        "seuil_batterie_pct": 85,
        "fraction_prix_suspect": 0.60,
        "roi_min": None,
        "reserve": 0.0,
        "frais_protection_pct": 0.0,
        "frais_protection_fixe": 0.0,
        "frais_port": 5.0,
        "frais_actifs": True,
        "charges_pct": 0.0,
        "charges_fixe": 0.0,
        "taille_lot": 1,
        "commande_min_pieces": 1,
        "qualite_piece_min": "OLED",
        "fournisseurs": [],
        "seuil_notification_score": 0,
        "criteres_rejet": [
            "icloud", "activation", "vole", "carte_mere", "carte mere",
            "oxyde", "oxydation", "clone", "replique", "accessoire", "recherche",
            "face_id", "ne_demarre_plus", "operateur", "pour_pieces",
            "ne_fonctionne_pas", "arnaque",
        ],
        "revente_a_confirmer": ["iPhone 15 Pro Max|256"],
    }


def _chemin(root):
    return Path(root) / FICHIER


def _hors_calibrage(section, valeurs):
    """Retire d'un réglage enregistré ou reçu les prix que seul le calibrage fixe : revente, écran et batterie."""
    if section == "revente":
        return {cle: v for cle, v in valeurs.items() if str(cle).split("|")[0] not in MODELES_SUIVIS}
    return {m: {p: v for p, v in (pieces or {}).items() if m not in MODELES_SUIVIS or p not in ("ecran", "batterie")}
            for m, pieces in valeurs.items()}


def charger(root):
    base = defauts(root)
    chemin = _chemin(root)
    if chemin.exists():
        data = json.loads(chemin.read_text(encoding="utf-8"))
        for k, v in data.items():
            if k in ("revente", "pieces") and isinstance(v, dict):
                v = _hors_calibrage(k, v)
                base[k].update(v) if k == "revente" else _fusion_pieces(base[k], v)
            else:
                base[k] = v
        # Ancienne liste par défaut, enregistrée avant l'ajout des iPhone 11 et 15.
        if "perimetre" not in data and set(data.get("modeles_suivis") or []) == set(ANCIENS_MODELES_SUIVIS):
            base["modeles_suivis"] = list(MODELES_SUIVIS)
    base["modeles_suivis"] = [m for m in base["modeles_suivis"] or [] if m != RETIRE]
    base["recherches_iphone"] = [
        r for r in base["recherches_iphone"] or []
        if not (isinstance(r, dict) and RETIRE.lower() in str(r.get("requete") or "").lower())
    ]
    base["modeles_calibres"] = list(MODELES_SUIVIS)  # prix affichés dans le CRM, mais pas modifiables
    return base


def _fusion_pieces(base, v):
    for modele, pieces in v.items():
        base.setdefault(modele, {}).update(pieces)


def sauver(root, data, auteur="crm"):
    actuel = charger(root)
    nouveau = json.loads(json.dumps(actuel))
    for k, v in (data or {}).items():
        if k not in actuel or k == "modeles_calibres":
            continue
        if k in ("revente", "pieces") and isinstance(v, dict):
            v = _hors_calibrage(k, v)
            if k == "revente":
                nouveau[k].update(v)
            else:
                _fusion_pieces(nouveau[k], v)
        else:
            nouveau[k] = v
    _valider(nouveau)
    root = Path(root)
    fichier = {k: _hors_calibrage(k, v) if k in ("revente", "pieces") else v
               for k, v in nouveau.items() if k != "modeles_calibres"}
    _chemin(root).write_text(json.dumps(fichier, ensure_ascii=False, indent=2), encoding="utf-8")
    changements = []
    for section in ("revente",):
        for cle, val in nouveau[section].items():
            if actuel[section].get(cle) != val:
                changements.append({"champ": f"{section}.{cle}", "avant": actuel[section].get(cle), "apres": val})
    for modele, pieces in nouveau["pieces"].items():
        for piece, val in pieces.items():
            if (actuel["pieces"].get(modele) or {}).get(piece) != val:
                changements.append({"champ": f"pieces.{modele}.{piece}", "avant": (actuel["pieces"].get(modele) or {}).get(piece), "apres": val})
    for k in ("profit_min", "seuil_pepite", "seuil_batterie_pct", "fraction_prix_suspect", "modeles_suivis", "recherches_iphone", "roi_min", "reserve", "frais_protection_pct", "frais_protection_fixe", "frais_port", "frais_actifs", "charges_pct", "charges_fixe"):
        if actuel.get(k) != nouveau.get(k):
            changements.append({"champ": k, "avant": actuel.get(k), "apres": nouveau.get(k)})
    if changements:
        with (root / HISTORIQUE).open("a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.time(), "auteur": auteur, "changements": changements}, ensure_ascii=False) + "\n")
    return nouveau


def _valider(d):
    for k in ("profit_min", "reserve", "frais_port", "charges_pct", "charges_fixe"):
        if float(d[k]) < 0:
            raise ValueError(f"{k} negatif")
    if d.get("roi_min") is not None and float(d["roi_min"]) < 0:
        raise ValueError("roi_min negatif")
    for cle, val in d["revente"].items():
        if val is not None and float(val) < 0:
            raise ValueError("revente negative")


def historique(root, limite=100):
    chemin = Path(root) / HISTORIQUE
    if not chemin.exists():
        return []
    lignes = chemin.read_text(encoding="utf-8").splitlines()
    out = []
    for ligne in lignes[-limite:]:
        try:
            out.append(json.loads(ligne))
        except ValueError:
            pass
    return out


def _prix_euros(annonce):
    brut = annonce.get("prix")
    if brut is None:
        return 0.0
    if isinstance(brut, str):
        brut = float(brut.replace(",", ".").replace("€", "").strip() or 0)
    brut = float(brut)
    # Les annonces stockees sont en centimes entiers.
    if isinstance(annonce.get("prix"), int) and brut >= 1000:
        return brut / 100.0
    if annonce.get("prix_centimes"):
        return float(annonce["prix_centimes"]) / 100.0
    return brut


def frais_totaux(cfg, prix_achat):
    if not cfg.get("frais_actifs"):
        protection = 0.0
        port = 0.0
    else:
        protection = prix_achat * float(cfg.get("frais_protection_pct") or 0) / 100.0 + float(cfg.get("frais_protection_fixe") or 0)
        port = float(cfg.get("frais_port") or 0)
    return round(protection + port, 2)


def cout_piece_unitaire(cfg, modele, piece):
    valeur = ((cfg.get("pieces") or {}).get(modele) or {}).get(piece)
    if valeur is None:
        return None
    return float(valeur)



PANNES_CODEX = {
    "ecran_casse": "ecran",
    "tactile_hs": "ecran",
    "batterie_faible": "batterie",
    "face_id_hs": "face_id",
    "camera_hs": "camera",
    "dos_casse": "vitre_arriere",
    "chassis_plie": "chassis",
    "connecteur_charge": "port_charge",
}


def _adapter_classification(c):
    c = dict(c)
    modele = c.get("modele")
    if isinstance(modele, str):
        modele = modele.replace(" mini", " Mini")
        c["modele"] = modele
    rejet = c.get("rejet")
    c["rejet"] = [] if not rejet else ([rejet] if isinstance(rejet, str) else list(rejet))
    revue = c.get("revue_manuelle")
    if isinstance(revue, bool):
        c["revue_manuelle"] = ["revue manuelle demandee par la classification"] if revue else []
    else:
        c["revue_manuelle"] = list(revue or [])
    pannes = []
    for panne in c.get("pannes") or []:
        nom = PANNES_CODEX.get(panne, panne)
        if nom not in pannes:
            pannes.append(nom)
    c["pannes"] = pannes
    c["infos_manquantes"] = list(c.get("infos_manquantes") or [])
    c["contradictions"] = list(c.get("contradictions") or [])
    c["pieces_non_originales"] = bool(c.get("pieces_non_originales"))
    return c

def profit_minimum(modele, cfg, root=None):
    """Marge du calibrage pour ce modèle, sauf si le propriétaire exige plus que le réglage d'origine."""
    general = float(cfg["profit_min"])
    cal = _calibrage(root)
    if cal is None or general > calibrage.marge_cible("", cal):
        return general
    return min(general, calibrage.marge_cible(modele, cal))


def evaluer(annonce, root=None, cfg=None, prix_euros=None):
    cfg = cfg or (charger(root) if root is not None else defauts())
    titre = str(annonce.get("titre") or "")
    description = str(annonce.get("description") or "")
    c = classifier(titre, description, annonce.get("attributs"), seuil_batterie=int(cfg.get("seuil_batterie_pct", 85)))
    c = _adapter_classification(c)
    prix = float(prix_euros) if prix_euros is not None else _prix_euros(annonce)
    res = {
        "statut": "rejet",
        "motifs": [],
        "classification": c,
        "modele": c["modele"],
        "stockage_go": c["stockage_go"],
        "prix": prix,
        "revente": None,
        "reparations": 0.0,
        "detail_pieces": [],
        "frais": 0.0,
        "reserve": float(cfg["reserve"]),
        "charges": 0.0,
        "profit": None,
        "roi": None,
        "prix_max": None,
        "score": 0,
        "confiance": c["confiance"],
        "risques": [],
        "pepite": False,
        "suspect": False,
    }
    actifs = set(cfg.get("criteres_rejet") or [])
    rejets = [r for r in c["rejet"] if r in actifs or r == "accessoire"]
    if rejets:
        res["motifs"] = ["rejet : " + ", ".join(rejets)]
        return res

    import re as _re_mod
    modele = c["modele"]
    suivis = set(cfg.get("modeles_suivis") or MODELES_SUIVIS)
    if modele and (modele == RETIRE or modele not in suivis):
        res["statut"] = "rejet"
        res["motifs"] = [f"hors perimetre ({modele})"]
        return res
    if not modele:
        texte_brut = f"{titre} {description}"
        m_hors = _re_mod.search(r"\bi\s?phone\s*(?:1[06789]|[4-9]|x[rs]?|se)\b", texte_brut, _re_mod.I)
        if m_hors:
            res["statut"] = "rejet"
            res["motifs"] = [f"hors perimetre ({m_hors.group(0).strip()})"]
            return res

    revue = list(c["revue_manuelle"])
    pannes_vues = list(c["pannes"])
    if "ecran" not in pannes_vues:
        res["statut"] = "rejet"
        res["motifs"] = ["pas un écran cassé"]
        import alerte_fonctionne

        # Téléphone qui marche, sous le prix : alerte à part. Le statut reste « rejet », donc jamais d'achat auto.
        try:
            alerte_fonctionne.juger(annonce, res, cfg, root)
        except Exception as exc:  # cette alerte en plus ne doit jamais empêcher de juger l'annonce
            logging.getLogger(__name__).warning("Alerte « Fonctionne » non calculée (%s)", type(exc).__name__)
        return res
    autres = [p for p in pannes_vues if p not in ("ecran", "batterie")]
    if autres:
        res["statut"] = "rejet"
        res["motifs"] = ["défaut autre que l'écran cassé : " + ", ".join(autres)]
        return res
    cal = _calibrage(root)
    if cal is None:
        res["statut"] = "revue"
        res["motifs"] = revue + ["calibrage illisible : aucun prix calcule"]
        return res
    if not modele or modele not in MODELES_SUIVIS:
        revue.append("prix de revente non documente")
        res["statut"] = "revue"
        res["motifs"] = revue
        return res

    stockage = c["stockage_go"] or CAPACITE_REF.get(modele, 128)
    cle = f"{modele}|{stockage}"
    revente = (cfg.get("revente") or {}).get(cle)
    if cle not in (cfg.get("revente") or {}) and c["stockage_go"] is not None:
        revente = calibrage.revente_iphone(modele, stockage, cal)
    if revente is None:
        # Capacite de reference seulement si la capacite n'est pas annoncee.
        if c["stockage_go"] is None:
            revente = (cfg.get("revente") or {}).get(f"{modele}|{CAPACITE_REF.get(modele, 128)}")
            res["risques"].append("capacite non annoncee : revente de reference")
        if revente is None:
            revue.append("prix de revente non documente pour cette capacite")
    if cle in (cfg.get("revente_a_confirmer") or []):
        res["risques"].append("revente a confirmer")
    if revente is None:
        res["statut"] = "revue"
        res["motifs"] = revue
        return res
    revente = float(revente)
    res["revente"] = revente

    reparations = 0.0
    inconnu = False
    pct = c.get("batterie_pct")
    seuil_batt = int(cfg.get("seuil_batterie_pct", 85))
    try:
        pct_n = float(pct) if pct is not None else None
    except (TypeError, ValueError):
        pct_n = None
    # Batterie inconnue ou sous 85 % : coût batterie ajouté. >= 85 % : pas de remplacement.
    if (pct_n is None or pct_n < seuil_batt) and "batterie" not in c["pannes"]:
        c["pannes"] = list(c["pannes"]) + ["batterie"]
    connues = {"ecran": "ecran_casse", "batterie": "batterie_faible"}
    plafond = calibrage.prix_max_iphone(modele, [connues[p] for p in c["pannes"] if p in connues], stockage, cal)
    for panne in c["pannes"]:
        piece = PANNE_PIECE.get(panne, panne)
        cout = cout_piece_unitaire(cfg, modele, piece)
        if cout is None:
            inconnu = True
            res["detail_pieces"].append({"piece": piece, "cout": None})
        else:
            reparations += cout
            res["detail_pieces"].append({"piece": piece, "cout": cout})
    res["reparations"] = round(reparations, 2)
    if inconnu:
        revue.append("cout de reparation inconnu")

    frais = frais_totaux(cfg, prix)
    charges = round(revente * float(cfg.get("charges_pct") or 0) / 100.0 + float(cfg.get("charges_fixe") or 0), 2)
    reserve = float(cfg["reserve"])
    profit = round(revente - prix - reparations - frais - reserve - charges, 2)
    investissement = prix + reparations + frais
    roi = round(100.0 * profit / investissement, 1) if investissement > 0 else None
    minimum = profit_minimum(modele, cfg, root)
    # Un prix réglé dans le CRM peut rendre le moteur plus strict, jamais plus large que le calibrage.
    prix_max = max(0, math.floor(min(revente - reparations - frais_totaux(cfg, 0) - reserve - charges - minimum, plafond)))
    res.update(frais=frais, charges=charges, profit=profit, roi=roi, prix_max=prix_max, investissement=round(investissement, 2))

    if revue:
        res["statut"] = "revue"
        res["motifs"] = revue
    elif profit < minimum:
        res["statut"] = "rejet"
        res["motifs"] = [f"profit {profit:.2f} € sous le minimum {minimum:.0f} €"]
    elif prix > plafond:
        res["statut"] = "rejet"
        res["motifs"] = [f"prix {prix:.0f} € au-dessus du maximum calibré {plafond:.0f} €"]
    elif cfg.get("roi_min") is not None and (roi is None or roi < float(cfg["roi_min"])):
        res["statut"] = "rejet"
        res["motifs"] = ["ROI sous le minimum"]
    elif c["confiance"] < 40:
        res["statut"] = "revue"
        res["motifs"] = ["informations insuffisantes"]
    else:
        res["statut"] = "confirmee"
        res["motifs"] = ["bonne affaire confirmee"]

    fraction = float(cfg.get("fraction_prix_suspect", 0.60))
    if revente and not c["pannes"] and prix < fraction * float(revente):
        res["suspect"] = True
        res["statut"] = "revue"
        motifs = list(res.get("motifs") or [])
        if "annonce suspecte" not in motifs:
            motifs.append("annonce suspecte")
        res["motifs"] = motifs

    seuil_pepite = float(cfg.get("seuil_pepite", 70.0))
    res["pepite"] = bool(res["statut"] == "confirmee" and profit >= seuil_pepite)

    res["score"] = score(res, cfg)
    if c["infos_manquantes"]:
        res["risques"].append("non precise : " + ", ".join(c["infos_manquantes"]))
    if c["pieces_non_originales"]:
        res["risques"].append("pieces non originales ou LCD/Incell cite")
    return res


def score(res, cfg):
    profit = res.get("profit") or 0
    s_profit = max(0, min(30, profit / 4))
    roi = res.get("roi") or 0
    s_roi = max(0, min(15, roi / 4))
    s_conf = (res.get("confiance") or 0) * 0.2
    s_risque = 15 - 5 * len(res["classification"]["pannes"])
    liquidite = {"iPhone 13": 10, "iPhone 14": 10, "iPhone 12": 8, "iPhone 15": 9, "iPhone 13 Pro": 8}.get(res.get("modele"), 6)
    s_info = max(0, 10 - 2 * len(res["classification"]["infos_manquantes"]))
    invest = res.get("investissement") or res.get("prix") or 0
    s_capital = 5 if invest <= 150 else (3 if invest <= 300 else 1)
    total = s_profit + s_roi + s_conf + max(0, s_risque) + liquidite + s_info + s_capital
    return int(max(0, min(100, round(total))))


def message_discord(res, annonce):
    c = res["classification"]
    pieces = ", ".join(
        f"{p['piece']} {'inconnu' if p['cout'] is None else format(p['cout'], '.2f') + ' €'}" for p in res["detail_pieces"]
    ) or "aucune"
    lignes = [
        f"{res.get('modele') or 'modele ?'} {res.get('stockage_go') or '?'} Go",
        f"Prix demande : {res['prix']:.2f} €",
        f"Revente estimee : {res['revente'] if res['revente'] is not None else 'non documentee'}",
        f"Pannes : {', '.join(c['pannes']) or 'aucune detectee'}",
        f"Pieces : {pieces}",
        f"Frais : {res['frais']:.2f} €",
        f"Investissement total : {res.get('investissement', res['prix']):.2f} €",
        f"Profit prevu : {res['profit'] if res['profit'] is not None else 'n/a'}",
        f"ROI : {res['roi'] if res['roi'] is not None else 'n/a'}",
        f"Prix max acceptable : {res['prix_max'] if res['prix_max'] is not None else 'n/a'}",
        f"Score : {res['score']}/100 · confiance {res['confiance']}/100",
        f"Risques : {'; '.join(res['risques']) or 'aucun'}",
        f"Statut : {res['statut']}",
        str(annonce.get("url") or ""),
    ]
    return "\n".join(lignes)


def cle_annonce(annonce):
    import re
    import re as _re, unicodedata
    def normaliser(texte):
        s = unicodedata.normalize('NFKD', str(texte or ''))
        return ''.join(ch for ch in s if not unicodedata.combining(ch)).lower()
    url = str(annonce.get("url") or "").split("?")[0].rstrip("/")
    ident = url.rsplit("/", 1)[-1] if url else ""
    m = re.match(r"(\d+)", ident)
    if m:
        return "id:" + m.group(1)
    titre = normaliser(annonce.get("titre"))
    return f"t:{titre}|{annonce.get('prix')}"


def deja_notifiee(root, annonce):
    chemin = Path(root) / "rentabilite_notifiees.json"
    vus = json.loads(chemin.read_text(encoding="utf-8")) if chemin.exists() else []
    return cle_annonce(annonce) in vus


def marquer_notifiee(root, annonce):
    chemin = Path(root) / "rentabilite_notifiees.json"
    vus = json.loads(chemin.read_text(encoding="utf-8")) if chemin.exists() else []
    cle = cle_annonce(annonce)
    if cle not in vus:
        vus.append(cle)
        chemin.write_text(json.dumps(vus[-5000:]), encoding="utf-8")
    return cle


def statut_annonce(item, root=None):
    """Statut rentabilite d'une annonce iPhone, recalcule si absent."""
    rent = item.get("rentabilite")
    if isinstance(rent, dict) and rent.get("statut"):
        return rent
    prix = item.get("prix")
    try:
        prix_e = float(prix) / 100.0 if isinstance(prix, int) else float(str(prix or 0).replace(",", "."))
    except ValueError:
        prix_e = 0.0
    try:
        return evaluer(
            {"titre": item.get("titre"), "description": item.get("description") or item.get("titre"), "url": item.get("url"), "prix": prix_e},
            root=root,
            prix_euros=prix_e,
        )
    except Exception:
        return {"statut": "revue", "motifs": ["moteur indisponible"]}


def est_iphone(item):
    return str(item.get("niche") or "").lower() == "iphone" or "iphone" in str(item.get("titre") or "").lower()


def annoter_affichage(rows, root=None):
    """Copie d'affichage : un iPhone non confirme sort du flux principal.

    Ne modifie pas l'evenement stocke, donc la simulation d'achat reste possible.
    """
    sortie = []
    for row in rows or []:
        if not isinstance(row, dict) or not est_iphone(row):
            sortie.append(row)
            continue
        rent = statut_annonce(row, root)
        copie = dict(row)
        copie["rentabilite"] = rent
        copie["statut_rentabilite"] = rent.get("statut")
        if rent.get("statut") != "confirmee" and not str(copie.get("motif") or "").strip():
            prefixe = ("" if rent.get("alerte") else
                       "Revue manuelle : " if rent.get("statut") == "revue" else "Rejet rentabilite : ")
            copie["motif"] = prefixe + "; ".join(rent.get("motifs") or [])
        sortie.append(copie)
    return sortie
