"""Calibrage de l'autobuy / autocop Vinted (DDR5 16 Go et iPhone 11-15).

Une seule table de reference (calibrage_autobuy.json) donne, pour chaque
modele, le prix de revente realiste (vendre vite), les couts de reparation
par panne (grille unique couts_reparation), les frais d'achat et la marge
nette cible. Le prix d'achat maximum en decoule :

    prix_max = revente - reparation - frais - marge_cible

Ce module ne paie rien et n'arme rien : il repond seulement si une annonce
respecte le calibrage. Les verrous existants (simulation, armement, quota
2/jour, budget, anti-pieges, verrou DDR5 < 50 EUR) restent prioritaires.
"""
from __future__ import annotations

import json
import math
import re
import unicodedata
from pathlib import Path

import couts_reparation

FICHIER = "calibrage_autobuy.json"

DEFAUTS_CALIBRES = (
    "ecran_casse",
    "batterie_faible",
    "dos_casse",
    "camera_hs",
    "connecteur_charge",
    "cosmetique",
    "ecran_non_officiel",
)

DEFAUTS_JSON = {
    "version": 1,
    "source_revente": "neufouoccasion.fr, releve du 1er janvier 2027 (annonces Leboncoin) : prix vendre vite, plus bas que le prix median demande.",
    "frais_achat_euros": 8.0,
    "prix_plancher_iphone_euros": 15.0,
    "iphone": {
        "marge_cible_euros": {
            "defaut": 40.0,
            "iPhone 11": 30.0,
            "iPhone 11 Pro": 30.0,
            "iPhone 11 Pro Max": 30.0,
        },
        "revente_rapide_euros": {
            "iPhone 11": 100.0,
            "iPhone 11 Pro": 130.0,
            "iPhone 11 Pro Max": 150.0,
            "iPhone 12": 130.0,
            "iPhone 12 mini": 120.0,
            "iPhone 12 Pro": 185.0,
            "iPhone 12 Pro Max": 210.0,
            "iPhone 13": 200.0,
            "iPhone 13 mini": 180.0,
            "iPhone 13 Pro": 265.0,
            "iPhone 13 Pro Max": 300.0,
            "iPhone 14": 250.0,
            "iPhone 14 Plus": 280.0,
            "iPhone 14 Pro": 340.0,
            "iPhone 14 Pro Max": 390.0,
            "iPhone 15": 345.0,
            "iPhone 15 Plus": 380.0,
            "iPhone 15 Pro": 450.0,
            "iPhone 15 Pro Max": 536.0,
        },
        "bonus_stockage_euros": {"128": 15.0, "256": 35.0, "512": 60.0, "1024": 90.0},
        "decote_panne_supplementaire_euros": 10.0,
    },
    "ddr5": {
        "source_revente": "flipdeal.fr, cote occasion janvier 2027 : DDR5 16 Go mediane 190 EUR, bon prix sous 155 EUR ; DDR5 32 Go mediane 386 EUR.",
        "16": {
            "revente_prudente_euros": 150.0,
            "frais_achat_euros": 8.0,
            "marge_cible_euros": 40.0,
            "prix_max_article_euros": 50.0,
            "prix_plancher_euros": 10.0,
        },
        "32": {
            "revente_prudente_euros": 290.0,
            "frais_achat_euros": 8.0,
            "marge_cible_euros": 40.0,
            "prix_max_article_euros": 50.0,
            "prix_plancher_euros": 10.0,
        },
    },
}


def _norm(texte):
    t = unicodedata.normalize("NFKD", str(texte or ""))
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    return t.replace("\u2019", "'")


class CalibrageInvalide(ValueError):
    """Fichier de calibrage present mais inutilisable : l'achat auto doit etre refuse."""


def _nombre_calibrage(valeur, chemin):
    if isinstance(valeur, bool) or not isinstance(valeur, (int, float)):
        raise CalibrageInvalide("valeur non numerique : " + chemin)
    nombre = float(valeur)
    if not math.isfinite(nombre) or nombre < 0:
        raise CalibrageInvalide("valeur non finie ou negative : " + chemin)
    return nombre


