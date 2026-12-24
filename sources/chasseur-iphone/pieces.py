"""
Prix des pièces neuves, relevés une fois par jour sur iFixit (boutique française).

Le robots.txt d'iFixit autorise les pages « Parts » et « products » : on lit la page
des pièces de chaque modèle, puis la fiche de chaque pièce utile, avec au moins
4 secondes entre deux pages. Les prix sont ceux d'une boutique grand public :
plus chers que chez un grossiste, mais neufs, fiables et suivis dans le temps.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

log = logging.getLogger("chasseur")

IFIXIT = "https://www.ifixit.com/fr-fr"
USER_AGENT = "ChasseurIphone/2.0 (outil perso, prix des pieces 1 fois par jour)"
PAUSE_MIN = 4.0
_verrou = threading.Lock()
_derniere = 0.0

# Pièce du bot -> (mots qui doivent être dans l'adresse de la fiche, mots interdits)
TYPES = {
    "ecran": (("screen",), ("protector", "adhesive", "mesh", "cable", "bracket", "gasket", "tool")),
    "batterie": (("battery",), ("adhesive", "strip", "connector", "cable", "tool")),
    "dos": (("rear-glass",), ("adhesive", "tool")),
    "vitre_camera": (("rear-camera-lens",), ()),
    "camera": (("rear-camera",), ("lens", "bezel", "cover", "bracket")),
    "connecteur_charge": (("lightning-connector",), ()),
    "haut_parleur": (("loudspeaker",), ("mesh", "gasket", "adhesive")),
    "micro": (("microphone",), ()),
    "boutons": (("audio-control-cable",), ()),
}
TYPES_AUSSI = {"haut_parleur": (("earpiece-speaker",), ("mesh", "gasket", "adhesive")),
               "connecteur_charge": (("charging-port",), ()),
               "boutons": (("power-button",), ())}

NOMS = {"ecran": "Écran", "batterie": "Batterie", "dos": "Vitre arrière", "vitre_camera": "Vitre caméra",
        "camera": "Caméra arrière", "connecteur_charge": "Connecteur de charge", "haut_parleur": "Haut-parleur",
        "micro": "Micro", "boutons": "Nappe boutons"}

# Valeurs d'options iFixit -> plus court
TRADUCTION = {"Pièce seule": "pièce seule", "Kit de réparation": "kit", "Hard OLED Aftermarket": "OLED dur",
              "Soft OLED Aftermarket": "OLED souple", "LCD In-Cell Aftermarket": "LCD", "Hard OLED": "OLED dur",
              "Soft OLED": "OLED souple"}
OPTIONS_IGNOREES = ("couleur", "color", "état", "etat", "condition")


class SiteIndisponible(Exception):
    pass


@dataclass
class PrixPiece:
    modele: str
    cle: str         # ecran, batterie... (comme dans le bot)
    sku: str
    nom: str         # « Écran · OLED dur · pièce seule »
    prix: float
    stock: int       # 0 = rupture
    url: str
    piece_seule: bool


def slug_ifixit(modele: str) -> str:
    return modele.replace(" ", "_")


def telecharger(url: str) -> str:
    global _derniere
    with _verrou:
        attente = PAUSE_MIN - (time.monotonic() - _derniere)
        if attente > 0:
            time.sleep(attente)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Language": "fr-FR,fr;q=0.9"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code in (403, 429, 503):
                raise SiteIndisponible(f"iFixit répond {e.code}") from e
            if e.code == 404:
                return ""
            raise
        finally:
            _derniere = time.monotonic()


def fiches_du_modele(html: str) -> dict[str, list[str]]:
    """Adresses des fiches utiles listées sur la page « Parts » d'un modèle, par type de pièce."""
    handles = sorted(set(re.findall(r"/products/([a-z0-9-]+)", html)))
    trouve: dict[str, list[str]] = {}
    for cle in TYPES:
        for regles in (TYPES[cle], TYPES_AUSSI.get(cle)):
            if not regles:
                continue
            obligatoires, interdits = regles
            for h in handles:
                if all(m in h for m in obligatoires) and not any(m in h for m in interdits):
                    if cle == "camera" and "front" in h:
                        continue
                    trouve.setdefault(cle, []).append(h)
    return trouve


