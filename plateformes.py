"""Plateformes d'annonces : URL canoniques, photos et verrou anti-achat.

Module pur, sans réseau ni base. La plateforme d'une annonce se déduit
TOUJOURS de l'hôte de son URL, jamais du champ « plateforme » d'un JSON.

Le moteur d'achat ne connaît que Vinted : toute annonce Leboncoin est à acheter
à la main, jamais par l'autocop ni par l'AUTOBUY.
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

VINTED = "vinted"
LEBONCOIN = "leboncoin"
MAX_URL = 1000
MAX_PHOTOS = 8
MAX_LOCALISATION = 80
HOTES_ANNONCE_VINTED = frozenset({"www.vinted.fr", "vinted.fr"})
HOTES_ANNONCE_LEBONCOIN = frozenset({"www.leboncoin.fr", "leboncoin.fr"})
# Espaces, contrôles, guillemets, chevrons et antislash : lus différemment
# par Python et par un navigateur, donc refusés d'emblée.
RE_CARACTERE_INTERDIT = re.compile(r"[\s\x00-\x20\x7f\"'<>\\`]")
RE_CHEMIN_AD = re.compile(
    r"/ad/([a-z0-9][a-z0-9_-]{0,59})/([1-9][0-9]{0,17})(?:\.htm)?/?"
)
RE_PHOTO_HORS_PRODUIT = re.compile(r"\.svg(?:\?|$)|logo|avatar|sprite|favicon", re.I)


def _decouper(url):
    """Morceaux d'une URL HTTPS sans ambiguïté, sinon None."""
    if not isinstance(url, str) or not 0 < len(url) <= MAX_URL:
        return None
    if RE_CARACTERE_INTERDIT.search(url):
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    return parts if parts.scheme == "https" and parts.netloc else None


def _hote(url):
    """Hôte réel (sans identifiants ni port), même pour une URL douteuse."""
    try:
        return (urlsplit(str(url or "").strip()).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def est_url_vinted(url):
    """True pour une URL HTTPS dont l'hôte est exactement vinted.fr."""
    parts = _decouper(url)
    return parts is not None and parts.netloc.lower() in HOTES_ANNONCE_VINTED


def est_url_leboncoin(url):
    """True dès que l'hôte réel appartient à leboncoin.fr.

    Volontairement plus large que `canonical_leboncoin` : sert à VERROUILLER.
    """
    hote = _hote(url)
    return hote == "leboncoin.fr" or hote.endswith(".leboncoin.fr")


def plateforme_url(url):
    """« leboncoin », « vinted » ou « » (inconnue), d'après l'hôte réel."""
    if est_url_leboncoin(url):
        return LEBONCOIN
    return VINTED if est_url_vinted(url) else ""


def canonical_leboncoin(url):
    """https://www.leboncoin.fr/ad/<catégorie>/<id>, ou ValueError.

    HTTPS, hôte exact, sans identifiants ni port, ID numérique obligatoire.
    """
    parts = _decouper(url)
    m = None
    if parts is not None and parts.netloc.lower() in HOTES_ANNONCE_LEBONCOIN:
        m = RE_CHEMIN_AD.fullmatch(parts.path)
    if not m:
        raise ValueError("Lien Leboncoin invalide")
    return f"https://www.leboncoin.fr/ad/{m[1]}/{m[2]}"


def canonical_annonce(url):
    """URL canonique Vinted ou Leboncoin. La validation Vinted reste celle du Searcher."""
    if est_url_leboncoin(url):
        return canonical_leboncoin(url)
    from searcher import canonical

    return canonical(url)


def photo_leboncoin(url):
    """URL de photo HTTPS servie par leboncoin.fr ou un sous-domaine, sinon « »."""
    texte = str(url or "").strip()
    if texte.startswith("//"):
        texte = "https:" + texte
    parts = _decouper(texte)
    if parts is None:
        return ""
    hote = parts.netloc.lower()  # brut : ni identifiants ni port tolérés
    if hote != "leboncoin.fr" and not re.fullmatch(r"(?:[a-z0-9-]+\.)+leboncoin\.fr", hote):
        return ""
    return "" if RE_PHOTO_HORS_PRODUIT.search(parts.path) else texte


def photos_leboncoin(sources):
    propres = []
    for source in sources or []:
        if isinstance(source, dict):
            source = source.get("url") or source.get("src") or ""
        url = photo_leboncoin(source) if isinstance(source, str) else ""
        if url and url not in propres:
            propres.append(url)
        if len(propres) >= MAX_PHOTOS:
            break
    return propres


def texte_localisation(valeur):
    return " ".join(valeur.split())[:MAX_LOCALISATION] if isinstance(valeur, str) else ""


def verrouiller_leboncoin(item, source=None):
    """Marque et verrouille une fiche dont l'URL est chez Leboncoin.

    À rappeler après tout calcul qui repose `blocage_autocop` ou
    `decision_regle`. Une fiche Vinted ressort strictement inchangée.
    """
    if not isinstance(item, dict) or not est_url_leboncoin(item.get("url")):
        return item
    item["plateforme"] = LEBONCOIN
    item["mode_achat"] = "manuel"
    item["blocage_autocop"] = True
    item.pop("auto_eligible", None)
    if item.get("decision_regle") in ("autocop", "autobuy"):
        item["decision_regle"] = "alerte"
    lieu = texte_localisation((source if isinstance(source, dict) else item).get("localisation"))
    if lieu:
        item["localisation"] = lieu
    return item