def _valider_calibrage(data):
    _nombre_calibrage(data.get("frais_achat_euros"), "frais_achat_euros")
    _nombre_calibrage(data.get("prix_plancher_iphone_euros"), "prix_plancher_iphone_euros")
    iphone = data.get("iphone")
    if not isinstance(iphone, dict):
        raise CalibrageInvalide("bloc iphone invalide")
    for cle in ("marge_cible_euros", "revente_rapide_euros", "bonus_stockage_euros"):
        bloc = iphone.get(cle)
        if not isinstance(bloc, dict):
            raise CalibrageInvalide("bloc iphone." + cle + " invalide")
        for nom, valeur in bloc.items():
            _nombre_calibrage(valeur, "iphone." + cle + "." + str(nom))
    _nombre_calibrage(iphone.get("decote_panne_supplementaire_euros"), "iphone.decote_panne_supplementaire_euros")
    ddr5 = data.get("ddr5")
    if not isinstance(ddr5, dict):
        raise CalibrageInvalide("bloc ddr5 invalide")
    for capacite in ("16", "32"):
        ligne = ddr5.get(capacite)
        if not isinstance(ligne, dict):
            raise CalibrageInvalide("bloc ddr5." + capacite + " invalide")
        for cle in (
            "revente_prudente_euros",
            "frais_achat_euros",
            "marge_cible_euros",
            "prix_max_article_euros",
            "prix_plancher_euros",
        ):
            _nombre_calibrage(ligne.get(cle), "ddr5." + capacite + "." + cle)
    return data


def charger(root=None):
    """Charge le calibrage.

    Fichier absent : valeurs par defaut calibrees.
    Fichier present mais illisible, mal forme, racine non objet, ou prix/seuil
    non fini, negatif ou non numerique : leve CalibrageInvalide. Le chemin
    d'achat traite cette erreur comme un refus (fail-closed), pour ne jamais
    retomber sur un plafond par defaut plus large que celui configure.
    """
    data = json.loads(json.dumps(DEFAUTS_JSON))
    if root is None:
        return _valider_calibrage(data)
    chemin = Path(root) / FICHIER
    if not chemin.exists() and not chemin.is_symlink():
        return _valider_calibrage(data)
    try:
        texte = chemin.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise CalibrageInvalide("calibrage illisible") from exc
    try:
        lu = json.loads(texte)
    except ValueError as exc:
        raise CalibrageInvalide("calibrage mal forme") from exc
    if not isinstance(lu, dict):
        raise CalibrageInvalide("racine du calibrage invalide")
    for cle in ("frais_achat_euros", "prix_plancher_iphone_euros"):
        if cle in lu:
            data[cle] = lu[cle]
    for bloc in ("iphone", "ddr5"):
        if bloc not in lu:
            continue
        if not isinstance(lu[bloc], dict):
            raise CalibrageInvalide("bloc " + bloc + " invalide")
        for k, v in lu[bloc].items():
            if isinstance(v, dict) and isinstance(data[bloc].get(k), dict):
                data[bloc][k].update(v)
            else:
                data[bloc][k] = v
    return _valider_calibrage(data)


def _canon(modele, table):
    n = " ".join(_norm(modele).split())
    for nom in table:
        if " ".join(_norm(nom).split()) == n:
            return nom
    return None


def marge_cible(modele, cfg=None):
    cfg = cfg or DEFAUTS_JSON
    table = cfg["iphone"]["marge_cible_euros"]
    nom = _canon(modele, cfg["iphone"]["revente_rapide_euros"])
    return float(table.get(nom, table.get("defaut", 40.0)))


def revente_iphone(modele, stockage_go=0, cfg=None):
    cfg = cfg or DEFAUTS_JSON
    table = cfg["iphone"]["revente_rapide_euros"]
    nom = _canon(modele, table)
    if nom is None:
        return None
    from filtre_iphone import REVENTE

    base = float(table[nom])
    plancher = int((REVENTE.get(nom) or {}).get("stockage") or 64)
    try:
        stockage_go = int(stockage_go or 0)
    except (TypeError, ValueError):
        stockage_go = 0
    bonus = 0.0
    if stockage_go and stockage_go > plancher:
        bonus = float(cfg["iphone"]["bonus_stockage_euros"].get(str(stockage_go), 0.0))
    return round(base + bonus, 2)


