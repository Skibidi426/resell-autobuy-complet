"""Scraper Leboncoin direct — strictement limité aux 6 modèles iPhone 13 / 14.

Complète la veille ChatGPT × Leboncoin (veille_watchdog.py, inbox_chatgpt_lbc/,
/api/leboncoin/*, #veille-chatgpt-lbc) sans jamais toucher au profil Edge personnel
ni au profil Edge-Recherche : profil persistant dédié Edge-Leboncoin uniquement.

Règles absolues :
- Exactement 6 modèles : iPhone 13, 13 Pro, 13 Pro Max, 14, 14 Pro, 14 Pro Max.
  Exclusion stricte de mini, Plus, 11, 12, 15, 16, SE, accessoires et coques.
- Cadence lente et humaine : 1 recherche par modèle toutes les 10 à 20 min avec
  jitter, peu de pages, plafond quotidien de requêtes, pause nocturne Europe/Paris
  et backoff exponentiel sur erreur. Désactivé par défaut (lbc_scraper_actif = false).
- Sur CAPTCHA, DataDome, mur de connexion, 403 ou 429 : arrêt immédiat, pause longue
  persistée sur disque, et envoi d'UN seul MP Discord au propriétaire. Aucun
  contournement anti-bot, aucun mot de passe ni cookie dans git.
- Leboncoin = alertes et achat manuel uniquement : aucun chemin d'autobuy.

Commandes :
    python scraper_leboncoin.py --connexion          ouvre Edge-Leboncoin pour connexion manuelle
    python scraper_leboncoin.py --once               exécute une passe (1 modèle)
    python scraper_leboncoin.py --loop               boucle supervisée (ou via veille_watchdog)
    python scraper_leboncoin.py --fichier page.html  importe un fichier HTML/JSON local
    python scraper_leboncoin.py --reprendre          lève manuellement la pause de blocage
    python scraper_leboncoin.py --statut             affiche le statut JSON courant
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import random
import re
import sqlite3
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

import filtre_iphone
import leboncoin_searcher as lbc
from fiscalite_resell import FUSEAU
from plateformes import canonical_leboncoin, photos_leboncoin, verrouiller_leboncoin
from searcher import ROOT, config, database, ingest

LOG = logging.getLogger("scraper_leboncoin")

SITE = "https://www.leboncoin.fr"
URL_CONNEXION = "https://www.leboncoin.fr/compte/part/mes-annonces"
SOURCE_COLLECTE = "lbc_scraper_direct"
FICHIER_ETAT = "lbc_scraper_etat.json"
FICHIER_STOP = "lbc_scraper.stop"
HEARTBEAT_TIMEOUT_S = 180.0
OWNER_ID_DEFAUT = 891710592568676402
CANAL_DISCORD_DEFAUT = "veille-chatgpt-lbc"
CANAUX_DISCORD_REPLI = ("veille-chatgpt-lbc", "veille-leboncoin", "chatgpt-lbc")

# Exactement 6 modèles cibles — rien d'autre.
MODELES_CIBLES: tuple[str, ...] = (
    "iPhone 13",
    "iPhone 13 Pro",
    "iPhone 13 Pro Max",
    "iPhone 14",
    "iPhone 14 Pro",
    "iPhone 14 Pro Max",
)

REQUETES_MODELES: dict[str, str] = {
    "iPhone 13": "iphone 13",
    "iPhone 13 Pro": "iphone 13 pro",
    "iPhone 13 Pro Max": "iphone 13 pro max",
    "iPhone 14": "iphone 14",
    "iPhone 14 Pro": "iphone 14 pro",
    "iPhone 14 Pro Max": "iphone 14 pro max",
}

# Valeurs par défaut sûres (toutes surchargeables dans config.toml).
DEFAUTS: dict[str, object] = {
    "lbc_scraper_actif": False,
    "lbc_intervalle_modele_min_s": 600,
    "lbc_intervalle_modele_max_s": 1200,
    "lbc_max_pages_par_modele": 1,
    "lbc_max_requetes_jour": 120,
    "lbc_pause_nuit": True,
    "lbc_nuit_debut_h": 23,
    "lbc_nuit_fin_h": 7,
    "lbc_backoff_base_s": 120,
    "lbc_backoff_max_s": 3600,
    "lbc_pause_blocage_s": 7200,
    "lbc_prix_min_euros": 40,
    "lbc_canal_discord": CANAL_DISCORD_DEFAUT,
}

_TZ_PARIS = FUSEAU  # heure de Paris même sans tzdata (Windows)

# Filtres stricts : exclusion accessoires / coques / boîtes / modèles hors cible.
_RE_ACCESSOIRE = re.compile(
    r"\b(?:"
    r"coques?|housses?|etuis?|étuis?|bumper|verres?\s+trempes?|verres?\s+de\s+protection|"
    r"films?\s+(?:de\s+)?protection|hydrogel|protections?\s+(?:ecran|écran|camera|caméra|lentille)|"
    r"cables?|câbles?|chargeurs?|adaptateurs?|magsafe\s+(?:charger|chargeur|coque|support|batterie\s+externe)|"
    r"boites?\s+vides?|boîtes?\s+vides?|emballages?\s+vides?|ecouteurs?|écouteurs?|airpods|"
    r"supports?\s+(?:voiture|bureau|velo|vélo|moto|telephone|téléphone)|"
    r"tr[ée]pied|stabilisateur|brassard|pochette|dragonne|ring\s+light|"
    r"lot\s+de\s+coques?|verre\s+protecteur|lentille\s+protectrice|"
    r"batterie\s+externe|powerbank|station\s+de\s+charge"
    r")\b",
    re.I,
)

_RE_PIECE_SEULE = re.compile(
    r"^\s*(?:ecran|écran|vitre|batterie|chassis|châssis|camera|caméra|carte\s+mere|carte\s+mère|"
    r"connecteur|nappe|haut[\s-]parleur|tiroir\s+sim|coque\s+arriere|coque\s+arrière)\s+"
    r"(?:seul[e]?\s+)?(?:pour|compatible|d['’]origine)?\s*iphone\b",
    re.I,
)

_RE_MODELE_EXCLU = re.compile(
    r"\biphone\s*(?:"
    r"13\s*mini|14\s*plus|12(?:\s*(?:mini|pro\s*max|pro))?|"
    r"15(?:\s*(?:plus|pro\s*max|pro))?|16(?:\s*(?:e|plus|pro\s*max|pro))?|"
    r"17(?:\s*(?:air|plus|pro\s*max|pro))?|11(?:\s*(?:pro\s*max|pro))?|"
    r"se(?:\s*[23])?|xr|xs(?:\s*max)?|x\b|[45678](?:\s*(?:plus|s))?"
    r")\b",
    re.I,
)

_RE_MINI_OU_PLUS = re.compile(r"\b(?:13\s*mini|14\s*plus|mini|plus)\b", re.I)

_RE_MODELES_CIBLES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("iPhone 14 Pro Max", re.compile(r"\biphone\s*14\s*pro\s*max\b", re.I)),
    ("iPhone 14 Pro", re.compile(r"\biphone\s*14\s*pro\b(?!\s*max)", re.I)),
    ("iPhone 14", re.compile(r"\biphone\s*14\b(?!\s*(?:pro|plus|mini))", re.I)),
    ("iPhone 13 Pro Max", re.compile(r"\biphone\s*13\s*pro\s*max\b", re.I)),
    ("iPhone 13 Pro", re.compile(r"\biphone\s*13\s*pro\b(?!\s*max)", re.I)),
    ("iPhone 13", re.compile(r"\biphone\s*13\b(?!\s*(?:pro|mini|plus))", re.I)),
)

# Détection CAPTCHA / DataDome / mur de connexion / blocage.
_RE_DATADOME = re.compile(
    r"datadome|geo\.captcha-delivery\.com|captcha-delivery\.com|dd_challenge|interstitial",
    re.I,
)
_RE_CAPTCHA = re.compile(
    r"captcha|are\s+you\s+human|vous\s+n['’]êtes\s+pas\s+un\s+robot|"
    r"v[ée]rification\s+de\s+s[ée]curit[ée]|acc[èe]s\s+temporairement\s+restreint|"
    r"unusual\s+traffic|trafic\s+inhabituel|blocked\s+by\s+security",
    re.I,
)
_RE_LOGIN_WALL = re.compile(
    r"connectez-vous\s+pour\s+continuer|connexion\s+requise|"
    r"se\s+connecter\s+[àa]\s+votre\s+compte|auth\.leboncoin\.fr|"
    r"identifiez-vous\s+pour\s+acc[ée]der",
    re.I,
)

CODE_OK = 0
CODE_DESACTIVE = 2
CODE_BLOQUE = 3
CODE_ERREUR = 4


class BlocageLeboncoin(Exception):
    """Levée sur CAPTCHA, DataDome, mur de connexion, 403 ou 429."""

    def __init__(self, motif: str, *, code_http: int | None = None):
        super().__init__(motif)
        self.motif = motif
        self.code_http = code_http


# ---------------------------------------------------------------- Configuration


def reglages_scraper(cfg: dict | None = None) -> dict:
    """Extrait et valide les réglages du scraper Leboncoin depuis config.toml."""
    source = cfg if isinstance(cfg, dict) else {}
    out = dict(DEFAUTS)
    for cle, defaut in DEFAUTS.items():
        if cle not in source or source[cle] is None:
            continue
        val = source[cle]
        if isinstance(defaut, bool):
            if type(val) is not bool:
                raise ValueError(f"{cle} doit être un booléen")
            out[cle] = val
        elif isinstance(defaut, int):
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise ValueError(f"{cle} doit être un nombre")
            out[cle] = int(val)
        else:
            out[cle] = str(val).strip() or defaut

    if out["lbc_intervalle_modele_min_s"] < 60 or out["lbc_intervalle_modele_min_s"] > 7200:
        raise ValueError("lbc_intervalle_modele_min_s hors bornes (60..7200)")
    if out["lbc_intervalle_modele_max_s"] < out["lbc_intervalle_modele_min_s"] or out["lbc_intervalle_modele_max_s"] > 14400:
        raise ValueError("lbc_intervalle_modele_max_s hors bornes")
    if not 1 <= out["lbc_max_pages_par_modele"] <= 3:
        raise ValueError("lbc_max_pages_par_modele hors bornes (1..3)")
    if not 1 <= out["lbc_max_requetes_jour"] <= 500:
        raise ValueError("lbc_max_requetes_jour hors bornes (1..500)")
    if not 0 <= out["lbc_nuit_debut_h"] <= 23 or not 0 <= out["lbc_nuit_fin_h"] <= 23:
        raise ValueError("Heures de pause nocturne invalides (0..23)")
    if not 30 <= out["lbc_backoff_base_s"] <= 3600:
        raise ValueError("lbc_backoff_base_s hors bornes (30..3600)")
    if out["lbc_backoff_max_s"] < out["lbc_backoff_base_s"] or out["lbc_backoff_max_s"] > 86400:
        raise ValueError("lbc_backoff_max_s hors bornes")
    if not 600 <= out["lbc_pause_blocage_s"] <= 86400:
        raise ValueError("lbc_pause_blocage_s hors bornes (600..86400)")
    return out


# ---------------------------------------------------------------- Profil Edge-Leboncoin


def profil_navigateur() -> Path:
    """Profil persistant dédié Edge-Leboncoin, isolé de Edge et Edge-Recherche."""
    return lbc.verifier_isolation(lbc.profil_navigateur())


def verifier_isolation(profil: Path | str | None = None) -> Path:
    return lbc.verifier_isolation(profil)


@contextmanager
def ouvrir_navigateur(visible: bool = True):
    """Ouvre Edge sur le profil dédié Edge-Leboncoin (sans aucun contournement)."""
    with lbc.ouvrir_navigateur(visible=visible) as page:
        yield page


def ouvrir_connexion_manuelle(root: Path, url: str = URL_CONNEXION, ouvrir=ouvrir_navigateur, dormir=time.sleep) -> dict:
    """Ouvre Edge-Leboncoin en fenêtre visible pour que l'utilisateur se connecte à la main.

    Aucun mot de passe ni cookie n'est lu ou écrit par ce code : Edge conserve
    la session localement dans son profil persistant Edge-Leboncoin.
    """
    profil = verifier_isolation()
    with ouvrir(visible=True) as page:
        page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        while True:
            is_closed = getattr(page, "is_closed", None)
            if callable(is_closed) and is_closed():
                break
            dormir(1.0)
    etat = lire_etat(root)
    etat["derniere_connexion_manuelle_ts"] = time.time()
    etat["bloque"] = False
    etat["motif_blocage"] = ""
    etat["reprise_ts"] = 0.0
    etat["alerte_blocage_envoyee"] = False
    ecrire_etat(root, etat)
    return {"ok": True, "profil": str(profil), "url": url}


# ---------------------------------------------------------------- Filtrage strict 6 modèles


def _norm(texte: str) -> str:
    return " ".join(str(texte or "").strip().split())


def identifier_modele_cible(titre: str, description: str = "") -> tuple[str | None, str]:
    """Renvoie (modele_cible, motif_rejet).

    Exactement l'un des 6 modèles cibles ou (None, motif_rejet).
    Exclut strictement mini, Plus, 11, 12, 15, 16, SE, accessoires et coques.
    """
    t = _norm(titre)
    d = _norm(description)
    if not t:
        return None, "titre_manquant"

    # 1. Rejet strict des accessoires / coques / boîtes vides / pièces seules dans le titre.
    if _RE_PIECE_SEULE.search(t):
        return None, "accessoire_ou_coque"
    t_low = filtre_iphone.normaliser(t)
    avec_acc = bool(re.search(
        r"\biphone\s*1[34](?:\s*pro(?:\s*max)?)?\b.*\b(?:avec|sans|\+)\s*(?:sa\s+|la\s+|une\s+|des\s+)?(?:coque|boite|cable|chargeur|verre|protection)",
        t_low,
    ))
    if not avec_acc and (_RE_ACCESSOIRE.search(t) or (
        hasattr(filtre_iphone, "_ACCESSOIRE_FORT") and filtre_iphone._ACCESSOIRE_FORT.search(t_low)
    )):
        return None, "accessoire_ou_coque"

    # 2. Rejet strict des modèles exclus dans le titre (mini, Plus, 11, 12, 15, 16, SE...).
    if _RE_MODELE_EXCLU.search(t):
        return None, "modele_exclu"

    # 3. Détection dans le titre en priorité.
    trouve = None
    for nom, motif in _RE_MODELES_CIBLES:
        if motif.search(t):
            trouve = nom
            break

    if trouve is None:
        if _RE_MINI_OU_PLUS.search(t):
            return None, "modele_exclu"
        if re.search(r"\biphone\b", t, re.I):
            if _RE_MODELE_EXCLU.search(d):
                return None, "modele_exclu"
            for nom, motif in _RE_MODELES_CIBLES:
                if motif.search(d):
                    trouve = nom
                    break

    if trouve is None:
        return None, "hors_6_modeles"

    if trouve in ("iPhone 13", "iPhone 14") and _RE_MINI_OU_PLUS.search(t):
        return None, "modele_exclu"

    if trouve not in MODELES_CIBLES:
        return None, "hors_6_modeles"

    return trouve, ""


def filtrer_annonce_cible(annonce: dict, *, prix_min_euros: int = 40) -> tuple[bool, str, str | None]:
    """Valide qu'une annonce brute Leboncoin correspond aux 6 modèles et n'est pas un accessoire."""
    if not isinstance(annonce, dict):
        return False, "format_invalide", None
    titre = str(annonce.get("titre") or annonce.get("title") or annonce.get("subject") or "").strip()
    desc = str(annonce.get("description") or annonce.get("body") or "").strip()
    modele, motif = identifier_modele_cible(titre, desc)
    if modele is None:
        return False, motif, None

    prix_cts = annonce.get("prix_centimes")
    if prix_cts is None:
        prix_cts = annonce.get("price_cents")
    if prix_cts is None and annonce.get("prix") is not None:
        try:
            prix_cts = int(round(float(str(annonce["prix"]).replace(",", ".")) * 100))
        except (TypeError, ValueError):
            prix_cts = None
    if not isinstance(prix_cts, int) or prix_cts <= 0:
        return False, "prix_manquant", None
    if prix_cts < int(prix_min_euros) * 100:
        return False, "prix_trop_bas", None

    try:
        canonical_leboncoin(annonce.get("url") or "")
    except (ValueError, TypeError):
        return False, "url_invalide", None

    return True, "", modele


# ---------------------------------------------------------------- Parsing HTML / JSON


def detecter_blocage(status: int | None, contenu: str, url: str = "") -> tuple[bool, str]:
    """Détecte CAPTCHA, DataDome, mur de connexion, 403 ou 429. Ne contourne jamais."""
    url_s = str(url or "")
    texte = str(contenu or "")
    if status == 429:
        return True, "HTTP 429 (trop de requêtes)"
    if status == 403:
        if _RE_DATADOME.search(texte):
            return True, "Blocage DataDome (HTTP 403)"
        if _RE_CAPTCHA.search(texte):
            return True, "CAPTCHA détecté (HTTP 403)"
        return True, "Accès refusé Leboncoin (HTTP 403)"
    if _RE_DATADOME.search(texte) or _RE_DATADOME.search(url_s):
        return True, "Challenge DataDome détecté"
    if _RE_CAPTCHA.search(texte):
        return True, "CAPTCHA / vérification de sécurité détectée"
    if "auth.leboncoin.fr" in url_s.lower() or "/login" in url_s.lower():
        return True, "Mur de connexion Leboncoin (session expirée)"
    if _RE_LOGIN_WALL.search(texte) and "__NEXT_DATA__" not in texte and '"list_id"' not in texte:
        return True, "Mur de connexion Leboncoin (reconnexion manuelle requise)"
    return False, ""


def _normaliser_ad_brut(ad: dict) -> dict | None:
    """Convertit un dict brut (API Leboncoin ou fixture simplifiée) en fiche annonce normalisée."""
    if not isinstance(ad, dict):
        return None
    fiche = lbc.lire_annonce(ad)
    if fiche is not None:
        return fiche

    ident = str(ad.get("id") or ad.get("list_id") or "").strip()
    url_brute = str(ad.get("url") or "").strip()
    if not url_brute and ident.isdigit():
        url_brute = f"{SITE}/ad/telephones_objets_connectes/{ident}"
    try:
        url = canonical_leboncoin(url_brute)
    except (ValueError, TypeError):
        return None
    if not ident:
        m = re.search(r"/([0-9]{5,20})(?:\.htm)?$", url)
        ident = m.group(1) if m else ""
    if not ident:
        return None
    titre = str(ad.get("titre") or ad.get("title") or ad.get("subject") or "").strip()
    if not titre:
        return None
    prix_cts = ad.get("prix_centimes")
    if prix_cts is None:
        prix_cts = ad.get("price_cents")
    if prix_cts is None and ad.get("price") is not None:
        p = ad["price"]
        if isinstance(p, list) and p:
            p = p[0]
        try:
            prix_cts = int(round(float(p) * 100))
        except (TypeError, ValueError):
            return None
    if not isinstance(prix_cts, int) or prix_cts <= 0:
        return None
    photos = photos_leboncoin(ad.get("photos") or ([ad["photo"]] if ad.get("photo") else []))
    return {
        "id": ident,
        "url": url,
        "titre": titre[:250],
        "description": str(ad.get("description") or ad.get("body") or "")[:5000],
        "prix_centimes": prix_cts,
        "date_iso": ad.get("date_iso") or ad.get("published_at"),
        "localisation": str(ad.get("localisation") or ad.get("city") or "")[:120],
        "photos": photos,
        "vendeur": str(ad.get("vendeur") or ad.get("seller") or "")[:120],
        "avis_vendeur": ad.get("avis_vendeur"),
        "note_vendeur": ad.get("note_vendeur"),
    }


def parser_html_ou_json(contenu: str, *, status: int | None = 200, url: str = "") -> list[dict]:
    """Parse une page HTML (__NEXT_DATA__) ou un JSON d'annonces Leboncoin.

    Lève BlocageLeboncoin si la réponse contient un CAPTCHA, DataDome,
    un mur de connexion ou un statut 403/429.
    """
    bloque, motif = detecter_blocage(status, contenu, url=url)
    if bloque:
        raise BlocageLeboncoin(motif, code_http=status)

    brut = (contenu or "").strip()
    if not brut:
        return []

    if brut.startswith("{") or brut.startswith("["):
        try:
            data = json.loads(brut)
        except ValueError:
            data = None
        if data is not None:
            if isinstance(data, list):
                ads = data
            elif isinstance(data, dict):
                ads = (
                    data.get("ads")
                    or data.get("annonces")
                    or (data.get("searchData") or {}).get("ads")
                    or lbc._chercher_ads(data)
                    or []
                )
            else:
                ads = []
            resultat = []
            vus = set()
            for item in ads:
                fiche = _normaliser_ad_brut(item)
                if fiche and fiche["id"] not in vus:
                    vus.add(fiche["id"])
                    resultat.append(fiche)
            return resultat

    try:
        return lbc.extraire_annonces(brut)
    except lbc.RefusLeboncoin as exc:
        raise BlocageLeboncoin(str(exc), code_http=status) from exc


# ---------------------------------------------------------------- État, cadence, nuit, plafond


def _chemin_etat(root: Path) -> Path:
    return Path(root) / FICHIER_ETAT


def _etat_vide() -> dict:
    return {
        "etat": "inactif",
        "en_cours": False,
        "heartbeat": None,
        "dernier_heartbeat": None,
        "jour_compteur": "",
        "requetes_jour": 0,
        "rotation_index": 0,
        "modele_courant": "",
        "dernier_scan_par_modele": {},
        "erreurs_consecutives": 0,
        "prochain_essai_ts": 0.0,
        "bloque": False,
        "motif_blocage": "",
        "reprise_ts": 0.0,
        "alerte_blocage_envoyee": False,
        "redemarrages": 0,
        "annonces_vues": 0,
        "annonces_rentables": 0,
        "derniere_erreur": "",
    }


def lire_etat(root: Path) -> dict:
    base = _etat_vide()
    try:
        brut = json.loads(_chemin_etat(root).read_text(encoding="utf-8"))
        if isinstance(brut, dict):
            base.update(brut)
    except (OSError, ValueError):
        pass
    if not isinstance(base.get("dernier_scan_par_modele"), dict):
        base["dernier_scan_par_modele"] = {}
    return base


def ecrire_etat(root: Path, etat: dict) -> None:
    chemin = _chemin_etat(root)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    tmp = chemin.with_suffix(".tmp")
    tmp.write_text(json.dumps(etat, ensure_ascii=False, indent=2), encoding="utf-8")
    for tentative in range(5):
        try:
            tmp.replace(chemin)
            return
        except PermissionError:
            if tentative == 4:
                raise
            time.sleep(0.05)


def jour_paris(maintenant: float | None = None) -> str:
    dt = datetime.fromtimestamp(time.time() if maintenant is None else maintenant, _TZ_PARIS)
    return dt.strftime("%Y-%m-%d")


def est_pause_nuit(reglages: dict, maintenant: float | None = None) -> bool:
    """True si l'heure Europe/Paris est dans la fenêtre nocturne configurée."""
    if not reglages.get("lbc_pause_nuit", True):
        return False
    dt = datetime.fromtimestamp(time.time() if maintenant is None else maintenant, _TZ_PARIS)
    h = dt.hour
    debut = int(reglages.get("lbc_nuit_debut_h", 23))
    fin = int(reglages.get("lbc_nuit_fin_h", 7))
    if debut == fin:
        return False
    if debut > fin:
        return h >= debut or h < fin
    return debut <= h < fin


