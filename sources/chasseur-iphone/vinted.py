"""
Lecture des pages publiques de Vinted.

Pas de compte, pas de contournement : au plus une page toutes les 3 secondes,
et si Vinted refuse (403, 429, page anti-bot), on s'arrête et on fait une pause.
"""
from __future__ import annotations

import gzip
import html
import json
import logging
import random
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from analyse import reserve_pour

log = logging.getLogger("chasseur")
VINTED = "https://www.vinted.fr"
USER_AGENT = "ChasseurIphone/2.0 (outil perso, faible frequence)"
PAUSE_MIN = 3.0  # secondes minimum entre deux pages Vinted, pour tout le programme

_verrou = threading.Lock()
_file = threading.Lock()
_prioritaires = 0  # pages urgentes en attente : les autres les laissent passer
_derniere_requete = 0.0


session_bloquee = threading.Event()


def blocage_explicite(page: str) -> bool:
    titres = re.findall(r"<(?:h[1-3]|title)\b[^>]*>(?=(.{0,400}))", page, re.I | re.S)
    return any(re.match("Ta session a été bloquée", " ".join(re.sub(r"<[^>]*>", " ", html.unescape(t)).split()), re.I) for t in titres)


class BlocageVinted(Exception):
    """Vinted refuse de répondre : on ne force pas."""


class PageEnErreur(Exception):
    """La page est arrivée, mais le serveur de Vinted a planté en la fabriquant : on réessaiera plus tard."""


class AnnonceIntrouvable(Exception):
    """L'annonce a été supprimée."""


def une_seule_annonce(erreur: Exception) -> bool:
    """Vrai : le problème vient de cette annonce, on peut lire la suivante. Faux : Vinted bloque ou le réseau est coupé, on n'insiste pas."""
    reseau = isinstance(erreur, OSError) and not isinstance(erreur, urllib.error.HTTPError)
    return not reseau and not isinstance(erreur, BlocageVinted)


# Vinted garde environ 2 minutes une copie de chaque recherche : relire la même adresse plus tôt ne montre rien de neuf.
# En alternant quelques filtres équivalents (un prix maximum très haut), chaque lecture est à jour, sans lire plus souvent.
COPIE = 150
VARIANTES = 8
_usages: dict[str, dict[int, float]] = {}


def a_jour(url: str) -> str:
    """La même recherche, avec le filtre utilisé il y a le plus longtemps. Sans effet s'il y a déjà un prix maximum."""
    if "price_to=" in url:
        return url
    with _file:
        usages, maintenant = _usages.setdefault(url, {}), time.monotonic()
        libres = [k for k in range(VARIANTES) if maintenant - usages.get(k, -1e9) > COPIE]
        k = random.choice(libres) if libres else min(usages, key=usages.get)
        usages[k] = maintenant
    return f"{url}{'&' if '?' in url else '?'}price_to={9000 + 100 * k}"


def telecharger(url: str, priorite: bool = False) -> str:
    """Une page Vinted, jamais plus d'une toutes les PAUSE_MIN secondes. priorite=True passe devant les autres pages en attente."""
    global _prioritaires
    if priorite:
        with _file:
            _prioritaires += 1
        try:
            with _verrou:
                return _lire_page(url)
        finally:
            with _file:
                _prioritaires -= 1
    while True:
        while _prioritaires:
            time.sleep(0.05)
        with _verrou:
            if not _prioritaires:
                return _lire_page(url)


def _lire_page(url: str) -> str:
    global _derniere_requete
    attente = PAUSE_MIN - (time.monotonic() - _derniere_requete)
    if attente > 0:
        time.sleep(attente)
    if session_bloquee.is_set():
        raise BlocageVinted('Session bloquée, reprise manuelle uniquement')
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "text/html",
        "Accept-Language": "fr-FR,fr;q=0.9",
        "Accept-Encoding": "gzip",  # environ huit fois moins de données à transporter
    })
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            brut = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                brut = gzip.decompress(brut)
            page = brut.decode("utf-8", "replace")
            if blocage_explicite(page):
                session_bloquee.set()
                raise BlocageVinted("Session bloquée, reprise manuelle uniquement")
            return page
    except urllib.error.HTTPError as e:
        if e.code in (403, 429):
            raise BlocageVinted(f"Vinted a répondu {e.code}") from None
        if e.code in (404, 410):
            raise AnnonceIntrouvable(url) from None
        raise
    finally:
        _derniere_requete = time.monotonic()


