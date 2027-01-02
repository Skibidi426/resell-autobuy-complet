"""Radar tendances marché Vinted : prix, heures d'or et arbitrage lots.

Analyse l'historique d'observations (``crm.sqlite`` / ``flux_annonces``, ou une
liste d'annonces passée en paramètre). Calcule médiane, P25, P75 et variation
7 j vs 30 j par niche (DDR5 16/32 Go, iPhone 11–15), les créneaux horaires
Europe/Paris où les pépites sous-cotées apparaissent, et les lots à fort levier.
Aucun appel réseau, aucun secret. SQLite toujours refermé.
"""
from __future__ import annotations

import json
import re
import sqlite3
import statistics
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from filtre_iphone import detecter_modele
from securite_vinted import FUSEAU

NICHES = (
    "DDR5 16 Go",
    "DDR5 32 Go",
    "iPhone 11",
    "iPhone 12",
    "iPhone 13",
    "iPhone 14",
    "iPhone 15",
)

SEUIL_SOUS_COTE = 0.25  # > 25 % sous la médiane récente
TOP_HEURES = 5
JOURS_RECENTS = 7
JOURS_REFERENCE = 30

_RE_DDR5 = re.compile(r"\bddr\s*5\b", re.I)
_RE_GO = re.compile(r"\b(8|16|32|64)\s*(?:go|gb|g)\b", re.I)
_RE_KIT = re.compile(
    r"\b(?:(\d+)\s*[x×]\s*(\d+)|(\d+)\s*[x×]\s*(\d+)\s*(?:go|gb))\b",
    re.I,
)
_RE_LOT_N = re.compile(
    r"\b(?:lot|kit|pack)\s*(?:de\s*)?(\d+)\b|\b(\d+)\s*(?:barrettes?|modules?|iphones?|t[ée]l[ée]phones?)\b",
    re.I,
)
_RE_2X8 = re.compile(r"\b2\s*[x×]\s*8\b", re.I)
_RE_2X16 = re.compile(r"\b2\s*[x×]\s*16\b", re.I)
_RE_2X32 = re.compile(r"\b2\s*[x×]\s*32\b", re.I)


def maintenant_paris(maintenant=None):
    if maintenant is None:
        return datetime.now(FUSEAU)
    if isinstance(maintenant, datetime):
        if maintenant.tzinfo is None:
            return maintenant.replace(tzinfo=FUSEAU)
        return maintenant.astimezone(FUSEAU)
    try:
        ts = float(maintenant)
    except (TypeError, ValueError):
        return datetime.now(FUSEAU)
    if ts > 1e12:
        ts = ts / 1000.0
    return datetime.fromtimestamp(ts, FUSEAU)


def _ts(valeur):
    if valeur in (None, ""):
        return None
    if isinstance(valeur, datetime):
        dt = valeur if valeur.tzinfo else valeur.replace(tzinfo=FUSEAU)
        try:
            return dt.timestamp()
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(valeur, (int, float)) and not isinstance(valeur, bool):
        n = float(valeur)
        if n > 1e12:
            n = n / 1000.0
        return n if n > 0 else None
    texte = str(valeur).strip()
    if not texte:
        return None
    try:
        n = float(texte)
        if n > 1e12:
            n = n / 1000.0
        if n > 0:
            return n
    except ValueError:
        pass
    iso = texte.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        dt = None
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d/%m/%Y"):
            try:
                dt = datetime.strptime(texte[:19], fmt)
                break
            except ValueError:
                continue
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=FUSEAU)
    try:
        return dt.timestamp()
    except (OverflowError, OSError, ValueError):
        return None