def delai_entre_recherches(reglages: dict, rng=random) -> float:
    """Délai avec jitter entre deux recherches consécutives (rotation sur 6 modèles).

    Avec 6 modèles et un intervalle par modèle de 600..1200 s (10..20 min),
    chaque recherche attend ~100..200 s avec jitter afin que chaque modèle soit
    interrogé toutes les 10 à 20 minutes.
    """
    nb = max(1, len(MODELES_CIBLES))
    lo = float(reglages["lbc_intervalle_modele_min_s"]) / nb
    hi = float(reglages["lbc_intervalle_modele_max_s"]) / nb
    return round(rng.uniform(lo, hi), 2)


def delai_backoff_erreur(erreurs: int, reglages: dict, rng=random) -> float:
    """Backoff exponentiel borné avec petit jitter sur erreur transitoire."""
    base = float(reglages["lbc_backoff_base_s"])
    plafond = float(reglages["lbc_backoff_max_s"])
    n = max(0, min(int(erreurs) - 1, 10))
    brut = min(plafond, base * (2 ** n))
    jitter = rng.uniform(0.85, 1.15)
    return round(min(plafond, brut * jitter), 2)


def _maj_compteur_jour(etat: dict, maintenant: float) -> None:
    jour = jour_paris(maintenant)
    if etat.get("jour_compteur") != jour:
        etat["jour_compteur"] = jour
        etat["requetes_jour"] = 0


