"""Rentabilité horaire réelle (€/h net-net) par niche et type de réparation.

Associe chaque vente CRM à une durée réelle (JSON atomique
``simulation/temps_lots.json``, chemin configurable) ou à un barème
réaliste par défaut. Calcule profit net, heures, taux horaire net,
taux horaire net-net après URSSAF (taux configurable, défaut 0 %) sur le CA, profit moyen par
flip, et le classement de la niche la plus rentable à l'heure.
Aucun secret, aucun appel réseau. SQLite toujours refermé via le CRM.
"""
from __future__ import annotations

import math
import threading
from datetime import datetime
from pathlib import Path

from fichiers import ecrire_json, lire_json
from fiscalite_resell import TAUX_URSSAF_DEFAUT, resoudre_taux_urssaf
from securite_vinted import FUSEAU

FICHIER_DEFAUT = Path("simulation") / "temps_lots.json"

BAREME_MINUTES = {
    "ram_ddr5": 12,
    "iphone_batterie": 25,
    "iphone_ecran": 35,
    "iphone_vitre_arriere": 50,
    "iphone_complet": 65,
    "autre": 20,
}

TYPES_REPARATION = tuple(BAREME_MINUTES)
NICHES = ("ram_ddr5", "iphone_repare", "autre")
MINUTES_MIN = 1
MINUTES_MAX = 24 * 60

_ALIAS_NICHE = {
    "ram_ddr5": "ram_ddr5",
    "ddr5": "ram_ddr5",
    "ram": "ram_ddr5",
    "ddr": "ram_ddr5",
    "ram ddr5": "ram_ddr5",
    "iphone_repare": "iphone_repare",
    "iphone": "iphone_repare",
    "iphone réparé": "iphone_repare",
    "iphone_réparé": "iphone_repare",
    "telephone": "iphone_repare",
}

_ALIAS_TYPE = {
    "ram_ddr5": "ram_ddr5",
    "ddr5": "ram_ddr5",
    "ram": "ram_ddr5",
    "iphone_batterie": "iphone_batterie",
    "batterie": "iphone_batterie",
    "battery": "iphone_batterie",
    "iphone_ecran": "iphone_ecran",
    "ecran": "iphone_ecran",
    "écran": "iphone_ecran",
    "screen": "iphone_ecran",
    "iphone_vitre_arriere": "iphone_vitre_arriere",
    "vitre_arriere": "iphone_vitre_arriere",
    "vitre arrière": "iphone_vitre_arriere",
    "vitre_arrière": "iphone_vitre_arriere",
    "dos": "iphone_vitre_arriere",
    "back_glass": "iphone_vitre_arriere",
    "iphone_complet": "iphone_complet",
    "complet": "iphone_complet",
    "complete": "iphone_complet",
    "autre": "autre",
    "other": "autre",
}

_VERROU = threading.Lock()


def maintenant_paris(maintenant=None):
    """Datetime aware Europe/Paris (repli CET/CEST sans tzdata)."""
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


def _nombre(valeur, defaut=0.0):
    if valeur in (None, ""):
        return defaut
    if isinstance(valeur, bool):
        return defaut
    if isinstance(valeur, (int, float)):
        n = float(valeur)
        if math.isnan(n) or math.isinf(n):
            return defaut
        return n
    try:
        n = float(
            str(valeur)
            .strip()
            .replace(",", ".")
            .replace("€", "")
            .replace("%", "")
            .replace(" ", "")
        )
    except (TypeError, ValueError):
        return defaut
    if math.isnan(n) or math.isinf(n):
        return defaut
    return n


def _arrondi(valeur, decimales=2):
    return round(float(valeur or 0.0), decimales)


def _cts_depuis(item, cles_cts, cles_eur):
    item = item or {}
    for cle in cles_cts:
        if item.get(cle) not in (None, ""):
            try:
                return int(round(float(item[cle])))
            except (TypeError, ValueError):
                continue
    for cle in cles_eur:
        if item.get(cle) not in (None, ""):
            return int(round(_nombre(item.get(cle), 0.0) * 100.0))
    return 0


def _eur(cts):
    return round(int(cts or 0) / 100.0, 2)