def prix_euros(annonce):
    """Prix article en euros. ``prix_cts`` prioritaire, puis ``prix``."""
    if not isinstance(annonce, dict):
        return None
    if annonce.get("prix_cts") not in (None, ""):
        try:
            cts = int(annonce["prix_cts"])
        except (TypeError, ValueError):
            cts = None
        if cts is not None and cts > 0:
            return round(cts / 100.0, 2)
    if annonce.get("prix_eur") not in (None, ""):
        try:
            n = float(str(annonce["prix_eur"]).replace(",", "."))
        except (TypeError, ValueError):
            n = None
        if n is not None and n > 0:
            return round(n, 2)
    brut = annonce.get("prix")
    if brut in (None, ""):
        return None
    if isinstance(brut, bool):
        return None
    centimes_searcher = any(
        k in annonce
        for k in ("prix_par_go", "score_affaire", "auto_eligible", "total", "prix_en_centimes")
    )
    if isinstance(brut, int) and (centimes_searcher or brut >= 1000):
        return round(brut / 100.0, 2)
    try:
        n = float(str(brut).replace("€", "").replace(" ", "").replace(",", "."))
    except (TypeError, ValueError):
        return None
    if n <= 0:
        return None
    if centimes_searcher:
        return round(n / 100.0, 2)
    return round(n, 2)


def _texte(annonce):
    if not isinstance(annonce, dict):
        return ""
    return " ".join(
        str(annonce.get(k) or "")
        for k in ("titre", "title", "description", "modele", "niche")
    )


def capacite_ddr5(annonce):
    if not isinstance(annonce, dict):
        return 0
    try:
        go = int(annonce.get("go") or 0)
    except (TypeError, ValueError):
        go = 0
    if go in (16, 32):
        return go
    texte = _texte(annonce)
    if _RE_2X8.search(texte):
        return 16
    if _RE_2X16.search(texte):
        return 32
    m = _RE_GO.search(texte)
    if m:
        n = int(m.group(1))
        if n in (16, 32):
            return n
        if n == 8 and _RE_2X8.search(texte):
            return 16
    return go if go in (16, 32) else 0


def nb_pieces_lot(annonce):
    """Nombre d'unités dans un lot (barrettes ou téléphones). 1 = pièce seule."""
    texte = _texte(annonce)
    if _RE_2X8.search(texte) or _RE_2X16.search(texte) or _RE_2X32.search(texte):
        return 2
    m = _RE_KIT.search(texte)
    if m:
        n = m.group(1) or m.group(3)
        try:
            q = int(n)
            if 2 <= q <= 8:
                return q
        except (TypeError, ValueError):
            pass
    m = _RE_LOT_N.search(texte)
    if m:
        n = m.group(1) or m.group(2)
        try:
            q = int(n)
            if 2 <= q <= 12:
                return q
        except (TypeError, ValueError):
            pass
    if re.search(r"\blot\b", texte, re.I) and re.search(
        r"\b(?:barrettes?|iphones?|ddr5)\b", texte, re.I
    ):
        return 2
    return 1


def classer_niche(annonce):
    """Retourne une niche radar, ou None si hors périmètre."""
    if not isinstance(annonce, dict):
        return None
    niche_brute = str(annonce.get("niche") or "").strip().lower()
    texte = _texte(annonce)
    modele = str(annonce.get("modele") or "").strip() or detecter_modele(texte)
    if modele:
        m = re.search(r"iPhone\s*(11|12|13|14|15)\b", modele)
        if m:
            return f"iPhone {m.group(1)}"
    if niche_brute == "iphone" or re.search(r"\bi\s*phone\b", texte, re.I):
        m = re.search(r"\bi\s*phone\s*(11|12|13|14|15)\b", texte, re.I)
        if m:
            return f"iPhone {m.group(1)}"
    ddr = niche_brute in ("ddr5", "ram", "ram_ddr5") or bool(_RE_DDR5.search(texte))
    if ddr or capacite_ddr5(annonce) in (16, 32):
        go = capacite_ddr5(annonce)
        if go == 16:
            return "DDR5 16 Go"
        if go == 32:
            return "DDR5 32 Go"
    return None


def _percentile(valeurs, fraction):
    if not valeurs:
        return None
    tries = sorted(float(v) for v in valeurs)
    if len(tries) == 1:
        return round(tries[0], 2)
    rang = (len(tries) - 1) * float(fraction)
    bas = int(rang)
    haut = min(bas + 1, len(tries) - 1)
    poids = rang - bas
    return round(tries[bas] * (1.0 - poids) + tries[haut] * poids, 2)