def peut_requeter(etat: dict, reglages: dict, maintenant: float | None = None) -> tuple[bool, str, float]:
    """Vérifie si une requête est autorisée maintenant. Renvoie (autorise, raison, attente_s)."""
    now = time.time() if maintenant is None else maintenant
    _maj_compteur_jour(etat, now)

    if etat.get("bloque"):
        reprise = float(etat.get("reprise_ts") or 0.0)
        if reprise > now:
            return False, "bloque", reprise - now
        etat["bloque"] = False
        etat["alerte_blocage_envoyee"] = False

    if est_pause_nuit(reglages, now):
        return False, "pause_nuit", 300.0

    plafond = int(reglages["lbc_max_requetes_jour"])
    if int(etat.get("requetes_jour") or 0) >= plafond:
        return False, "plafond_jour", 600.0

    prochain = float(etat.get("prochain_essai_ts") or 0.0)
    if prochain > now:
        return False, "backoff", prochain - now

    return True, "ok", 0.0


def choisir_prochain_modele(etat: dict, reglages: dict, maintenant: float | None = None) -> tuple[str | None, float]:
    """Choisit le prochain modèle parmi les 6 en respectant l'intervalle mini par modèle."""
    now = time.time() if maintenant is None else maintenant
    intervalle_min = float(reglages["lbc_intervalle_modele_min_s"])
    scans = etat.get("dernier_scan_par_modele") or {}
    idx = int(etat.get("rotation_index") or 0) % len(MODELES_CIBLES)

    attente_min = float("inf")
    for decalage in range(len(MODELES_CIBLES)):
        pos = (idx + decalage) % len(MODELES_CIBLES)
        modele = MODELES_CIBLES[pos]
        dernier = float(scans.get(modele) or 0.0)
        reste = (dernier + intervalle_min) - now
        if reste <= 0:
            etat["rotation_index"] = (pos + 1) % len(MODELES_CIBLES)
            return modele, 0.0
        attente_min = min(attente_min, reste)

    return None, max(1.0, attente_min)