def normaliser_niche(valeur, titre=""):
    brut = str(valeur or "").strip().lower().replace("-", "_")
    brut_espace = " ".join(brut.replace("_", " ").split())
    if brut in _ALIAS_NICHE:
        return _ALIAS_NICHE[brut]
    if brut_espace in _ALIAS_NICHE:
        return _ALIAS_NICHE[brut_espace]
    texte = str(titre or "").lower()
    if "ddr5" in texte or "ram " in texte:
        return "ram_ddr5"
    if "iphone" in texte:
        return "iphone_repare"
    return brut if brut in NICHES else "autre"


def _texte_lot(item):
    item = item or {}
    morceaux = [
        item.get("titre"),
        item.get("notes"),
        item.get("type_reparation"),
        item.get("reparation"),
        item.get("defauts"),
        item.get("pannes"),
    ]
    return " ".join(str(m or "") for m in morceaux).lower()


def normaliser_type_reparation(valeur, item=None):
    """Type de réparation : saisie explicite, sinon inférence titre / notes / niche."""
    if valeur not in (None, ""):
        brut = str(valeur).strip().lower().replace("-", "_")
        brut_espace = " ".join(brut.replace("_", " ").split())
        if brut in _ALIAS_TYPE:
            return _ALIAS_TYPE[brut]
        if brut_espace in _ALIAS_TYPE:
            return _ALIAS_TYPE[brut_espace]
        if brut in BAREME_MINUTES:
            return brut
    item = item or {}
    niche = normaliser_niche(item.get("niche") or item.get("categorie"), item.get("titre"))
    if niche == "ram_ddr5":
        return "ram_ddr5"
    texte = _texte_lot(item)
    if niche != "iphone_repare" and "iphone" not in texte:
        return "autre"
    hits = []
    if any(mot in texte for mot in ("batterie", "battery")):
        hits.append("iphone_batterie")
    if any(mot in texte for mot in ("ecran", "écran", "screen", "lcd", "oled")):
        hits.append("iphone_ecran")
    if any(
        mot in texte
        for mot in ("vitre arriere", "vitre arrière", "vitre_arriere", "back glass", "dos cass")
    ):
        hits.append("iphone_vitre_arriere")
    if len(hits) >= 2 or any(mot in texte for mot in ("complet", "hs ", " hs", "plusieurs")):
        return "iphone_complet"
    if hits:
        return hits[0]
    pieces = _cts_depuis(
        item,
        ("cout_reparation_cts", "cout_pieces_cts"),
        ("cout_reparation", "cout_pieces"),
    )
    if pieces > 0:
        return "iphone_complet"
    return "autre"


def _est_vendue(item):
    item = item or {}
    statut = str(item.get("statut") or "").strip().lower()
    if statut in ("annule", "annulé"):
        return False
    if statut:
        return statut == "vendu"  # un prix saisi d'avance ne fait pas une vente
    if item.get("prix_revente_reel_cts") not in (None, ""):
        return True
    return item.get("prix_revente_reel") not in (None, "") or item.get("prix_vente") not in (None, "")


_CLES_CA = (
    ("prix_revente_reel_cts", "prix_vente_cts", "ca_cts"),
    ("prix_revente_reel", "prix_vente", "ca_eur", "prix_revente"),
)


def _prix_connu(item):
    return any(item.get(cle) not in (None, "") for cles in _CLES_CA for cle in cles)


def ca_cts(item):
    return max(0, _cts_depuis(item, *_CLES_CA))


def cout_total_cts(item):
    if item.get("cout_total_cts") not in (None, ""):
        try:
            return max(0, int(round(float(item["cout_total_cts"]))))
        except (TypeError, ValueError):
            pass
    achat = max(
        0,
        _cts_depuis(item, ("prix_achat_cts", "cout_achat_cts"), ("prix_achat", "cout_achat")),
    )
    pieces = max(
        0,
        _cts_depuis(
            item,
            ("cout_reparation_cts", "cout_pieces_cts"),
            ("cout_reparation", "cout_pieces"),
        ),
    )
    frais = max(
        0,
        _cts_depuis(item, ("frais_vinted_cts", "frais_cts"), ("frais_vinted", "frais")),
    )
    return achat + pieces + frais


def profit_net_cts(item):
    if item.get("marge_realisee_cts") not in (None, "") and _est_vendue(item):
        try:
            return int(round(float(item["marge_realisee_cts"])))
        except (TypeError, ValueError):
            pass
    return ca_cts(item) - cout_total_cts(item)