def _mediane(valeurs):
    if not valeurs:
        return None
    return round(float(statistics.median(valeurs)), 2)


def _stats_prix(valeurs):
    if not valeurs:
        return dict(echantillon=0, mediane=None, p25=None, p75=None, min=None, max=None)
    return dict(
        echantillon=len(valeurs),
        mediane=_mediane(valeurs),
        p25=_percentile(valeurs, 0.25),
        p75=_percentile(valeurs, 0.75),
        min=round(min(valeurs), 2),
        max=round(max(valeurs), 2),
    )


def normaliser_annonce(annonce, maintenant=None):
    if not isinstance(annonce, dict):
        return None
    prix = prix_euros(annonce)
    if prix is None:
        return None
    niche = classer_niche(annonce)
    if not niche:
        return None
    ts = _ts(
        annonce.get("ts")
        or annonce.get("horodatage")
        or annonce.get("created_at")
        or annonce.get("quand")
    )
    if ts is None:
        ts = maintenant_paris(maintenant).timestamp()
    dt = datetime.fromtimestamp(ts, FUSEAU)
    qte = nb_pieces_lot(annonce)
    unitaire = round(prix / qte, 2) if qte else prix
    return dict(
        titre=str(annonce.get("titre") or annonce.get("title") or "")[:200],
        niche=niche,
        prix_eur=prix,
        prix_unitaire_eur=unitaire,
        quantite_lot=qte,
        lot=qte > 1,
        ts=ts,
        heure=dt.hour,
        horodatage=dt.isoformat(),
        url=str(annonce.get("url") or "")[:200],
        vendeur=str(annonce.get("vendeur") or "")[:80],
        go=capacite_ddr5(annonce) if niche.startswith("DDR5") else 0,
        modele=detecter_modele(_texte(annonce)) or str(annonce.get("modele") or ""),
    )


def _chemin_crm(root):
    root = Path(root)
    candidats = [
        root / "crm.sqlite",
        root / "simulation" / "crm.sqlite",
    ]
    for c in candidats:
        if c.is_file():
            return c
    return candidats[0]


def charger_observations_crm(root, limite=5000):
    """Lit ``flux_annonces`` en lecture seule. Base absente → liste vide."""
    if root is None:
        return []
    chemin = _chemin_crm(root)
    if not chemin.is_file():
        return []
    rows = []
    try:
        with closing(sqlite3.connect(str(chemin), timeout=5)) as db:
            db.row_factory = sqlite3.Row
            try:
                data = db.execute(
                    # Tendances Vinted uniquement : prix Leboncoin exclus.
                    """SELECT niche, titre, prix_cts, go, vendeur, url, ts, raison
                       FROM flux_annonces
                       WHERE coalesce(url,'') NOT LIKE 'https://www.leboncoin.fr/%'
                       ORDER BY id DESC LIMIT ?""",
                    (int(limite),),
                ).fetchall()
            except sqlite3.OperationalError:
                return []
            for row in data:
                rows.append(dict(row))
    except sqlite3.Error:
        return []
    # Repli : événements Searcher (ram.sqlite) si le flux CRM est vide.
    if rows:
        return rows
    ram = Path(root) / "ram.sqlite"
    if not ram.is_file():
        ram = Path(root) / "simulation" / "ram.sqlite"
    if not ram.is_file():
        return []
    try:
        with closing(sqlite3.connect(str(ram), timeout=5)) as db:
            try:
                data = db.execute(
                    "SELECT data, ts FROM events "
                    "WHERE coalesce(url,'') NOT LIKE 'https://www.leboncoin.fr/%' "
                    "ORDER BY id DESC LIMIT ?",
                    (int(limite),),
                ).fetchall()
            except sqlite3.OperationalError:
                return []
            for brut, ts in data:
                try:
                    item = json.loads(brut)
                except (TypeError, ValueError, json.JSONDecodeError):
                    continue
                if isinstance(item, dict):
                    item.setdefault("ts", ts)
                    rows.append(item)
    except sqlite3.Error:
        return []
    return rows