# ---------------------------------------------------------------------------
# Liens
# ---------------------------------------------------------------------------

RE_ID_LIEN = re.compile(r"vinted\.[a-z.]{2,6}/(?:[a-z-]+/)?items/(\d+)", re.I)


def id_depuis_lien(lien: str) -> int | None:
    m = RE_ID_LIEN.search(lien or "")
    if m:
        return int(m.group(1))
    return int(lien) if (lien or "").strip().isdigit() else None


def url_annonce(annonce_id: int) -> str:
    return f"{VINTED}/items/{annonce_id}"


def url_recherche(texte: str, prix_min: float) -> str:
    # Pas de prix maximum : le bot doit voir aussi les annonces chères pour apprendre les prix.
    params = {"search_text": texte, "order": "newest_first", "price_from": int(prix_min)}
    return f"{VINTED}/catalog?" + urllib.parse.urlencode(params)


def frais_protection(prix: float) -> float:
    """Protection acheteurs Vinted : 0,70 € + 5 % du prix."""
    return round(prix * 0.05 + 0.70, 2)


# ---------------------------------------------------------------------------
# Page de recherche
# ---------------------------------------------------------------------------

@dataclass
class Annonce:
    id: int
    titre: str
    url: str
    image: str
    prix: float
    total: float  # prix + protection acheteurs
    etat: str
    modele_vinted: str  # champ « modèle » de Vinted (vide pour les coques, pièces...)
    marque: str = ""
    taille: str = ""


RE_IMG = re.compile(r'<img\b[^>]*data-testid="product-item-id-(\d+)--image--img"[^>]*>')
RE_ATTR = re.compile(r'(?<![\w-])([\w-]+)="([^"]*)"')
RE_LIEN = re.compile(r'href="(/items/(\d+)-[^"?#]*)')
RE_ALT = re.compile(
    r"^(?P<titre>.*?), (?:marque: (?P<marque>.*?), )?(?:modèle: (?P<modele>.*?), )?"
    r"(?:état: (?P<etat>.*?), )?(?:taille: (?P<taille>.*?), )?"
    r"(?P<prix>\d+(?:\.\d+)?)\s*€(?:, (?P<total>\d+(?:\.\d+)?)\s*€)?",
    re.S,
)
# Un vendeur peut écrire un prix dans son titre : le vrai est le dernier de la ligne.
RE_ALT_FIN = re.compile(RE_ALT.pattern + r"(?!.*\d\s*€)", re.S)


# Une vraie page de vérification : elle remplace tout le site. Le mot « datadome » seul ne prouve rien, il est dans toutes les pages.
RE_REFUS = re.compile(r"captcha-delivery\.com|cf-chl-|/cdn-cgi/challenge-platform/h/|id=\"challenge-|<title>\s*(?:Just a moment|Access denied|Attention Required|vinted\.[a-z]+)\s*[.!|<]", re.I)
RE_PLANTAGE = re.compile(r'E\{\\?"digest\\?":')  # erreur du serveur, laissée dans la page à la place des annonces
ERREURS_MAX, VIDES_MAX = 3, 15
_erreurs = 0  # pages en erreur de suite
_vides: dict[str, int] = {}  # recherche (titre de la page) -> lectures sans aucune annonce de suite : Vinted a peut-être changé sa page


def recherches_vides() -> int:
    return max(_vides.values(), default=0)


PAGE_MIN = 300_000  # une vraie page du site fait plus d'un million de caractères


