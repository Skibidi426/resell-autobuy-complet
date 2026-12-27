"""Producteur Leboncoin : pages de recherche publiques, profil Edge dédié.

Même contrat que vinted_searcher : une fiche = un JSON dans <root>/entree, lu
ensuite par searcher.scan(). Les annonces Leboncoin sont toujours en ACHAT
MANUEL : le verrou est posé par `plateformes.verrouiller_leboncoin` à l'import.

FORMAT À CONFIRMER : la structure lue ici (`__NEXT_DATA__`, `searchData.ads`,
`list_id`, `price_cents`, `images`…) et les paramètres de l'URL de recherche
(`sort`, `order`, `price`) n'ont pas encore été vérifiés sur une page réelle.
Pour vérifier sans aucun accès automatique : enregistrer une page de recherche
depuis son navigateur, puis `python leboncoin_searcher.py --fichier page.html`.
Un HTTP 403 seul ne permet pas d'identifier la cause du refus. Le CRM signale
une vérification anti-bot uniquement si la réponse en porte les marqueurs.
Edge gère ses en-têtes et cookies dans le profil persistant Edge-Leboncoin.
En cas de blocage, enregistrer la page de résultats après vérification manuelle.

Aucun contournement anti-bot : pas de résolution de CAPTCHA, pas de User-Agent
modifié, pas de compte. Au premier refus (403, 429, page de blocage), le
programme s'arrête de lire. La pause est écrite en base : relancer le programme
ne l'abrège pas. Après 3 refus de suite, il attend une reprise humaine.

Le robots.txt de Leboncoin interdit l'accès automatisé sans autorisation : la
lecture en ligne reste donc désactivée par défaut (`leboncoin_actif = false`).

    python leboncoin_searcher.py --fichier page.html   importe une page enregistrée
    python leboncoin_searcher.py --once                une seule page, puis fin
    python leboncoin_searcher.py --loop                boucle (le bot doit tourner)
    python leboncoin_searcher.py --reprendre           lève l'arrêt après 3 refus
    python leboncoin_searcher.py --validation          ouvre Edge visible sur le profil
                                                       dédié : vous résolvez le CAPTCHA
                                                       à la main, puis fermez la fenêtre

Session validée : après un 403 ou un CAPTCHA, la collecte s'arrête en « validation
requise » et prévient Discord (file d'alertes existante). Seule une validation
manuelle réussie (--validation, page de recherche lisible) la relance. La collecte
lit une page toutes les 60 à 120 s, jamais en parallèle, au plus 30 pages par heure,
en priorité les recherches iPhone.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import random
import re
import sqlite3
import sys
import time
from contextlib import closing, contextmanager
from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlsplit

import horaires_scan
from plateformes import (
    HOTES_ANNONCE_LEBONCOIN,
    LEBONCOIN,
    canonical_leboncoin,
    photos_leboncoin,
    texte_localisation,
)
from searcher import (
    ROOT,
    cents,
    config,
    database,
    plafond_article_centimes,
    plafond_iphone_centimes,
)
from vinted_searcher import RE_NEXT_DATA, canal_navigateur, delai_backoff, ecrire_annonce

log = logging.getLogger("leboncoin_searcher")

SITE = "https://www.leboncoin.fr"
COMPOSANT = "leboncoin"
REQUETES = {
    "ddr5": ("ddr5", "ram ddr5"),
    "ddr4": ("ddr4 sodimm", "ram ddr4"),
    "iphone": (
        "iphone 12", "iphone 12 mini", "iphone 12 pro", "iphone 12 pro max",
        "iphone 13", "iphone 13 mini", "iphone 13 pro", "iphone 13 pro max",
        "iphone 14", "iphone 14 plus", "iphone 14 pro", "iphone 14 pro max",
        "iphone écran cassé",
    ),
}
# Écarte coques et câbles dès la recherche, sans lire davantage de pages.
PRIX_MIN_EUROS = {"ddr5": 10, "ddr4": 10, "iphone": 20}

INTERVALLE_S = (60.0, 120.0)
MAX_PAGES_HEURE = 30
FACTEUR_NUIT = 3.0
AGE_MAX_S = 2 * 3600
MAX_DEPOTS_PASSE = 10
PAUSE_REFUS_S = 15 * 60
PAUSE_REFUS_MAX_S = 6 * 3600
RETRY_AFTER_MAX_S = 24 * 3600
REFUS_AVANT_ARRET = 3
BATTEMENT_S = 60.0
MAX_FICHIER_OCTETS = 20_000_000
IMPORT_MANUEL = "Import manuel : python leboncoin_searcher.py --fichier page.html"
VALIDATION_CMD = "Ouvrir Leboncoin pour validation : python leboncoin_searcher.py --validation"

CODE_OK, CODE_ERREUR, CODE_DESACTIVE, CODE_PAUSE, CODE_DEJA_LANCE = 0, 1, 2, 3, 4

# Le script DataDome ordinaire (js.datadome.co/tags.js) est présent sur une page
# normale : il n'est PAS un refus. Seule la page de blocage elle-même l'est.
RE_BLOCAGE = re.compile(
    r"captcha-delivery\.com|\bvar\s+dd\s*=\s*\{|"
    r"Please enable JS and disable any ad blocker|"
    r"<title>\s*(?:Access denied|Just a moment|Accès refusé)",
    re.I,
)
CAPTCHA_VISIBLE = r"""() => [...document.querySelectorAll(
  'iframe[src*="captcha-delivery"],iframe[src*="captcha/"],[data-testid="captcha"]'
)].some(e => e.getClientRects().length > 0)"""


class RefusLeboncoin(Exception):
    """Leboncoin refuse ou demande une vérification : on ne force pas."""

    def __init__(self, motif, retry_after=0.0):
        super().__init__(motif)
        self.retry_after = float(retry_after or 0)


class DejaLance(Exception):
    """Un autre chercheur Leboncoin tient déjà le verrou."""


class AccesRestreint(RefusLeboncoin):
    """Blocage dur « accès restreint » : pas de CAPTCHA à résoudre, on attend."""


# Page de blocage dur Leboncoin / DataDome, distincte d'un CAPTCHA à résoudre.
RE_RESTREINT = re.compile(
    r"acc[eè]s\s+(?:temporairement\s+)?restreint|temporarily\s+restricted|"
    r"you have been blocked|vous avez été bloqué|acc[eè]s\s+bloqu[ée]",
    re.I,
)

SONDE_RESTREINT_S = 2 * 3600
LENT_MIN_S = 180.0
LENT_MAX_S = 300.0


class FormatInattendu(RefusLeboncoin):
    """Page lisible mais sans données reconnues : inutile d'insister non plus."""


