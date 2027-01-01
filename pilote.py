"""Pilote automatique (autocop) : budget et règles de référence, sous contrôle du propriétaire.

État persisté dans <racine>/autopilote.json. Aucune règle n'achète si le pilote
n'est pas ARMÉ explicitement, et le plafond dur du moteur reste valable.
"""
import math
import re
import unicodedata
from pathlib import Path

from fichiers import ecrire_json, lire_json

FICHIER = "autopilote.json"
BUDGET_MAX_GLOBAL = 500000  # 5 000,00 € — garde-fou anti-erreur de saisie

PAR_DEFAUT = {"budget_euros": 50.0, "arme": False, "regles": []}


def normaliser(s):
    s = unicodedata.normalize("NFKD", str(s or ""))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return s.replace("\u00a0", " ").replace("\u202f", " ").strip()


def charger(root):
    p = Path(root) / FICHIER
    try:
        etat = lire_json(p)
        if not isinstance(etat, dict):
            raise ValueError
        etat.setdefault("budget_euros", PAR_DEFAUT["budget_euros"])
        etat.setdefault("arme", False)
        etat.setdefault("regles", [])
        return etat
    except (OSError, ValueError):
        return dict(PAR_DEFAUT, regles=[])


def sauvegarder(root, etat):
    ecrire_json(Path(root) / FICHIER, etat, indent=1)


def amorcer(root, cfg):
    """Premier lancement : le budget de départ est `budget_jour`, pas 50 € d'office."""
    if (Path(root) / FICHIER).exists() or "budget_jour" not in cfg:
        return
    sauvegarder(root, dict(charger(root), budget_euros=float(str(cfg["budget_jour"]).replace(",", "."))))


def budget_centimes(etat):
    try:
        c = round(float(etat.get("budget_euros", 50)) * 100)
    except (TypeError, ValueError):
        c = 5000
    return max(100, min(c, BUDGET_MAX_GLOBAL))


def centimes(s):
    try:
        f = float(str(s).replace(",", "."))
        return int(round(f * 100))
    except (TypeError, ValueError):
        return None


MOTIF_PLAFOND_ILLISIBLE = "Plafond pilote illisible. Blocage prudent. Aucun paiement."


def plafond_illisible(etat):
    """Un plafond pilote présent doit être un nombre fini et positif ou nul.

    L'absence de la clé conserve le comportement historique (plafond de config).
    """
    if "plafond_euros" not in etat:
        return False
    try:
        f = float(str(etat["plafond_euros"]).replace(",", "."))
        if not math.isfinite(f) or f < 0:
            return True
        # Même plage que centimes() : un très grand nombre peut déborder à ×100.
        return int(round(f * 100)) < 0
    except (TypeError, ValueError, OverflowError):
        return True


