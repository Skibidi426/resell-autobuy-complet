"""Surveillance locale : dossier JSON, et producteur Vinted optionnel."""

import copy
import json
import logging
import os
import re
import sqlite3
import threading
import time
import tomllib
import unicodedata
from contextlib import closing, contextmanager
from pathlib import Path

from plateformes import (
    canonical_annonce,
    est_url_leboncoin,
    photos_leboncoin,
    verrouiller_leboncoin,
)

ROOT = Path(__file__).resolve().parent
JOURNAL = dict(
    level=logging.WARNING, format="%(asctime)s %(message)s", encoding="utf-8"
)
FORMATS_RAM = {"any", "dimm", "sodimm"}
SOURCES = {"dossier", "vinted"}
# Garde-fou global : jamais au-dessus de 400 € (presets iPhone jusqu'à 220 € livré).
PLAFOND_GLOBAL_CENTIMES = 40000
PLAFOND_IPHONE_PRESET_CENTIMES = 22000


def cents(value):
    s = str(value).strip().replace(",", ".")
    if not re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,2})?", s):
        raise ValueError("Montant invalide")
    a, _, b = s.partition(".")
    return int(a) * 100 + int(b.ljust(2, "0"))


def prix_en_euros(prix, annonce=None):
    """Convertit un prix moteur (centimes) ou catalogue (euros) sans seuil 200.

    Entier + fiche moteur (url / ts / disponible) = centimes.
    Chaîne ou float = euros. Entier nu > 400 = centimes (ex. 15000 → 150 €).
    Entier nu ≤ 400 = euros (ex. 250 → 250 €, presets iPhone).
    """
    if isinstance(prix, bool) or prix in (None, ""):
        return 0.0
    if isinstance(prix, float):
        return float(prix)
    if isinstance(prix, int):
        moteur = False
        if isinstance(annonce, dict):
            moteur = bool(
                annonce.get("url")
                or annonce.get("ts") is not None
                or "disponible" in annonce
                or annonce.get("niche")
            )
        if moteur or prix > 400:
            return prix / 100.0
        return float(prix)
    try:
        return float(str(prix).strip().replace(",", ".").replace("€", "").strip())
    except (TypeError, ValueError):
        return 0.0


def plafond_article_centimes(cfg):
    """Prix article maximum (hors frais). Nécessaire, jamais suffisant pour payer."""
    return min(cents(cfg["plafond_euros"]), PLAFOND_GLOBAL_CENTIMES)


def plafond_livre_centimes(cfg):
    """Total livré maximum (article + port + protection)."""
    return min(
        cents(cfg.get("plafond_livre_euros", cfg["plafond_euros"])),
        PLAFOND_GLOBAL_CENTIMES,
    )


def plafond_iphone_centimes(cfg):
    """Plafond iPhone : max(config, presets) borné par le garde-fou global."""
    cfg_cap = plafond_article_centimes(cfg)
    preset_cap = 0
    actives = [str(x).strip().lower() for x in (cfg.get("niches_actives") or ["ddr5"])]
    if "iphone" in actives:
        preset_cap = PLAFOND_IPHONE_PRESET_CENTIMES
        try:
            from regles_autocop import PRESETS_AUTOCOP

            preset_cap = max(
                int(round(float(p.get("prix_max_livre") or p.get("prix_max_article") or 0) * 100))
                for p in PRESETS_AUTOCOP.values()
                if p.get("niche") == "iphone"
            ) or preset_cap
        except Exception:
            pass
        extra = cfg.get("plafond_iphone_euros")
        if extra not in (None, ""):
            try:
                preset_cap = max(preset_cap, cents(extra))
            except (TypeError, ValueError):
                pass
    return min(PLAFOND_GLOBAL_CENTIMES, max(cfg_cap, preset_cap))


def plafond_recherche_centimes(cfg):
    """price_to Vinted : plafond config, élargi aux presets iPhone si la niche est active."""
    return min(
        PLAFOND_GLOBAL_CENTIMES,
        max(plafond_article_centimes(cfg), plafond_iphone_centimes(cfg)),
    )


def format_ram_effectif(cfg):
    raw = str(cfg.get("format_ram", "any")).strip().lower().replace("-", "")
    if raw in ("sodimm", "so dimm"):
        return "sodimm"
    if raw == "dimm":
        return "dimm"
    return "any"


def format_accepte(fmt, cfg):
    """True si le format lu (DIMM, SO-DIMM ou '') est autorisé par la config."""
    voulu = format_ram_effectif(cfg)
    formats = set(cfg.get("formats") or [])
    if fmt == "DIMM":
        return voulu in ("any", "dimm") and "DIMM" in formats
    if fmt == "SO-DIMM":
        return voulu in ("any", "sodimm") and "SO-DIMM" in formats
    if fmt:
        return False
    # Format non précisé : accepté seulement en mode any, et si les deux formats
    # restent autorisés (un filtre DIMM-only ne doit pas avaler l'inconnu).
    return voulu == "any" and formats == {"DIMM", "SO-DIMM"}


def config():
    try:
        cfg = _config()
        if os.environ.get("RESELL_SIMULATION_V1") == "1":
            # Conserver le verrou dans les workers et à chaque relecture à chaud.
            collecte = os.environ.get("RESELL_COLLECTE_V1") == "1"
            # collecte-autorisee autorise la collecte Vinted ; il ne peut jamais
            # rallumer le chercheur Leboncoin si config.toml dit leboncoin_actif = false.
            cfg.update(dry_run=True, autorisation_plateforme=False, autocop=False,
                       leboncoin_actif=collecte and cfg.get("leboncoin_actif") is True)
            if not collecte:
                cfg["source_annonces"] = "dossier"
        return cfg
    except (KeyError, TypeError) as exc:
        # Clé manquante ou mauvais type : même traitement qu'une valeur refusée,
        # sinon une faute de frappe dans config.toml arrête la surveillance.
        raise ValueError(f"Configuration invalide ({exc})") from exc