# ---------------------------------------------------------------- Lecture de page


def _bloc(valeur):
    return valeur if isinstance(valeur, dict) else {}


def _texte(valeur):
    return valeur if isinstance(valeur, str) else ""


def _premier_texte(*valeurs):
    for valeur in valeurs:
        texte = _texte(valeur).strip()
        if texte:
            return texte
    return ""


def _est_annonce(valeur):
    return isinstance(valeur, dict) and any(valeur.get(k) for k in ("list_id", "ad_id"))


def _chercher_ads(racine):
    """Liste d'annonces, ou None si la structure est inconnue. [] = aucun résultat."""
    page = _bloc(_bloc(_bloc(racine).get("props")).get("pageProps"))
    for bloc in (page, _bloc(page.get("initialProps")), _bloc(racine)):
        recherche = bloc.get("searchData")
        if isinstance(recherche, dict):
            ads = recherche.get("ads")
            if isinstance(ads, list):
                return ads
            if ads is None and recherche.get("total") == 0:
                return []
    # Repli : n'importe quelle liste « ads » qui contient de vraies annonces.
    pile, vus = [racine], 0
    while pile and vus < 200_000:
        n = pile.pop()
        vus += 1
        if isinstance(n, dict):
            ads = n.get("ads")
            if isinstance(ads, list) and any(_est_annonce(x) for x in ads):
                return ads
            pile.extend(n.values())
        elif isinstance(n, list):
            pile.extend(n)
    return None


def _prix_centimes(ad):
    """Prix en centimes entiers, ou None (absent, nul, à débattre, illisible)."""
    brut = ad.get("price_cents")
    if type(brut) is int and brut > 0:
        return brut
    prix = ad.get("price")
    if isinstance(prix, list):
        prix = prix[0] if prix else None
    if isinstance(prix, bool) or prix is None:
        return None
    if isinstance(prix, float):
        prix = f"{prix:.2f}"
    try:
        return cents(re.sub(r"[\s€]", "", str(prix))) or None
    except ValueError:
        return None


def _date(ad):
    """Horodatage de publication (heure de Paris), ou None."""
    for cle in ("first_publication_date", "index_date"):
        try:
            quand = datetime.fromisoformat(str(ad.get(cle) or "").strip())
            if quand.tzinfo is None and horaires_scan.PARIS is not None:
                quand = quand.replace(tzinfo=horaires_scan.PARIS)
            return quand.timestamp()
        except (ValueError, OverflowError, OSError):
            continue
    return None


def _photos(ad):
    images = _bloc(ad.get("images"))
    for cle in ("urls", "urls_large", "urls_thumb"):
        if isinstance(images.get(cle), list):
            photos = photos_leboncoin(images[cle])
            if photos:
                return photos
    return photos_leboncoin([images.get("small_url"), images.get("thumb_url")])[:1]


def _avis_vendeur(ad):
    """(note sur 5, nombre d'avis) si la page les donne. Note 0..1 ramenée sur 5."""
    valeurs = {}
    for attribut in ad.get("attributes") if isinstance(ad.get("attributes"), list) else []:
        if isinstance(attribut, dict) and isinstance(attribut.get("key"), str):
            valeurs[attribut["key"]] = attribut.get("value")
    note = nombre = None
    note_brute = valeurs.get("rating_score")
    if type(note_brute) in (int, float, str):  # type() exclut bool
        try:
            brut = float(note_brute)
            if 0 <= brut <= 5:
                note = round(brut * 5, 1) if brut <= 1 else round(brut, 1)
        except (TypeError, ValueError, OverflowError):
            pass
    avis_brut = valeurs.get("rating_count")
    if type(avis_brut) in (int, float, str):  # type() exclut bool
        try:
            nombre = max(0, int(avis_brut))
        except (TypeError, ValueError, OverflowError):
            pass
    return note, nombre


def lire_annonce(ad):
    """Annonce normalisée, ou None sans ID, titre ou URL sûre."""
    if not isinstance(ad, dict):
        return None
    ident = ""
    for brut_id in (ad.get("list_id"), ad.get("ad_id")):
        if type(brut_id) is int and brut_id > 0:
            brut_id = str(brut_id)
        elif isinstance(brut_id, str):
            brut_id = brut_id.strip()
        else:
            continue
        if brut_id.isascii() and brut_id.isdigit() and brut_id.lstrip("0"):
            ident = brut_id
            break
    titre = " ".join(_premier_texte(ad.get("subject"), ad.get("title")).split())
    try:
        url = canonical_leboncoin(urljoin(SITE, _texte(ad.get("url"))))
    except ValueError:
        return None
    if not titre or url.rsplit("/", 1)[1] != ident:
        return None
    lieu = _bloc(ad.get("location"))
    ville = _premier_texte(lieu.get("city"), lieu.get("city_label"))
    code_brut = lieu.get("zipcode")
    code = str(code_brut) if type(code_brut) is int and code_brut > 0 else _premier_texte(code_brut)
    note, avis = _avis_vendeur(ad)
    return dict(
        id=ident,
        url=url,
        titre=titre,
        description=_premier_texte(ad.get("body"), ad.get("description")),
        prix_centimes=_prix_centimes(ad),
        disponible=str(ad.get("status") or "active").strip().lower() == "active",
        photos=_photos(ad),
        vendeur=" ".join(_texte(_bloc(ad.get("owner")).get("name")).split()),
        note_vendeur=note,
        avis_vendeur=avis,
        localisation=texte_localisation(ville if code in ville else f"{ville} {code}"),
        publie_ts=_date(ad),
    )


def extraire_annonces(contenu):
    """Annonces d'une page de recherche, des plus récentes aux plus anciennes.

    Lève RefusLeboncoin sur une page de blocage, FormatInattendu si les données
    ne sont pas reconnues : « 0 annonce » ne doit jamais masquer une panne.
    """
    if isinstance(contenu, bytes):
        texte = contenu.decode("utf-8-sig", "replace")
    else:
        texte = _texte(contenu)
    m = RE_NEXT_DATA.search(texte)
    brut = m.group(1) if m else (texte if texte.lstrip().startswith("{") else "")
    ads = None
    if brut:
        try:
            ads = _chercher_ads(json.loads(brut))
        except (ValueError, RecursionError):
            ads = None
    if ads is None:
        if RE_BLOCAGE.search(texte):
            raise RefusLeboncoin("page de vérification anti-bot")
        raise FormatInattendu("données de recherche introuvables dans la page")
    annonces = {}
    for ad in ads:
        annonce = lire_annonce(ad)
        if annonce:
            ident = annonce["id"]
            ancienne = annonces.get(ident)
            if ancienne is None or (
                ancienne["prix_centimes"] is None and annonce["prix_centimes"] is not None
            ):
                annonces[ident] = annonce
    if ads and not annonces:
        raise FormatInattendu("annonces présentes mais illisibles")
    # Les annonces mises en avant cassent l'ordre du site : on retrie par date.
    return sorted(annonces.values(), key=lambda a: a["publie_ts"] or 0, reverse=True)