def charger_inventaire(root=None, inventaire=None):
    """Inventaire fourni, ou CRM sqlite. Base absente => []."""
    if inventaire is not None:
        if isinstance(inventaire, dict):
            inventaire = (
                inventaire.get("inventaire")
                or inventaire.get("ventes")
                or inventaire.get("operations")
                or inventaire.get("items")
                or []
            )
        if not isinstance(inventaire, (list, tuple)):
            return []
        return [dict(x) for x in inventaire if isinstance(x, dict)]
    if root is None:
        return []
    racine = Path(root)
    if not (racine / "crm.sqlite").is_file():
        return []
    try:
        import crm

        return list(crm.lister_inventaire(racine) or [])
    except Exception:
        return []


def chemin_temps(root=None, chemin=None, cfg=None):
    """Chemin du JSON des temps réels. ``chemin`` prime, puis config, puis défaut."""
    if chemin:
        return Path(chemin)
    cfg = cfg or {}
    brut = cfg.get("chemin_temps_lots") or cfg.get("temps_lots")
    if brut:
        cible = Path(str(brut))
        if not cible.is_absolute() and root is not None:
            return Path(root) / cible
        return cible
    if root is None:
        return FICHIER_DEFAUT
    return Path(root) / FICHIER_DEFAUT


def _vide_temps():
    return {"version": 1, "lots": {}}


def charger_temps(root=None, chemin=None, cfg=None):
    cible = chemin_temps(root, chemin, cfg)
    if not cible.is_file():
        return _vide_temps()
    try:
        data = lire_json(cible)
    except FileNotFoundError:
        return _vide_temps()
    except (OSError, ValueError, TypeError):
        return _vide_temps()
    if not isinstance(data, dict):
        return _vide_temps()
    lots = data.get("lots")
    propres = {}
    if isinstance(lots, dict):
        for cle, fiche in lots.items():
            if isinstance(fiche, dict):
                propres[str(cle)] = dict(fiche)
    elif isinstance(lots, list):
        for fiche in lots:
            if not isinstance(fiche, dict):
                continue
            ident = fiche.get("lot_id", fiche.get("id"))
            if ident in (None, ""):
                continue
            propres[str(ident)] = dict(fiche)
    return {"version": int(data.get("version") or 1), "lots": propres}


def sauver_temps(data, root=None, chemin=None, cfg=None):
    cible = chemin_temps(root, chemin, cfg)
    cible.parent.mkdir(parents=True, exist_ok=True)
    lots = (data or {}).get("lots") or {}
    if isinstance(lots, list):
        normalises = {}
        for fiche in lots:
            if isinstance(fiche, dict) and fiche.get("lot_id") not in (None, ""):
                normalises[str(fiche["lot_id"])] = dict(fiche)
        lots = normalises
    payload = {"version": 1, "lots": dict(lots)}
    ecrire_json(cible, payload, indent=2)
    return payload