_CACHE_TOML = {}


def _lire_toml_config(chemin):
    """Relit config.toml seulement si son contenu a changé.

    La lecture reste systématique (0,4 ms) et la clé de cache est le texte
    lui-même : pas de faux négatif si Windows retarde mtime après un remplace,
    et jamais de plafond périmé qui laisserait passer un achat.
    """
    brut = chemin.read_text("utf-8-sig")
    cache = _CACHE_TOML.get(str(chemin))
    if cache is not None and cache[0] == brut:
        return copy.deepcopy(cache[1])
    c = tomllib.loads(brut)
    _CACHE_TOML[str(chemin)] = (brut, copy.deepcopy(c))
    return c


def _config():
    reel = os.environ.get("RESELL_REEL_V1") == "1"
    projet = ROOT.parent / "Resell-Autobuy" if reel else ROOT
    c = _lire_toml_config(projet / "config.toml")
    from reglages import fusionner

    if reel:
        c = fusionner(c, fichier=projet / "reglages.json")
        if c.get("dry_run") is not False or c.get("autorisation_plateforme") is not True:
            raise ValueError("Mode réel non autorisé par la configuration principale.")
        if (projet / "local" / "reglages_crm.json").exists():
            import fichiers
            choix = fichiers.lire_json(projet / "local" / "reglages_crm.json")
            c["autocop"] = c.get("autocop") is True and choix.get("autocop") is True
    c = fusionner(c)
    if reel:
        # La pause HTTP reste dans l'état Leboncoin ; le réglage leboncoin_actif est conservé.
        c["max_autocops_par_jour"] = min(2, c.get("max_autocops_par_jour", 2))
        c["max_checkouts_par_jour"] = min(2, c.get("max_checkouts_par_jour", 2))
    c.setdefault("format_ram", "any")
    c.setdefault("plafond_livre_euros", c.get("plafond_euros"))
    c.setdefault("source_annonces", "dossier")
    c.setdefault("intervalle_recherche_s", 25)
    c.setdefault("recherche_vinted", "ddr5 ram")
    if not c.get("requetes_vinted"):
        c["requetes_vinted"] = [str(c.get("recherche_vinted") or "ddr5 ram").strip()]
    c.setdefault("budget_jour", "50.00")
    c.setdefault("mots_exclus", [])
    c.setdefault("avis_vendeur_min", 0)
    c.setdefault("note_vendeur_min", 0.0)
    c.setdefault("vendeurs_bloques", [])
    c.setdefault("backoff_base_s", 30)
    c.setdefault("cadence_adaptative", False)
    c.setdefault("scan_adaptatif", True)
    c.setdefault("seuil_autocop_euros", "0.00")
    c.setdefault("niches_actives", ["ddr5"])
    c.setdefault("requetes_pepites", [])
    c.setdefault("ia_active", False)
    c.setdefault("proprietaire_discord_id", 0)
    c.setdefault("max_autocops_par_jour", 2)
    c.setdefault("cooldown_checkout_s", 180)
    c.setdefault("max_checkouts_par_heure", 2)
    c.setdefault("max_checkouts_par_jour", 2)
    c.setdefault("taux_urssaf", 0.0)
    c.setdefault("vision_antipiege", True)
    c.setdefault("max_tentatives_autocop_jour", 6)
    c.setdefault("leboncoin_actif", False)
    c.setdefault("lbc_scraper_actif", False)
    mots = c.get("mots_exclus") or []
    requetes = c.get("requetes_vinted") or []
    bloques = c.get("vendeurs_bloques") or []
    try:
        avis_min = int(c.get("avis_vendeur_min", 0))
        note_min = float(c.get("note_vendeur_min", 0.0))
    except (TypeError, ValueError):
        raise ValueError("Configuration invalide")
    if (
        type(c["dry_run"]) is not bool
        or type(c["notifications"]) is not bool
        or not 0 < cents(c["plafond_euros"]) <= PLAFOND_GLOBAL_CENTIMES
        or not 0 < cents(c["plafond_livre_euros"]) <= PLAFOND_GLOBAL_CENTIMES
        or not 0 < cents(c["budget_jour"]) <= 500000
        or not 100 <= c["intervalle_ms"] <= 5000
        or not 1024 <= c["port"] <= 65535
        or not set(c["formats"]) <= {"DIMM", "SO-DIMM"}
        or not set(c["capacites"]) <= {16, 32}
        or format_ram_effectif(c) not in FORMATS_RAM
        or str(c["source_annonces"]).strip().lower() not in SOURCES
        or not 5 <= float(c["intervalle_recherche_s"]) <= 600
        or not isinstance(c["recherche_vinted"], str)
        or not c["recherche_vinted"].strip()
        or len(c["recherche_vinted"]) > 80
        or type(requetes) is not list
        or not requetes
        or len(requetes) > 12
        or any(type(x) is not str or not x.strip() or len(x) > 80 for x in requetes)
        or type(mots) is not list
        or any(type(x) is not str or not x.strip() or len(x) > 40 for x in mots)
        or len(mots) > 40
        or avis_min < 0
        or avis_min > 100000
        or note_min < 0
        or note_min > 5
        or type(bloques) is not list
        or any(type(x) is not str or not str(x).strip() or len(str(x)) > 80 for x in bloques)
        or len(bloques) > 80
        or not 5 <= float(c.get("backoff_base_s", 30)) <= 900
        or type(c.get("cadence_adaptative", False)) is not bool
        or type(c.get("scan_adaptatif", True)) is not bool
        or not 0 <= cents(c.get("seuil_autocop_euros", "0.00")) <= PLAFOND_GLOBAL_CENTIMES
        or type(c.get("niches_actives", ["ddr5"])) is not list
        or not c.get("niches_actives")
        or any(str(x).strip().lower() not in ("ddr5", "iphone", "ddr4") for x in c.get("niches_actives"))
        or type(c.get("requetes_pepites", [])) is not list
        or any(
            type(x) is not str or not x.strip() or len(x) > 80
            for x in (c.get("requetes_pepites") or [])
        )
        or len(c.get("requetes_pepites") or []) > 12
        or not 0 <= int(c.get("max_autocops_par_jour", 2)) <= 10
        or not 0 <= float(c.get("cooldown_checkout_s", 180)) <= 3600
        or not 0 <= int(c.get("max_checkouts_par_heure", 2)) <= 10
        or not 0 <= int(c.get("max_checkouts_par_jour", 2)) <= 10
        or type(c.get("vision_antipiege", True)) is not bool
        or not 0 <= int(c.get("max_tentatives_autocop_jour", 6)) <= 30
        or type(c["leboncoin_actif"]) is not bool
        or type(c["lbc_scraper_actif"]) is not bool
    ):
        raise ValueError("Configuration invalide")
    c["avis_vendeur_min"] = avis_min
    c["note_vendeur_min"] = note_min
    c["backoff_base_s"] = float(c.get("backoff_base_s", 30))
    c["seuil_autocop_euros"] = (
        f"{cents(c.get('seuil_autocop_euros', '0.00')) // 100}."
        f"{cents(c.get('seuil_autocop_euros', '0.00')) % 100:02d}"
    )
    c["niches_actives"] = [str(x).strip().lower() for x in c["niches_actives"]]
    # Extensions facultatives : salon autocop, point relais, alerte bancaire.
    if "autocop" in c and type(c["autocop"]) is not bool:
        raise ValueError("Configuration invalide")
    if "alerte_bancaire" in c and type(c["alerte_bancaire"]) is not bool:
        raise ValueError("Configuration invalide")
    if "point_relais" in c and (
        type(c["point_relais"]) is not list
        or any(type(x) is not str for x in c["point_relais"])
        or len(c["point_relais"]) > 20
        or any(not x.strip() or len(x) > 200 for x in c["point_relais"])
    ):
        raise ValueError("Configuration invalide")
    if "format_ram" in c and str(c["format_ram"]).strip().lower() not in (
        "any",
        "dimm",
        "sodimm",
        "so-dimm",
        "so_dimm",
    ):
        raise ValueError("Configuration invalide")
    if "ia_active" in c and type(c["ia_active"]) is not bool:
        raise ValueError("Configuration invalide")
    if any(k.startswith("lbc_") for k in c):
        try:
            from scraper_leboncoin import reglages_scraper
            c.update(reglages_scraper(c))
        except (TypeError, ValueError):
            raise ValueError("Configuration invalide")
    try:
        from fiscalite_resell import valider_taux_urssaf

        c["taux_urssaf"] = valider_taux_urssaf(c.get("taux_urssaf", 0.0))
    except (TypeError, ValueError):
        raise ValueError("Configuration invalide")
    try:
        c["proprietaire_discord_id"] = int(c.get("proprietaire_discord_id") or 0)
        c["max_autocops_par_jour"] = int(c.get("max_autocops_par_jour", 2))
        c["cooldown_checkout_s"] = float(c.get("cooldown_checkout_s", 180))
        c["max_checkouts_par_heure"] = int(c.get("max_checkouts_par_heure", 2))
        c["max_checkouts_par_jour"] = int(c.get("max_checkouts_par_jour", 2))
        c["max_tentatives_autocop_jour"] = int(c.get("max_tentatives_autocop_jour", 6))
        c["vision_antipiege"] = bool(c.get("vision_antipiege", True))
    except (TypeError, ValueError):
        raise ValueError("Configuration invalide")
    return c