def fiche_vers_json(annonce):
    """Contrat JSON lu par searcher.ingest. ValueError si la fiche est inutilisable."""
    if not isinstance(annonce, dict):
        raise ValueError("Fiche incomplète")
    prix = annonce.get("prix_centimes")
    titre = _texte(annonce.get("titre")).strip()[:250]
    brut_description = annonce.get("description")
    if brut_description is not None and not isinstance(brut_description, str):
        raise ValueError("Fiche incomplète")
    description = (brut_description or "").strip() or "Description à lire sur le site."
    disponible = annonce.get("disponible", True)
    if type(prix) is not int or prix <= 0 or not titre or type(disponible) is not bool:
        raise ValueError("Fiche incomplète")
    texte_prix = f"{prix // 100}.{prix % 100:02d}"
    cents(texte_prix)
    payload = {
        "url": canonical_leboncoin(annonce.get("url")),
        "plateforme": LEBONCOIN,
        "titre": titre,
        "description": description[:5000],
        "disponible": disponible,
        "prix": texte_prix,
    }
    vendeur = _texte(annonce.get("vendeur")).strip()
    if vendeur:
        payload["vendeur"] = vendeur[:80]
    note, avis = annonce.get("note_vendeur"), annonce.get("avis_vendeur")
    if type(note) in (int, float) and 0 <= note <= 5:
        payload["note_vendeur"] = note
    if type(avis) is int and avis >= 0:
        payload["avis_vendeur"] = avis
    lieu = texte_localisation(annonce.get("localisation"))
    if lieu:
        payload["localisation"] = lieu
    sources = annonce.get("photos")
    photos = photos_leboncoin(sources if isinstance(sources, (list, tuple)) else [])
    payload["photo"] = photos[0] if photos else ""
    if photos:
        payload["photos"] = photos
        payload["photo_urls"] = photos
    return payload


# ---------------------------------------------------------------- État en base


@contextmanager
def _base(root):
    """ram.sqlite, avec les deux tables propres à Leboncoin."""
    with database(Path(root)) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS leboncoin_vus("
            "id TEXT PRIMARY KEY, prix_centimes INTEGER, ts REAL)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS leboncoin_etat("
            "id INTEGER PRIMARY KEY CHECK(id=1), refus INTEGER NOT NULL DEFAULT 0, "
            "reprise_ts REAL NOT NULL DEFAULT 0, arret INTEGER NOT NULL DEFAULT 0, "
            "motif TEXT NOT NULL DEFAULT '', dernier_appel_ts REAL NOT NULL DEFAULT 0, "
            "rotation INTEGER NOT NULL DEFAULT 0)"
        )
        db.execute("INSERT OR IGNORE INTO leboncoin_etat(id) VALUES(1)")
        if not any(c[1] == "validation_requise" for c in db.execute("PRAGMA table_info(leboncoin_etat)")):
            db.execute(
                "ALTER TABLE leboncoin_etat ADD COLUMN validation_requise INTEGER NOT NULL DEFAULT 0"
            )
        if not any(c[1] == "derniere_validation_ts" for c in db.execute("PRAGMA table_info(leboncoin_etat)")):
            db.execute("ALTER TABLE leboncoin_etat ADD COLUMN derniere_validation_ts REAL")
        colonnes = {c[1] for c in db.execute("PRAGMA table_info(leboncoin_etat)")}
        if "restreint" not in colonnes:
            db.execute("ALTER TABLE leboncoin_etat ADD COLUMN restreint INTEGER NOT NULL DEFAULT 0")
        if "prochaine_sonde_ts" not in colonnes:
            db.execute("ALTER TABLE leboncoin_etat ADD COLUMN prochaine_sonde_ts REAL NOT NULL DEFAULT 0")
        # L'écriture précédente sérialise la migration des anciennes bases.
        if not any(c[1] == "disponible" for c in db.execute("PRAGMA table_info(leboncoin_vus)")):
            db.execute("ALTER TABLE leboncoin_vus ADD COLUMN disponible INTEGER NOT NULL DEFAULT 1")
        yield db


CHAMPS_ETAT = ("refus", "reprise_ts", "arret", "motif", "dernier_appel_ts", "rotation", "validation_requise",
               "derniere_validation_ts", "restreint", "prochaine_sonde_ts")