def _lot_id(valeur):
    if valeur in (None, ""):
        raise ValueError("Identifiant de lot CRM requis")
    try:
        ident = int(str(valeur).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError("Identifiant de lot CRM invalide") from exc
    if ident <= 0:
        raise ValueError("Identifiant de lot CRM invalide")
    return ident


def _minutes(valeur):
    if valeur in (None, ""):
        raise ValueError("Minutes requises")
    n = _nombre(valeur, None)
    if n is None:
        raise ValueError("Minutes invalides")
    minutes = int(round(n))
    if minutes < MINUTES_MIN or minutes > MINUTES_MAX:
        raise ValueError(f"Minutes hors bornes ({MINUTES_MIN}–{MINUTES_MAX})")
    return minutes


def _lot_existe(root, ident):
    if root is None:
        return True
    racine = Path(root)
    if not (racine / "crm.sqlite").is_file():
        return True
    try:
        import crm

        for item in crm.lister_inventaire(racine) or []:
            if int(item.get("id") or 0) == int(ident):
                return True
    except Exception:
        return False
    return False


def enregistrer_temps(data, root=None, chemin=None, cfg=None, maintenant=None):
    """Enregistre les minutes réelles d'un lot. Écriture JSON atomique."""
    if not isinstance(data, dict):
        raise ValueError("Corps JSON attendu")
    ident = _lot_id(data.get("lot_id", data.get("id")))
    minutes = _minutes(data.get("minutes", data.get("duree_min", data.get("temps_min"))))
    if not _lot_existe(root, ident):
        raise ValueError("Lot CRM introuvable")
    type_rep = None
    if data.get("type_reparation") not in (None, ""):
        type_rep = normaliser_type_reparation(data.get("type_reparation"))
        if type_rep not in BAREME_MINUTES:
            raise ValueError("Type de réparation inconnu")
    maintenant = maintenant_paris(maintenant)
    fiche = dict(
        lot_id=ident,
        minutes=minutes,
        type_reparation=type_rep,
        notes=str(data.get("notes") or "")[:200],
        maj_at=maintenant.isoformat(),
        fuseau="Europe/Paris",
        source="saisie_reelle",
    )
    with _VERROU:
        stock = charger_temps(root, chemin, cfg)
        stock["lots"][str(ident)] = fiche
        sauver_temps(stock, root=root, chemin=chemin, cfg=cfg)
    fiche["ok"] = True
    return fiche


def minutes_lot(item, temps=None):
    """Minutes réelles si saisies, sinon barème du type de réparation."""
    item = item or {}
    temps = temps or {}
    lots = temps.get("lots") if isinstance(temps, dict) else {}
    ident = item.get("id", item.get("lot_id"))
    fiche = None
    if ident not in (None, "") and isinstance(lots, dict):
        fiche = lots.get(str(ident))
        if fiche is None:
            try:
                fiche = lots.get(str(int(ident)))
            except (TypeError, ValueError):
                fiche = None
    if isinstance(fiche, dict) and fiche.get("minutes") not in (None, ""):
        minutes = int(round(_nombre(fiche.get("minutes"), 0.0)))
        if minutes > 0:
            type_rep = fiche.get("type_reparation") or normaliser_type_reparation(
                item.get("type_reparation"), item
            )
            return minutes, type_rep, "saisie_reelle"
    type_rep = normaliser_type_reparation(item.get("type_reparation"), item)
    return int(BAREME_MINUTES.get(type_rep, BAREME_MINUTES["autre"])), type_rep, "bareme"


def _vide_agregat(nom, cle="niche"):
    return {
        cle: nom,
        "nb_ventes": 0,
        "profit_net_cts": 0,
        "ca_cts": 0,
        "minutes": 0,
        "profit_net_eur": 0.0,
        "ca_eur": 0.0,
        "heures": 0.0,
        "taux_horaire_net": 0.0,
        "urssaf_eur": 0.0,
        "profit_net_net_eur": 0.0,
        "taux_horaire_net_net": 0.0,
        "profit_moyen_flip_eur": 0.0,
    }


def _finaliser_agregat(fiche, taux=TAUX_URSSAF_DEFAUT):
    profit = int(fiche.get("profit_net_cts") or 0)
    ca = int(fiche.get("ca_cts") or 0)
    minutes = int(fiche.get("minutes") or 0)
    heures = minutes / 60.0
    urssaf_cts = int(round(ca * float(taux)))
    net_net = profit - urssaf_cts
    nb = int(fiche.get("nb_ventes") or 0)
    fiche["profit_net_eur"] = _eur(profit)
    fiche["ca_eur"] = _eur(ca)
    fiche["heures"] = _arrondi(heures, 4)
    fiche["taux_horaire_net"] = _arrondi((profit / 100.0) / heures, 2) if heures else 0.0
    fiche["urssaf_eur"] = _eur(urssaf_cts)
    fiche["profit_net_net_eur"] = _eur(net_net)
    fiche["taux_horaire_net_net"] = _arrondi((net_net / 100.0) / heures, 2) if heures else 0.0
    fiche["profit_moyen_flip_eur"] = _arrondi((profit / 100.0) / nb, 2) if nb else 0.0
    fiche["taux_urssaf"] = float(taux)
    return fiche


def _ajouter(fiche, profit, ca, minutes):
    fiche["nb_ventes"] += 1
    fiche["profit_net_cts"] += int(profit)
    fiche["ca_cts"] += int(ca)
    fiche["minutes"] += int(minutes)


def calculer_rentabilite(
    inventaire=None,
    temps=None,
    root=None,
    chemin=None,
    cfg=None,
    maintenant=None,
    taux_urssaf=None,
):
    """Agrège ventes, temps et taux horaires net / net-net."""
    maintenant = maintenant_paris(maintenant)
    taux_urssaf = resoudre_taux_urssaf(root=root, cfg=cfg, taux=taux_urssaf)
    items = charger_inventaire(root, inventaire)
    if temps is None:
        temps = charger_temps(root, chemin, cfg)
    elif isinstance(temps, dict) and "lots" not in temps:
        temps = {"version": 1, "lots": dict(temps)}
    niches = {nom: _vide_agregat(nom, "niche") for nom in NICHES}
    types = {nom: _vide_agregat(nom, "type_reparation") for nom in TYPES_REPARATION}
    glob = _vide_agregat("global", "portee")
    details = []
    sans_prix = 0
    for item in items:
        if not _est_vendue(item):
            continue
        if not _prix_connu(item):  # à compléter : ni profit ni temps, comme dans Rentabilité
            sans_prix += 1
            continue
        minutes, type_rep, source = minutes_lot(item, temps)
        niche = normaliser_niche(item.get("niche") or item.get("categorie"), item.get("titre"))
        if niche not in niches:
            niche = "autre"
        if type_rep not in types:
            type_rep = "autre"
        profit = profit_net_cts(item)
        ca = ca_cts(item)
        _ajouter(niches[niche], profit, ca, minutes)
        _ajouter(types[type_rep], profit, ca, minutes)
        _ajouter(glob, profit, ca, minutes)
        heures = minutes / 60.0
        urssaf = int(round(ca * float(taux_urssaf)))
        details.append(
            dict(
                id=item.get("id"),
                titre=item.get("titre") or "",
                niche=niche,
                type_reparation=type_rep,
                minutes=minutes,
                source_temps=source,
                profit_net_eur=_eur(profit),
                ca_eur=_eur(ca),
                taux_horaire_net=_arrondi((profit / 100.0) / heures, 2) if heures else 0.0,
                taux_horaire_net_net=_arrondi(((profit - urssaf) / 100.0) / heures, 2)
                if heures
                else 0.0,
            )
        )
    for fiche in niches.values():
        _finaliser_agregat(fiche, taux_urssaf)
    for fiche in types.values():
        _finaliser_agregat(fiche, taux_urssaf)
    _finaliser_agregat(glob, taux_urssaf)
    classement = sorted(
        (
            dict(
                niche=fiche["niche"],
                taux_horaire_net=fiche["taux_horaire_net"],
                taux_horaire_net_net=fiche["taux_horaire_net_net"],
                profit_net_eur=fiche["profit_net_eur"],
                heures=fiche["heures"],
                nb_ventes=fiche["nb_ventes"],
            )
            for fiche in niches.values()
            if fiche["nb_ventes"]
        ),
        key=lambda x: (x["taux_horaire_net_net"], x["profit_net_eur"], x["nb_ventes"]),
        reverse=True,
    )
    meilleure = classement[0]["niche"] if classement else None
    return dict(
        ok=True,
        fuseau="Europe/Paris",
        genere_at=maintenant.isoformat(),
        taux_urssaf=float(taux_urssaf),
        bareme_minutes=dict(BAREME_MINUTES),
        global_=glob,
        niches=niches,
        types_reparation=types,
        classement_niches=classement,
        niche_plus_rentable=meilleure,
        ventes=details,
        nb_ventes_sans_prix=sans_prix,
        lecture_seule=True,
    )


def payload_horaire(root=None, cfg=None, query=None, inventaire=None, chemin=None, maintenant=None):
    """GET /api/rentabilite/horaire — lecture seule, CRM et JSON tolérants."""
    cfg = cfg or {}
    # Le fichier des temps ne vient jamais de l'adresse demandée.
    payload = calculer_rentabilite(
        inventaire=inventaire,
        root=root,
        chemin=chemin,
        cfg=cfg,
        maintenant=maintenant,
    )
    # Clé JSON lisible (évite le suffixe Python).
    payload["global"] = payload.pop("global_")
    payload["dry_run"] = bool(cfg.get("dry_run", True))
    payload["source_annonces"] = str(cfg.get("source_annonces", "dossier"))
    payload["autocop"] = bool(cfg.get("autocop", False))
    return payload
