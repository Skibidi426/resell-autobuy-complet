"""Flux live optimisé (delta SQLite), AUTOBUY CRM et réglages parité Discord."""
from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import pilote
import reglages
from alerte_fonctionne import REGLAGE_ETAT, a_signaler, est_etat_a_demander, libelle as libelle_alerte
from fichiers import ecrire_json, lire_json
from hors_cible import est_accessoire, est_hors_cible
from plateformes import (
    LEBONCOIN,
    VINTED,
    canonical_leboncoin,
    est_url_leboncoin,
    photo_leboncoin,
    plateforme_url,
    texte_localisation,
)
from reglages_extra import CLES as CLES_EXTRA, ecrire_toml, lire_extra, valider as valider_extra
from searcher import cents, database, fresh, plafond_livre_centimes
from securite_vinted import FUSEAU

PARIS = FUSEAU  # repli CET/CEST si tzdata manque (Windows)
LOG = logging.getLogger("flux_crm")

LECTURE_PAGE = 200
LECTURE_MAX = 2000  # annonces relues au plus pour remplir une vue filtrée
_NICHES_VALIDES = ("iphone", "ddr5", "ddr4")
_SOURCES_VALIDES = ("vinted", "dossier")
_FORMATS_VALIDES = {"dimm": "dimm", "sodimm": "sodimm", "tous": "any", "any": "any"}


def valider_url_photo(url) -> str:
    """Valide strictement une URL photo HTTPS (rejette http://, javascript:, data:, etc.)."""
    texte = str(url or "").strip()
    if not texte or len(texte) > 1000:
        return ""
    if texte.startswith("//"):
        texte = "https:" + texte
    try:
        p = urlsplit(texte)
    except ValueError:
        return ""
    if p.scheme.lower() != "https" or not p.netloc:
        return ""
    if any(c in texte for c in ("\n", "\r", "\t", " ", '"', "'", "<", ">")):
        return ""
    return texte


def valider_url_vinted(url) -> str:
    """Valide strictement une URL d'annonce Vinted (https://www.vinted.fr/... ou https://vinted.fr/...)."""
    texte = str(url or "").strip()
    if not texte or len(texte) > 1000:
        return ""
    try:
        p = urlsplit(texte)
    except ValueError:
        return ""
    if p.scheme.lower() != "https":
        return ""
    host = (p.hostname or "").lower()
    if host not in ("www.vinted.fr", "vinted.fr"):
        return ""
    if not p.path or p.path == "/":
        return ""
    if any(c in texte for c in ("\n", "\r", "\t", " ", '"', "'", "<", ">")):
        return ""
    return texte


def valider_url_annonce(url) -> str:
    """Lien affichable d'une annonce Vinted ou Leboncoin.

    Affichage seulement : l'AUTOBUY garde `valider_url_vinted`."""
    if est_url_leboncoin(url):
        try:
            return canonical_leboncoin(url)
        except ValueError:
            return ""
    return valider_url_vinted(url)


def _extraire_photo_valide(item: dict) -> str:
    candidats = []
    for cle in ("photo", "photos", "photo_urls", "images", "image"):
        val = item.get(cle)
        if not val:
            continue
        if isinstance(val, str):
            candidats.append(val)
        elif isinstance(val, (list, tuple)):
            for x in val:
                if isinstance(x, str):
                    candidats.append(x)
                elif isinstance(x, dict):
                    candidats.append(x.get("url") or x.get("src") or "")
    valider = photo_leboncoin if est_url_leboncoin(item.get("url")) else valider_url_photo
    for c in candidats:
        ok = valider(c)
        if ok:
            return ok
    return ""


def _prix_euros(item: dict) -> float:
    brut = item.get("prix")
    if isinstance(brut, bool) or brut is None:
        return 0.0
    if isinstance(brut, int):
        # Dans events.data, prix est en centimes (int).
        return round(brut / 100.0, 2)
    try:
        v = float(str(brut).replace(",", ".").strip())
        if not math.isfinite(v) or v < 0:
            return 0.0
        return round(v, 2)
    except (ValueError, TypeError):
        return 0.0


def _inferer_niche(item: dict) -> str:
    niche = str(item.get("niche") or "").strip().lower()
    if niche in _NICHES_VALIDES:
        return niche
    texte = f"{item.get('titre') or ''} {item.get('modele') or ''}".lower()
    if "iphone" in texte:
        return "iphone"
    return "ddr5"