def _dans_fenetre(obs, maintenant_ts, jours):
    debut = maintenant_ts - float(jours) * 86400.0
    return [o for o in obs if o["ts"] >= debut]


def tendances_par_niche(observations, maintenant=None):
    maintenant_dt = maintenant_paris(maintenant)
    maintenant_ts = maintenant_dt.timestamp()
    par_niche = {n: [] for n in NICHES}
    for obs in observations:
        if obs["niche"] in par_niche:
            par_niche[obs["niche"]].append(obs)
    resultats = []
    for niche in NICHES:
        toutes = par_niche[niche]
        recentes = _dans_fenetre(toutes, maintenant_ts, JOURS_RECENTS)
        reference = _dans_fenetre(toutes, maintenant_ts, JOURS_REFERENCE)
        prix_7 = [o["prix_unitaire_eur"] for o in recentes]
        prix_30 = [o["prix_unitaire_eur"] for o in reference]
        stats_7 = _stats_prix(prix_7)
        stats_30 = _stats_prix(prix_30)
        variation = None
        if stats_7["mediane"] is not None and stats_30["mediane"]:
            variation = round(
                (stats_7["mediane"] - stats_30["mediane"]) / stats_30["mediane"] * 100.0,
                2,
            )
        resultats.append(
            dict(
                niche=niche,
                echantillon_7j=stats_7["echantillon"],
                echantillon_30j=stats_30["echantillon"],
                mediane_7j=stats_7["mediane"],
                p25_7j=stats_7["p25"],
                p75_7j=stats_7["p75"],
                mediane_30j=stats_30["mediane"],
                p25_30j=stats_30["p25"],
                p75_30j=stats_30["p75"],
                variation_7j_vs_30j_pct=variation,
            )
        )
    return resultats


def _mediane_reference(niche, observations, maintenant_ts):
    fenetre = [
        o["prix_unitaire_eur"]
        for o in observations
        if o["niche"] == niche and o["ts"] >= maintenant_ts - JOURS_REFERENCE * 86400.0
    ]
    if len(fenetre) < 3:
        fenetre = [o["prix_unitaire_eur"] for o in observations if o["niche"] == niche]
    return _mediane(fenetre)


def heures_dor(observations, tendances=None, maintenant=None, top=TOP_HEURES):
    """Top créneaux Europe/Paris où les pépites sous-cotées apparaissent."""
    maintenant_dt = maintenant_paris(maintenant)
    maintenant_ts = maintenant_dt.timestamp()
    medianes = {}
    for niche in NICHES:
        medianes[niche] = _mediane_reference(niche, observations, maintenant_ts)
    compteur = {h: 0 for h in range(24)}
    pepites = []
    for obs in observations:
        med = medianes.get(obs["niche"])
        if not med:
            continue
        seuil = med * (1.0 - SEUIL_SOUS_COTE)
        if obs["prix_unitaire_eur"] <= seuil:
            compteur[obs["heure"]] += 1
            pepites.append(obs)
    classes = sorted(compteur.items(), key=lambda kv: (-kv[1], kv[0]))
    top_n = max(1, min(int(top or TOP_HEURES), 24))
    heures = []
    for heure, nb in classes:
        if nb <= 0:
            continue
        heures.append(
            dict(
                heure=heure,
                creneau=f"{heure:02d}h–{(heure + 1) % 24:02d}h",
                nb_pepites=nb,
                fuseau="Europe/Paris",
            )
        )
        if len(heures) >= top_n:
            break
    return dict(
        heures=heures,
        repartition=[dict(heure=h, nb_pepites=compteur[h]) for h in range(24)],
        nb_pepites=len(pepites),
        fuseau="Europe/Paris",
        seuil_sous_cote_pct=int(SEUIL_SOUS_COTE * 100),
    )