def cout_reparations(modele, defauts, cfg=None):
    cfg = cfg or DEFAUTS_JSON
    nom = couts_reparation.modele_ou_defaut(modele)
    total = 0.0
    vus = []
    for d in defauts or []:
        d = str(d or "").strip().lower()
        if not d or d in vus:
            continue
        if d not in DEFAUTS_CALIBRES:
            return None
        vus.append(d)
        total += float(couts_reparation.prix_piece(nom, d))
    pannes = [d for d in vus if d != "cosmetique"]
    if len(pannes) > 1:
        total += float(cfg["iphone"].get("decote_panne_supplementaire_euros", 10.0)) * (len(pannes) - 1)
    return round(total, 2)


def prix_max_iphone(modele, defauts=(), stockage_go=0, cfg=None):
    cfg = cfg or DEFAUTS_JSON
    revente = revente_iphone(modele, stockage_go, cfg)
    if revente is None:
        return None
    cout = cout_reparations(modele, defauts, cfg)
    if cout is None:
        return None
    brut = revente - cout - float(cfg["frais_achat_euros"]) - marge_cible(modele, cfg)
    return float(max(0, math.floor(brut)))


def prix_max_ddr5(go, cfg=None):
    cfg = cfg or DEFAUTS_JSON
    try:
        cle = str(int(go or 0))
    except (TypeError, ValueError):
        return None
    ligne = cfg["ddr5"].get(cle)
    if not isinstance(ligne, dict):
        return None
    calcule = float(ligne["revente_prudente_euros"]) - float(ligne["frais_achat_euros"]) - float(ligne["marge_cible_euros"])
    return float(max(0, min(math.floor(calcule), float(ligne["prix_max_article_euros"]))))


def _prix_euros(item):
    prix = item.get("prix")
    try:
        from searcher import prix_en_euros

        return float(prix_en_euros(prix, item))
    except Exception:
        try:
            return float(prix)
        except (TypeError, ValueError):
            return 0.0


def evaluer_iphone(item, cfg=None):
    cfg = cfg or DEFAUTS_JSON
    from filtre_iphone import analyser_iphone

    titre = str(item.get("titre") or "")
    desc = str(item.get("description") or "")
    prix = _prix_euros(item)
    fiche = analyser_iphone(titre, desc, prix=prix)
    modele = fiche.get("modele")
    defauts = list(fiche.get("defauts") or [])
    res = dict(ok=False, niche="iphone", modele=modele, defauts=defauts, prix=prix, prix_max=None, marge_cible=None, raison="")
    if item.get("motif"):
        res["raison"] = "annonce deja ecartee : " + str(item.get("motif"))
        return res
    if fiche.get("red_flags"):
        res["raison"] = "red flags : " + ", ".join(fiche["red_flags"])
        return res
    try:
        from analyse_claude import pas_un_telephone

        if pas_un_telephone(titre, desc):
            res["raison"] = "accessoire ou objet qui n'est pas un telephone"
            return res
    except Exception:
        res["raison"] = "detection d'accessoire indisponible"
        return res
    if not defauts:
        # Niche iPhone = téléphones cassés / réparables. Un iPhone propre reste
        # en achat manuel : l'autobuy calibré ne vise que les défauts réparables.
        res["raison"] = "iPhone sans defaut reparable : hors calibrage autobuy"
        return res
    if not modele:
        res["raison"] = "modele ambigu"
        return res
    if fiche.get("pour_pieces"):
        res["raison"] = "vendu pour pieces"
        return res
    lecture = fiche.get("lecture") or {}
    if fiche.get("vague") and lecture.get("verdict") != "ok":
        res["raison"] = "description trop vague"
        return res
    prix_max = prix_max_iphone(modele, defauts, fiche.get("stockage_go") or 0, cfg)
    res["prix_max"] = prix_max
    res["marge_cible"] = marge_cible(modele, cfg)
    if prix_max is None:
        res["raison"] = "modele ou defaut non calibre"
        return res
    if not math.isfinite(prix):
        res["raison"] = "prix annonce non fini"
        return res
    if prix < float(cfg.get("prix_plancher_iphone_euros", 15.0)):
        res["raison"] = "prix trop bas pour un telephone"
        return res
    if prix > prix_max:
        res["raison"] = "prix %.2f EUR au-dessus du prix max calibre %.0f EUR" % (prix, prix_max)
        return res
    res["ok"] = True
    res["raison"] = "calibrage respecte"
    return res