def canonical(url):
    m = re.fullmatch(
        r"https://(?:www\.)?vinted\.fr/items/([1-9][0-9]{0,17})(?:-[\w%-]+)?/?(?:[?#].*)?",
        str(url),
    )
    if not m:
        raise ValueError("Lien Vinted France invalide")
    return "https://www.vinted.fr/items/" + m[1]


def clean(s):
    return (
        "".join(
            x
            for x in unicodedata.normalize("NFKD", s.lower())
            if not unicodedata.combining(x)
        )
        .replace("×", "x")
        .replace(" ", " ")
    )


BAD = re.compile(
    r"\b(?:hs\b|h\.s|casse|defect|defectueux|abim|panne|incomplet|pour pieces|a reparer|instable|"
    # Mentions saines : « sans erreur », « aucune erreur », « 0 erreur », « pas d'erreur ».
    r"(?:pas|jamais|plus) sans (?:aucune )?erreur|"
    r"(?<!sans )(?<!aucune )(?<!aucun )(?<!sans la moindre )(?<!zero )(?<!\D0 )(?<!pas d.)erreur|"
    r"ne (?:s['’])?(?:fonctionne|marche|demarre|reconn|allume)|(?:fonctionne|marche)\w* (?:pas|plus|mal)|"
    r"non test|pas test|jamais test|non fonction|non reconnu|non detect|grille|plie|"
    r"(?<!sans )(?<!aucun )(?<!pas de )(?<!zero )probleme|"
    r"untested|broken|faulty|not working|as is|en l.etat|vides?\b|boite seule|emballage seul|sans ram|"
    r"facture seule|radiateur seul|heatsink|ventilateur|waterblock|cle usb|"
    r"(?:une?|1) (?:seule? |sur |/ ?)|pas de (?:barrette|ram|memoire)|(?:boite|emballage) uniquement|"
    r"uniquement (?:la boite|l.emballage)|dummy|factice|photo seule|adaptateur|dissipateur|"
    r"recherche|j.achete|reserve|vendu\b(?! suite (?:a|au) (?:un |une |mon |ma |l.)?(?:passage|upgrade|mise a niveau|migration))|a l.unite|par barrette|separement|prix unitaire|"
    r"carte (?:mere|graphique)|ssd\b|rtx|processeur|ordinateur complet|pc complet|pc gamer|"
    r"(?:lp|g)ddr|ddr[ -]?[1-4]|pc[1-4]\b|l?rdimm|(?<!non )(?<!non-)ecc\b)"
)
KIT = re.compile(
    r"(?<!\d)(\d{1,3})\s*(?:x|\*|barrettes? de|modules? de)\s*(\d{1,3})\s*g[ob]\b"
)
REV = re.compile(r"(?<!\d)(\d{1,3})\s*g[ob]\s*[x*]\s*(\d{1,3})\b")
KIT_SANS_GO = re.compile(r"(?<![\dx*])([124])\s?[x*]\s?(4|8|16|32)\b(?!\s*(?:[x*]|g[ob]?\b|mm\b|pins?\b))")