def _formater_ts(ts) -> str:
    try:
        t = float(ts)
        if not math.isfinite(t) or t <= 0:
            return ""
        return datetime.fromtimestamp(t, tz=PARIS).strftime("%H:%M:%S")
    except (ValueError, TypeError, OSError):
        return ""


def _enrichir_telephone(item: dict, prix_eur: float) -> tuple[float | None, float | None, bool, list[str]]:
    defauts = item.get("defauts") or item.get("defauts_detectes") or []
    if isinstance(defauts, str):
        defauts = [d.strip() for d in defauts.split(",") if d.strip()]
    elif isinstance(defauts, (list, tuple)):
        defauts = [str(d).strip() for d in defauts if str(d).strip()]
    else:
        defauts = []

    prix_max = item.get("prix_max_a_payer_eur")
    marge = item.get("marge_estimee_eur")
    if marge is None:
        marge = item.get("benefice_net_eur")
    if marge is None:
        marge = item.get("marge_nette")
    donneur = bool(item.get("donneur_pieces") or item.get("est_donneur"))

    modele = str(item.get("modele") or "").strip()
    if prix_max is None and modele:
        try:
            from couts_reparation import cout_pieces
            from filtre_iphone import REVENTE

            spec = REVENTE.get(modele)
            if isinstance(spec, dict) and spec.get("base"):
                revente = float(spec["base"])
                cout_rep = float(cout_pieces(modele, defauts) or 0.0)
                prix_max = max(0.0, round(revente - cout_rep - 35.0, 2))
                if marge is None:
                    marge = round(revente - prix_eur - cout_rep, 2)
        except Exception:
            pass

    if prix_max is not None:
        try:
            v = float(prix_max)
            prix_max = round(v, 2) if math.isfinite(v) else None
        except (ValueError, TypeError):
            prix_max = None
    if marge is not None:
        try:
            v = float(marge)
            marge = round(v, 2) if math.isfinite(v) else None
        except (ValueError, TypeError):
            marge = None
    return prix_max, marge, donneur, defauts


def _prix_centimes_annonce(item: dict) -> int:
    """Prix d'annonce en centimes entiers (events.data : prix entier = centimes)."""
    brut = item.get("prix_annonce_cts")
    if brut in (None, ""):
        brut = item.get("prix")
    if isinstance(brut, bool) or brut is None:
        return 0
    if isinstance(brut, int):
        return max(0, brut)
    texte = str(brut).replace(",", ".").replace("€", "").strip()
    try:
        v = float(texte)
    except (TypeError, ValueError):
        return 0
    if not math.isfinite(v) or v < 0:
        return 0
    return int(round(v * 100)) if "." in texte else int(round(v))


def _diagnostic_flux(item: dict) -> dict | None:
    """Diagnostic pannes / Pépite réparation d'une annonce iPhone du flux live."""
    try:
        from diagnostic_reparation import diagnostiquer_annonce_iphone

        diag = item.get("diagnostic_reparation")
        if not isinstance(diag, dict) or "est_pepite_reparation" not in diag:
            plateforme = "leboncoin" if "leboncoin" in str(item.get("url") or "").lower() else "vinted"
            diag = diagnostiquer_annonce_iphone(
                str(item.get("titre") or ""),
                str(item.get("description") or ""),
                _prix_centimes_annonce(item),
                plateforme=plateforme,
            )
    except Exception:
        return None
    exclu = bool(diag.get("exclu"))
    return {
        "est_pepite_reparation": bool(diag.get("est_pepite_reparation")) and not exclu,
        "exclu_reparation": exclu,
        "raisons_exclusion_libelles": [str(x)[:80] for x in (diag.get("raisons_exclusion_libelles") or [])][:4],
        "pannes_libelles": [str(x)[:60] for x in (diag.get("pannes_libelles") or [])][:6],
        "cout_pieces_estime_cts": int(diag.get("cout_pieces_estime_cts") or 0),
        "cout_total_estime_cts": int(diag.get("cout_total_estime_cts") or 0),
        "marge_nette_estimee_cts": int(diag.get("marge_nette_estimee_cts") or 0),
        "score_confiance": int(diag.get("score_confiance") or 0),
    }


