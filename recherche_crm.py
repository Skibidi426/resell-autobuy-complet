"""Recherche transversale du CRM : stock, atelier, annonces et brouillons.

Lecture seule des données locales. Aucun appel réseau, aucun achat.
Montants renvoyés en centimes entiers.
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
import threading
import time
import unicodedata
from contextlib import closing
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

import etiquettes_annonce
from avis_claude import cle_annonce
from radar_pepites import url_sure

SOURCES = {
    "stock": "Stock",
    "atelier": "Atelier",
    "annonce": "Annonce",
    "brouillon": "Brouillon de revente",
}
STATUTS = {
    "achete": "Acheté",
    "en_transit": "En transit",
    "recu": "Reçu",
    "en_reparation": "En réparation",
    "en_vente": "En vente",
    "vendu": "Vendu",
    "annule": "Annulé",
    "deal": "Bonne affaire",
    "alerte": "Alerte",
    "rejete": "Rejeté",
    "rejeter": "Rejeté",
    "revue": "À vérifier",
    "autobuy": "Achat automatique",
    "autocop": "Autocop",
    "brouillon": "Brouillon",
    "enregistre": "Enregistrée",
    "indisponible": "Indisponible",
    "pret_revente": "Prêt à revendre",
    "a_reprendre": "À reprendre",
    "piece_commandee": "Pièce commandée",
    "teste": "Testé",
}
DEFAUTS = {
    "ecran_casse": "Écran cassé",
    "batterie_faible": "Batterie faible, batterie à changer",
    "dos_casse": "Dos cassé",
    "connecteur_charge": "Connecteur de charge",
    "camera_hs": "Caméra HS",
    "face_id_hs": "Face ID HS",
    "micro_hp_hs": "Micro / HP HS",
    "ecran_non_officiel": "Écran non officiel",
    "cosmetique": "Cosmétique",
    "pour_pieces": "Pour pièces",
}
TEXTES_ANNONCE = (
    "titre", "title", "modele", "model", "description", "etat", "etat_vinted",
    "condition", "statut", "status", "notes", "note", "defauts", "defauts_detectes",
    "pannes", "pannes_libelles", "reparations", "niche", "plateforme", "stockage",
    "go", "format", "vendeur", "decision", "raison", "motif", "score", "score_affaire",
)
TRIS = ("recent", "achat_asc", "achat_desc", "vente_asc", "vente_desc", "marge_asc", "marge_desc")
CHAMPS_PRIX = {"achat": "prix_achat_cts", "vente": "prix_vente_cts", "marge": "marge_cts"}


class ErreurRecherche(ValueError):
    code_http = 400


_ACCENTS = re.compile("[\u0300-\u036f\u1ab0-\u1aff\u1dc0-\u1dff\u20d0-\u20ff\ufe20-\ufe2f]+")


@lru_cache(maxsize=8192)
def _normaliser_cache(texte: str) -> str:
    t = texte.replace("_", " ").replace("’", "'")
    t = t.replace("œ", "oe").replace("Œ", "OE").replace("æ", "ae").replace("Æ", "AE")
    if t.isascii():
        return t.casefold()
    return _ACCENTS.sub("", unicodedata.normalize("NFKD", t)).casefold()


def normaliser(texte) -> str:
    s = "" if texte is None else str(texte)
    # Les descriptions longues et uniques n'ont pas besoin de remplir le cache.
    return _normaliser_cache.__wrapped__(s) if len(s) > 120 else _normaliser_cache(s)


def _texte(v) -> str:
    if v is None or v is False:
        return ""
    if type(v) is str:
        return DEFAUTS.get(v, v).strip()
    if isinstance(v, (list, tuple)):
        return ", ".join(t for t in (_texte(x) for x in v) if t)
    if isinstance(v, dict):
        return ", ".join(
            t for t in (_texte(v[k]) for k in ("libelle", "nom", "label", "texte", "type") if k in v) if t
        )
    return str(v)


def _json(v):
    if isinstance(v, dict):
        return dict(v)
    try:
        d = json.loads(v) if v else {}
    except (TypeError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _premier(*valeurs):
    for v in valeurs:
        if v is not None and v != "":
            return v
    return None


def _nombre(v):
    if v is None or v == "" or isinstance(v, bool):
        return None
    try:
        d = Decimal(str(v).replace(",", ".").replace("€", "").strip())
    except (InvalidOperation, ValueError):
        return None
    if not d.is_finite() or abs(d) > Decimal("100000000000"):
        return None
    return d


def _cts(v):
    d = _nombre(v)
    return None if d is None else int(d.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _eur(v):
    d = _nombre(v)
    return None if d is None else int((d * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _prix_annonce(item):
    for k in ("prix_annonce_cts", "prix_cts", "prix_centimes", "price_cents"):
        if item.get(k) not in (None, ""):
            return _cts(item[k])
    p = item.get("prix")
    if isinstance(p, int) and not isinstance(p, bool):
        return p
    if p is None or p == "":
        return None
    # Même convention que le flux : entier = centimes, texte décimal = euros.
    texte = str(p).replace(",", ".").replace("€", "").strip()
    return _eur(texte) if "." in texte else _cts(texte)


def _ts(v) -> float:
    if v is None or v == "":
        return 0.0
    try:
        f = float(v)
        return f if math.isfinite(f) else 0.0
    except (TypeError, ValueError):
        try:
            return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
        except (ValueError, OverflowError, OSError):
            return 0.0


def _cle(url) -> str:
    return str(url or "").strip().split("#", 1)[0].split("?", 1)[0].rstrip("/").lower()


def _plateforme(url, item=None) -> str:
    try:
        hote = (urlsplit(str(url or "")).hostname or "").lower()
    except ValueError:
        hote = ""
    if hote == "leboncoin.fr" or hote.endswith(".leboncoin.fr"):
        return "Leboncoin"
    if "vinted" in hote.split("."):
        return "Vinted"
    p = str((item or {}).get("plateforme") or "").strip().lower()
    return {"vinted": "Vinted", "leboncoin": "Leboncoin"}.get(p, "")


def _libelle(v) -> str:
    s = _texte(v)
    return STATUTS.get(s, s.replace("_", " "))


def _fichier(chemin: Path, avertissements: list):
    if not chemin.is_file() or chemin.is_symlink():
        return {}
    try:
        d = json.loads(chemin.read_text(encoding="utf-8-sig"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        message = "Une fiche locale est illisible : certains résultats peuvent manquer."
        if message not in avertissements:
            avertissements.append(message)
        return {}


def charger(root) -> tuple[list[dict], list[str]]:
    from hors_cible import est_hors_cible

    root = Path(root)
    avertissements: list[str] = []
    data: dict[tuple[str, str], list[dict]] = {}

    def lire_base(nom, tables):
        chemin = root / nom
        if not chemin.is_file():
            return
        try:
            with closing(sqlite3.connect(chemin.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
                db.row_factory = sqlite3.Row
                presentes = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                for table in tables:
                    if table not in presentes:
                        continue
                    colonnes = {r[1] for r in db.execute(f'PRAGMA table_info("{table}")')}
                    ordre = " ORDER BY rowid DESC" if "id" in colonnes else ""
                    lignes = []
                    for r in db.execute(f'SELECT * FROM "{table}"{ordre}'):
                        lignes.append(dict(r))
                    data[(nom, table)] = lignes
        except (sqlite3.Error, OSError):
            avertissements.append(f"Lecture incomplète de {nom} : certains résultats peuvent manquer.")

    lire_base("crm.sqlite", ("inventaire", "pieces_posees", "qc_points", "flux_annonces"))
    lire_base("ram.sqlite", ("events", "inbox_lbc"))
    lire_base("annonces.db", ("events",))
    lire_base("avis_claude.sqlite", ("avis", "etiquettes_annonce"))
    lire_base("simulation/argus_vinted.db", ("annonces",))

    def get(nom, table):
        return data.get((nom, table), [])

    releves = []

    def ajouter(item, ts, url=None, ident=None):
        d = dict(item)
        d["_url"] = str(_premier(url, d.get("url"), d.get("link"), "") or "")
        d["_date"] = _ts(ts)
        d["_id"] = ident
        releves.append(d)

    for nom in ("ram.sqlite", "annonces.db"):
        for r in get(nom, "events"):
            d = _json(r.get("data"))
            if d:
                d["_achat"] = _prix_annonce(d)
                ajouter(d, r.get("ts"), r.get("url"), f"{nom}:{r.get('id')}")

    for r in get("ram.sqlite", "inbox_lbc"):
        d = _json(r.get("donnees"))
        d["_achat"] = _cts(r.get("prix_centimes"))
        d.setdefault("plateforme", "leboncoin")
        if r.get("disponible") == 0:
            d["disponible"] = False
        ajouter(d, r.get("maj_ts"), r.get("url"), f"lbc:{r.get('id')}")

    for r in get("avis_claude.sqlite", "avis"):
        d = _json(r.get("donnees"))
        d["_achat"] = _cts(r.get("prix"))
        rapport = _json(r.get("rapport"))
        if rapport:
            d["_rapport"] = " · ".join(
                t for t in (
                    _texte(rapport.get(k))
                    for k in ("avis", "decision", "verdict", "note", "etat", "drapeaux", "reparations", "commentaire", "resume")
                ) if t
            )
        elif isinstance(r.get("rapport"), str):
            d["_rapport"] = r["rapport"]
        d["_pepite"] = True
        ajouter(d, _premier(r.get("maj_at"), r.get("cree_at")), None, f"avis:{r.get('cle')}")

    for r in get("crm.sqlite", "flux_annonces"):
        d = dict(r)
        d["_achat"] = _cts(r.get("prix_cts"))
        ajouter(d, r.get("ts"), r.get("url"), f"flux:{r.get('id')}")

    for r in get("simulation/argus_vinted.db", "annonces"):
        d = dict(r)
        d["_achat"] = _cts(r.get("prix_cts"))
        if not d.get("titre"):
            d["titre"] = d.get("modele") or "Annonce Argus"
        ajouter(d, r.get("ts"), r.get("url"), f"argus:{r.get('id')}")

    releves.sort(key=lambda d: -d["_date"])
    annonces: dict[str, dict] = {}
    for i, d in enumerate(releves):
        cle = _cle(d["_url"]) or f"sans-url:{i}"
        if cle not in annonces:
            annonces[cle] = d
            continue
        base = annonces[cle]
        for k, v in d.items():
            if not base.get(k) and v not in (None, "", [], {}) and base.get(k) in (None, "", [], {}):
                base[k] = v

    sortie = []

    def fiche(source, ident, titre, **kw):
        f = dict(
            id=str(ident), source=source, source_libelle=SOURCES[source],
            titre=_texte(titre) or "Sans titre", modele="", plateforme="", etat="",
            statut="", details="", url="", prix_achat_cts=None, prix_vente_cts=None,
            marge_cts=None, type_vente="", type_marge="", ts=0.0, vue="cockpit",
        )
        extra = kw.pop("extra", [])
        f.update(kw)
        # Le même texte revient souvent plusieurs fois (description, détails…) : une seule suffit.
        f["_texte"] = normaliser("\n".join(dict.fromkeys(
            _texte(x) for x in (
                f["titre"], f["modele"], f["plateforme"], f["etat"], f["statut"],
                f["details"], f["source_libelle"], *extra,
            ) if x
        )))
        sortie.append(f)
        return f

    for cle, d in annonces.items():
        rent = d.get("rentabilite") if isinstance(d.get("rentabilite"), dict) else {}
        diag = d.get("diagnostic_reparation") if isinstance(d.get("diagnostic_reparation"), dict) else {}
        achat = d.get("_achat")
        vente = _cts(_premier(d.get("prix_revente_estime_cts"), d.get("revente_estimee_cts"), d.get("prix_vente_cts")))
        if vente is None:
            vente = _eur(_premier(rent.get("revente"), d.get("prix_revente"), d.get("prix_revente_estime"), d.get("prix_revente_eur")))
        marge = _cts(_premier(d.get("marge_cts"), d.get("marge_nette_cts")))
        if marge is None:
            marge = _eur(_premier(rent.get("profit"), d.get("marge_estimee_eur"), d.get("marge_nette"), d.get("benefice_net_eur")))
        if marge is None:
            marge = _cts(diag.get("marge_nette_estimee_cts"))
        if marge is None and achat is not None and vente is not None:
            marge = vente - achat - (_cts(_premier(d.get("cout_reparation_cts"), diag.get("cout_total_estime_cts"))) or 0)

        defauts = [
            _texte(d.get(k)) for k in ("defauts", "defauts_detectes", "pannes", "pannes_libelles", "notes")
        ]
        defauts.append(_texte(diag.get("pannes_libelles")))
        description = _texte(d.get("description"))
        details = " · ".join(dict.fromkeys(t for t in [*defauts, description, _texte(d.get("_rapport"))] if t))
        pepite = bool(
            d.get("_pepite") or rent.get("pepite") or d.get("pepite")
            or diag.get("est_pepite_reparation")
            or "pepite" in normaliser(_premier(d.get("score_affaire"), d.get("score"), ""))
        )
        if pepite and not d.get("_pepite") and est_hors_cible({**d, "prix_cts": achat}):
            pepite = False
        statut = _premier(d.get("decision"), d.get("decision_regle"), d.get("statut"), d.get("status"), "enregistre")
        if d.get("disponible") in (False, 0, "false", "0"):
            statut = "indisponible"
        modele = _texte(_premier(d.get("modele"), d.get("model"), rent.get("modele"), ""))
        f = fiche(
            "annonce", d.get("_id"), _premier(d.get("titre"), d.get("title"), modele),
            modele=modele, plateforme=_plateforme(d["_url"], d),
            etat=_texte(_premier(d.get("etat"), d.get("etat_vinted"), d.get("condition"), "")),
            statut=_libelle(statut), details=details[:5000], url=url_sure(d["_url"]),
            prix_achat_cts=achat, prix_vente_cts=vente, marge_cts=marge,
            type_vente="estimé" if vente is not None else "",
            type_marge="estimée" if marge is not None else "",
            ts=d["_date"], vue="journal",
            extra=[*[d[k] for k in TEXTES_ANNONCE if d.get(k)], "pépite" if pepite else ""],
        )
        f["pepite"] = pepite

    pieces: dict[str, list[dict]] = {}
    for p in get("crm.sqlite", "pieces_posees"):
        pieces.setdefault(str(p.get("deal_id")), []).append(p)
    qc: dict[str, list[str]] = {}
    points_qc = {
        "true_tone": "True Tone", "biometrie": "Face ID / Touch ID",
        "tactile": "Tactile et affichage", "batterie": "Batterie et santé",
        "cameras": "Caméras", "audio": "Micros et haut-parleurs", "reseau": "Wi-Fi, 4G et Bluetooth",
        "charge": "Charge", "boutons": "Boutons physiques", "icloud": "iCloud",
    }
    for q in get("crm.sqlite", "qc_points"):
        if not q.get("ok"):
            p = str(q.get("point") or "")
            qc.setdefault(str(q.get("deal_id")), []).append(
                "Contrôle à reprendre : " + points_qc.get(p, p.replace("_", " "))
            )

    def texte_piece(p):
        return " ".join(t for t in (
            _libelle(p.get("type")), _libelle(p.get("etat")), _texte(p.get("note")),
            _libelle(p.get("etat_sav")) if p.get("etat_sav") not in (None, "", "ok") else "",
            _libelle(p.get("panne_motif")),
        ) if t)

    inventaire = get("crm.sqlite", "inventaire")
    connus = {str(i.get("id")) for i in inventaire}
    for i in inventaire:
        ident = str(i.get("id"))
        cle = _cle(i.get("url"))
        origine = annonces.get(cle, {}) if cle else {}
        achat = _cts(i.get("prix_achat_cts"))
        statut = str(i.get("statut") or "")
        reelle = statut == "vendu" and i.get("prix_revente_reel_cts") not in (None, "")
        vente = _cts(i.get("prix_revente_reel_cts") if reelle else i.get("prix_revente_estime_cts"))
        marge = None
        if vente is not None and achat is not None and statut != "annule":
            marge = vente - achat - (_cts(i.get("frais_vinted_cts")) or 0) - (_cts(i.get("cout_reparation_cts")) or 0)
        notes_pieces = ["Pièce : " + texte_piece(p) for p in pieces.get(ident, [])]
        diagnostic = origine.get("diagnostic_reparation")
        diagnostic = diagnostic if isinstance(diagnostic, dict) else {}
        pieces_origine = [
            _texte(origine.get(k)) for k in ("defauts", "defauts_detectes", "pannes", "pannes_libelles")
        ]
        details = " · ".join(dict.fromkeys(t for t in [
            _texte(i.get("notes")), *notes_pieces, *qc.get(ident, []),
            *pieces_origine, _texte(diagnostic.get("pannes_libelles")),
            _texte(origine.get("description")),
        ] if t))
        etape = str(i.get("etape") or "")
        atelier = (
            statut == "en_reparation"
            or (statut not in ("en_vente", "vendu", "annule") and etape in ("piece_commandee", "en_reparation", "a_reparer", "teste"))
        )
        # Un article peut relever à la fois du stock et de l'atelier pour les filtres.
        f = fiche(
            "atelier" if atelier else "stock", "stock:" + ident, i.get("titre"),
            modele=_texte(_premier(i.get("modele"), origine.get("modele"), origine.get("model"), "")),
            plateforme=_plateforme(i.get("url"), origine),
            etat=_texte(_premier(i.get("etat"), origine.get("etat"), origine.get("etat_vinted"), origine.get("condition"), "")),
            statut=_libelle(statut), details=details[:5000], url=url_sure(i.get("url")),
            prix_achat_cts=achat, prix_vente_cts=vente, marge_cts=marge,
            type_vente=("réel" if reelle else "estimé") if vente is not None else "",
            type_marge=("réelle" if reelle else "estimée") if marge is not None else "",
            ts=_ts(_premier(i.get("updated_at"), i.get("created_at"))),
            vue="reparation" if atelier else "stock",
            extra=[
                _texte(i.get("niche")), _libelle(etape), _texte(i.get("vendeur")),
                _texte(i.get("plateforme_vente")),
                *[_texte(origine.get(k)) for k in ("titre", "description", "notes", "defauts", "defauts_detectes", "etat", "etat_vinted", "go", "stockage")],
            ],
        )
        f["_inventaire"] = True
        f["_atelier"] = atelier or bool(notes_pieces or qc.get(ident) or (_cts(i.get("cout_reparation_cts")) or 0) > 0)

    for ident, liste in pieces.items():
        if ident in connus:
            continue
        for p in liste:
            fiche(
                "atelier", "piece:" + str(p.get("id")), _libelle(p.get("type")) or "Pièce de réparation",
                etat=_libelle(p.get("etat")), statut=_libelle(p.get("etat_sav")),
                details=" ".join(t for t in (_texte(p.get("note")), _libelle(p.get("panne_motif"))) if t),
                prix_achat_cts=_cts(p.get("cout_cts")), ts=_ts(_premier(p.get("created_at"), p.get("date"))),
                vue="reparation",
            )

    diagnostics = _fichier(root / "simulation" / "diagnostics_iphone.json", avertissements).get("diagnostics")
    for n, d in enumerate(diagnostics if isinstance(diagnostics, list) else []):
        if not isinstance(d, dict):
            continue
        points = d.get("points") if isinstance(d.get("points"), dict) else {}
        echecs = [p.replace("_", " ") for p, v in points.items() if v is False or (type(v) is int and v == 0)]
        batterie = d.get("batterie_pct")
        details = " · ".join(t for t in [
            _texte(d.get("notes")),
            f"Batterie {batterie} %" if batterie not in (None, "") else "",
            "Batterie à changer" if _nombre(batterie) is not None and _nombre(batterie) < 80 else "",
            "À reprendre : " + ", ".join(echecs) if echecs else "",
        ] if t)
        fiche(
            "atelier", "diagnostic:" + str(d.get("id") or n), _premier(d.get("modele"), "Diagnostic iPhone"),
            modele=_texte(d.get("modele")), etat=_libelle(d.get("etat_cosmetique")),
            statut=_libelle(d.get("statut")), details=details,
            ts=_ts(_premier(d.get("maj_at"), d.get("cree_at"))), vue="reparation",
            extra=["diagnostic"],
        )

    base_brouillons = root / "brouillons_vinted"
    if base_brouillons.is_dir() and not base_brouillons.is_symlink():
        try:
            dossiers = list(base_brouillons.iterdir())
        except OSError:
            dossiers = []
            avertissements.append("Les brouillons de revente sont illisibles.")
        for dossier in dossiers:
            if not dossier.is_dir() or dossier.is_symlink():
                continue
            d = _fichier(dossier / "annonce.json", avertissements)
            if not d:
                continue
            vente = _eur(_premier(d.get("prix"), d.get("prix_conseille")))
            achat = _cts(d.get("prix_achat_cts"))
            if achat is None:
                achat = _eur(d.get("prix_achat"))
            fiche(
                "brouillon", "brouillon:" + dossier.name, d.get("titre") or "Brouillon",
                modele=_texte(d.get("modele")), etat=_texte(d.get("etat")), statut="Brouillon",
                details=" · ".join(t for t in (_texte(d.get("description")), _texte(d.get("notes"))) if t)[:5000],
                prix_achat_cts=achat, prix_vente_cts=vente, marge_cts=_eur(d.get("marge")),
                type_vente="conseillé" if vente is not None else "",
                type_marge="estimée" if _eur(d.get("marge")) is not None else "",
                ts=_ts(d.get("created_at")), vue="revente",
                extra=[_texte(d.get("niche")), _texte(d.get("categorie")), _texte(d.get("defauts"))],
            )
    enregistrees: dict[str, list[dict]] = {}
    for e in get("avis_claude.sqlite", "etiquettes_annonce"):
        enregistrees.setdefault(e["cle"], []).append(e)
    for f in sortie:
        f["_etiquettes"] = enregistrees.get(f["id"]) or enregistrees.get(cle_annonce(f["url"])) or []
        if not f["_etiquettes"] and f["source"] != "annonce":
            # Peu nombreux : lus tout de suite. Les annonces sont étiquetées en arrière-plan.
            f["_etiquettes"] = _etiqueter(f["titre"], f["modele"], f["details"], f["etat"])
    return sortie, avertissements


@lru_cache(maxsize=2048)
def _etiqueter(titre, modele, details, etat):
    return etiquettes_annonce.lire(dict(titre=titre, modele=modele, description=details, etat=etat))


def _etiquettes_voulues(valeur) -> dict[str, set]:
    """« ecran:casse,batterie:a_changer » → une valeur au choix par étiquette, toutes les étiquettes exigées."""
    voulues: dict[str, set] = {}
    for bout in str(valeur or "").split(",")[:40]:
        nom, _, v = bout.strip().partition(":")
        if not bout.strip():
            continue
        if not v or not (nom in etiquettes_annonce.LIBRES or v in etiquettes_annonce.VALEURS.get(nom, {})):
            raise ErreurRecherche("Étiquette inconnue.")
        voulues.setdefault(nom, set()).add(v)
    return voulues


def _choix_etiquettes(fiches) -> list[dict]:
    """Étiquettes proposées : toutes les valeurs fixes, et seulement les modèles et stockages présents."""
    presents: dict[tuple, int] = {}
    for f in fiches:
        for e in f["_etiquettes"]:
            k = (e["etiquette"], e["valeur"])
            presents[k] = presents.get(k, 0) + 1
    libres = sorted((k for k in presents if k[0] in etiquettes_annonce.LIBRES),
                    key=lambda k: (k[0], [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", k[1])]))
    fixes = [(nom, v) for nom, valeurs in etiquettes_annonce.VALEURS.items() for v in valeurs]
    return [dict(etiquette=nom, valeur=v, nombre=presents.get((nom, v), 0),
                 libelle=etiquettes_annonce.libelle(dict(etiquette=nom, valeur=v))) for nom, v in [*fixes, *libres]]


def _entier(valeur, defaut, nom, maxi=1000000):
    if valeur in (None, ""):
        return defaut
    s = str(valeur).strip()
    if not s.isascii() or not s.isdigit() or len(s) > 8:
        raise ErreurRecherche(f"Paramètre {nom} invalide.")
    n = int(s)
    if n < 1 or n > maxi:
        raise ErreurRecherche(f"Paramètre {nom} invalide.")
    return n


def _filtre_prix(valeur, nom, marge=False):
    if valeur in (None, ""):
        return None
    d = _nombre(valeur)
    if d is None or (d < 0 and not marge):
        raise ErreurRecherche(f"Prix {nom} invalide : indique un montant en euros.")
    return int((d * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def termes(q) -> list[str]:
    q = str(q or "")
    if len(q) > 500:
        raise ErreurRecherche("La recherche dépasse 500 caractères.")
    sortie = []
    for m in re.finditer(r'["«]([^"»]+)["»]|([^\s+,;]+)', q):
        if m.group(1) is not None:
            t = normaliser(m.group(1)).strip()
            if t:
                sortie.append(t)
        else:
            t = normaliser(m.group(2)).strip()
            if t and t != "and":
                sortie.append(t)
    return list(dict.fromkeys(sortie))


def _correspond(terme: str, texte: str) -> bool:
    # « 13 » ne doit pas retrouver un iPhone à cause de « 130 € » ou « 2013 ».
    if terme.isdigit():
        return re.search(r"(?<!\d)" + re.escape(terme) + r"(?!\d)", texte) is not None
    return terme in texte


_CACHE: dict[str, tuple] = {}
_VERROU_CACHE = threading.Lock()
CACHE_MAX_S = 600


def _charger_cache(root, duree_s):
    """Taper un mot ou cocher des puces ne relit pas toutes les bases à chaque fois.

    Passé ``duree_s``, la dernière lecture sert encore une fois pendant que la suivante se fait à part.
    """
    if not duree_s:
        return charger(root)
    avis = Path(root) / "avis_claude.sqlite"
    signature = avis.stat().st_mtime_ns if avis.is_file() else 0  # de nouvelles étiquettes se voient tout de suite
    cle = str(Path(root).resolve())

    def lire():
        with _VERROU_CACHE:  # deux recherches en même temps ne lisent qu'une fois
            garde = _CACHE.get(cle)
            if not garde or garde[0] != signature or time.monotonic() - garde[1] >= duree_s:
                donnees = charger(root)
                garde = _CACHE[cle] = (signature, time.monotonic(), donnees)
            return garde[2]

    garde = _CACHE.get(cle)
    age = time.monotonic() - garde[1] if garde else CACHE_MAX_S
    if garde and garde[0] == signature and age < CACHE_MAX_S:
        if age >= duree_s and not _VERROU_CACHE.locked():
            threading.Thread(target=lire, name="recherche", daemon=True).start()
        return garde[2]
    return lire()


def rechercher(root, query=None, cache_s=0) -> dict:
    query = dict(query or {})

    def val(cle, defaut=""):
        v = query.get(cle, defaut)
        return defaut if v is None else v

    mots = termes(val("q"))
    source = str(val("source") or "")
    if source and source not in (*SOURCES, "pepites"):
        raise ErreurRecherche("Catégorie de recherche inconnue.")
    tri = str(val("tri") or "recent")
    if tri not in TRIS:
        raise ErreurRecherche("Tri inconnu.")
    sur = str(val("sur") or "achat")
    if sur not in CHAMPS_PRIX:
        raise ErreurRecherche("Type de prix inconnu.")
    minimum = _filtre_prix(val("min"), "minimum", sur == "marge")
    maximum = _filtre_prix(val("max"), "maximum", sur == "marge")
    if minimum is not None and maximum is not None and minimum > maximum:
        raise ErreurRecherche("Le prix minimum dépasse le prix maximum.")
    voulues = _etiquettes_voulues(val("etiquettes"))
    limite = _entier(query.get("par_page"), 50, "par_page", 200)
    page = _entier(val("page"), 1, "page")

    tous, avertissements = _charger_cache(root, cache_s)
    resultats = []
    for f in tous:
        if source == "stock":
            if not f.get("_inventaire"):
                continue
        elif source == "atelier":
            if f["source"] != "atelier" and not f.get("_atelier"):
                continue
        elif source == "pepites":
            if not f.get("pepite"):
                continue
        elif source and f["source"] != source:
            continue
        if not all(_correspond(m, f["_texte"]) for m in mots):
            continue
        if voulues:
            siennes = {(e["etiquette"], e["valeur"]) for e in f["_etiquettes"]}
            if not all(any((nom, v) in siennes for v in valeurs) for nom, valeurs in voulues.items()):
                continue
        p = f[CHAMPS_PRIX[sur]]
        if minimum is not None or maximum is not None:
            if p is None:
                continue
            if minimum is not None and p < minimum:
                continue
            if maximum is not None and p > maximum:
                continue
        resultats.append(f)

    resultats.sort(key=lambda f: -f["ts"])
    if tri != "recent":
        champ, sens = tri.rsplit("_", 1)
        cle = CHAMPS_PRIX[champ]
        presents = [f for f in resultats if f[cle] is not None]
        absents = [f for f in resultats if f[cle] is None]
        presents.sort(key=lambda f: f[cle], reverse=sens == "desc")
        resultats = presents + absents

    total = len(resultats)
    pages = max(1, math.ceil(total / limite))
    page = min(page, pages)
    lignes = [
        dict({k: v for k, v in f.items() if not k.startswith("_")}, etiquettes=[
            dict(etiquette=e["etiquette"], valeur=e["valeur"], libelle=etiquettes_annonce.libelle(e),
                 extrait=e.get("extrait") or "", confiance=e.get("confiance"))
            for e in sorted(f["_etiquettes"], key=lambda e: etiquettes_annonce.ORDRE.index(e["etiquette"]))])
        for f in resultats[(page - 1) * limite:page * limite]
    ]
    return dict(ok=True, resultats=lignes, total=total, page=page, pages=pages,
                par_page=limite, termes=mots, choix_etiquettes=_choix_etiquettes(tous), avertissements=list(dict.fromkeys(avertissements)))