def est_un_refus(page: str) -> bool:
    """Page de vérification reconnue, ou page bien trop courte pour venir du site : dans le doute, on s'arrête."""
    return len(page) < PAGE_MIN and (bool(RE_REFUS.search(page)) or "<html" not in page[:2000].lower() or "_next/static" not in page)


def garder_blocage(page: str):
    """Garde la dernière page de refus : pour savoir après coup si Vinted freinait vraiment, ou si la page était juste vide."""
    try:
        (Path(__file__).parent / "dernier_blocage.html").write_text(page, encoding="utf-8")
    except OSError:
        pass


def lire_recherche(page: str) -> list[Annonce]:
    liens = {int(i): chemin for chemin, i in RE_LIEN.findall(page)}
    annonces = []
    for m in RE_IMG.finditer(page):
        attrs = dict(RE_ATTR.findall(m.group(0)))
        alt = html.unescape(attrs.get("alt", ""))
        a = RE_ALT_FIN.match(alt) or RE_ALT.match(alt)
        if not a:
            continue
        id_ = int(m.group(1))
        prix = float(a["prix"])
        annonces.append(Annonce(
            id=id_,
            titre=a["titre"].strip(),
            url=VINTED + liens.get(id_, f"/items/{id_}"),
            image=html.unescape(attrs.get("src", "")),
            prix=prix,
            total=float(a["total"] or prix + frais_protection(prix)),
            etat=(a["etat"] or "").strip(),
            modele_vinted=(a["modele"] or "").strip(),
            marque=(a["marque"] or "").strip(),
            taille=(a["taille"] or "").strip(),
        ))
    global _erreurs
    titre = m.group(1)[:80] if (m := re.search(r"<title>([^<]*)", page)) else "?"
    _vides[titre] = 0 if annonces else _vides.get(titre, 0) + 1  # une catégorie peut devenir aveugle pendant que les autres marchent
    if _vides[titre] == VIDES_MAX:
        log.warning("%d lectures de suite sans aucune annonce (%s) : Vinted a peut-être changé sa page", VIDES_MAX, titre)
    if annonces:
        _erreurs = 0
    elif est_un_refus(page):
        garder_blocage(page)
        raise BlocageVinted("page de vérification anti-bot")
    elif RE_PLANTAGE.search(page):
        garder_blocage(page)
        _erreurs += 1
        log.info("Page de recherche en erreur chez Vinted (%d de suite), je passe", _erreurs)
        if _erreurs >= ERREURS_MAX:  # ça insiste : dans le doute, on fait comme si Vinted freinait
            _erreurs = 0
            raise BlocageVinted(f"{ERREURS_MAX} pages en erreur de suite")
    return annonces


# ---------------------------------------------------------------------------
# Fiche d'une annonce
# ---------------------------------------------------------------------------

@dataclass
class Fiche:
    titre: str
    description: str
    image: str
    prix: float | None
    disponible: bool
    reserve: bool
    vendeur: str = ""
    avis: int | None = None
    note: float | None = None  # sur 5
    pro: bool = False
    ajoute: str = ""  # « il y a 2 minutes »
    etat: str = ""
    photos: list[str] = field(default_factory=list)