def normaliser_annonce(event_id: int, item: dict, ts=None) -> dict:
    niche = _inferer_niche(item)
    prix = _prix_euros(item)
    frais = item.get("frais_port_eur")
    if frais is None and item.get("frais_port") is not None:
        try:
            fp = float(item.get("frais_port"))
            frais = round(fp / 100.0, 2) if isinstance(item.get("frais_port"), int) and fp > 50 else round(fp, 2)
        except (ValueError, TypeError):
            frais = 0.0
    try:
        frais_port = round(float(frais or 0.0), 2)
        if not math.isfinite(frais_port) or frais_port < 0:
            frais_port = 0.0
    except (ValueError, TypeError):
        frais_port = 0.0

    prix_total = round(prix + frais_port, 2)
    motif = str(item.get("motif") or "").strip()
    admissible = not bool(motif)

    modele = str(item.get("modele") or "").strip()
    if not modele and niche in ("ddr4", "ddr5"):
        go = item.get("go")
        fmt = item.get("format") or ""
        modele = f"{niche.upper()} {go} Go {fmt}".strip() if go else niche.upper()

    prix_max, marge, donneur, defauts = (
        _enrichir_telephone(item, prix) if niche == "iphone" else (None, item.get("marge_nette"), False, [])
    )
    if marge is not None:
        try:
            marge = round(float(marge), 2) if math.isfinite(float(marge)) else None
        except (ValueError, TypeError):
            marge = None

    note = item.get("note_vendeur")
    try:
        vendeur_note = round(float(note), 2) if note not in (None, "") and math.isfinite(float(note)) else None
    except (ValueError, TypeError):
        vendeur_note = None

    avis = item.get("avis_vendeur")
    try:
        vendeur_avis = int(avis) if avis not in (None, "") else None
    except (ValueError, TypeError):
        vendeur_avis = None
    if vendeur_avis == 0 and not vendeur_note:
        vendeur_note = None  # aucun avis : Vinted écrit 0, ce n'est pas une mauvaise note

    fiche = {
        "id": int(event_id),
        "niche": niche,
        "titre": str(item.get("titre") or "Annonce sans titre")[:240],
        "modele": modele[:120],
        "prix": prix,
        "frais_port": frais_port,
        "prix_total": prix_total,
        "photo": _extraire_photo_valide(item),
        "url": valider_url_annonce(item.get("url")),
        "plateforme": plateforme_url(item.get("url")),
        "source_collecte": "chatgpt_lbc" if item.get("source_collecte") == "chatgpt_lbc" else "",
        "localisation": texte_localisation(item.get("localisation")),
        "score_affaire": str(item.get("score_affaire") or ""),
        "admissible": admissible,
        "defauts": defauts,
        "prix_max_a_payer_eur": prix_max,
        "marge_estimee_eur": marge,
        "donneur_pieces": donneur,
        "vendeur_note": vendeur_note,
        "vendeur_avis": vendeur_avis,
        "detecte_a": _formater_ts(ts or item.get("ts")),
        "raison_rejet": motif[:200],
        "description": str(item.get("description") or "").strip()[:5000],
    }
    if niche == "iphone":
        diag = _diagnostic_flux(item)
        if diag is not None:
            fiche.update(diag)
            fiche["diagnostic_reparation"] = diag
    return fiche


def _tresorerie_flux(root, annonces):
    """Badge « Finançable cash libre » par annonce du flux live. Lecture seule, tolérant."""
    try:
        from tresorerie_resell import resume_tresorerie

        budget = int(resume_tresorerie(root)["budget_prochain_achat_cts"])
    except Exception:
        return None
    for fiche in annonces:
        try:
            prix = fiche.get("prix_total") or fiche.get("prix") or 0
            cts = int(round(float(prix) * 100))
        except (TypeError, ValueError):
            continue
        if cts <= 0:
            continue
        fiche["tresorerie"] = dict(
            budget_prochain_achat_cts=budget,
            prix_cts=cts,
            financable=cts <= budget,
            manque_cts=max(0, cts - budget),
        )
    return dict(budget_prochain_achat_cts=budget)