def url_recherche_modele(modele: str, *, page_num: int = 1, prix_min_euros: int = 40) -> str:
    """Construit l'URL de recherche Leboncoin pour l'un des 6 modèles cibles."""
    if modele not in REQUETES_MODELES:
        raise ValueError(f"Modèle non autorisé : {modele}")
    params = {
        "category": "17",
        "text": REQUETES_MODELES[modele],
        "sort": "time",
        "order": "desc",
        "price": f"{int(prix_min_euros)}-max",
    }
    if page_num > 1:
        params["page"] = str(int(page_num))
    return f"{SITE}/recherche?{urlencode(params)}"


# ---------------------------------------------------------------- Déduplication SQLite, scoring, CRM


def _table_vus(db: sqlite3.Connection) -> None:
    db.execute(
        "CREATE TABLE IF NOT EXISTS lbc_scraper_vus("
        "id TEXT PRIMARY KEY, url TEXT NOT NULL, modele TEXT, "
        "prix_centimes INTEGER NOT NULL, rang INTEGER NOT NULL DEFAULT 0, "
        "alerte_envoyee INTEGER NOT NULL DEFAULT 0, maj_ts REAL NOT NULL)"
    )


def _rang_verdict(item: dict | None) -> int:
    """0 rejeté < 1 revue < 2 confirmée < 3 pépite."""
    if not isinstance(item, dict):
        return 0
    rent = item.get("rentabilite") if isinstance(item.get("rentabilite"), dict) else {}
    if rent.get("statut") == "rejet":
        return 0
    if rent.get("pepite"):
        return 3
    if rent.get("statut") == "confirmee" or item.get("statut_rentabilite") == "confirmee":
        return 2
    if item.get("motif"):
        return 0
    return 1