# Indices de format repris du parseur RAM de référence (sources/, lecture seule).
PORTABLE = re.compile(
    r"\bso[ -]?dimms?\b|\bsodimm\b|\bsodi(?:m|um)\b|\bportables?\b|\blaptops?\b|"
    r"\bnotebooks?\b|\bpc portable\b|\b260 ?-?(?:pin|broches)\b|\bnuc\b"
)
FIXE = re.compile(
    r"\bu[ -]?dimms?\b|(?<!so)(?<!so )(?<!so-)\bdimms?\b|\bpc (?:fixe|de bureau)\b|"
    r"\bdesktop\b|\b288 ?-?(?:pin|broches)\b|\btour\b"
)
GAMER = re.compile(
    r"vengeance|trident|ripjaws|fury (?:beast|renegade)|hyper ?x|predator|savage|"
    r"ballisti[xc]|dominator|t-?force|delta|viper|venom|aegis|flare|\brgb\b|\blpx\b|"
    r"\bxpg\b|\bxmp\b|\bexpo\b"
)
# Références fabricant fréquentes : format déduit sans jeton DIMM dans le titre.
REF_PORTABLE = re.compile(
    r"\bm425r|\bct\d+g\d\dc\d\ds|\bkvr(?:48|52|56)s|\bkf5\d\ds|\bhmcg\w*s0|\bcms[xo]\d+gx5"
)
REF_FIXE = re.compile(
    r"\bm323r|\bct\d+g\d\dc\d\du|\bkvr(?:48|52|56)u|\bkf5\d\dc|\bhmcg\w*u0|\bcmk\d+gx5"
)


# Nouvelle configuration du vendeur (« vendue suite au passage à 64 Go »).
# Tournures volontairement étroites : « remplacée par 16 Go » ou « monté en 2x16 Go »
# peuvent décrire ce qui est vendu et restent donc ambigus.
MISE_A_NIVEAU = re.compile(
    r"\b(?:passage|upgrade|mise a niveau|migration|(?:je|on) passe|"
    r"(?:suis|j.ai|ayant|etant) (?:passe|upgrade)e?)\s+"
    r"(?P<avant>de \d{1,3}(?:\s*[x*]\s*\d{1,3})?(?:\s*g[ob])?\s+)?"
    r"(?:a|en|vers|sur|pour)\s+(?:du |des |une? )?(?:kit |lot )?(?:de )?"
    r"(?:(?P<nb>\d{1,2})\s*[x*]\s*)?(?P<go>\d{1,3})\s*g[ob]\b"
)


def extraire_kit(t):
    """Retourne (total_go, kit_label, valide) à partir du texte nettoyé."""
    cibles = [int(m["nb"] or 1) * int(m["go"]) for m in MISE_A_NIVEAU.finditer(t)]
    if cibles:
        vendu = _lire_kit(MISE_A_NIVEAU.sub(lambda m: f" {m['avant'] or ''} ", t))
        # Une mise à niveau va vers plus grand : sinon, on garde la lecture stricte.
        if vendu[2] and 0 < vendu[0] < min(cibles):
            return vendu
    return _lire_kit(t)


def _lire_kit(t):
    kits = {(int(a), int(b)) for a, b in KIT.findall(t)}
    kits.update((int(b), int(a)) for a, b in REV.findall(t))
    rest = REV.sub(" ", KIT.sub(" ", t))
    sizes = {int(s) for s in re.findall(r"(?<!\d)(\d{1,5})\s*g[ob]\b", rest)}
    counts = {int(n) for n in re.findall(r"\b(\d+)\s*(?:barrettes?|modules?)\b", t)}
    label = ""
    if len(kits) == 1:
        count, unit = next(iter(kits))
        total = count * unit
        valid = (
            count in (1, 2, 4)
            and unit in (4, 8, 16, 32)
            and sizes <= {total}
            and counts <= {count}
        )
        if valid:
            label = f"{count}x{unit}" if count > 1 else f"{total}"
    else:
        valid = not kits and len(sizes) == 1 and counts <= {1}
        total = next(iter(sizes), 0)
        if valid and total:
            label = str(total)
    if re.search(r"\d\s*(?:g[ob])?\s*\+|\b\d+\s*[x*]\s*\d+|[x*]\s*[24]\b", rest):
        valid = False
    return (total if valid else 0), label if valid else "", valid


def kit_a_verifier(t, capacites):
    """« 2x8 » écrit sans « Go » : le kit probable, ou "". Jamais assez sûr pour un achat automatique."""
    kits = {(int(a), int(b)) for a, b in KIT_SANS_GO.findall(t)}
    if len(kits) != 1 or KIT.search(t) or REV.search(t):
        return ""
    (nombre, unite), = kits
    tailles = {int(s) for s in re.findall(r"(?<!\d)(\d{1,5})\s*g[ob]\b", t)}
    return f"{nombre}x{unite}" if nombre * unite in capacites and tailles <= {nombre * unite} else ""


