"""Étiquettes normalisées d'un téléphone : écran, batterie, châssis, blocages, modèle…

Le titre, la description et l'état déclaré sont lus phrase par phrase. Chaque
étiquette garde l'extrait qui la justifie et une confiance entre 0 et 1. Ce qui n'est pas
écrit n'est jamais inventé : seule la batterie a une valeur « inconnue ».
Claude peut corriger ces étiquettes dans son avis ; sa correction est alors gardée.

    python etiquettes_annonce.py relancer          étiquette tout ce qui est déjà enregistré

Le dossier lu est celui du bot : « simulation » en alertes seules, « local » en mode réel.
« --dossier » en choisit un autre.

Aucun accès réseau. Le texte d'une annonce est une donnée, jamais une consigne.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
import sqlite3
import sys
import threading
import time
import unicodedata
from contextlib import closing
from pathlib import Path

LOG = logging.getLogger(__name__)
FICHIER = "avis_claude.sqlite"
SEUIL_BATTERIE = 80
EXTRAIT_MAX = 120
VERSION = 1  # à augmenter quand les règles de lecture changent : tout sera relu

# étiquette -> valeur -> libellé, de la plus grave à la moins grave
VALEURS = {
    "ecran": {"casse": "Écran cassé", "raye": "Écran rayé", "parfait": "Écran parfait état"},
    "batterie": {"a_changer": "Batterie à changer", "ok": "Batterie OK", "inconnue": "Batterie : santé inconnue"},
    "chassis": {"abime": "Châssis abîmé", "raye": "Châssis rayé", "parfait": "Châssis parfait état"},
    "face_id": {"hs": "Face ID HS"},
    "touch_id": {"hs": "Touch ID HS"},
    "camera": {"hs": "Caméra HS"},
    "icloud": {"verrouille": "iCloud verrouillé"},
    "operateur": {"bloque": "Bloqué opérateur"},
    "pieces": {"non_origine": "Pièces non d'origine"},
    "boite": {"oui": "Complet avec boîte"},
    "pour_pieces": {"oui": "Pour pièces"},
    "fonctionne": {"oui": "Fonctionne, sous le prix", "a_demander": "Sous le prix, état à demander"},
}
LIBRES = ("modele", "stockage")  # valeur en texte : « iPhone 13 Pro », « 128 Go »
ORDRE = (*LIBRES, *VALEURS)


def _propre(texte):
    """Minuscules sans accent, un caractère pour un caractère : les positions restent justes."""
    sortie = []
    for c in str(texte or "").replace("\u2019", "'").replace("\u00a0", " ").replace("\u202f", " "):
        base = unicodedata.normalize("NFKD", c)[:1].lower()
        sortie.append(base if len(base) == 1 else " ")
    return "".join(sortie)


_ORGANES = {
    "camera": r"(?:cameras?|appareils? photos?|objectifs?)(?: (?:arrieres?|avant|frontale|selfie|principale))?"
              r"|(?:vitres?|verres?|lentilles?) (?:de |d'|des )?(?:la |l')?(?:cameras?|appareil photo|objectifs?)",
    "face_id": r"face ?-?id|faceid|reconnaissance faciale",
    "touch_id": r"touch ?-?id|touchid|lecteur d'empreintes?|capteur d'empreintes?",
    "batterie": r"batteries?|batteri|battery|\bbh\b|(?:etat|capacite|sante) (?:de la batterie|maximale|max)",
    "chassis": r"(?:vitres?|faces?|coques?|glaces?|parties?|ecrans?) (?:de )?(?:arrieres?|derriere)|back (?:glass|cover|panel)|dos|chassis|chassi|contours?|cadres?|tranches?"
               r"|coque|bords?|coins?|angles?|cotes",
    "ecran": r"ecrans?|ecrant|dalles?|vitres?(?: avant)?|face avant|tactile|screen",
}
_RX_ORGANE = re.compile("|".join(rf"(?P<{nom}>\b(?:{motif})\b)" for nom, motif in _ORGANES.items()))

_NE_MARCHE_PAS = (r"ne (?:fonctionne|marche|repond|charge|s'allume|tient)(?:nt)? (?:pas|plus)|(?:fonctionne|marche|repond) (?:pas|plus)"
                  r"|non fonctionnel\w*|h\.?s\b\.?|defectueu\w*|defaillant\w*|en panne|mort[es]?\b|(?:a|ont) lache")
_A_CHANGER = r"(?:a|est a|sont a|a faire|faudra|faut|besoin d'etre|doit etre) (?:la |le |l')?(?:changer|remplacer|reparer|refaire|changee?|remplacee?)"
_BRISE = (r"cass\w+|fissur\w+|bris[ee]\w*|explos\w+|eclat\w+|fel[ee]\w*|fendu\w*|pet[ee]e?s?\b|brok?en|cracked"
          r"|toile d'araignee")
_RAYE = (r"ray[ee]\w*|rayures?|micro-?rayures?|microrayures?|griff\w+|traces?|marques?|usure|usee?s?\b|impacts?|scratch(?!-free)\w*")
_PARFAIT = (r"parfait\w*|impeccables?|nickel\w*|comme neu\w+|neuf\b|neufs\b|neuves?\b|intacts?\b|intactes?\b|excellente?s?\b"
            r"|scratch-free|aucun defaut|sans (?:aucun )?defauts?|irreprochables?|tres bon etat|tres propres?|10/10")
ETATS = {  # organe -> [(valeur, motif)], de la plus grave à la moins grave
    "ecran": [("casse", rf"{_BRISE}|{_NE_MARCHE_PAS}|{_A_CHANGER}|lignes? (?:verte|rose|blanche|noire)s?|pixels? morts?|taches?\b"),
              ("raye", _RAYE), ("parfait", _PARFAIT)],
    "chassis": [("abime", rf"{_BRISE}|{_A_CHANGER}|abim\w+|enfonc\w+|tordue?s?\b|pliee?s?\b|bosse\w*|chocs?|coups?\b"),
                ("raye", _RAYE), ("parfait", _PARFAIT)],
    "camera": [("hs", rf"{_NE_MARCHE_PAS}|{_BRISE}|{_A_CHANGER}|floues?\b|noires?\b|tache\w*")],
    "face_id": [("hs", rf"{_NE_MARCHE_PAS}|{_A_CHANGER}|desactive\w*|indisponibles?|{_BRISE}")],
    "touch_id": [("hs", rf"{_NE_MARCHE_PAS}|{_A_CHANGER}|desactive\w*|indisponibles?|{_BRISE}")],
    "batterie": [("a_changer", rf"{_NE_MARCHE_PAS}|{_A_CHANGER}|faibles?\b|fatiguee?s?|usee?s?\b|gonflee?s?|degradee?s?"
                               r"|mauvais etat|entretien|maintenance|service|se (?:vide|decharge) (?:vite|rapidement)"),
                 ("ok", r"neuves?\b|changee?s?\b|remplacee?s?\b|parfait\w*|excellente?s?\b|nickel|bon etat|tient (?:tres )?(?:bien|la charge)"
                        r"|(?:tres )?bonne\b|impeccable|\bok\b|aucun (?:souci|probleme)")],
}
ETATS = {organe: [(v, re.compile(rf"\b(?:{m})")) for v, m in etats] for organe, etats in ETATS.items()}
_RX_ETAT = {organe: re.compile("|".join(m.pattern for _, m in etats)) for organe, etats in ETATS.items()}
_TOUT_ETAT = re.compile("|".join(m.pattern for m in _RX_ETAT.values()) + r"|\bok\b|\d{2,3} ?%")

_NEG = re.compile(r"\b(?:aucune?s?|sans|absence|no|without|senza|pas|jamais|ni|zero|plus aucune?|plus de|non|rien de)\b"
                  r"(?:\s*(?:d'|(?:de|du|la|le|les|un|une|moindre|seule|etre|ete|eu|probleme|souci|micro|petite?s?|grosse?s?|gros"
                  r"|ecrans?|vitres?|dos|autres?)\b))*\s*$")
_FAUX_ORGANE = re.compile(
    r"verre trempe|(?:film|vitre|verre|coque|etui|housse)s? (?:de |d'|en )?(?:protec\w+|silicone|cuir|transparente?|magsafe)"
    r"|protege[- ]ecran|protection (?:d'|de l')?ecran|(?:avec|plus|sous|\+|une|des|mon|ma|ancienne|\d)(?: mon| ma| sa| une)?(?: ancienne)? coques?(?! arriere)|coques? (?:offerte?s?|incluse?s?|fournie?s?|neuves?|et )"
    r"|batterie externe|bon de cote|a cote|d'un cote|de mon cote|mis de cote")
_COUPE = re.compile(r"[.!?;\n()\[\]•|/*]+(?!\d)|,(?!\d)|,(?=\d+ ?go)| [-–—+]+ |\b(?P<suite>mais|sauf|hormis|excepte|a part|par contre)\b|\bsinon\b")
_ACCESSOIRE = re.compile(r"\b(?:charger|cavo|caricatore|scatola|cover|chargeur|cable|boite|ecouteurs|airpods|prise|adaptateur|etui|housse)s?\b")

_PCT = re.compile(r"(?<![\d.,])(\d{2,3})(?:[.,]\d)? ?(?:%|pour ?cent)")
_PCT_NU = re.compile(r"(?:\bbh\b|batterie|battery|capacite max\w*|sante)(?: (?:est|de|a|la|maximale|d'origine|encore))*\s*[:=]?\s*(\d{2,3})(?![\d%]| ?(?:go|gb|€|euros?|mah|cycles?|h\b|jours?|mois|ans?))")
_SANTE_SEULE = re.compile(r"\b(?:sante|capacite(?: max\w*)?)\s*[:=]?\s*(?:a |de )?(\d{2,3}) ?%")

_ICLOUD = re.compile(
    r"\b(?:bloque|verrouille|lock|locked)\w* (?:par |sur |avec |en |a cause d')?(?:l'|un |le |mon )?(?:compte )?(?:i-?cloud|apple)"
    r"|i-?cloud (?:est |encore |toujours )?(?:bloque|verrouille|lock|actif|active\b|non (?:supprime|retire|deconnecte|debloque))"
    r"|\b(?:verrouillage|verrou|blocage|bloque) (?:d'|a l'|par )?(?:activation|i-?cloud)|activation lock"
    r"|(?:mot de passe|code|identifiants?) (?:i-?cloud|apple) (?:oublie|perdu|inconnu)")
_OPERATEUR = re.compile(
    r"\b(?:bloque|verrouille|simlocke?|locke?)e?\w* (?:sur |chez |par |au reseau |a |reseau )?(?:l'|un |le )?(?:reseau |operateur )?"
    r"(?:sfr|orange|bouygues|free|sosh|red|operateur|reseau|sim)\b|\bsimlockee?\b|non desimlocke|pas desimlocke"
    r"|uniquement (?:sfr|orange|bouygues|free)\b|operateur (?:sfr|orange|bouygues|free) uniquement")
_NON_ORIGINE = re.compile(
    r"(?:non|pas|plus)(?: (?:l'|les|des|une|pieces?))*\s*(?:d')?(?:origines?\b|originale?s?\b|originaux|officiel\w*)"
    r"|pieces? (?:apple )?(?:inconnue|compatible|generique|adaptable|non reconnue)s?|aftermarket|\bincell\b"
    r"|ecran (?:compatible|generique|adaptable|copie|refait)")
_BOITE = re.compile(r"\b(?:boites?|emballage)\b(?! (?:aux lettres|postale|de protection|a lettre))")
_BOITE_SANS = re.compile(r"\b(?:sans|pas|plus|ni|manque|aucune)\b[^,;.]{0,25}\b(?:boites?|emballage)\b|\b(?:boites?|emballage)\b"
                         r" (?:non |pas |manquante|perdue|jetee|abimee uniquement)")
_POUR_PIECES = re.compile(r"\b(?:pour|en) (?:des )?pieces?\b(?! jointes?)|\bpieces? detachees?\b")
_GENERAL = re.compile(rf"\b(?:{_PARFAIT})")
_FONCTION = re.compile(r"etat (?:de marche|de fonctionnement|fonctionnel)|fonctionne|marche (?:parfait|tres bien|bien)")
_DEBUT_NIE = re.compile(r"\b(?:non|pas|jamais|aucun|sans|ni|plus)\b[^,;.]{0,18}$")


def _extrait(brut):
    texte = " ".join(str(brut).split()).strip(" ,;:-–—")
    return texte if len(texte) <= EXTRAIT_MAX else texte[: EXTRAIT_MAX - 1].rstrip() + "…"


def _morceaux(brut):
    """(texte d'origine, texte propre, suite) par bout de phrase. Un nouvel organe ouvre un nouveau bout."""
    brut = re.sub(r"\s*:\s*\n\s*", " : ", str(brut or "")[:6000])
    propre = _propre(brut)
    debut, suite, bouts = 0, False, []
    for m in [*_COUPE.finditer(propre), None]:
        fin = m.start() if m else len(propre)
        bouts.append((debut, fin, suite))
        if m:
            debut, suite = m.end(), bool(m["suite"])
    for a, b, suite in bouts:
        coupe = a
        organe = False
        for m in _RX_ORGANE.finditer(propre, a, b):
            if organe and _TOUT_ETAT.search(propre, coupe, m.start()):
                milieu = m.start()
                # « batterie ok petite rayure écran » : l'adjectif avant l'organe lui appartient.
                avant = re.search(r"(?:\bet |\bavec )?(?:(?:petite?|legere?|grosse?|micro|quelques|aucune?|sans|pas de)s? ?)*"
                                  rf"(?:{_RAYE}|{_BRISE}|chocs?|coups?)\w*(?: (?:sur|a|au|aux|de|du|d'|le|la|l'|les|un|une))*\s*$",
                                  propre[coupe:milieu])
                if avant and _TOUT_ETAT.search(propre[coupe:coupe + avant.start()]):
                    milieu = coupe + avant.start()
                yield brut[coupe:milieu], propre[coupe:milieu], suite
                coupe, suite = milieu, False
            organe = True
        if propre[coupe:b].strip():
            yield brut[coupe:b], propre[coupe:b], suite


def _pourcentage(t, organe_batterie):
    """Santé de la batterie écrite dans ce bout de phrase, ou None. Un niveau de charge ne compte pas."""
    m = _SANTE_SEULE.search(t) or (organe_batterie and (_PCT.search(t) or _PCT_NU.search(t))) or None
    if not m or re.search(r"\bcharge[er]?\b", t):
        return None
    pct = int(m[1])
    if not 40 <= pct <= 100:
        return None
    return pct - 1 if re.search(r"(?:moins de|inferieure? a|sous les?|en dessous de)\s*$", t[:m.start(1)]) else pct


def _defaut_nie(t, debut):
    return bool(_NEG.search(t[:debut]))


def _nombre(valeur):
    try:
        return float(str(valeur).replace(",", ".").replace("%", ""))
    except (TypeError, ValueError):
        return None


def est_telephone(annonce):
    from analyse_claude import pas_un_telephone
    from filtre_iphone import detecter_modele

    x = annonce or {}
    titre = str(x.get("titre") or x.get("title") or "")
    texte = f"{titre} {x.get('modele') or ''}"
    if str(x.get("niche") or "").lower() != "iphone" and "iphone" not in _propre(texte) and not detecter_modele(texte):
        return False
    return not pas_un_telephone(titre, str(x.get("description") or ""))


def lire(annonce):
    """Liste de dict(etiquette, valeur, confiance, extrait), triée comme ORDRE. Vide si ce n'est pas un téléphone."""
    from filtre_iphone import detecter_modele, detecter_stockage

    x = dict(annonce or {})
    if not est_telephone(x):
        return []
    titre = str(x.get("titre") or x.get("title") or "")
    description = str(x.get("_description_vendeur") or x.get("description") or x.get("notes") or "")
    etat = " ".join(dict.fromkeys(str(x[k]) for k in ("etat", "etat_vinted", "condition") if isinstance(x.get(k), str) and x[k]))
    vus = {}

    def noter(etiquette, valeur, confiance, extrait):
        vus.setdefault(etiquette, []).append((valeur, confiance, _extrait(extrait)))

    for source, brut in (("titre", titre), ("description", description), ("etat", etat)):
        dernier = None
        for original, t, suite in _morceaux(brut):
            _lire_morceau(original, t, source, suite and dernier, noter)
            m = _RX_ORGANE.search(_FAUX_ORGANE.sub(lambda m: " " * len(m[0]), t))
            dernier = m.lastgroup if m else (dernier if suite else None)

    pct = _nombre(x.get("batterie_pct"))
    if pct is not None and 1 <= pct <= 100 and "batterie" not in vus:
        noter("batterie", "ok" if pct >= SEUIL_BATTERIE else "a_changer", 0.9, f"santé relevée : {pct:.0f} %")

    rent = x.get("rentabilite")
    if isinstance(rent, dict) and rent.get("alerte") == "fonctionne":
        noter("fonctionne", "oui", 0.9, "annoncé en état de marche, marge du calibrage atteinte")
    elif isinstance(rent, dict) and rent.get("alerte") == "etat_a_demander":
        noter("fonctionne", "a_demander", 0.6, "annoncé en bon état, sans dire qu'il fonctionne")

    for source in (x.get("modele"), titre, description[:400]):
        modele = detecter_modele(str(source or ""))
        if modele:
            noter("modele", modele, 0.95 if source != description[:400] else 0.6, source)
            break
    go = _nombre(x.get("go")) or _nombre(re.sub(r"(?i)\s*(?:go|gb)\b", "", str(x.get("stockage") or "")))
    for source, valeur in ((f"{go:.0f} Go" if go else "", int(go or 0)), (titre, detecter_stockage(titre)),
                           (description, detecter_stockage(description))):
        if valeur in (64, 128, 256, 512, 1024):
            noter("stockage", f"{valeur} Go" if valeur < 1024 else "1 To", 0.95, source)
            break

    sortie = []
    for etiquette in ORDRE:
        choix = vus.get(etiquette)
        if not choix:
            if etiquette == "batterie":
                sortie.append(dict(etiquette="batterie", valeur="inconnue", confiance=1.0, extrait=""))
            continue
        if etiquette in LIBRES:
            valeur, confiance, extrait = choix[0]
        else:
            rang = list(VALEURS[etiquette])
            # Le plus grave l'emporte ; une contradiction fait baisser la confiance.
            valeur, confiance, extrait = min(choix, key=lambda c: (rang.index(c[0]), -c[1]))
            if len({c[0] for c in choix if c[1] >= 0.6}) > 1:
                confiance = min(confiance, 0.6)
        sortie.append(dict(etiquette=etiquette, valeur=valeur, confiance=round(confiance, 2), extrait=extrait))
    return sortie


def _lire_morceau(original, t, source, herite, noter):
    bonus = 0.9 if source != "etat" else 0.7
    masque = _FAUX_ORGANE.sub(lambda m: " " * len(m[0]), t)
    organes = list(dict.fromkeys(m.lastgroup for m in _RX_ORGANE.finditer(masque)))
    if "camera" in organes and "chassis" in organes and re.search(r"cameras? arrieres?", masque):
        organes.remove("chassis")
    if "ecran" in organes and "chassis" in organes and not re.search(r"ecran(?! arriere)|dalle|tactile|(?:vitre|face) avant", masque):
        organes.remove("ecran")  # « face arrière : la vitre est fissurée »
    if not organes and herite and not masque.strip().startswith("livr"):
        organes = [herite]

    pct = _pourcentage(t, "batterie" in organes)
    if pct is not None:
        noter("batterie", "ok" if pct >= SEUIL_BATTERIE else "a_changer", 0.95, original)
    for organe in organes:
        if organe == "batterie" and pct is not None:
            continue
        # « plus de Face ID », « sans Face ID » : l'organe lui-même manque.
        if organe in ("face_id", "touch_id") and re.search(
                rf"\b(?:plus de|sans|pas de|perte du?|perdu le) (?:{_ORGANES[organe]})", masque):
            noter(organe, "hs", 0.9, original)
            continue
        for valeur, motif in ETATS[organe]:
            m = motif.search(masque)
            if not m:
                continue
            bon = valeur in ("parfait", "ok")
            if _defaut_nie(masque, m.start()):
                # « aucune rayure sur l'écran » vaut un écran parfait ; « pas parfait » ne dit rien de sûr.
                if valeur == "raye":
                    noter(organe, "parfait", 0.8, original)
                    break
                if bon:
                    break
                continue
            if valeur == "parfait" and _FONCTION.search(masque):
                break
            noter(organe, valeur, bonus if not bon else bonus - 0.1, original)
            break

    if not organes and not _ACCESSOIRE.search(t) and "coque" not in t.replace("sous coque", ""):
        m = re.search(rf"\b(?:{_RAYE})", masque)
        if m and re.search(r"\b(?:rayures?|micro-?rayures?|traces? d'us|usure|marques? d'us|raye)", masque):
            if _defaut_nie(masque, m.start()):
                noter("ecran", "parfait", 0.6, original)
                noter("chassis", "parfait", 0.6, original)
            else:
                noter("chassis", "raye", 0.5, original)  # le vendeur ne dit pas où
        elif _GENERAL.search(masque) and not _FONCTION.search(masque) and not re.search(r"\b(?:pas|presque|sauf) ", masque):
            if re.search(r"\betat\b|comme neu|impeccable|nickel|aucun defaut|sans (?:aucun )?defaut", masque) or source == "etat":
                if "tres bon etat" not in masque:
                    noter("ecran", "parfait", 0.5, original)
                    noter("chassis", "parfait", 0.5, original)

    for etiquette, valeur, motif in (("icloud", "verrouille", _ICLOUD), ("operateur", "bloque", _OPERATEUR),
                                     ("pour_pieces", "oui", _POUR_PIECES)):
        m = motif.search(t)
        if m and not _DEBUT_NIE.search(t[:m.start()]) and not re.search(r"\b(?:debloque|desimlocke)\w*\s*$", t[:m.start()]):
            noter(etiquette, valeur, bonus, original)
    m = _NON_ORIGINE.search(t)
    if m and not _ACCESSOIRE.search(t) and not re.search(r"\b(?:aucune?|sans|jamais)\b[^,;.]{0,18}$", t[:m.start()]):
        noter("pieces", "non_origine", bonus, original)
    if _BOITE.search(t) and not _BOITE_SANS.search(t):
        noter("boite", "oui", bonus, original)


def libelle(e):
    """« Batterie à changer », « iPhone 13 Pro »… Une valeur inconnue du module est rendue telle quelle."""
    return VALEURS.get(e["etiquette"], {}).get(e["valeur"], str(e["valeur"]))


def resume(annonce=None, etiquettes=None, limite=400):
    """Ligne courte pour Discord, sans le modèle ni le stockage, déjà dans le titre."""
    liste = lire(annonce) if etiquettes is None else etiquettes
    return " · ".join(libelle(e) for e in liste if e["etiquette"] not in LIBRES)[:limite]


def valider(liste):
    """Corrections de Claude : [{etiquette, valeur, extrait?}]. ValueError si une valeur n'existe pas."""
    if not isinstance(liste, (list, tuple)):
        raise ValueError("etiquettes : liste attendue")
    propres = {}
    for e in liste:
        nom = e.get("etiquette") if isinstance(e, dict) else None
        valeur = " ".join(str(e.get("valeur") or "").split())[:60] if nom else ""
        if not valeur or not (nom in LIBRES or valeur in VALEURS.get(nom, {})):
            raise ValueError(f"étiquette inconnue : {nom} = {valeur}")
        propres[nom] = dict(etiquette=nom, valeur=valeur, confiance=0.95, extrait=_extrait(e.get("extrait") or "vu par Claude"))
    return list(propres.values())


# ---------------------------------------------------------------- Table


def _base(root):
    db = sqlite3.connect(Path(root) / FICHIER, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE IF NOT EXISTS etiquettes_annonce("
               "cle TEXT, etiquette TEXT, valeur TEXT, confiance REAL, extrait TEXT, origine TEXT, maj_at REAL, "
               "PRIMARY KEY(cle, etiquette))")
    db.execute("CREATE TABLE IF NOT EXISTS etiquettes_lues(cle TEXT PRIMARY KEY, empreinte TEXT)")
    return db


def _ranger(db, cle, liste, origine, ts):
    if origine == "texte":  # une nouvelle lecture du texte n'efface jamais une correction de Claude
        db.execute("DELETE FROM etiquettes_annonce WHERE cle=? AND origine='texte'", (cle,))
    db.executemany(
        f"INSERT OR {'IGNORE' if origine == 'texte' else 'REPLACE'} INTO etiquettes_annonce VALUES(?,?,?,?,?,?,?)",
        [(cle, e["etiquette"], e["valeur"], e["confiance"], e["extrait"], origine, ts) for e in liste])


def enregistrer(root, cle, liste, origine="texte", maintenant=None):
    with closing(_base(root)) as db, db:
        _ranger(db, cle, liste, origine, time.time() if maintenant is None else maintenant)


def de(root, cle):
    """Étiquettes enregistrées pour cette annonce, dans l'ordre d'affichage."""
    if not (Path(root) / FICHIER).exists():
        return []
    with closing(_base(root)) as db:
        lignes = [dict(r) for r in db.execute(
            "SELECT etiquette,valeur,confiance,extrait,origine FROM etiquettes_annonce WHERE cle=?", (cle,))]
    return sorted(lignes, key=lambda e: ORDRE.index(e["etiquette"]) if e["etiquette"] in ORDRE else 99)


def _tables(chemin, *noms):
    """Lignes des tables demandées, en lecture seule. Une base absente ou abîmée est sautée."""
    if not chemin.is_file():
        return
    try:
        with closing(sqlite3.connect(chemin.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            presentes = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for nom in noms:
                if nom in presentes:
                    for r in db.execute(f'SELECT * FROM "{nom}"'):
                        yield nom, dict(r)
    except sqlite3.Error as exc:
        LOG.warning("%s illisible (%s)", chemin.name, type(exc).__name__)


def _fiches(root):
    """(clé, fiche) de tout ce qui est enregistré : annonces, pépites, boîte Leboncoin, stock et atelier."""
    from avis_claude import cle_annonce

    root = Path(root)
    annonces = {}

    def ajouter(url, fiche):
        cle = cle_annonce(url)
        if not cle:
            return
        base = annonces.setdefault(cle, {})
        for k, v in fiche.items():
            if v in (None, "", [], {}):
                continue
            # La plus longue description est la plus complète ; pour le reste, la dernière valeur.
            if k != "description" or len(str(v)) >= len(str(base.get(k) or "")):
                base[k] = v

    def contenu(texte):
        try:
            d = json.loads(texte or "{}")
        except (TypeError, ValueError):
            return {}
        return d if isinstance(d, dict) else {}

    for _, r in _tables(root / "crm.sqlite", "flux_annonces"):
        ajouter(r.get("url"), dict(titre=r.get("titre"), niche=r.get("niche"), go=r.get("go")))
    for nom, r in _tables(root / "ram.sqlite", "events", "inbox_lbc"):
        ajouter(r.get("url"), contenu(r.get("data" if nom == "events" else "donnees")))
    for _, r in _tables(root / FICHIER, "avis"):
        d = contenu(r.get("donnees"))
        ajouter(d.get("url"), d)
    yield from annonces.items()
    for _, r in _tables(root / "crm.sqlite", "inventaire"):  # le stock et l'atelier partagent ce numéro
        origine = annonces.get(cle_annonce(r.get("url")), {})
        yield f"stock:{r['id']}", dict(
            niche=r.get("niche"), titre=r.get("titre") or origine.get("titre"),
            description=". ".join(t for t in (r.get("notes"), origine.get("description")) if t))


def _empreinte(fiche):
    utile = {k: fiche.get(k) for k in ("titre", "title", "description", "_description_vendeur", "notes", "etat", "etat_vinted",
                                       "condition", "modele", "stockage", "go", "batterie_pct", "niche")}
    texte = json.dumps([VERSION, utile], sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(texte.encode("utf-8")).hexdigest()


def relancer(root, tout=True, pause_s=0, maintenant=None):
    """Relit ce qui est déjà enregistré. Renvoie (téléphones étiquetés, fiches lues).

    ``tout=False`` saute les fiches dont le texte n'a pas changé depuis la dernière lecture.
    ``pause_s`` laisse respirer le CRM entre deux fiches quand la lecture se fait en arrière-plan.
    """
    ts = time.time() if maintenant is None else maintenant
    with closing(_base(root)) as db:
        connues = {} if tout else dict(db.execute("SELECT cle, empreinte FROM etiquettes_lues").fetchall())
    fiches = []
    for cle, x in _fiches(root):
        empreinte = _empreinte(x)
        if connues.get(cle) != empreinte:
            fiches.append((cle, lire(x), empreinte))
            time.sleep(pause_s)
    with closing(_base(root)) as db, db:
        for cle, liste, empreinte in fiches:
            _ranger(db, cle, liste, "texte", ts)
            db.execute("INSERT OR REPLACE INTO etiquettes_lues VALUES(?,?)", (cle, empreinte))
    return sum(bool(liste) for _, liste, _ in fiches), len(fiches)


_EN_COURS = threading.Lock()
_DERNIERE = {}
PAUSE_S = 300


def completer_en_fond(root, maintenant=None):
    """Étiquette les nouvelles fiches sans faire attendre la page, toutes les 5 minutes au plus.

    Renvoie True tant que la lecture est en cours.
    """
    ts = time.monotonic() if maintenant is None else maintenant
    cle = str(Path(root).resolve())
    if ts - _DERNIERE.get(cle, ts - PAUSE_S) < PAUSE_S or not _EN_COURS.acquire(blocking=False):
        return _EN_COURS.locked()
    _DERNIERE[cle] = ts

    def travail():
        try:
            relancer(root, tout=False, pause_s=0.005)
        except Exception as exc:
            LOG.warning("Étiquettes non complétées (%s)", type(exc).__name__)
        finally:
            _EN_COURS.release()

    threading.Thread(target=travail, name="etiquettes", daemon=True).start()
    return True


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="Étiquettes des annonces enregistrées, sans accès à Internet")
    p.add_argument("action", choices=("relancer",))
    p.add_argument("--dossier")
    args = p.parse_args(argv)
    from avis_claude import dossier_du_bot

    args.dossier = args.dossier or dossier_du_bot()
    faits, lus = relancer(args.dossier)
    print(f"{faits} téléphones étiquetés sur {lus} fiches enregistrées dans {args.dossier}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