def _dernier_evenement(root: Path, url: str) -> dict | None:
    with database(Path(root)) as db:
        ligne = db.execute(
            "SELECT data FROM events WHERE url=? ORDER BY id DESC LIMIT 1", (url,)
        ).fetchone()
    if not ligne:
        return None
    try:
        return json.loads(ligne[0])
    except ValueError:
        return None


def construire_payload_crm(annonce: dict, modele: str) -> dict:
    """Construit la fiche normalisée envoyée au CRM (achat manuel uniquement)."""
    prix_cts = int(annonce["prix_centimes"])
    titre = str(annonce["titre"]).strip()[:250]
    desc = str(annonce.get("description") or "").strip()[:5000]
    photos = photos_leboncoin(annonce.get("photos") or [])
    payload = {
        "url": canonical_leboncoin(annonce["url"]),
        "plateforme": "leboncoin",
        "source_collecte": SOURCE_COLLECTE,
        "id_leboncoin": str(annonce["id"]).strip(),
        "modele_cible": modele,
        "titre": titre,
        "description": desc or "Description à lire sur Leboncoin.",
        "disponible": True,
        "prix": f"{prix_cts // 100}.{prix_cts % 100:02d}",
        "photo": photos[0] if photos else "",
    }
    if photos:
        payload["photos"] = photos
        payload["photo_urls"] = photos
    if annonce.get("localisation"):
        payload["localisation"] = str(annonce["localisation"])[:120]
    if annonce.get("vendeur"):
        payload["vendeur"] = str(annonce["vendeur"])[:120]
    if annonce.get("avis_vendeur") is not None:
        payload["avis_vendeur"] = annonce["avis_vendeur"]
    if annonce.get("note_vendeur") is not None:
        payload["note_vendeur"] = annonce["note_vendeur"]
    return verrouiller_leboncoin(payload)


def construire_embed_leboncoin(item: dict, root: Path | None = None) -> dict:
    """Construit un embed Discord propre (lien, photo, prix, marge, verdict, achat manuel)."""
    import embed_alerte_iphone

    enrichi = dict(item or {})
    enrichi["plateforme"] = "leboncoin"
    enrichi.setdefault("source_collecte", SOURCE_COLLECTE)
    verrouiller_leboncoin(enrichi)
    return embed_alerte_iphone.construire(enrichi, root=root)


def traiter_annonces(root: Path, cfg: dict, annonces: list[dict], *, envoyer_discord=None) -> dict:
    """Filtre les 6 modèles, déduplique, évalue rentabilité + anti-piège, stocke en CRM et alerte Discord."""
    root = Path(root)
    reglages = reglages_scraper(cfg)
    cfg_eval = dict(cfg or {})
    niches = list(cfg_eval.get("niches_actives") or [])
    if "iphone" not in [str(n).lower() for n in niches]:
        niches.append("iphone")
    cfg_eval["niches_actives"] = niches
    cfg_eval["_root"] = str(root)

    bilan = {
        "total": len(annonces),
        "filtrees_hors_cible": 0,
        "doublons": 0,
        "nouvelles": 0,
        "baisses": 0,
        "rentables": 0,
        "rejets_antipiege": 0,
        "embeds": [],
        "details": [],
    }

    for annonce in annonces:
        ok, motif, modele = filtrer_annonce_cible(annonce, prix_min_euros=int(reglages["lbc_prix_min_euros"]))
        if not ok or modele is None:
            bilan["filtrees_hors_cible"] += 1
            bilan["details"].append({"id": annonce.get("id"), "resultat": "filtree", "motif": motif})
            continue

        ident = str(annonce["id"]).strip()
        prix_cts = int(annonce["prix_centimes"])
        payload = construire_payload_crm(annonce, modele)

        with database(root) as db:
            _table_vus(db)
            ancien = db.execute(
                "SELECT prix_centimes, rang, alerte_envoyee FROM lbc_scraper_vus WHERE id=?",
                (ident,),
            ).fetchone()

        if ancien is not None and prix_cts >= int(ancien[0]):
            bilan["doublons"] += 1
            bilan["details"].append({"id": ident, "modele": modele, "resultat": "doublon"})
            continue

        est_baisse = ancien is not None and prix_cts < int(ancien[0])
        ancien_rang = int(ancien[1]) if ancien is not None else 0

        if est_baisse:
            payload["maj_alerte"] = time.time_ns()
        ingest(root, payload, cfg_eval)
        item = _dernier_evenement(root, payload["url"]) or payload
        verrouiller_leboncoin(item)
        rang = _rang_verdict(item)

        if rang == 0:
            bilan["rejets_antipiege"] += 1

        doit_alerter = rang >= 2 and (not est_baisse or rang > ancien_rang)
        if doit_alerter:
            bilan["rentables"] += 1
            bilan["embeds"].append(construire_embed_leboncoin(item, root=root))
            try:
                import avis_claude

                # « prix » est un texte si la fiche n'a pas pu être relue en base.
                avis_claude.proposer(root, dict(item, prix=prix_cts))
            except Exception as exc:
                LOG.warning("Annonce non proposée à la relecture (%s)", type(exc).__name__)

        with database(root) as db:
            _table_vus(db)
            db.execute(
                "INSERT INTO lbc_scraper_vus(id, url, modele, prix_centimes, rang, alerte_envoyee, maj_ts) "
                "VALUES(?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET url=excluded.url, modele=excluded.modele, "
                "prix_centimes=excluded.prix_centimes, rang=excluded.rang, "
                "alerte_envoyee=MAX(lbc_scraper_vus.alerte_envoyee, excluded.alerte_envoyee), "
                "maj_ts=excluded.maj_ts",
                (ident, payload["url"], modele, prix_cts, rang, int(doit_alerter), time.time()),
            )

        if est_baisse:
            bilan["baisses"] += 1
            resultat = "baisse"
        else:
            bilan["nouvelles"] += 1
            resultat = "nouvelle"

        bilan["details"].append({
            "id": ident,
            "modele": modele,
            "url": payload["url"],
            "prix_centimes": prix_cts,
            "rang": rang,
            "alerte": doit_alerter,
            "resultat": resultat,
        })

    if bilan["embeds"] and envoyer_discord is not None:
        envoyer_discord(bilan["embeds"], dict(cfg or {}, _root=str(root)))

    return bilan