def analyser_reference(texte):
    """«ddr5 ram 16go en dessous de 70€» -> règle structurée.

    Extrait capacité (go), format (dimm/sodimm) et prix maximal (marqueur
    «sous / max / moins de / inférieur à / <» ou montant suivi de €).
    """
    t = normaliser(texte)
    gos = [int(g) for g in re.findall(r"(\d{1,3})\s*(?:go|gb|g)\b", t)]
    fmt = (
        "SO-DIMM"
        if re.search(r"so[\s-]?dimm", t)
        else ("DIMM" if re.search(r"\bdimm\b|\budimm\b", t) else None)
    )
    max_c = None
    m = re.search(
        r"(?:sous|max(?:imum)?|moins de|inferieur a|max\b|<)\s*(:?\d+(?:[.,]\d{1,2})?)", t
    )
    if m:
        max_c = centimes(m.group(1))
    if max_c is None:
        m = re.search(r"(\d+(?:[.,]\d{1,2})?)\s*(?:€|eur\b|euros?\b)", t)
        if m:
            max_c = centimes(m.group(1))
    if max_c is None:
        max_c = BUDGET_MAX_GLOBAL
    # Cœur descriptif : sans la phrase de prix, sans la capacité déjà extraite
    # et sans mots-outils («dessous», «en dessous de», unités…).
    coeur = re.sub(r"(?:sous|max(?:imum)?|moins de|inferieur a)\s+\d+(?:[.,]\d{1,2})?\s*(?:€|eur\b|euros?\b)?", " ", t)
    coeur = re.sub(r"\d+(?:[.,]\d{1,2})?\s*(?:€|eur\b|euros?\b)", " ", coeur)
    coeur = re.sub(r"\b\d{1,3}\s*(?:go|gb|g)\b", " ", coeur)
    coeur = re.sub(r"\b(?:en\s+)?dessous\b|\ben?\s+dessous\b|\bmax(?:imum)?\b|\bmoins de\b|\binferieur a\b", " ", coeur)
    mots = [
        w
        for w in re.split(r"[^\w]+", coeur)
        if len(w) >= 3
        and w not in ("ddr5", "ram", "memoire", "barrette", "pour", "les", "des", "une", "octet")
    ]
    return {
        "reference": str(texte).strip(),
        "coeur": " ".join(mots),
        "go": gos[-1] if gos else None,
        "format": fmt,
        "max_centimes": max_c,
    }


def correspond(x, regle, budget_c):
    """Une annonce correspond si le cœur descriptif est couvert, capacité/format
    compatibles et prix sous le max de la règle ET du budget global."""
    niche = str(x.get("niche") or "ddr5").strip().lower()
    if niche != "ddr5":
        return False
    texte = normaliser(x.get("titre", "") + " " + x.get("description", ""))
    if "iphone" in texte:
        return False
    prix_article = x.get("prix", 10**9)
    for mot in regle.get("coeur", "").split():
        if mot not in texte:
            return False
    rg = regle.get("go")
    if rg and x.get("go") != rg:
        return False
    rf = regle.get("format")
    if rf and x.get("format") != rf:
        return False
    # Les max de règle / budget portent sur le PRIX ARTICLE (hors frais).
    # Le total livré (article + port + protection) est revérifié au checkout
    # contre le plafond livré et le budget quotidien restant.
    if prix_article > regle.get("max_centimes", 10**9):
        return False
    if prix_article > budget_c:
        return False
    try:
        from score_vendeur import autorise_achat_auto

        if not autorise_achat_auto(x):
            return False
    except Exception:
        return False
    return True


def evaluer_programmable(root, annonce, compteurs_jour=None):
    """Évalue les règles programmables (`regles_autocop.json`) si elles existent."""
    from regles_autocop import charger, charger_compteurs, evaluer_annonce_regles

    etat = charger(root)
    if etat.get("pause_urgence") or etat.get("corrompu"):
        return None
    compteurs = compteurs_jour if compteurs_jour is not None else charger_compteurs(root)
    return evaluer_annonce_regles(annonce, etat.get("regles") or [], compteurs)


def regle_programmable_ok(x, regle, budget_c):
    """Contrôle de dernière minute pour une règle programmable."""
    if not isinstance(regle, dict) or not regle.get("id"):
        return False
    niche_regle = str(regle.get("niche") or "").strip().lower()
    if niche_regle and niche_regle != "ddr5":
        return False
    niche_annonce = str((x or {}).get("niche") or "ddr5").strip().lower()
    if niche_annonce != "ddr5":
        return False
    prix = x.get("prix", 10**9)
    try:
        from searcher import prix_en_euros

        prix_e = prix_en_euros(prix, x)
    except Exception:
        try:
            prix_e = float(prix)
        except (TypeError, ValueError):
            return False
    if prix_e <= 0:
        return False
    plafond = float(regle.get("prix_max_article") or 0)
    if plafond and prix_e > plafond + 1e-9:
        return False
    if isinstance(prix, int) and prix > budget_c:
        return False
    return bool(regle.get("actif", True))