def _retirer_chiffres_telephone(fiche):
    """Une coque n'a ni panne, ni marge de téléphone : la carte n'affiche que le rejet."""
    raison = "accessoire" if est_accessoire(fiche) else "prix trop bas pour un téléphone"
    diag = dict(
        est_pepite_reparation=False, exclu_reparation=True, raisons_exclusion_libelles=[raison], pannes_libelles=[],
        cout_pieces_estime_cts=0, cout_total_estime_cts=0, marge_nette_estimee_cts=0, score_confiance=0,
    )
    fiche.update(diag, diagnostic_reparation=diag, marge_estimee_eur=None, prix_max_a_payer_eur=None,
                 reparation_estimee_eur=None, defauts=[])


def _verdict_flux(fiche, rent):
    """Libellé visible : pépite, suspect, bonne affaire, revue ou rejeté, avec la raison."""
    statut = str((rent or {}).get("statut") or fiche.get("statut_rentabilite") or "")
    raison = str(fiche.get("motif") or fiche.get("raison_rejet") or "").strip()
    if libelle_alerte(rent):
        libelle, code = libelle_alerte(rent), rent["alerte"]
        raison = "Achat manuel uniquement" + (" · demande si tout fonctionne" if est_etat_a_demander(rent) else "") + (" · prix suspect, demande une preuve" if rent.get("suspect") else "")
    elif (rent or {}).get("pepite"):
        libelle, code = "Pépite", "pepite"
    elif (rent or {}).get("suspect"):
        libelle, code = "Suspect", "suspect"
    elif statut == "confirmee":
        libelle, code = "Bonne affaire", "bonne"
    elif statut == "revue":
        libelle, code = "Revue", "revue"
    elif statut == "rejet":
        libelle, code = "Rejeté", "rejet"
    else:
        libelle, code = (statut or "Revue"), "revue"
    return {"code": code, "libelle": libelle, "raison": raison[:240]}