# ---------------------------------------------------------------- Notifications Discord


def _owner_id(cfg: dict | None) -> int:
    if isinstance(cfg, dict):
        for cle in ("proprietaire_discord_id", "proprietaire_id"):
            try:
                val = int(cfg.get(cle) or 0)
                if val > 0:
                    return val
            except (TypeError, ValueError):
                pass
    return OWNER_ID_DEFAUT


async def _envoyer_mp_blocage_async(owner_id: int, message: str) -> None:
    import discord
    from acces_discord import connexion

    async with discord.Client(intents=discord.Intents.none()) as client:
        await connexion(client)
        owner = await client.fetch_user(owner_id)
        await owner.send(message)


def notifier_blocage_mp(root: Path, cfg: dict, motif: str, reprise_ts: float, *, envoyer_mp=None) -> bool:
    """Envoie UN seul MP Discord au propriétaire lors d'un blocage / CAPTCHA / DataDome / login wall."""
    etat = lire_etat(root)
    if etat.get("alerte_blocage_envoyee"):
        return False

    reprise_txt = datetime.fromtimestamp(reprise_ts, _TZ_PARIS).strftime("%H:%M")
    message = (
        f"⚠️ **Scraper Leboncoin mis en pause** ({motif}).\n"
        f"Arrêt immédiat sans contournement — reprise automatique au plus tôt à **{reprise_txt}** (heure de Paris).\n"
        "Pour te reconnecter ou vérifier la session : python scraper_leboncoin.py --connexion"
    )
    owner_id = _owner_id(cfg)
    try:
        if envoyer_mp is not None:
            envoyer_mp(owner_id, message)
        else:
            asyncio.run(asyncio.wait_for(_envoyer_mp_blocage_async(owner_id, message), timeout=12))
    except (Exception, SystemExit) as exc:
        LOG.warning("Envoi du MP blocage Leboncoin impossible (%s)", type(exc).__name__)
        return False

    etat["alerte_blocage_envoyee"] = True
    ecrire_etat(root, etat)
    return True


DELAI_PASSERELLE_S = 10  # l'envoi complet est coupé à 20 s par poster_annonces_discord


async def _poster_embeds_salon_async(embeds_dicts: list[dict], cfg: dict) -> int:
    import discord
    from acces_discord import connexion
    from salons_pilote import prive

    reglages = reglages_scraper(cfg)
    cible = str(reglages.get("lbc_canal_discord") or CANAL_DISCORD_DEFAUT).strip().lower()
    noms = [cible] + [n for n in CANAUX_DISCORD_REPLI if n != cible]
    owner_id = _owner_id(cfg)
    envoyes = 0

    intents = discord.Intents(guilds=True)
    async with discord.Client(intents=intents) as client:
        await connexion(client)
        # Sans la passerelle, la liste des serveurs reste vide et rien ne part.
        passerelle = asyncio.create_task(client.connect(reconnect=False))
        pret = asyncio.create_task(client.wait_until_ready())
        try:
            # Une passerelle refusée ne rend jamais le client « prêt » : on s'arrête dès qu'elle tombe.
            await asyncio.wait({passerelle, pret}, timeout=DELAI_PASSERELLE_S, return_when=asyncio.FIRST_COMPLETED)
            if not pret.done():
                LOG.warning("Passerelle Discord indisponible : annonces Leboncoin non publiées dans le salon")
                return 0
            salon = None
            for guild in client.guilds:
                if owner_id and getattr(guild, "owner_id", None) not in (None, owner_id):
                    continue
                for nom in noms:
                    for ch in getattr(guild, "text_channels", []):
                        if str(getattr(ch, "name", "")).lower() == nom and prive(ch, owner_id):
                            salon = ch
                            break
                    if salon is not None:
                        break
                if salon is not None:
                    break
            if salon is None:
                LOG.warning("Aucun salon Leboncoin privé : annonces laissées au MP du bot et au CRM")
                return 0
            for d in embeds_dicts:
                e = discord.Embed(
                    title=d.get("title"),
                    url=d.get("url"),
                    description=d.get("description") or None,
                    color=d.get("color", 0x10B981),
                )
                for f in d.get("fields") or []:
                    e.add_field(name=f["name"], value=f["value"], inline=bool(f.get("inline")))
                if d.get("image"):
                    e.set_image(url=d["image"])
                if d.get("footer"):
                    e.set_footer(text=d["footer"])
                msg = await salon.send(embed=e, allowed_mentions=discord.AllowedMentions.none())
                envoyes += 1
                if cfg.get("_root"):
                    try:
                        import avis_claude

                        avis_claude.noter_message(cfg["_root"], d.get("url"), salon.id, msg.id, remplacer=True)
                    except Exception as exc:
                        LOG.warning("Alerte non reliée à la relecture (%s)", type(exc).__name__)
        finally:
            pret.cancel()
            passerelle.cancel()
            # Lit aussi l'erreur éventuelle de la passerelle.
            await asyncio.gather(pret, passerelle, return_exceptions=True)
    return envoyes