def prix_par_go(prix_centimes, go):
    if not go or not prix_centimes or prix_centimes <= 0:
        return None
    return round((prix_centimes / 100) / go, 2)


def score_affaire(prix_go):
    """Libellé simple à partir du prix au Go."""
    if prix_go is None:
        return ""
    if prix_go <= 2.20:
        return "EXCELLENTE"
    if prix_go <= 3.00:
        return "BONNE"
    return "CORRECTE"


def extraire_photos_annonce(d):
    """URLs ou sources photo déjà présentes sur une fiche / un JSON d'entrée."""
    if not isinstance(d, dict):
        return []
    bruts = []
    for cle in ("photos", "photo_urls", "images", "photo", "image"):
        val = d.get(cle)
        if not val:
            continue
        if isinstance(val, (str, bytes, bytearray)):
            bruts.append(val)
        elif isinstance(val, (list, tuple)):
            bruts.extend(val)
        else:
            bruts.append(val)
    if est_url_leboncoin(d.get("url")):
        return photos_leboncoin(bruts)
    propres = []
    vus = set()
    for item in bruts:
        if isinstance(item, dict):
            item = item.get("url") or item.get("src") or item.get("full_size_url") or ""
        if isinstance(item, (bytes, bytearray, memoryview)):
            marque = bytes(item)
            if marque in vus:
                continue
            vus.add(marque)
            propres.append(bytes(item))
            continue
        texte = str(item or "").strip()
        if not texte or texte in vus:
            continue
        if texte.startswith(("http://", "https://", "//", "data:", "blob:")):
            try:
                from vision_antipiege import est_photo_produit_vinted, _url_photo_normalisee

                if not est_photo_produit_vinted(texte):
                    continue
                texte = _url_photo_normalisee(texte)
            except Exception:
                if not texte.startswith("https://") and not texte.startswith("//"):
                    continue
        vus.add(texte)
        propres.append(texte)
        if len(propres) >= 8:
            break
    return propres


def attacher_photos(item, source):
    """Recopie photos / photo_urls sur la fiche analysée, sans bloquer l'ingest."""
    if not isinstance(item, dict):
        return item
    photos = extraire_photos_annonce(source if isinstance(source, dict) else item)
    urls = [p for p in photos if isinstance(p, str) and p.startswith("https://")]
    item["photo"] = urls[0] if urls else ""
    if photos:
        item["photos"] = photos
        item["photo_urls"] = urls
    return item


def _meta_vendeur(d):
    vendeur = (
        d.get("vendeur")
        or d.get("vendeur_login")
        or d.get("seller")
        or d.get("login")
        or ""
    )
    avis = d.get("avis_vendeur", d.get("nb_avis", d.get("seller_reviews")))
    note = d.get("note_vendeur", d.get("note", d.get("seller_rating")))
    return str(vendeur).strip(), avis, note


def filtre_vendeur(d, cfg):
    """Rejette seulement si les métadonnées vendeur sont présentes."""
    vendeur, avis, note = _meta_vendeur(d)
    bloques = {
        clean(x)
        for x in (cfg.get("vendeurs_bloques") or [])
        if isinstance(x, str) and clean(x)
    }
    if vendeur and clean(vendeur) in bloques:
        return "Vendeur bloqué"
    try:
        avis_min = int(cfg.get("avis_vendeur_min", 0) or 0)
    except (TypeError, ValueError):
        avis_min = 0
    try:
        note_min = float(cfg.get("note_vendeur_min", 0.0) or 0.0)
    except (TypeError, ValueError):
        note_min = 0.0
    if avis is not None and avis != "" and avis_min > 0:
        try:
            if int(avis) < avis_min:
                return "Vendeur insuffisant"
        except (TypeError, ValueError):
            pass
    if note is not None and note != "" and note_min > 0:
        try:
            if float(str(note).replace(",", ".")) < note_min:
                return "Vendeur insuffisant"
        except (TypeError, ValueError):
            pass
    return ""


def inferer_format(t):
    """DIMM / SO-DIMM / '' (inconnu) / None (ambigu DIMM et SO-DIMM)."""
    sans_so = re.sub(r"\bso[ -]?dimms?\b|\bsodimm\b", " ", t)
    mobile = bool(PORTABLE.search(t) or REF_PORTABLE.search(t))
    desktop = bool(FIXE.search(sans_so) or REF_FIXE.search(t))
    if mobile and desktop:
        return None
    if mobile:
        return "SO-DIMM"
    if desktop:
        return "DIMM"
    if GAMER.search(t):
        return "DIMM"
    return ""


def mot_exclu_present(mot, texte):
    """True si `mot` apparaît comme mot / phrase, pas comme sous-chaîne.

    « port » ne rejette pas « portable ». Les locutions « pour pieces » restent prises.
    """
    mot = clean(mot) if mot else ""
    texte = texte or ""
    if not mot:
        return False
    return bool(re.search(r"(?<!\w)" + re.escape(mot) + r"(?!\w)", texte))


def analyse_ddr5(d, cfg):
    return analyser_ram(d, cfg, "ddr5")