def etat_crm(root, cfg):
    """Lecture seule, même avant le premier démarrage ou la migration."""
    root = Path(root)
    fichier = root / "ram.sqlite"
    etat = {}
    if fichier.is_file():
        with closing(sqlite3.connect(fichier.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            if db.execute("PRAGMA table_info(leboncoin_etat)").fetchone():
                etat = dict(db.execute("SELECT * FROM leboncoin_etat WHERE id=1").fetchone() or {})
    if etat.get("restreint") or "restreint" in str(etat.get("motif") or "").lower():
        statut = "restreint"
    elif etat.get("validation_requise"):
        statut = "validation requise"
    elif (cfg.get("leboncoin_actif") is not True or etat.get("arret")
          or etat.get("reprise_ts", 0) > time.time()
          or (root / "STOP").exists() or (root / "PAUSE").exists()):
        statut = "en pause"
    else:
        statut = "actif"
    return {"statut": statut, "derniere_validation_ts": etat.get("derniere_validation_ts")}


def lire_etat(root):
    with _base(root) as db:
        ligne = db.execute(f"SELECT {','.join(CHAMPS_ETAT)} FROM leboncoin_etat").fetchone()
    etat = dict(zip(CHAMPS_ETAT, ligne))
    # Ancien motif écrit à la main : « acces restreint - pause 6h ».
    if not etat.get("restreint") and "restreint" in str(etat.get("motif") or "").lower():
        etat["restreint"] = 1
        if not etat.get("prochaine_sonde_ts"):
            # La pause enregistrée durait 6 h : la première sonde tombe 2 h après le blocage.
            reprise = float(etat.get("reprise_ts") or 0)
            etat["prochaine_sonde_ts"] = (reprise - 4 * 3600) if reprise else (time.time() + SONDE_RESTREINT_S)
    return etat


def maj_etat(root, **valeurs):
    if not set(valeurs) <= set(CHAMPS_ETAT):
        raise ValueError("Champ d'état inconnu")
    with _base(root) as db:
        db.execute(
            "UPDATE leboncoin_etat SET " + ",".join(f"{c}=?" for c in valeurs),
            tuple(valeurs.values()),
        )


def prix_vu(root, ident):
    """(déjà vue, prix connu en centimes ou None)."""
    vue, prix, _ = _derniere_fiche(root, ident)
    return vue, prix


def _derniere_fiche(root, ident):
    with _base(root) as db:
        ligne = db.execute(
            "SELECT prix_centimes, disponible FROM leboncoin_vus WHERE id=?", (str(ident),)
        ).fetchone()
    return (True, ligne[0], bool(ligne[1])) if ligne else (False, None, None)


def marquer_vu(root, ident, prix_centimes=None, disponible=True):
    with _base(root) as db:
        db.execute(
            "INSERT INTO leboncoin_vus(id,prix_centimes,ts,disponible) VALUES(?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET prix_centimes=excluded.prix_centimes, "
            "ts=excluded.ts, disponible=excluded.disponible",
            (str(ident), prix_centimes, time.time(), disponible),
        )


def noter_sante(root, statut, detail):
    """Santé réelle du composant : « ok », « ko » ou « pause », jamais « inconnu »."""
    if statut not in ("ok", "ko", "pause"):
        raise ValueError("Statut de santé inconnu")
    try:
        import crm

        return crm.noter_sante(root, COMPOSANT, statut=statut, detail=detail)
    except Exception as exc:
        log.warning("Santé Leboncoin non enregistrée (%s)", type(exc).__name__)
        return False


# ---------------------------------------------------------------- Dépôt


def deposer(root, annonces, age_max=AGE_MAX_S, maximum=MAX_DEPOTS_PASSE, maintenant=None):
    """Dépose les nouveautés, baisses de prix et changements de disponibilité.

    Une annonce neuve mais trop ancienne est seulement mémorisée : le premier
    passage n'inonde pas Discord, et une baisse de prix future sera signalée.
    """
    maintenant = time.time() if maintenant is None else maintenant
    retenues = []
    vus_lot = set()
    for annonce in annonces or []:
        if not isinstance(annonce, dict):
            continue
        brut_id = annonce.get("id")
        if isinstance(brut_id, bool) or not isinstance(brut_id, (str, int)):
            continue
        ident = str(brut_id).strip()
        if not ident or ident in vus_lot:
            continue
        try:
            payload = fiche_vers_json(annonce)
        except ValueError:
            continue  # sans prix ou fiche invalide : pas mémorisée
        prix = annonce["prix_centimes"]
        vue, ancien, disponible = _derniere_fiche(root, ident)
        if vue and disponible == payload["disponible"] and not (ancien and prix < ancien):
            continue
        publie = annonce.get("publie_ts")
        if isinstance(publie, bool) or not isinstance(publie, (int, float)):
            publie = None
        if not vue and age_max is not None and publie and maintenant - publie > age_max:
            marquer_vu(root, ident, prix, payload["disponible"])
            continue
        vus_lot.add(ident)
        retenues.append((ident, prix, payload))
        if maximum is not None and len(retenues) >= maximum:
            break  # le reste n'est pas mémorisé : il passera la fois suivante
    # Les plus récentes sont gardées, mais écrites en dernier : le flux du CRM
    # affiche d'abord le dernier événement importé.
    for ident, prix, payload in reversed(retenues):
        ecrire_annonce(root, payload)
        marquer_vu(root, ident, prix, payload["disponible"])
    return len(retenues)


def importer_fichier(root, chemin):
    """Importe une page enregistrée à la main : aucun accès réseau, aucune limite d'âge."""
    chemin = Path(chemin)
    if chemin.stat().st_size > MAX_FICHIER_OCTETS:
        raise ValueError("Fichier trop grand")
    annonces = extraire_annonces(chemin.read_bytes().decode("utf-8-sig", "replace"))
    return len(annonces), deposer(root, annonces, age_max=None, maximum=None)


# ---------------------------------------------------------------- Recherche


def requetes_iphone_ecran_casse():
    """« iphone <modèle> écran cassé », depuis la liste iPhone des niches si elle existe."""
    try:
        from niches import REQUETES as requetes_niches
        base = list(requetes_niches.get("iphone") or REQUETES["iphone"])
    except Exception:
        base = list(REQUETES["iphone"])
    sortie = []
    for brut in base:
        texte = str(brut or "").strip()
        if not texte:
            continue
        bas = texte.lower()
        if "écran cassé" not in bas and "ecran casse" not in bas:
            texte = f"{texte} écran cassé"
        if texte not in sortie:
            sortie.append(texte)
    return sortie or ["iphone écran cassé"]


def recherches(cfg):
    """[(niche, texte), …]. iPhone actif : uniquement les recherches écran cassé 12–14."""
    from niches import niches_actives

    actives = [n for n in niches_actives(cfg) if n in REQUETES]
    if "iphone" in actives:
        return [("iphone", q) for q in requetes_iphone_ecran_casse()]
    iphone = [("iphone", q) for q in REQUETES["iphone"]] if "iphone" in actives else []
    autres_listes = [[(n, q) for q in REQUETES[n]] for n in actives if n != "iphone"]
    autres = [
        liste[i]
        for i in range(max(map(len, autres_listes), default=0))
        for liste in autres_listes
        if i < len(liste)
    ]
    if not iphone or not autres:
        return iphone or autres
    sortie, ia = [], 0
    for i, item in enumerate(iphone):
        sortie.append(item)
        if i % 2 == 1:
            sortie.append(autres[ia % len(autres)])
            ia += 1
    while ia < len(autres):
        sortie.append(autres[ia])
        ia += 1
    return sortie


def url_recherche(cfg, niche, texte):
    plafond = plafond_iphone_centimes(cfg) if niche == "iphone" else plafond_article_centimes(cfg)
    maximum = max(1, plafond // 100)
    if niche == "iphone":
        try:
            from vinted_searcher import _bornes_recherche_iphone
            _mini, max_modele = _bornes_recherche_iphone(cfg, texte)
            if max_modele > 0:
                maximum = int(max_modele)
        except Exception:
            pass
    params = dict(
        text=texte,
        price=f"{min(PRIX_MIN_EUROS[niche], maximum)}-{maximum}",
        sort="time",
        order="desc",
    )
    return f"{SITE}/recherche?" + urlencode(params)


def _nombre(cfg, cle, defaut):
    try:
        return float((cfg or {}).get(cle, defaut))
    except (TypeError, ValueError):
        return float(defaut)


def bornes_lentes(cfg=None):
    """Cadence lente après reprise : au moins 3 min, au plus la borne haute, avec jitter."""
    bas = _nombre(cfg, "leboncoin_lent_min_s", LENT_MIN_S)
    haut = _nombre(cfg, "leboncoin_lent_max_s", LENT_MAX_S)
    if cfg and "leboncoin_intervalle_s" in cfg and "leboncoin_lent_min_s" not in cfg:
        # Réglage CRM existant : sert de minimum s'il est déjà lent.
        bas = max(bas, _nombre(cfg, "leboncoin_intervalle_s", bas))
    bas = max(LENT_MIN_S, bas)
    haut = max(bas, haut)
    return bas, haut


def delai_sonde(cfg=None):
    """Secondes entre deux sondes en accès restreint (2 h par défaut, jamais sous 30 min)."""
    return max(1800.0, _nombre(cfg, "leboncoin_sonde_restreint_s", SONDE_RESTREINT_S))


def intervalle(maintenant=None, rng=random, cfg=None):
    """3 à 5 min au hasard par défaut (mode lent), réglable."""
    return rng.uniform(*bornes_lentes(cfg))


def lire_retry_after(valeur, maintenant=None):
    """En-tête Retry-After (secondes ou date HTTP) en secondes, borné à 24 h."""
    texte = str(valeur or "").strip()
    try:
        secondes = float(texte) if texte.isascii() and texte.isdigit() else (
            parsedate_to_datetime(texte).timestamp()
            - (time.time() if maintenant is None else maintenant)
        )
    except (TypeError, ValueError, IndexError, OverflowError):
        return 0.0
    return max(0.0, min(float(RETRY_AFTER_MAX_S), secondes))


def lire_page(page, url):
    """Ouvre UNE page de recherche publique et renvoie ses annonces."""
    reponse = page.goto(url, wait_until="domcontentloaded", timeout=30000)
    statut = reponse.status if reponse is not None else None
    try:
        contenu = page.content()
    except Exception:
        contenu = ""
    if RE_RESTREINT.search(contenu or ""):
        raise AccesRestreint("accès restreint")
    if statut in (401, 403, 405, 429):
        entetes = reponse.headers or {}
        motif = f"HTTP {statut}"
        if statut == 403:
            motif += " · accès refusé"
            try:
                blocage = RE_BLOCAGE.search(page.content())
            except Exception:
                # Une navigation peut rendre le DOM indisponible. Garder la pause HTTP.
                blocage = None
            if blocage:
                motif += " (vérification anti-bot)"
        raise RefusLeboncoin(motif, lire_retry_after(entetes.get("retry-after")))
    if statut is not None and statut >= 400:
        raise OSError(f"HTTP {statut}")
    arrivee = urlsplit(page.url)
    if arrivee.netloc.lower() not in HOTES_ANNONCE_LEBONCOIN or not arrivee.path.startswith("/recherche"):
        raise RefusLeboncoin("redirection hors de la recherche publique")
    if page.evaluate(CAPTCHA_VISIBLE):
        raise RefusLeboncoin("CAPTCHA affiché")
    try:
        return extraire_annonces(page.content())
    except RefusLeboncoin as exc:
        if RE_RESTREINT.search(contenu or ""):
            raise AccesRestreint("accès restreint") from exc
        raise


def profil_navigateur():
    """Profil réservé à Leboncoin, sans compte : ni celui d'achat, ni celui de Vinted."""
    local = os.environ.get("LOCALAPPDATA")
    base = Path(local) if local else Path.home() / ".local" / "share"
    return base / "Resell-Autobuy" / "Edge-Leboncoin"


def verifier_isolation(profil=None):
    import edge_projet
    import vinted_searcher

    profil = Path(profil or profil_navigateur()).resolve()
    for autre in (edge_projet.PROFIL, vinted_searcher.profil_navigateur()):
        autre = Path(autre).resolve()
        if profil == autre or profil in autre.parents or autre in profil.parents:
            raise RuntimeError("Isolation Edge rompue : Leboncoin doit avoir son propre profil.")
    return profil


@contextmanager
def ouvrir_navigateur(visible=False):
    """Edge ordinaire, sans masquer l'automatisation ni changer le User-Agent.

    La collecte utilise le profil dédié en fenêtre visible réduite : la session
    validée à la main l'a été dans ce même Edge visible.
    """
    from playwright.sync_api import sync_playwright

    profil = verifier_isolation()
    profil.mkdir(parents=True, exist_ok=True)
    # Fenêtre visible : Edge réel (canal msedge), profil persistant dédié Edge-Leboncoin.
    args = ["--no-first-run", "--no-default-browser-check"]
    options = dict(
        user_data_dir=str(profil),
        headless=False,
        locale="fr-FR",
        timezone_id="Europe/Paris",
        viewport={"width": 1280, "height": 900},
        args=args,
    )
    canal = canal_navigateur()
    if canal:
        options["channel"] = canal
    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(**options)
        try:
            yield ctx.pages[0] if ctx.pages else ctx.new_page()
        finally:
            ctx.close()


# ---------------------------------------------------------------- Passe et boucle


def _fichier_cadence(root):
    return Path(root) / "leboncoin_cadence.json"


def _acces_recents(root, maintenant):
    try:
        valeurs = json.loads(_fichier_cadence(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return sorted(float(t) for t in valeurs if isinstance(t, (int, float)) and maintenant - float(t) < 3600)


def noter_acces(root, maintenant=None):
    maintenant = time.time() if maintenant is None else maintenant
    recents = _acces_recents(root, maintenant) + [maintenant]
    _fichier_cadence(root).write_text(json.dumps(recents[-MAX_PAGES_HEURE * 2:]), encoding="utf-8")


def attente_quota(root, maintenant=None):
    """Secondes avant qu'une place se libère si MAX_PAGES_HEURE pages ont été lues dans l'heure."""
    maintenant = time.time() if maintenant is None else maintenant
    recents = _acces_recents(root, maintenant)
    if len(recents) < MAX_PAGES_HEURE:
        return 0.0
    return max(0.0, recents[-MAX_PAGES_HEURE] + 3600 - maintenant)


def attente_due(root, maintenant=None):
    """Secondes à attendre avant le prochain accès : refus, débit minimal ou quota horaire."""
    maintenant = time.time() if maintenant is None else maintenant
    etat = lire_etat(root)
    quota = attente_quota(root, maintenant)
    # Une horloge reculée ne doit pas bloquer des jours entiers.
    debit = min(LENT_MIN_S, etat["dernier_appel_ts"] + LENT_MIN_S - maintenant)
    refus = min(float(RETRY_AFTER_MAX_S), etat["reprise_ts"] - maintenant)
    return max(0.0, debit, refus, quota)


def noter_restriction(root, exc, cfg=None):
    """Accès restreint : aucune fenêtre, aucun ping, une sonde dans 2 h."""
    delai = delai_sonde(cfg)
    motif = str(exc)[:200] or "accès restreint"
    maj_etat(
        root, restreint=1, prochaine_sonde_ts=time.time() + delai,
        validation_requise=0, arret=0, motif=motif,
        reprise_ts=time.time() + delai,
    )
    detail = f"restreint · prochaine sonde dans {delai / 3600:.1f} h · {motif}"
    noter_sante(root, "pause", detail)
    log.warning("Leboncoin : %s. Aucun contournement.", detail)
    return delai


def noter_refus(root, exc, cfg=None):
    """Enregistre le refus : santé ko, pause en base, arrêt au troisième d'affilée."""
    if isinstance(exc, AccesRestreint) or RE_RESTREINT.search(str(exc) or ""):
        return noter_restriction(root, exc, cfg)
    refus = int(lire_etat(root)["refus"]) + 1
    delai = max(
        delai_backoff(refus, base=PAUSE_REFUS_S, plafond=PAUSE_REFUS_MAX_S), exc.retry_after
    )
    arret = refus >= REFUS_AVANT_ARRET
    motif = str(exc)[:200]
    texte = motif.lower()
    validation = ("403" in texte or "captcha" in texte or "anti-bot" in texte
                  or "vérification" in texte) and not isinstance(exc, FormatInattendu)
    deja = bool(lire_etat(root)["validation_requise"])
    if validation:
        arret = True
    maj_etat(root, refus=refus, reprise_ts=time.time() + delai, arret=int(arret), motif=motif,
             validation_requise=int(validation or deja))
    detail = f"{motif} · pause {delai / 60:.0f} min"
    if validation or deja:
        detail = f"validation requise · {motif} · {VALIDATION_CMD}"
    elif arret:
        detail += f" · {refus} refus de suite, reprise manuelle requise (--reprendre)"
    detail += f" · {IMPORT_MANUEL}"
    noter_sante(root, "ko", detail)
    log.warning("Leboncoin : %s. Aucun contournement.", detail)
    try:
        import crm

        # Alerte CRM seulement : la file urgente et le compteur CAPTCHA sont ceux de Vinted.
        crm.noter_alerte(root, "Leboncoin · " + detail, type_="bloque", composant=COMPOSANT)
    except Exception as erreur:
        log.warning("Alerte Leboncoin non enregistrée (%s)", type(erreur).__name__)
    if validation and not deja:
        try:
            from vinted_searcher import deposer_alerte_ipc

            # File d'alertes lue par Discord : aucun envoi direct depuis le chercheur.
            deposer_alerte_ipc(root, f"Leboncoin · validation requise · {detail}. "
                               "La collecte est en pause. " + VALIDATION_CMD)
            import crm

            # deposer_alerte_ipc note l'alerte comme « searcher » : garder la dernière au nom de Leboncoin.
            crm.noter_alerte(root, "Leboncoin · " + detail, type_="bloque", composant=COMPOSANT)
        except Exception as erreur:
            log.warning("Notification Leboncoin non déposée (%s)", type(erreur).__name__)
    return delai


def passe(root, cfg, page):
    """Une page de recherche → dépôts. Renvoie leur nombre, ou lève l'erreur rencontrée."""
    liste = recherches(cfg)
    if not liste:
        return 0
    if lire_etat(root)["validation_requise"]:
        raise RefusLeboncoin("validation requise")
    rotation = int(lire_etat(root)["rotation"])
    noter_acces(root)
    # Écrit AVANT l'accès : un plantage ne permet pas de relire aussitôt.
    maj_etat(root, rotation=rotation + 1, dernier_appel_ts=time.time())
    niche, texte = liste[rotation % len(liste)]
    try:
        annonces = lire_page(page, url_recherche(cfg, niche, texte))
    except RefusLeboncoin as exc:
        noter_refus(root, exc)
        raise
    maj_etat(root, refus=0, reprise_ts=0, arret=0, motif="", restreint=0, prochaine_sonde_ts=0)
    depots = deposer(root, annonces)
    noter_sante(root, "ok", f"« {texte} » : {len(annonces)} annonce(s) lue(s), {depots} dépôt(s)")
    return depots


def _attendre(root, secondes, statut, detail, dormir=time.sleep):
    """Attend en renouvelant la santé. False dès que STOP est demandé."""
    fin = time.monotonic() + max(0.0, secondes)
    battement = 0.0
    while not (root / "STOP").exists():
        reste = fin - time.monotonic()
        if reste <= 0:
            return True
        if time.monotonic() >= battement:
            noter_sante(root, statut, detail)
            battement = time.monotonic() + BATTEMENT_S
        dormir(min(1.0, reste))
    return False


def _refus_de_depart(root, cfg):
    """(code, message) si aucun accès réseau n'est permis maintenant, sinon None."""
    if cfg.get("leboncoin_actif") is not True:
        return CODE_DESACTIVE, "Leboncoin désactivé (leboncoin_actif = false dans config.toml)."
    if (root / "STOP").exists():
        return CODE_PAUSE, "Bot arrêté (STOP) : lance-le d'abord, c'est lui qui importe les fiches."
    if lire_etat(root)["validation_requise"]:
        return CODE_PAUSE, f"Validation requise ({lire_etat(root)['motif']}). {VALIDATION_CMD}"
    if lire_etat(root)["arret"]:
        return CODE_PAUSE, (
            f"Arrêt après {REFUS_AVANT_ARRET} refus de suite ({lire_etat(root)['motif']}). "
            "Vérifie Leboncoin dans ton navigateur, puis --reprendre."
        )
    return None


def une_fois(root, cfg, ouvrir=ouvrir_navigateur):
    refus = _refus_de_depart(root, cfg)
    if refus:
        return refus
    if (root / "PAUSE").exists():
        return CODE_PAUSE, "Bot en pause."
    attente = attente_due(root)
    if attente > 0:
        return CODE_PAUSE, f"Trop tôt : prochain accès possible dans {attente:.0f} s."
    try:
        with ouvrir() as page:
            depots = passe(root, cfg, page)
    except RefusLeboncoin as exc:
        return CODE_PAUSE, f"Leboncoin a refusé la lecture ({exc}). Pause enregistrée."
    except Exception as exc:
        noter_sante(root, "ko", f"lecture impossible : {type(exc).__name__}")
        log.exception("Lecture Leboncoin interrompue")
        return CODE_ERREUR, f"Lecture impossible ({type(exc).__name__})."
    return CODE_OK, f"{depots} fiche(s) déposée(s)."



def _ping_validation_unique(root):
    """Un seul ping Discord par épisode de blocage."""
    marque = Path(root) / "leboncoin_ping_validation"
    if marque.exists():
        return
    try:
        from vinted_searcher import deposer_alerte_ipc
        deposer_alerte_ipc(
            root,
            "Leboncoin · CAPTCHA ou 403. Résous la vérification dans la fenêtre Edge ouverte sur ce PC. "
            "La collecte reprend toute seule ensuite.",
        )
        marque.write_text(str(time.time()), encoding="utf-8")
    except Exception as erreur:
        log.warning("Ping Leboncoin non déposé (%s)", type(erreur).__name__)


def _attendre_validation_humaine(root, dormir=time.sleep, ouvrir=None):
    """Ouvre Edge visible sur la page bloquée et reprend dès qu'une recherche est lisible.

    Ne résout pas le CAPTCHA. False seulement si STOP est demandé.
    """
    root = Path(root)
    etat = lire_etat(root)
    if etat["arret"] and not etat["validation_requise"]:
        maj_etat(root, validation_requise=1)
    noter_sante(root, "ko", "validation requise · fenêtre Edge ouverte · en attente de résolution")
    url = f"{SITE}/recherche?" + urlencode({"text": "iphone 13 écran cassé", "sort": "time", "order": "desc"})
    try:
        with (ouvrir or (lambda: ouvrir_navigateur(visible=True)))() as page:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            try:
                contenu = page.content()
            except Exception:
                contenu = ""
            if RE_RESTREINT.search(contenu or ""):
                # Blocage dur : rien à résoudre. Pas de ping, on repasse en sondes espacées.
                noter_restriction(root, AccesRestreint("accès restreint"))
                return True
            _ping_validation_unique(root)
            while not (root / "STOP").exists():
                try:
                    if RE_RESTREINT.search(page.content() or ""):
                        noter_restriction(root, AccesRestreint("accès restreint"))
                        return True
                except Exception:
                    pass
                ferme = getattr(page, "is_closed", None)
                if callable(ferme):
                    try:
                        if ferme():
                            return True
                    except Exception:
                        return True
                if page_validee(page):
                    maj_etat(root, derniere_validation_ts=time.time(), validation_requise=0,
                             arret=0, refus=0, reprise_ts=0, motif="")
                    (root / "leboncoin_ping_validation").unlink(missing_ok=True)
                    noter_sante(root, "ok", "session validée, collecte reprise")
                    return True
                noter_sante(root, "ko", "validation requise · fenêtre Edge ouverte · en attente de résolution")
                dormir(2.0)
    except Exception as exc:
        log.warning("Fenêtre de validation Leboncoin indisponible (%s)", type(exc).__name__)
        return _attendre(root, 20.0, "ko", "validation requise · nouvelle ouverture de la fenêtre", dormir)
    return not (root / "STOP").exists()


class _SessionEdge:
    """Garde un seul Edge visible ouvert pendant la collecte lente, au lieu de l'ouvrir et le fermer à chaque page."""

    def __init__(self, ouvrir):
        self.ouvrir = ouvrir
        self.cm = None
        self.page = None

    def obtenir(self):
        if self.page is not None:
            ferme = getattr(self.page, "is_closed", None)
            if callable(ferme):
                try:
                    if ferme():
                        self.fermer()
                except Exception:
                    self.fermer()
        if self.page is None:
            if self.ouvrir is ouvrir_navigateur:
                self.cm = ouvrir_navigateur(visible=True)
            else:
                self.cm = self.ouvrir()
            self.page = self.cm.__enter__()
        return self.page

    def fermer(self):
        cm, self.cm, self.page = self.cm, None, None
        if cm is not None:
            try:
                cm.__exit__(None, None, None)
            except Exception:
                pass


def boucle(root, cfg, ouvrir=ouvrir_navigateur, dormir=time.sleep, charger=config):
    """Boucle jusqu'à STOP, désactivation ou arrêt de sécurité."""
    refus = _refus_de_depart(root, cfg)
    etat0 = lire_etat(root)
    bloque = bool(etat0["validation_requise"] or etat0["arret"])
    if refus and not (bloque and cfg.get("leboncoin_actif") is True and not (root / "STOP").exists()):
        return refus
    pannes = 0
    statut, detail = "ok", "démarrage"
    reste = 0.0
    session = _SessionEdge(ouvrir)
    try:
        while True:
            etat = lire_etat(root)
            if etat.get("restreint") and not etat["validation_requise"]:
                session.fermer()
                try:
                    cfg = charger()
                except (OSError, ValueError):
                    pass
                if cfg.get("leboncoin_actif") is not True:
                    return CODE_DESACTIVE, "Leboncoin désactivé (leboncoin_actif = false dans config.toml)."
                if (root / "STOP").exists():
                    return CODE_OK, "Arrêt demandé (STOP)."
                reste_sonde = float(etat.get("prochaine_sonde_ts") or 0) - time.time()
                if reste_sonde > 0:
                    if not _attendre(
                        root, min(reste_sonde, 60.0), "pause",
                        f"restreint · prochaine sonde dans {reste_sonde / 60:.0f} min", dormir,
                    ):
                        return CODE_OK, "Arrêt demandé (STOP)."
                    continue
                # Une seule sonde.
                try:
                    with ouvrir(visible=True) if ouvrir is ouvrir_navigateur else ouvrir() as page:
                        passe(root, cfg, page)
                except AccesRestreint:
                    pass  # noter_refus a replanifié la sonde
                except RefusLeboncoin:
                    pass  # CAPTCHA : la boucle passe au flux de validation humaine
                except Exception as exc:
                    log.warning("Sonde Leboncoin impossible (%s)", type(exc).__name__)
                    maj_etat(root, prochaine_sonde_ts=time.time() + delai_sonde(cfg), restreint=1)
                else:
                    noter_sante(root, "ok", "accès rétabli · reprise en mode lent")
                continue
            if etat["validation_requise"] or etat["arret"]:
                session.fermer()
                if not _attendre_validation_humaine(root, dormir, ouvrir=lambda: ouvrir(visible=True) if ouvrir is ouvrir_navigateur else ouvrir()):
                    return CODE_OK, "Arrêt demandé (STOP)."
                continue
            if etat["reprise_ts"] > time.time():
                statut, detail = "ko", f"en pause après refus : {etat['motif']} · {IMPORT_MANUEL}"
            if not _attendre(root, max(reste, attente_due(root)), statut, detail, dormir):
                return CODE_OK, "Arrêt demandé (STOP)."
            try:
                cfg = charger()
            except (OSError, ValueError):
                pass  # réglage illisible un instant : les derniers valides restent
            refus = _refus_de_depart(root, cfg)
            etat = lire_etat(root)
            if refus and (etat["validation_requise"] or etat["arret"]) and cfg.get("leboncoin_actif") is True:
                continue
            if refus:
                return refus
            if (root / "PAUSE").exists():
                statut, detail, reste = "pause", "bot en pause", 5.0
                continue
            try:
                passe(root, cfg, session.obtenir())
                statut, detail, pannes = "ok", "en attente de la prochaine page", 0
                reste = intervalle(cfg=cfg)
            except RefusLeboncoin:
                reste = 0.0  # la pause enregistrée en base fait foi
            except Exception as exc:
                pannes += 1
                log.exception("Lecture Leboncoin interrompue")
                statut, detail = "ko", f"lecture impossible : {type(exc).__name__}"
                noter_sante(root, statut, detail)
                reste = delai_backoff(pannes, base=INTERVALLE_S[1], plafond=3600)
    finally:
        session.fermer()
        if not lire_etat(root)["arret"]:  # sinon le motif du refus reste affiché
            noter_sante(root, "ko", "arrêté")


# ---------------------------------------------------------------- Ligne de commande


@contextmanager
def verrou(root):
    """Un seul chercheur Leboncoin à la fois."""
    root.mkdir(parents=True, exist_ok=True)
    with (root / "leboncoin.lock").open("a+b") as f:
        f.seek(0)
        try:
            try:
                import msvcrt

                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            except ImportError:
                import fcntl

                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise DejaLance from None
        yield  # la fermeture du fichier libère le verrou


def page_validee(page):
    """True si la page affichée est une recherche lisible, sans CAPTCHA ni blocage."""
    try:
        arrivee = urlsplit(page.url)
        if arrivee.netloc.lower() not in HOTES_ANNONCE_LEBONCOIN:
            return False
        if page.evaluate(CAPTCHA_VISIBLE):
            return False
        extraire_annonces(page.content())
        return True
    except Exception:
        return False


def valider_session(root, ouvrir=None, dormir=time.sleep):
    """Ouvre Edge visible sur le profil dédié. L'utilisateur résout le CAPTCHA lui-même.

    La validation n'est enregistrée que si une page de recherche devient lisible.
    Fermer la fenêtre sans page lisible laisse « validation requise ».
    """
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    url = f"{SITE}/recherche?" + urlencode({"text": "iphone", "sort": "time", "order": "desc"})
    valide = False
    try:
        with (ouvrir or (lambda: ouvrir_navigateur(visible=True)))() as page:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            while True:
                try:
                    if page.is_closed():
                        break
                except Exception:
                    break
                if page_validee(page):
                    valide = True
                    break
                dormir(2.0)
    except Exception as exc:
        print(f"Validation impossible ({type(exc).__name__}). Fermez Edge s'il utilise déjà ce profil.")
        return CODE_ERREUR
    if not valide:
        noter_sante(root, "ko", f"validation requise · {VALIDATION_CMD}")
        print("Validation non confirmée : aucune page de recherche lisible. La collecte reste en pause.")
        return CODE_PAUSE
    maj_etat(root, derniere_validation_ts=time.time(), validation_requise=0, arret=0, refus=0, reprise_ts=0, motif="")
    noter_sante(root, "ok", "session validée à la main")
    print("Session Leboncoin validée. La collecte peut reprendre.")
    return CODE_OK


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Chercheur Leboncoin (achat manuel uniquement).",
    )
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--fichier", help="importer une page de recherche enregistrée (sans réseau)")
    action.add_argument("--once", action="store_true", help="lire une seule page puis finir")
    action.add_argument("--loop", action="store_true", help="lire en boucle, poliment")
    action.add_argument("--reprendre", action="store_true", help="lever l'arrêt après 3 refus")
    action.add_argument("--validation", action="store_true",
                        help="ouvrir Edge visible pour résoudre le CAPTCHA à la main")
    parser.add_argument("--root", help="dossier de données (défaut : simulation/ ou local/)")
    args = parser.parse_args(argv)
    try:
        cfg = config()
    except (OSError, ValueError) as exc:
        print(f"Configuration illisible : {exc}")
        return CODE_ERREUR
    root = Path(args.root) if args.root else ROOT / ("simulation" if cfg["dry_run"] else "local")
    root.mkdir(parents=True, exist_ok=True)

    if args.fichier:
        try:
            lues, depots = importer_fichier(root, args.fichier)
        except (OSError, ValueError, RefusLeboncoin) as exc:
            print(f"Import impossible : {exc}")
            return CODE_ERREUR
        print(f"{lues} annonce(s) lue(s), {depots} fiche(s) déposée(s) dans {root / 'entree'}.")
        return CODE_OK
    if args.validation:
        return valider_session(root)
    if args.reprendre:
        if lire_etat(root)["validation_requise"]:
            print(f"Validation requise : --reprendre ne relance pas la collecte. {VALIDATION_CMD}")
            return CODE_PAUSE
        # La pause en cours reste due, et le compteur garde la pause suivante longue.
        maj_etat(root, arret=0)
        print(f"Arrêt levé. Prochain accès possible dans {attente_due(root):.0f} s.")
        return CODE_OK

    if cfg.get("leboncoin_actif") is not True:  # rien à créer ni à verrouiller
        code, message = _refus_de_depart(root, cfg)
        print(message)
        return code
    logging.basicConfig(
        filename=root / "leboncoin.log", level=logging.WARNING,
        format="%(asctime)s %(message)s", encoding="utf-8",
    )
    try:
        with verrou(root):
            code, message = (boucle if args.loop else une_fois)(root, cfg)
    except KeyboardInterrupt:
        code, message = CODE_OK, "Arrêt demandé."
    except DejaLance:
        code, message = CODE_DEJA_LANCE, "Un chercheur Leboncoin tourne déjà."
    except (OSError, sqlite3.Error) as exc:
        code, message = CODE_ERREUR, f"Données inaccessibles ({type(exc).__name__}). Relance le chercheur."
    print(message)
    return code


if __name__ == "__main__":
    sys.exit(main())