_PIEGES_DDR5 = re.compile(
    r"\b(?:onboard|soudee?s?|solo scatola|scatola vuota|boite vide|boite seule|seulement la boite|"
    r"only box|box only|empty box|nur verpackung|nur karton|solo caja|caja vacia|pour pieces|"
    r"non testee?|non funzionante|ne fonctionne pas|defective|defekt)\b"
)
_DOUTES_FICHE = {"phrase \u00e0 v\u00e9rifier", "rien ne dit que \u00e7a marche"}


def evaluer_ddr5(item, cfg=None):
    cfg = cfg or DEFAUTS_JSON
    prix = _prix_euros(item)
    try:
        go = int(item.get("go") or 0)
    except (TypeError, ValueError):
        go = 0
    res = dict(ok=False, niche="ddr5", go=go, prix=prix, prix_max=None, raison="")
    if item.get("motif"):
        res["raison"] = "annonce deja ecartee : " + str(item.get("motif"))
        return res
    texte = _norm(str(item.get("titre") or "") + " " + str(item.get("description") or ""))
    if not re.search(r"\bddr\s?5\b|\bpc5\b", texte):
        res["raison"] = "pas une DDR5"
        return res
    if _PIEGES_DDR5.search(texte):
        res["raison"] = "piege DDR5 (boite seule, memoire soudee, HS)"
        return res
    prix_max = prix_max_ddr5(go, cfg)
    res["prix_max"] = prix_max
    if prix_max is None:
        res["raison"] = "capacite DDR5 hors calibrage"
        return res
    ligne = cfg["ddr5"][str(go)]
    if not math.isfinite(prix):
        res["raison"] = "prix annonce non fini"
        return res
    if prix < float(ligne.get("prix_plancher_euros", 10.0)):
        res["raison"] = "prix trop bas : annonce suspecte"
        return res
    if prix > prix_max:
        res["raison"] = "prix %.2f EUR au-dessus du prix max calibre %.0f EUR" % (prix, prix_max)
        return res
    res["ok"] = True
    res["raison"] = "calibrage respecte"
    return res


def evaluer(item, cfg=None):
    from achat import niche_annonce_autocop

    if niche_annonce_autocop(item) == "iphone":
        return evaluer_iphone(item, cfg)
    return evaluer_ddr5(item, cfg)


def doute_fiche_technique_ddr5(item, cfg=None):
    cfg = cfg or DEFAUTS_JSON
    if not item.get("doute_description"):
        return False
    if item.get("motif") or item.get("confirmation_manuelle_vendeur") or item.get("paiement_hors_vinted"):
        return False
    # Un blocage vendeur (score suspect, scoring indisponible) n'est jamais levé.
    if str(item.get("motif_vendeur") or "").strip() or str(item.get("niveau_vendeur") or "").strip().lower() == "suspect":
        return False
    if item.get("blocage_autocop") and not item.get("doute_description"):
        return False
    if not evaluer_ddr5(item, cfg)["ok"]:
        return False
    try:
        from lecture_description import lire

        lecture = lire(str(item.get("titre") or ""), str(item.get("description") or ""), "ddr5")
    except Exception:
        return False
    if lecture.get("verdict") != "doute" or lecture.get("refus"):
        return False
    raisons = {str(d.get("raison") or "") for d in lecture.get("doutes") or []}
    if not raisons or not raisons <= _DOUTES_FICHE:
        return False
    texte = _norm(str(item.get("titre") or "") + " " + str(item.get("description") or ""))
    if not re.search(r"\b(?:16|32)\s*(?:gb|go)\b", texte):
        return False
    if not re.search(r"\b\d{4}\s*(?:mhz|mt/?s)\b|\bpc5\b", texte):
        return False
    return True


def lever_doute_fiche_technique(item, root=None):
    if not isinstance(item, dict):
        return item
    try:
        calibrage = charger(root)
    except Exception:
        # Calibrage local indisponible : conserver le doute et le blocage.
        return item
    if doute_fiche_technique_ddr5(item, calibrage):
        item["blocage_autocop"] = False
        item["doute_description"] = False
        item["calibrage_doute_leve"] = "fiche technique DDR5 claire sous le prix max calibre"
    return item


def motif_refus_calibrage(item, root=None):
    # iPhone : le calibrage est un plafond supplementaire seulement si l'annonce
    # a deja passe les filtres. DDR5 : idem.
    res = evaluer(item, charger(root))
    if res["ok"]:
        return ""
    return "Calibrage autobuy : " + res["raison"]