def analyser_ram(d, cfg, generation):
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
    )
    if type(item["disponible"]) is not bool:
        raise ValueError("Disponibilité requise")
    t = clean(item["titre"] + " " + item["description"])
    ddr4 = generation == "ddr4"
    # En DDR4, laisser passer uniquement les mentions de cette génération.
    controle = re.sub(r"\b(?:ddr[ -]?4|pc4)\b", " ", t) if ddr4 else t
    plafond_article = plafond_article_centimes(cfg)
    exclus = [
        clean(m)
        for m in (cfg.get("mots_exclus") or [])
        if isinstance(m, str) and clean(m)
    ]
    vendeur_motif = filtre_vendeur(d, cfg)
    if not item["disponible"]:
        item["motif"] = "Indisponible"
    elif item["prix"] <= 0:
        item["motif"] = "Prix nul ou négatif"
    elif not 0 < item["prix"] <= plafond_article:
        item["motif"] = "Prix hors budget"
    elif vendeur_motif:
        item["motif"] = vendeur_motif
    elif any(mot_exclu_present(mot, t) for mot in exclus):
        item["motif"] = "Mot exclu"
    elif BAD.search(controle) or (ddr4 and re.search(r"\b(?:ddr[ -]?5|pc5)\b", t)):
        item["motif"] = "Type, état ou pertinence"
    elif not re.search(r"\bddr[ -]?4\b" if ddr4 else r"\bddr[ -]?5\b", t):
        item["motif"] = "Type, état ou pertinence"
    else:
        fmt = inferer_format(t)
        total, kit, valid = extraire_kit(t)
        item.update(format=fmt or "", go=total if valid else 0, kit=kit)
        if fmt is None or not format_accepte(fmt or "", cfg):
            item["motif"] = "Format absent, ambigu ou exclu"
        elif ddr4 and (fmt, kit) not in {
            ("SO-DIMM", "16"), ("SO-DIMM", "32"), ("DIMM", "2x8"), ("DIMM", "2x16")
        }:
            item["motif"] = "Kit DDR4 hors cible"
        elif not valid or total not in cfg["capacites"]:
            item["motif"] = "Capacité ambiguë ou exclue"
            probable = "" if ddr4 else kit_a_verifier(t, cfg["capacites"])
            if probable:
                # Le motif reste rempli : aucun chemin d'achat n'accepte cette fiche.
                item.update(motif=f"Capacité à vérifier : « {probable} » écrit sans « Go »",
                            capacite_a_verifier=probable)
    if item["go"]:
        item["prix_par_go"] = prix_par_go(item["prix"], item["go"])
        item["score_affaire"] = score_affaire(item["prix_par_go"])
    vendeur, avis, note = _meta_vendeur(d)
    if vendeur:
        item["vendeur"] = vendeur
    if avis is not None and avis != "":
        item["avis_vendeur"] = avis
    if note is not None and note != "":
        item["note_vendeur"] = note
    item["niche"] = generation
    if ddr4:
        item["blocage_autocop"] = True
    attacher_photos(item, d)
    try:
        from score_vendeur import attacher_evaluation

        attacher_evaluation(item, d)
    except Exception:
        pass
    if ddr4 or item.get("capacite_a_verifier"):
        item["blocage_autocop"] = True  # l'évaluation du vendeur vient de le recalculer
    if item.get("capacite_a_verifier"):
        try:
            from lecture_description import lire

            if lire(item["titre"], item["description"], generation)["verdict"] == "refus":
                del item["capacite_a_verifier"]
        except Exception:
            del item["capacite_a_verifier"]
    if not item["motif"]:
        try:
            from lecture_description import lire

            lecture = lire(item["titre"], item["description"], generation)
            if not isinstance(lecture, dict):
                raise ValueError("Lecture de description invalide")
            verdict = lecture.get("verdict")
            resume = lecture.get("resume") or ""
            if verdict == "refus":
                item["motif"] = "Panne ou piège lu dans la description : " + resume
            elif verdict == "doute":
                item["blocage_autocop"] = True
                item["doute_description"] = True
                item["raison_downgrade"] = "À vérifier avant de cliquer : " + resume
            elif verdict != "ok":
                raise ValueError("Verdict de description inconnu")
        except Exception:
            # Fail-closed : une lecture en erreur ne doit jamais laisser passer un paiement auto.
            item["motif"] = "Description illisible par le filtre, annonce écartée"
            item["blocage_autocop"] = True
            item["doute_description"] = True
    if not ddr4 and item.get("doute_description") and not item["motif"]:
        # Calibrage : une fiche technique DDR5 claire (capacité + fréquence écrites),
        # sous le prix max calibré, n'est plus bloquée par un simple doute de lecture.
        # Boîte seule, mémoire soudée, réserve du vendeur : toujours bloqué.
        try:
            from calibrage_autobuy import lever_doute_fiche_technique

            racine = (cfg.get("_root") or cfg.get("root") or ROOT) if isinstance(cfg, dict) else ROOT
            lever_doute_fiche_technique(item, racine)
        except Exception:
            pass
    return item


def analyse(d, cfg):
    """Analyse historique DDR5, ou dispatch multi-niches si iPhone est activé."""
    item = analyse_ddr5(d, cfg)
    actives = [str(x).strip().lower() for x in (cfg.get("niches_actives") or ["ddr5"])]
    if actives != ["ddr5"]:
        from niches import analyser

        item = analyser(d, cfg, ddr5=item)
    # Dernière étape : rien ne doit pouvoir lever le verrou d'une fiche Leboncoin.
    return verrouiller_leboncoin(item, d)


@contextmanager
def database(root):
    root.mkdir(exist_ok=True, parents=True)
    with closing(sqlite3.connect(root / "ram.sqlite", timeout=5)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,url TEXT,data TEXT,ts REAL,ms REAL)"
        )
        db.execute("CREATE INDEX IF NOT EXISTS by_url ON events(url,id)")
        db.execute("CREATE INDEX IF NOT EXISTS by_time ON events(ts)")
        db.execute(
            "CREATE TABLE IF NOT EXISTS vinted_vus("
            "id TEXT PRIMARY KEY, prix_centimes INTEGER, ts REAL)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS latences("
            "id INTEGER PRIMARY KEY, url TEXT, detection_ms REAL, "
            "checkout_ms REAL, total_ms REAL, ts REAL, "
            "niche TEXT, statut TEXT, raison TEXT)"
        )
        cols = {r[1] for r in db.execute("PRAGMA table_info(latences)")}
        for col, typ in (("niche", "TEXT"), ("statut", "TEXT"), ("raison", "TEXT")):
            if col not in cols:
                try:
                    db.execute(f"ALTER TABLE latences ADD COLUMN {col} {typ}")
                except sqlite3.OperationalError as exc:
                    # Deux ouvertures concurrentes (Windows) peuvent migrer
                    # la même colonne : la seconde voit déjà « duplicate column ».
                    if "duplicate column name" not in str(exc).lower():
                        raise
        yield db