def poster_annonces_discord(embeds_dicts: list[dict], cfg: dict) -> int:
    """Envoie les embeds d'annonces rentables dans le salon Leboncoin existant."""
    if not embeds_dicts:
        return 0
    try:
        return int(asyncio.run(asyncio.wait_for(_poster_embeds_salon_async(embeds_dicts, cfg), timeout=20)))
    except (Exception, SystemExit) as exc:
        LOG.warning("Publication Discord Leboncoin impossible (%s)", type(exc).__name__)
        return 0


# ---------------------------------------------------------------- Lecture & passe


def lire_page_recherche(page, url: str) -> list[dict]:
    """Lit une page de recherche Leboncoin dans Edge-Leboncoin et détecte tout blocage."""
    resp = page.goto(url, wait_until="domcontentloaded", timeout=35_000)
    status = getattr(resp, "status", None) if resp is not None else None
    url_finale = str(getattr(page, "url", url) or url)
    contenu = page.content()
    return parser_html_ou_json(contenu, status=status, url=url_finale)


def enregistrer_blocage(root: Path, cfg: dict, motif: str, *, maintenant: float | None = None, envoyer_mp=None) -> dict:
    """Stoppe immédiatement, enregistre une longue pause persistée et envoie 1 MP propriétaire."""
    now = time.time() if maintenant is None else maintenant
    reglages = reglages_scraper(cfg)
    pause_s = float(reglages["lbc_pause_blocage_s"])
    reprise_ts = now + pause_s

    etat = lire_etat(root)
    etat.update(
        etat="bloque",
        en_cours=False,
        bloque=True,
        motif_blocage=str(motif)[:250],
        reprise_ts=reprise_ts,
        heartbeat=now,
        dernier_heartbeat=datetime.fromtimestamp(now, timezone.utc).isoformat(),
    )
    ecrire_etat(root, etat)
    notifier_blocage_mp(root, cfg, motif, reprise_ts, envoyer_mp=envoyer_mp)
    return lire_etat(root)


def executer_passe(
    root: Path,
    cfg: dict,
    *,
    ouvrir=ouvrir_navigateur,
    envoyer_discord=poster_annonces_discord,
    envoyer_mp=None,
    maintenant: float | None = None,
    rng=random,
) -> tuple[int, dict]:
    """Exécute une passe sur 1 modèle cible (1 à lbc_max_pages_par_modele pages)."""
    root = Path(root)
    reglages = reglages_scraper(cfg)
    if not reglages["lbc_scraper_actif"]:
        return CODE_DESACTIVE, {"etat": "desactive", "detail": "lbc_scraper_actif = false"}

    now = time.time() if maintenant is None else maintenant
    etat = lire_etat(root)
    autorise, raison, attente = peut_requeter(etat, reglages, now)
    if not autorise:
        etat.update(
            etat=raison,
            en_cours=(raison != "bloque"),
            heartbeat=now,
            dernier_heartbeat=datetime.fromtimestamp(now, timezone.utc).isoformat(),
        )
        ecrire_etat(root, etat)
        return (CODE_BLOQUE if raison == "bloque" else CODE_OK), {"etat": raison, "attente_s": round(attente, 1)}

    modele, attente_modele = choisir_prochain_modele(etat, reglages, now)
    if modele is None:
        etat.update(
            etat="attente_cadence",
            en_cours=True,
            heartbeat=now,
            dernier_heartbeat=datetime.fromtimestamp(now, timezone.utc).isoformat(),
        )
        ecrire_etat(root, etat)
        return CODE_OK, {"etat": "attente_cadence", "attente_s": round(attente_modele, 1)}

    max_pages = int(reglages["lbc_max_pages_par_modele"])
    prix_min = int(reglages["lbc_prix_min_euros"])
    plafond_jour = int(reglages["lbc_max_requetes_jour"])
    toutes: list[dict] = []

    try:
        with ouvrir(visible=False) as page:
            for num in range(1, max_pages + 1):
                if int(etat.get("requetes_jour") or 0) >= plafond_jour:
                    break
                url = url_recherche_modele(modele, page_num=num, prix_min_euros=prix_min)
                annonces = lire_page_recherche(page, url)
                etat["requetes_jour"] = int(etat.get("requetes_jour") or 0) + 1
                toutes.extend(annonces)
                if not annonces:
                    break
    except BlocageLeboncoin as exc:
        etat_b = enregistrer_blocage(root, cfg, exc.motif, maintenant=now, envoyer_mp=envoyer_mp)
        return CODE_BLOQUE, {"etat": "bloque", "motif": exc.motif, "reprise_ts": etat_b["reprise_ts"]}
    except Exception as exc:
        erreurs = int(etat.get("erreurs_consecutives") or 0) + 1
        backoff = delai_backoff_erreur(erreurs, reglages, rng=rng)
        etat.update(
            etat="erreur",
            en_cours=True,
            erreurs_consecutives=erreurs,
            prochain_essai_ts=now + backoff,
            derniere_erreur=f"{type(exc).__name__}: {exc}"[:250],
            heartbeat=now,
            dernier_heartbeat=datetime.fromtimestamp(now, timezone.utc).isoformat(),
        )
        ecrire_etat(root, etat)
        return CODE_ERREUR, {"etat": "erreur", "backoff_s": backoff, "erreur": etat["derniere_erreur"]}

    bilan = traiter_annonces(root, cfg, toutes, envoyer_discord=envoyer_discord)
    etat["dernier_scan_par_modele"][modele] = now
    etat.update(
        etat="actif",
        en_cours=True,
        modele_courant=modele,
        erreurs_consecutives=0,
        prochain_essai_ts=0.0,
        derniere_erreur="",
        annonces_vues=int(etat.get("annonces_vues") or 0) + bilan["nouvelles"] + bilan["baisses"],
        annonces_rentables=int(etat.get("annonces_rentables") or 0) + bilan["rentables"],
        heartbeat=now,
        dernier_heartbeat=datetime.fromtimestamp(now, timezone.utc).isoformat(),
    )
    ecrire_etat(root, etat)
    return CODE_OK, {"etat": "actif", "modele": modele, "bilan": bilan}