def detecter_arbitrage(observations, maintenant=None, limite=25):
    """Annonces > 25 % sous la médiane récente, lots à fort levier inclus."""
    maintenant_dt = maintenant_paris(maintenant)
    maintenant_ts = maintenant_dt.timestamp()
    medianes = {
        niche: _mediane_reference(niche, observations, maintenant_ts) for niche in NICHES
    }
    sous_cotes = []
    lots = []
    for obs in observations:
        med = medianes.get(obs["niche"])
        if not med or med <= 0:
            continue
        unitaire = obs["prix_unitaire_eur"]
        decote = (med - unitaire) / med
        fiche = dict(
            titre=obs["titre"],
            niche=obs["niche"],
            prix_eur=obs["prix_eur"],
            prix_unitaire_eur=unitaire,
            mediane_eur=med,
            decote_pct=round(decote * 100.0, 2),
            quantite_lot=obs["quantite_lot"],
            lot=obs["lot"],
            url=obs["url"],
            horodatage=obs["horodatage"],
            heure=obs["heure"],
        )
        if decote > SEUIL_SOUS_COTE:
            sous_cotes.append(fiche)
        if obs["lot"]:
            levier = round(med * obs["quantite_lot"] - obs["prix_eur"], 2)
            lots.append(
                dict(
                    fiche,
                    valeur_theorique_eur=round(med * obs["quantite_lot"], 2),
                    levier_eur=levier,
                    fort_levier=bool(decote > SEUIL_SOUS_COTE or levier > med * 0.25),
                )
            )
    sous_cotes.sort(key=lambda x: -x["decote_pct"])
    lots.sort(key=lambda x: -float(x.get("levier_eur") or 0))
    n = max(1, min(int(limite or 25), 100))
    return dict(
        seuil_pct=int(SEUIL_SOUS_COTE * 100),
        sous_cotes=sous_cotes[:n],
        nb_sous_cotes=len(sous_cotes),
        lots=lots[:n],
        nb_lots=len(lots),
        lots_fort_levier=[x for x in lots if x.get("fort_levier")][:n],
    )


def analyser_tendances(annonces=None, root=None, maintenant=None, limite_crm=5000):
    """Point d'entrée métier : liste d'annonces ou historique CRM."""
    if annonces is None:
        brutes = charger_observations_crm(root, limite=limite_crm) if root is not None else []
    else:
        brutes = list(annonces)
    from hors_cible import est_hors_cible

    observations = []
    for brut in brutes:
        if est_hors_cible(brut):  # une coque à 5 € ferait passer tout téléphone pour cher
            continue
        obs = normaliser_annonce(brut, maintenant=maintenant)
        if obs:
            observations.append(obs)
    tendances = tendances_par_niche(observations, maintenant=maintenant)
    heures = heures_dor(observations, tendances=tendances, maintenant=maintenant)
    arbitrage = detecter_arbitrage(observations, maintenant=maintenant)
    return dict(
        ok=True,
        fuseau="Europe/Paris",
        genere_le=maintenant_paris(maintenant).isoformat(),
        nb_observations=len(observations),
        tendances=tendances,
        heures_dor=heures,
        arbitrage=arbitrage,
        niches=list(NICHES),
        seuil_sous_cote_pct=int(SEUIL_SOUS_COTE * 100),
    )


def payload_tendances(root=None, cfg=None, query=None, annonces=None, maintenant=None):
    """GET /api/marche/tendances."""
    cfg = cfg or {}
    query = query or {}
    payload = analyser_tendances(
        annonces=annonces, root=root, maintenant=maintenant
    )
    payload["dry_run"] = bool(cfg.get("dry_run", True))
    payload["source_annonces"] = str(cfg.get("source_annonces", "dossier"))
    payload["autocop"] = bool(cfg.get("autocop", False))
    if query.get("niche"):
        nom = str(query.get("niche"))
        payload["tendances"] = [t for t in payload["tendances"] if t["niche"] == nom]
    return payload