RE_LDJSON = re.compile(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', re.S)
Q = r'\\?"'  # guillemet, échappé ou non (les données sont parfois dans une chaîne JSON)
RE_AVIS = re.compile(Q + r"feedback_count" + Q + r":(\d+)")
RE_NOTE = re.compile(Q + r"feedback_reputation" + Q + r":([\d.]+)")
RE_PRO = re.compile(Q + r"business" + Q + r":(true|false)")
RE_NOM = re.compile(Q + r"name" + Q + r":" + Q + r"([^\"\\]{1,60})" + Q)
RE_RESERVE = re.compile(Q + r"is_reserved" + Q + r":(true|false)")
RE_FERME = re.compile(Q + r"is_closed" + Q + r":(true|false)")
RE_AJOUTE = re.compile(r"Ajouté\s+(il y a [^<\"\\]{1,25}|hier|aujourd'hui)")
ETATS_LD = {"NewCondition": "Neuf", "UsedCondition": "Occasion", "RefurbishedCondition": "Reconditionné",
            "DamagedCondition": "Abîmé"}


def lire_photos(page: str, principale: str) -> list[str]:
    """Toutes les photos de l'annonce (la page contient aussi celles d'autres annonces : on prend la bonne galerie)."""
    id_photo = re.search(r"/t/([^/]+)/", principale or "")
    if not id_photo:
        return [principale] if principale else []
    t = page.replace('\\"', '"').replace("\\u0026", "&")
    dec = json.JSONDecoder()
    for m in re.finditer(r'"photos":(?=\[)', t):
        try:
            galerie, _ = dec.raw_decode(t, m.end())
        except json.JSONDecodeError:
            continue
        urls = []
        for p in galerie:
            if not isinstance(p, dict):
                continue
            tailles = [v for v in p.get("thumbnails") or [] if isinstance(v, dict) and v.get("url")]
            url = p.get("url") or (max(tailles, key=lambda v: v.get("width") or 0)["url"] if tailles else "")
            if url.startswith("https://images1.vinted.net/"):
                urls.append(url)
        if any(id_photo.group(1) in u for u in urls):
            return urls
    return [principale]


RE_PRODUIT = re.compile(r'<script[^>]*application/ld\+json[^>]*>[^<]{0,300}"@type"\s*:\s*"Product"')


def lire_fiche(page: str) -> Fiche | None:
    produit = None
    for bloc in RE_LDJSON.findall(page):
        try:
            data = json.loads(bloc)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and data.get("@type") == "Product":
            produit = data
            break
    if produit is None:
        if est_un_refus(page):
            raise BlocageVinted("page de vérification anti-bot")
        if RE_PLANTAGE.search(page) or RE_PRODUIT.search(page):  # erreur, ou page coupée en route : surtout ne pas la croire vendue
            raise PageEnErreur("page de l'annonce en erreur chez Vinted")
        return None

    offre = produit.get("offers") or {}
    if isinstance(offre, list):
        offre = offre[0] if len(offre) == 1 else {}
    if not isinstance(offre, dict):
        offre = {}
    try:
        prix = float(offre.get("price"))
    except (TypeError, ValueError):
        prix = None
    condition = str(offre.get("itemCondition") or "").rsplit("/", 1)[-1]
    ferme = RE_FERME.search(page)
    reserve = RE_RESERVE.search(page)
    image = produit.get("image") or ""
    if isinstance(image, list):
        image = image[0] if image else ""
    if isinstance(image, dict):
        image = image.get("url", "")
    fiche = Fiche(
        titre=str(produit.get("name") or ""),
        description=str(produit.get("description") or ""),
        image=str(image),
        prix=prix,
        disponible="InStock" in str(offre.get("availability") or "") and not (ferme and ferme.group(1) == "true"),
        reserve=bool(reserve and reserve.group(1) == "true") or reserve_pour(str(produit.get("name") or "")) or reserve_pour(str(produit.get("description") or "")),
        etat=ETATS_LD.get(condition, ""),
    )

    fiche.photos = lire_photos(page, fiche.image)

    # Infos vendeur : dans le bloc qui contient feedback_count
    m = RE_AVIS.search(page)
    if m:
        bloc = page[max(0, m.start() - 300):m.end() + 600]
        fiche.avis = int(m.group(1))
        if (n := RE_NOTE.search(bloc)):
            fiche.note = round(float(n.group(1)) * 5, 1)
        if (p := RE_PRO.search(bloc)):
            fiche.pro = p.group(1) == "true"
        if (nom := RE_NOM.search(page, m.end(), m.end() + 600)):
            fiche.vendeur = html.unescape(nom.group(1))
    if (a := RE_AJOUTE.search(page)):
        fiche.ajoute = a.group(1).replace("\xa0", " ")
    return fiche