def payload_flux_annonces(root: Path, cfg: dict, query: dict | None = None) -> dict:
    """Endpoint delta ultra-rapide directement sur SQLite events."""
    q = query or {}
    try:
        depuis_id = max(0, int(q.get("depuis_id", 0) or 0))
    except (ValueError, TypeError):
        raise ValueError("depuis_id doit être un entier positif.")
    try:
        limit = int(q.get("limit", 40) or 40)
    except (ValueError, TypeError):
        raise ValueError("limit doit être un entier.")
    limit = max(1, min(100, limit))

    niche_filtre = str(q.get("niche", "tous") or "tous").strip().lower()
    if niche_filtre not in ("tous", *_NICHES_VALIDES):
        raise ValueError("niche doit être tous, iphone, ddr4 ou ddr5.")
    plateforme = str(q.get("plateforme", "toutes") or "toutes").strip().lower()
    if plateforme not in ("toutes", VINTED, LEBONCOIN):
        raise ValueError("plateforme doit être toutes, vinted ou leboncoin.")
    admissibles_seuls = str(q.get("admissibles", "0") or "0").strip().lower() in ("1", "true", "oui")

    # Filtré en base : sinon les annonces Vinted, plus nombreuses, cachent celles de Leboncoin.
    # La base appelle est_url_leboncoin : même règle d'hôte que partout. LIKE évite d'analyser les autres URL.
    est_lbc = "(COALESCE(url, '') LIKE '%leboncoin.fr%' AND est_lbc(url))"
    sql_hote = {"toutes": "", LEBONCOIN: f" AND {est_lbc}", VINTED: f" AND NOT {est_lbc}"}[plateforme]
    annonces = []
    dernier_id = 0
    with database(root) as db:
        row_max = db.execute("SELECT MAX(id) FROM events").fetchone()
        dernier_id = int(row_max[0] or 0) if row_max else 0

    def lignes():
        """Par pages, jusqu'à remplir la vue : une limite fixe laisserait les annonces écartées cacher les bonnes."""
        avant = dernier_id + 1
        for _ in range(LECTURE_MAX // LECTURE_PAGE):
            with database(root) as db:  # fermée entre deux pages : le calcul ne bloque pas la veille
                db.create_function("est_lbc", 1, est_url_leboncoin, deterministic=True)
                page = db.execute(
                    f"SELECT id, data, ts FROM events WHERE id > ? AND id < ?{sql_hote} ORDER BY id DESC LIMIT ?",
                    (depuis_id, avant, LECTURE_PAGE),
                ).fetchall()
            yield from page
            if len(page) < LECTURE_PAGE:
                return
            avant = page[-1][0]

    calculs_restants = min(limit * 5, 500)  # classer une annonce coûte cher, la lire presque rien
    for ev_id, raw, ts in lignes():
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                continue
        except (ValueError, TypeError):
            continue
        # Écartées avant tout calcul : lire loin en arrière reste rapide.
        if niche_filtre != "tous" and _inferer_niche(data) != niche_filtre:
            continue
        if admissibles_seuls and str(data.get("motif") or "").strip():
            continue
        if not calculs_restants:
            break
        calculs_restants -= 1
        fiche = normaliser_annonce(ev_id, data, ts=ts)
        if plateforme != "toutes" and (fiche["plateforme"] == LEBONCOIN) != (plateforme == LEBONCOIN):
            continue
        from moteur_rentabilite import est_iphone, statut_annonce
        if est_iphone(data):
            rent = statut_annonce(data, root)
            fiche["statut_rentabilite"] = rent.get("statut")
            fiche["pepite"] = bool(rent.get("pepite"))
            fiche["suspect"] = bool(rent.get("suspect"))
            fiche["verdict"] = _verdict_flux(fiche, rent)
            if rent.get("profit") is not None:
                # Un seul calcul par carte : celui qui décide du verdict.
                fiche.update(marge_estimee_eur=rent["profit"], prix_max_a_payer_eur=rent["prix_max"],
                             reparation_estimee_eur=rent["reparations"])
            fiche["achat_manuel"] = bool(libelle_alerte(rent))
            if not a_signaler(rent):
                fiche["admissible"] = False
                if not fiche.get("motif"):
                    fiche["motif"] = ("Revue manuelle : " if rent.get("statut") == "revue" else "Rejet rentabilite : ") + "; ".join(rent.get("motifs") or [])
                if est_hors_cible(data) or est_accessoire(fiche):
                    _retirer_chiffres_telephone(fiche)
        if admissibles_seuls and not fiche["admissible"]:
            continue
        annonces.append(fiche)
        if len(annonces) >= limit:
            break

    tresorerie = _tresorerie_flux(root, annonces)
    try:  # à part des fiches : l'avis arrive après l'annonce, la carte est déjà affichée
        import avis_claude

        avis = avis_claude.recents(root)
    except Exception:
        avis = {}
    return {
        "ok": True,
        "dernier_id": dernier_id,
        "mode_pause": (Path(root) / "PAUSE").exists(),
        "dry_run": bool(cfg.get("dry_run", True)),
        "source_annonces": str(cfg.get("source_annonces") or "dossier"),
        "annonces": annonces,
        "tresorerie": tresorerie,
        "avis_claude": avis,
    }


def _chemin_reglages_crm(root: Path) -> Path:
    return Path(root) / "reglages_crm.json"


def _lire_autocop_crm(root: Path, cfg: dict) -> bool:
    base = bool(cfg.get("autocop", False))
    try:
        data = lire_json(_chemin_reglages_crm(root))
        if isinstance(data, dict) and isinstance(data.get("autocop"), bool):
            return data["autocop"]
    except (FileNotFoundError, ValueError, OSError):
        pass
    try:
        import regles_autocop as R

        etat = R.charger(root)
        if etat.get("pause_urgence"):
            return False
    except Exception:
        pass
    return base


def payload_reglages(root: Path, cfg: dict) -> dict:
    """Lit les réglages live (parité Discord) sans exposer aucun secret."""
    simulation = bool(cfg.get("dry_run", True))
    cfg = dict(cfg)
    try:
        reglages.relire(cfg)
    except Exception:
        pass
    plafond_art = round(cents(cfg.get("plafond_euros", "50.00")) / 100.0, 2)
    plafond_liv = round(plafond_livre_centimes(cfg) / 100.0, 2)
    fmt = str(cfg.get("format_ram") or "any").strip().lower()
    extra = lire_extra(cfg)
    extra["pilote_arme"] = bool(pilote.charger(root).get("arme"))
    return {
        **extra,
        "ok": True,
        "dry_run": simulation,
        "autocop": _lire_autocop_crm(root, cfg),
        "plafond_euros": plafond_art,
        "plafond_livre_euros": plafond_liv,
        "budget_jour": reglages.budget_jour_centimes(root, cfg) / 100,
        "max_autocops_par_jour": int(cfg.get("max_autocops_par_jour", 2)),
        "source_annonces": str(cfg.get("source_annonces") or "dossier"),
        "format_ram": "tous" if fmt == "any" else fmt,
        "niches_actives": list(cfg.get("niches_actives") or ["ddr5"]),
        REGLAGE_ETAT: cfg.get(REGLAGE_ETAT, True) is True,
        "pause": reglages.pause_active(root),
    }


def enregistrer_reglages_crm(root: Path, cfg: dict, data: dict) -> dict:
    """Valide et persiste les réglages CRM (atomique via reglages.py + PAUSE)."""
    if not isinstance(data, dict):
        raise ValueError("Corps JSON attendu.")

    maj_reglages = {}
    if "dry_run" in data:
        if not isinstance(data["dry_run"], bool):
            raise ValueError("dry_run doit être un booléen.")
        if data["dry_run"] is False and cfg.get("autorisation_plateforme") is not True:
            raise ValueError("Mode réel bloqué sans autorisation_plateforme.")
        maj_reglages["dry_run"] = data["dry_run"]

    if "plafond_euros" in data:
        raw_p = data["plafond_euros"]
        if isinstance(raw_p, bool):
            raise ValueError("plafond_euros invalide.")
        try:
            pv = float(str(raw_p).replace(",", ".").strip())
        except (ValueError, TypeError):
            raise ValueError("plafond_euros invalide.")
        if not math.isfinite(pv) or not (1 <= pv <= 50) or round(pv, 2) != pv:
            raise ValueError("Plafond livré : entre 1 et 50 €, au centime près.")
        maj_reglages["plafond_livre_euros"] = f"{pv:.2f}"
        maj_reglages["plafond_euros"] = f"{pv:.2f}"

    if "max_autocops_par_jour" in data:
        raw_m = data["max_autocops_par_jour"]
        if isinstance(raw_m, bool):
            raise ValueError("max_autocops_par_jour doit être un entier entre 0 et 10.")
        try:
            mv = int(raw_m)
        except (ValueError, TypeError):
            raise ValueError("max_autocops_par_jour doit être un entier entre 0 et 10.")
        if not (0 <= mv <= 10):
            raise ValueError("max_autocops_par_jour doit être compris entre 0 et 10.")
        maj_reglages["max_autocops_par_jour"] = mv

    if "source_annonces" in data:
        src = str(data["source_annonces"]).strip().lower()
        if src not in _SOURCES_VALIDES:
            raise ValueError("source_annonces doit être vinted ou dossier.")
        maj_reglages["source_annonces"] = src

    if "format_ram" in data:
        fmt_brut = str(data["format_ram"]).strip().lower().replace("-", "")
        if fmt_brut not in _FORMATS_VALIDES:
            raise ValueError("format_ram doit être dimm, sodimm ou tous.")
        maj_reglages["format_ram"] = _FORMATS_VALIDES[fmt_brut]

    if "niches_actives" in data:
        raw_n = data["niches_actives"]
        if not isinstance(raw_n, list) or not raw_n:
            raise ValueError("Sélectionne au moins une niche active (iphone, ddr4 ou ddr5).")
        propres = []
        for n in raw_n:
            nom = str(n).strip().lower()
            if nom not in _NICHES_VALIDES:
                raise ValueError(f"Niche inconnue : {nom}")
            if nom not in propres:
                propres.append(nom)
        maj_reglages["niches_actives"] = propres

    if REGLAGE_ETAT in data:
        if not isinstance(data[REGLAGE_ETAT], bool):
            raise ValueError("alerte_etat_a_demander doit être un booléen.")
        maj_reglages[REGLAGE_ETAT] = data[REGLAGE_ETAT]

    if "autocop" in data and not isinstance(data["autocop"], bool):
        raise ValueError("autocop doit être un booléen.")
    if "pause" in data and not isinstance(data["pause"], bool):
        raise ValueError("pause doit être un booléen.")

    # Tout vérifier avant la première écriture : pas d'enregistrement à moitié fait.
    extra = {k: data[k] for k in data if k in CLES_EXTRA}
    pilote_arme = extra.pop("pilote_arme", None)
    if pilote_arme is not None and not isinstance(pilote_arme, bool):
        raise ValueError("pilote_arme doit être un booléen.")
    valider_extra(extra, cfg)
    budget = extra.pop("budget_jour", None)
    if budget is not None:
        maj_reglages["budget_jour"] = f"{float(str(budget).replace(',', '.')):.2f}"

    if maj_reglages:
        reglages.enregistrer(maj_reglages, cfg=cfg)
        cfg.update(maj_reglages)

    if "autocop" in data:
        actif = data["autocop"]
        cfg["autocop"] = actif
        ecrire_json(_chemin_reglages_crm(root), {"autocop": actif, "maj_ts": time.time()})
        try:
            import regles_autocop as R

            R.pause_urgence(root, not actif)
        except Exception:
            pass

    if "pause" in data:
        if data["pause"]:
            reglages.pauser(root)
        else:
            reglages.reprendre(root)

    if extra:
        ecrire_toml(extra)
    if budget is not None or pilote_arme is not None:
        etat = pilote.charger(root)
        if budget is not None:
            # Le moteur lit cette limite dans le pilote. Jamais armé avec un budget
            # que personne n'a confirmé : même règle que sur Discord.
            etat.update(budget_euros=float(maj_reglages["budget_jour"]), arme=False, confirme=False)
        if pilote_arme is not None:
            etat["arme"] = pilote_arme
            if pilote_arme:
                etat["confirme"] = True
        pilote.sauvegarder(root, etat)

    return payload_reglages(root, cfg)


def _refus_budget_pilote(root: Path, cfg: dict, prix_c: int) -> str:
    """Motif de refus d'un achat réel, sinon ''. Un état illisible refuse."""
    etat = pilote.charger(root)
    if not (etat.get("arme") is True and etat.get("confirme") is True):
        return "Pilote désarmé : aucun achat lancé. Arme-le dans les réglages avancés."
    if pilote.plafond_illisible(etat):
        LOG.warning(pilote.MOTIF_PLAFOND_ILLISIBLE)
        return pilote.MOTIF_PLAFOND_ILLISIBLE
    try:
        from achat import Achat

        reste = Achat(root, cfg, None).budget_autocop_disponible()
    except Exception as exc:
        LOG.warning("Budget du jour illisible (%s)", type(exc).__name__)
        reste = None
    if reste is None:
        return "Dépense du jour incertaine : aucun achat lancé."
    if prix_c > reste:
        montant = f"{reste / 100:.2f}".replace(".", ",")
        return f"Budget du jour dépassé : il reste {montant} €. Aucun achat lancé."
    return ""


def _relire_annonce(root: Path, ident: int, url: str, niche: str, prix_c: int) -> tuple[dict, str]:
    """(fiche en base, '') ou ({}, motif). Le moteur reçoit la fiche enregistrée, jamais celle de la page."""
    fiche = next((x for x in fresh(root, 0) if x["id"] == ident), None)
    if fiche is None:
        return {}, "Annonce trop ancienne (plus de 90 s), modifiée ou inconnue : vérifie-la sur Vinted."
    prix = fiche.get("prix")
    if valider_url_vinted(fiche.get("url")) != url or _inferer_niche(fiche) != niche:
        return {}, "Cette annonce ne correspond pas à celle confirmée."
    if fiche.get("motif") != "" or fiche.get("disponible") is not True:
        return {}, "Annonce écartée ou plus disponible."
    if libelle_alerte(fiche.get("rentabilite")):
        return {}, f"« {libelle_alerte(fiche['rentabilite'])} » : achat manuel uniquement."
    if isinstance(prix, bool) or not isinstance(prix, int) or prix <= 0:
        return {}, "Prix enregistré illisible."
    if prix > prix_c:
        return {}, "Le prix a augmenté depuis ta confirmation."
    return dict(fiche, source="crm_autobuy"), ""


def traiter_autobuy(root: Path, cfg: dict, data: dict, engine=None, autobuy_queue=None) -> tuple[dict, int]:
    """Traite une demande POST /api/crm/autobuy avec tous les garde-fous."""
    if not isinstance(data, dict):
        return {"ok": False, "error": "Requête JSON invalide."}, 400
    if data.get("confirme") is not True:
        return {"ok": False, "error": "Confirmation explicite requise (confirme: true)."}, 400

    url = valider_url_vinted(data.get("url"))
    if not url:
        return {"ok": False, "error": "URL Vinted invalide (https://www.vinted.fr/... requis)."}, 400

    raw_prix = data.get("prix")
    if isinstance(raw_prix, bool) or raw_prix is None:
        return {"ok": False, "error": "Prix manquant ou invalide."}, 400
    try:
        prix_eur = float(str(raw_prix).replace(",", ".").strip())
    except (ValueError, TypeError):
        return {"ok": False, "error": "Prix invalide."}, 400
    if not math.isfinite(prix_eur) or prix_eur <= 0:
        return {"ok": False, "error": "Le prix doit être strictement positif."}, 400

    if reglages.pause_active(root):
        return {
            "ok": False,
            "error": "Bot en pause : reprends la surveillance avant de déclencher un AUTOBUY.",
        }, 409

    try:
        plafond_c = plafond_livre_centimes(cfg)
    except (KeyError, TypeError, ValueError, OverflowError):
        motif = "Plafond livré illisible. Blocage prudent. Aucun achat lancé."
        LOG.warning(motif)
        return {"ok": False, "error": motif}, 409
    prix_c = int(round(prix_eur * 100))
    if prix_c > plafond_c:
        return {
            "ok": False,
            "error": f"Prix ({prix_eur:.2f} €) supérieur au plafond livré autorisé ({plafond_c / 100:.2f} €).",
        }, 409

    ident = data.get("id") or 0
    if isinstance(ident, bool) or not re.fullmatch(r"[0-9]{1,18}", str(ident)):
        return {"ok": False, "error": "Identifiant d'annonce invalide."}, 400

    niche = str(data.get("niche") or "ddr5").strip().lower()
    if niche not in _NICHES_VALIDES:
        return {"ok": False, "error": "Niche inconnue : achat à faire à la main."}, 400

    if cfg.get("dry_run", True):
        return {
            "ok": True,
            "mode": "simulation",
            "message": "Simulation AUTOBUY validée (aucun achat réel).",
            "url": url,
            "prix": round(prix_eur, 2),
            "niche": niche,
        }, 200

    if cfg.get("autorisation_plateforme") is not True:
        return {"ok": False, "error": "Mode réel bloqué sans autorisation_plateforme."}, 403

    # La confirmation vaut pour le mode affiché : un clic donné pour une simulation
    # n'achète jamais, même si le mode réel a été activé entre-temps.
    if data.get("mode_confirme") != "reel":
        return {
            "ok": False,
            "mode": "reel",
            "error": "Le mode réel est actif : aucun achat lancé. Recommence et confirme l'achat réel.",
        }, 409
    refus = _refus_budget_pilote(root, cfg, prix_c)
    if refus:
        return {"ok": False, "mode": "reel", "error": refus}, 409

    fiche, refus = _relire_annonce(root, int(ident), url, niche, prix_c)
    if refus:
        return {"ok": False, "mode": "reel", "error": refus + " Aucun achat lancé."}, 409

    # Conserver le plafond livré en vigueur lorsque l'utilisateur confirme.
    fiche["plafond_livre_crm"] = plafond_c

    if engine is not None:
        def _lancer():
            try:
                exec_fn = getattr(engine, "execute", None)
                if callable(exec_fn):
                    res = exec_fn(fiche)
                    if asyncio.iscoroutine(res):
                        loop = getattr(engine, "loop", None)
                        if loop is not None and loop.is_running():
                            asyncio.run_coroutine_threadsafe(res, loop)
                        else:
                            asyncio.run(res)
            except Exception as exc:
                LOG.warning("AUTOBUY CRM interrompu (%s)", type(exc).__name__)

        threading.Thread(target=_lancer, daemon=True, name="crm-autobuy").start()
        return {
            "ok": True,
            "mode": "reel",
            "statut": "en_cours",
            "message": "AUTOBUY lancé sur le moteur Edge (garde-fous CAPTCHA/3DS/plafond actifs).",
            "url": url,
        }, 202

    if autobuy_queue is not None:
        try:
            autobuy_queue.put_nowait(fiche)
            return {
                "ok": True,
                "mode": "reel",
                "statut": "en_file",
                "message": "Demande AUTOBUY transmise au moteur Edge (garde-fous CAPTCHA/3DS/plafond actifs).",
                "url": url,
            }, 202
        except Exception:
            return {"ok": False, "error": "File AUTOBUY indisponible."}, 503

    return {
        "ok": False,
        "error": "Aucun moteur d'achat connecté (lancez le bot complet via connecter.py).",
    }, 409