def variantes(html: str) -> list[dict]:
    """Les variantes (type d'écran, pièce seule / kit...) avec prix et stock, lues dans les données de la page."""
    morceaux = re.findall(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)</script>', html, re.S)
    try:
        texte = "".join(json.loads('"' + m + '"') for m in morceaux)
    except json.JSONDecodeError:
        return []
    dec, vues = json.JSONDecoder(), {}
    for m in re.finditer(r'\{"id":"gid://shopify/ProductVariant/\d+","sku":"', texte):
        try:
            obj, _ = dec.raw_decode(texte, m.start())
        except json.JSONDecodeError:
            continue
        if "optionid" in obj and obj.get("price"):  # variantes de la fiche (pas les suggestions)
            vues[obj["sku"]] = obj
    return list(vues.values())


def nom_variante(cle: str, variante: dict) -> tuple[str, bool, bool]:
    """Options iFixit (État : Neuf, Panneau d'écran : Hard OLED, Pièce ou kit : Pièce seule)
    -> (« Écran · OLED dur · pièce seule », pièce seule ?, neuf ?). La couleur est ignorée."""
    options = {o.get("name", ""): o.get("value", "") for o in variante.get("selectedOptions") or []}
    etat = next((v for k, v in options.items() if k.lower() in ("état", "etat", "condition")), "Neuf")
    neuf = etat.lower() in ("neuf", "new")
    texte = " ".join(options.values()).lower()
    seule = "pièce seule" in texte or "part only" in texte or not ("kit" in texte)
    utiles = [TRADUCTION.get(v, v) for k, v in options.items() if k.lower() not in OPTIONS_IGNOREES]
    return " · ".join([NOMS[cle]] + [u for u in utiles if u]), seule, neuf


def prix_modele(modele: str, cache: dict[str, str] | None = None) -> list[PrixPiece]:
    """Toutes les pièces neuves d'un modèle sur iFixit (cache : fiches déjà lues, partagées entre modèles)."""
    cache = {} if cache is None else cache
    page = telecharger(f"{IFIXIT}/Parts/{slug_ifixit(modele)}")
    if not page:
        log.warning("iFixit : pas de page pièces pour %s", modele)
        return []
    resultat: dict[tuple[str, str], PrixPiece] = {}
    for cle, handles in fiches_du_modele(page).items():
        for h in handles[:3]:
            url = f"{IFIXIT}/products/{h}"
            if url not in cache:
                cache[url] = telecharger(url)
            for v in variantes(cache[url]):
                nom, seule, neuf = nom_variante(cle, v)
                if not neuf:
                    continue
                p = PrixPiece(modele=modele, cle=cle, sku=v["sku"], nom=nom, prix=float(v["price"]["amount"]),
                              stock=int(v.get("quantityAvailable") or 0), url=url, piece_seule=seule)
                deja = resultat.get((cle, nom))
                if deja is None:  # les couleurs d'une même pièce : on garde le moins cher, stocks additionnés
                    resultat[(cle, nom)] = p
                else:
                    stock = deja.stock + p.stock
                    if p.prix < deja.prix:
                        resultat[(cle, nom)] = p
                    resultat[(cle, nom)].stock = stock
    return list(resultat.values())


def moins_cher(pieces: list[PrixPiece], cle: str) -> PrixPiece | None:
    """La pièce seule en stock la moins chère pour ce type (sinon le kit le moins cher)."""
    choix = [p for p in pieces if p.cle == cle and p.stock > 0]
    seules = [p for p in choix if p.piece_seule]
    return min(seules or choix, key=lambda p: p.prix, default=None)


def releve(modeles: list[str]) -> tuple[list[PrixPiece], str | None]:
    """Relevé complet (environ 10 min avec la pause entre les pages). Renvoie (pièces, erreur éventuelle)."""
    cache: dict[str, str] = {}
    tout: list[PrixPiece] = []
    for m in modeles:
        try:
            tout += prix_modele(m, cache)
        except SiteIndisponible as e:
            return tout, str(e)
        except Exception as e:  # un modèle qui plante ne bloque pas les autres
            log.warning("iFixit %s : %s", m, e)
    return tout, None


ORDRE_VARIANTES = ("mini", "", "Plus", "Pro", "Pro Max")


def ordre_modeles(noms) -> list[str]:
    """iPhone 11, 12 mini, 12, 12 Pro, 12 Pro Max, 13 mini..."""
    def cle(n: str):
        mots = n.split()
        try:
            gen = int(mots[1])
        except (IndexError, ValueError):
            return (999, 9, n)
        variante = " ".join(mots[2:])
        return (gen, ORDRE_VARIANTES.index(variante) if variante in ORDRE_VARIANTES else 9, n)
    return sorted(noms, key=cle)