def fresh(root, after):
    """Dernière version des annonces vues depuis 90 s au plus (alertes Discord et bouton du CRM)."""
    with database(root) as db:
        data = db.execute(
            """SELECT id,data,ts FROM events a WHERE ts>=? AND
          NOT EXISTS(SELECT 1 FROM events b WHERE b.url=a.url AND b.id>a.id)
          ORDER BY id DESC""",
            (max(after, time.time() - 90),),
        ).fetchall()
    return [dict(json.loads(row), id=i, ts=t) for i, row, t in data]


def ingest(root, d, cfg, start=None):
    start = start or time.perf_counter()
    cfg_analyse = dict(cfg or {}, _root=str(root))
    x = analyse(d, cfg_analyse)
    if (
        x["motif"] == "Prix hors budget"
        and cfg.get("autocop")
        and not est_url_leboncoin(x["url"])
    ):
        import pilote
        state = pilote.charger(root)
        if state.get("arme") and state.get("confirme") and "plafond_euros" in state:
            # Le plafond pilote est un plafond PAR COMMANDE livrée ; le prix
            # article doit déjà tenir dedans, le total réel est revérifié au checkout.
            plafond_auto = state["plafond_euros"]
            if pilote.plafond_illisible(state):
                logging.getLogger("searcher").warning(pilote.MOTIF_PLAFOND_ILLISIBLE)
            else:
                candidate = analyse(
                    d,
                    dict(cfg, _root=str(root), plafond_euros=plafond_auto, plafond_livre_euros=plafond_auto),
                )
                if not candidate["motif"]:
                    x["auto_eligible"] = candidate
    try:
        from regles_autocop import enrichir_annonce

        enrichir_annonce(root, x)
    except Exception:
        pass
    # Les règles viennent de recalculer decision_regle : on reverrouille.
    verrouiller_leboncoin(x)
    if isinstance(d, dict) and d.get("source_collecte") in ("codex_inbox_lbc", "chatgpt_lbc", "lbc_scraper_direct"):
        # Conserver la provenance et les mises à jour silencieuses des imports Leboncoin.
        for cle in ("source_collecte", "id_leboncoin", "import_sans_alerte", "maj_silencieuse", "maj_alerte",
                    "estimation_collecteur"):
            if cle in d:
                x[cle] = d[cle]
        if d["source_collecte"] == "chatgpt_lbc" and x.get("statut_rentabilite") != "confirmee":
            x["import_sans_alerte"] = True
        verrouiller_leboncoin(x)
    baisse = d.get("baisse_pct") if isinstance(d, dict) else None
    if type(baisse) in (int, float) and 0 < baisse < 100:
        x["baisse_pct"] = baisse  # calculée par le scraper, affichée dans l'alerte du salon et l'avis
    etat = d.get("etat_vinted") if isinstance(d, dict) else None
    if isinstance(etat, str) and etat.strip():
        x["etat_vinted"] = etat.strip()[:40]  # choisi par le vendeur, pour l'alerte et l'avis
    data = json.dumps(x, ensure_ascii=False)
    with database(root) as db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute(
            "SELECT data FROM events WHERE url=? ORDER BY id DESC LIMIT 1", (x["url"],)
        ).fetchone()
        if old and old[0] == data:
            return False
        detection_ms = (time.perf_counter() - start) * 1000
        db.execute(
            "INSERT INTO events(url,data,ts,ms) VALUES(?,?,?,?)",
            (x["url"], data, time.time(), detection_ms),
        )
    try:
        import crm

        crm.noter_flux(
            root,
            x,
            detection_ms=detection_ms,
        )
        crm.noter_sante(root, "searcher", statut="ok", detail="ingest")
    except Exception:
        pass
    try:
        from watchdog_resell import noter_detection

        noter_detection(root, cfg, latence_ms=detection_ms)
    except Exception:
        pass
    return True


_VERROUILLES = set()


def scan(root, cfg):
    inbox = root / "entree"
    inbox.mkdir(exist_ok=True, parents=True)
    for f in sorted(inbox.glob("*.json"), key=lambda p: p.name):
        if (root / "STOP").exists():
            break
        try:
            try:
                start = time.perf_counter()
                if f.stat().st_size > 65536:
                    raise ValueError("Fichier trop grand")
                ingest(root, json.loads(f.read_text("utf-8-sig")), cfg, start)
                f.replace(f.with_suffix(".traite"))
            except (ValueError, RecursionError) as e:
                logging.warning("Import rejeté (%s)", type(e).__name__)
                f.replace(f.with_suffix(".erreur"))
            _VERROUILLES.discard(f)
        except OSError as e:
            # Encore ouvert par un autre programme : il sera relu au prochain tour
            # et ne bloque pas les annonces suivantes.
            if f not in _VERROUILLES:
                _VERROUILLES.add(f)
                logging.warning("Fichier %s verrouillé (%s)", f.name, type(e).__name__)


def source_vinted_active(cfg):
    return str(cfg.get("source_annonces", "dossier")).strip().lower() == "vinted"


def surveillance_en_pause(root):
    root = Path(root)
    return (root / "STOP").exists() or (root / "PAUSE").exists()


_PRODUCTEUR = {"thread": None, "stop": None}
_PRODUCTEUR_VERROU = threading.Lock()