def boucle(
    root: Path,
    cfg: dict | None = None,
    *,
    ouvrir=ouvrir_navigateur,
    dormir=time.sleep,
    charger=config,
    envoyer_discord=poster_annonces_discord,
    envoyer_mp=None,
    pulse=None,
    rng=random,
) -> tuple[int, str]:
    """Boucle humaine supervisée : s'arrête proprement sur lbc_scraper.stop, veille.stop ou STOP."""
    root = Path(root)
    arrets = (root / FICHIER_STOP, root / "veille.stop", root / "STOP")

    def arret_demande() -> bool:
        return any(p.exists() for p in arrets)

    while not arret_demande():
        courant = cfg if cfg is not None else charger()
        reglages = reglages_scraper(courant)
        if not reglages["lbc_scraper_actif"]:
            now = time.time()
            etat = lire_etat(root)
            etat.update(
                etat="desactive",
                en_cours=False,
                heartbeat=now,
                dernier_heartbeat=datetime.fromtimestamp(now, timezone.utc).isoformat(),
            )
            ecrire_etat(root, etat)
            return CODE_DESACTIVE, "lbc_scraper_actif = false"

        code, info = executer_passe(
            root,
            courant,
            ouvrir=ouvrir,
            envoyer_discord=envoyer_discord,
            envoyer_mp=envoyer_mp,
            rng=rng,
        )
        if pulse is not None:
            try:
                pulse.send(time.time())
            except Exception:
                pass

        if arret_demande():
            break

        if code == CODE_BLOQUE:
            attente = min(60.0, float(info.get("attente_s") or 60.0))
        elif info.get("etat") in ("pause_nuit", "plafond_jour", "backoff", "attente_cadence"):
            attente = min(60.0, max(1.0, float(info.get("attente_s") or 30.0)))
        elif code == CODE_ERREUR:
            attente = min(60.0, float(info.get("backoff_s") or 60.0))
        else:
            attente = delai_entre_recherches(reglages, rng=rng)

        fin = time.monotonic() + attente
        while not arret_demande():
            reste = fin - time.monotonic()
            if reste <= 0:
                break
            dormir(min(15.0, reste))
            if pulse is not None:
                try:
                    pulse.send(time.time())
                except Exception:
                    pass
            etat = lire_etat(root)
            now = time.time()
            etat["heartbeat"] = now
            etat["dernier_heartbeat"] = datetime.fromtimestamp(now, timezone.utc).isoformat()
            ecrire_etat(root, etat)

    etat = lire_etat(root)
    etat["en_cours"] = False
    etat["etat"] = "arrete"
    ecrire_etat(root, etat)
    return CODE_OK, "Arrêt demandé"


# ---------------------------------------------------------------- Statut & Heartbeat CRM


def statut_scraper(root: Path, cfg: dict | None = None, *, maintenant: float | None = None) -> dict:
    """Renvoie l'état + heartbeat du scraper Leboncoin pour /api/leboncoin/statut."""
    now = time.time() if maintenant is None else maintenant
    reglages = reglages_scraper(cfg or {})
    etat = lire_etat(Path(root))
    _maj_compteur_jour(etat, now)
    stamp = etat.get("heartbeat")
    age = (now - float(stamp)) if isinstance(stamp, (int, float)) else float("inf")
    vivant = bool(etat.get("en_cours")) and 0 <= age < HEARTBEAT_TIMEOUT_S

    return {
        "actif": bool(reglages["lbc_scraper_actif"]),
        "en_cours": vivant,
        "etat": etat.get("etat") or ("inactif" if not reglages["lbc_scraper_actif"] else "arrete"),
        "heartbeat": stamp,
        "dernier_heartbeat": etat.get("dernier_heartbeat"),
        "age_heartbeat_s": round(age, 1) if age != float("inf") else None,
        "modele_courant": etat.get("modele_courant") or "",
        "modeles_cibles": list(MODELES_CIBLES),
        "requetes_jour": int(etat.get("requetes_jour") or 0),
        "plafond_jour": int(reglages["lbc_max_requetes_jour"]),
        "jour_compteur": etat.get("jour_compteur") or jour_paris(now),
        "pause_nuit": bool(reglages["lbc_pause_nuit"]),
        "bloque": bool(etat.get("bloque")),
        "motif_blocage": etat.get("motif_blocage") or "",
        "reprise_ts": float(etat.get("reprise_ts") or 0.0),
        "redemarrages": int(etat.get("redemarrages") or 0),
        "annonces_vues": int(etat.get("annonces_vues") or 0),
        "annonces_rentables": int(etat.get("annonces_rentables") or 0),
        "profil": "Edge-Leboncoin",
        "achat_manuel_uniquement": True,
    }


def importer_fichier_local(root: Path, cfg: dict, chemin: Path, *, envoyer_discord=None) -> dict:
    """Importe un fichier HTML ou JSON local (aucun appel réseau)."""
    contenu = Path(chemin).read_text(encoding="utf-8", errors="replace")
    annonces = parser_html_ou_json(contenu, status=200, url=SITE)
    return traiter_annonces(Path(root), cfg, annonces, envoyer_discord=envoyer_discord)


# ---------------------------------------------------------------- CLI


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scraper Leboncoin iPhone 13 / 14 (6 modèles, achat manuel uniquement)")
    parser.add_argument("--root", type=Path, default=ROOT)
    groupe = parser.add_mutually_exclusive_group(required=True)
    groupe.add_argument("--connexion", action="store_true", help="Ouvre Edge-Leboncoin pour connexion manuelle")
    groupe.add_argument("--once", action="store_true", help="Exécute une passe (1 modèle)")
    groupe.add_argument("--loop", action="store_true", help="Lance la boucle lente supervisée")
    groupe.add_argument("--fichier", type=Path, help="Importe une page HTML ou JSON locale")
    groupe.add_argument("--reprendre", action="store_true", help="Lève manuellement une pause de blocage")
    groupe.add_argument("--statut", action="store_true", help="Affiche le statut JSON du scraper")
    args = parser.parse_args(argv)

    cfg = config()
    if args.connexion:
        res = ouvrir_connexion_manuelle(args.root)
        print(json.dumps(res, ensure_ascii=False))
        return CODE_OK
    if args.reprendre:
        etat = lire_etat(args.root)
        etat.update(bloque=False, motif_blocage="", reprise_ts=0.0, alerte_blocage_envoyee=False, erreurs_consecutives=0, prochain_essai_ts=0.0)
        ecrire_etat(args.root, etat)
        print("Pause Leboncoin levée.")
        return CODE_OK
    if args.statut:
        print(json.dumps(statut_scraper(args.root, cfg), ensure_ascii=False, indent=2))
        return CODE_OK
    if args.fichier:
        bilan = importer_fichier_local(args.root, cfg, args.fichier)
        print(json.dumps({k: v for k, v in bilan.items() if k != "embeds"}, ensure_ascii=False, indent=2))
        return CODE_OK
    if args.once:
        code, info = executer_passe(args.root, cfg)
        print(json.dumps(info, ensure_ascii=False, default=str))
        return code
    if args.loop:
        code, msg = boucle(args.root, cfg)
        print(msg)
        return code
    return CODE_OK


if __name__ == "__main__":
    raise SystemExit(main())