def assurer_producteur(root, cfg):
    """Démarre ou arrête le producteur Vinted selon source_annonces, sans bloquer le scan.

    Jamais deux producteurs à la fois : ils se disputeraient le même profil Edge
    et doubleraient les lectures de Vinted."""
    root = Path(root)
    actif = source_vinted_active(cfg) and not surveillance_en_pause(root)
    with _PRODUCTEUR_VERROU:
        thread = _PRODUCTEUR["thread"]
        stop = _PRODUCTEUR["stop"]
        if thread is not None and not thread.is_alive():
            thread = stop = None
            _PRODUCTEUR.update(thread=None, stop=None)
        if not actif:
            if stop is not None:
                stop.set()
            return None
        if thread is not None:
            # Arrêt déjà demandé : on attend qu'il ait fermé son navigateur.
            return None if stop.is_set() else thread
        from scraper_vinted import boucle_sync

        stop = threading.Event()
        thread = threading.Thread(
            target=boucle_sync,
            args=(root, cfg, stop),
            name="vinted-searcher",
            daemon=True,
        )
        thread.start()
        _PRODUCTEUR.update(thread=thread, stop=stop)
        return thread


def arreter_producteur(root, cfg, delai=5):
    """Demande l'arrêt et laisse au producteur le temps de fermer Edge."""
    thread = _PRODUCTEUR["thread"]
    assurer_producteur(root, dict(cfg, source_annonces="dossier"))
    if thread is not None:
        thread.join(delai)


def cfg_live(cfg):
    try:
        live = config()
    except (OSError, ValueError):
        return cfg
    fusion = dict(cfg)
    for cle in (
        "dry_run",
        "plafond_euros",
        "plafond_livre_euros",
        "budget_jour",
        "format_ram",
        "mots_inclus",
        "mots_exclus",
        "source_annonces",
        "formats",
        "capacites",
        "intervalle_ms",
        "intervalle_recherche_s",
        "recherche_vinted",
        "requetes_vinted",
        "avis_vendeur_min",
        "note_vendeur_min",
        "vendeurs_bloques",
        "autocop",
        "alerte_bancaire",
        "point_relais",
        "autorisation_plateforme",
        "backoff_base_s",
        "cadence_adaptative",
        "scan_adaptatif",
        "seuil_autocop_euros",
        "niches_actives",
        "max_autocops_par_jour",
        "requetes_pepites",
        "leboncoin_actif",
        "alerte_etat_a_demander",
    ):
        if cle in live:
            fusion[cle] = live[cle]
    return fusion


def faut_noter_sante(en_pause, pause_signalee, pause_echec, maintenant, dernier_battement):
    """Dit s'il faut écrire la santé maintenant.

    La première écriture de pause part tout de suite. Si elle échoue, le nouvel
    essai attend 5 s, comme le battement hors pause. La reprise écrit « ok » tout de suite.
    """
    if pause_signalee and not en_pause:
        return True
    if en_pause and not pause_signalee:
        return (not pause_echec) or (maintenant - dernier_battement >= 5.0)
    if not en_pause:
        return maintenant - dernier_battement >= 5.0
    return False


def noter_battement(root, live, pause_signalee):
    """Écrit la santé du searcher. Pendant une pause : une fois au début, puis plus rien.

    Renvoie vrai si la pause est déjà signalée, pour ne pas réécrire à chaque tour.
    À la reprise, le battement « ok » repart tout de suite.
    """
    en_pause = (Path(root) / "PAUSE").exists()
    if en_pause and pause_signalee:
        return True
    try:
        import crm

        ecrit = crm.noter_sante(
            root,
            "searcher",
            statut="pause" if en_pause else "ok",
            detail=str(live.get("source_annonces", "dossier")),
        )
    except Exception:
        return False
    if not ecrit:
        return False
    return en_pause


def run(root, cfg):
    root = Path(root)
    logging.basicConfig(filename=root / "erreurs.log", **JOURNAL)
    live = cfg
    dernier_battement = 0.0
    dernier_watchdog = 0.0
    pause_signalee = False
    pause_echec = False
    while not (root / "STOP").exists():
        try:
            live = cfg_live(live)
            assurer_producteur(root, live)
            if not (root / "PAUSE").exists():
                scan(root, live)
            try:
                from import_lbc import passe_periodique

                passe_periodique(root, live)
            except Exception:
                logging.exception("Import Leboncoin (dossier Codex) interrompu")
            # Battement de santé borné : inutile d'écrire SQLite + JSON 10 fois
            # par seconde quand rien ne change (Windows lent / accès disque).
            # En pause, une seule écriture au début, une autre à la reprise.
            maintenant = time.monotonic()
            en_pause = (root / "PAUSE").exists()
            if faut_noter_sante(en_pause, pause_signalee, pause_echec, maintenant, dernier_battement):
                pause_signalee = noter_battement(root, live, pause_signalee and en_pause)
                pause_echec = en_pause and not pause_signalee
                dernier_battement = maintenant
            if not en_pause:
                pause_echec = False
            # Le watchdog reste relancé toutes les 5 s, y compris pendant une pause.
            if maintenant - dernier_watchdog >= 5.0:
                try:
                    from watchdog_resell import demarrer

                    demarrer(root, live)
                except Exception:
                    pass
                dernier_watchdog = maintenant
        except (sqlite3.Error, OSError):
            logging.exception("Lecture du dossier interrompue")
        time.sleep(live.get("intervalle_ms", cfg["intervalle_ms"]) / 1000)
    arreter_producteur(root, cfg)


if __name__ == "__main__":
    cfg = config()
    folder = ROOT / ("simulation" if cfg["dry_run"] else "local")
    folder.mkdir(exist_ok=True)
    try:
        run(folder, cfg)
    except KeyboardInterrupt:
        pass
