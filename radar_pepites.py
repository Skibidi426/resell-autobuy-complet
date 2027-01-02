"""Radar unifié « Pépites du jour » : iPhone à réparer + kits RAM DDR4/DDR5.

Lecture seule, centimes entiers, bibliothèque standard uniquement.
Agrège les annonces locales (ram.sqlite / events) et le flux CRM
(crm.sqlite / flux_annonces), toutes plateformes (Vinted, Leboncoin).
Aucun achat, aucun message : le radar ne fait que lire et calculer.
"""
from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from contextlib import closing
from functools import lru_cache
from pathlib import Path

FILTRES = ("tout", "reparation", "ram")
LIMITE_DEFAUT = 10
LIMITE_MAX = 25
LECTURE_MAX = 600
# Le Cockpit relit le radar toutes les 30 s, presque toujours sur les mêmes annonces. Celles
# déjà jugées sans intérêt ne sont pas rejugées tant que l'annonce, le taux et les tarifs
# fournisseurs n'ont pas bougé. Une pépite, elle, est toujours recalculée.
_SANS_INTERET: set = set()
_SANS_INTERET_MAX = 3000

LIBELLES_CATEGORIE = {
    "reparation": "Réparation iPhone",
    "ddr4": "RAM DDR4",
    "ddr5": "RAM DDR5",
}
LIBELLES_PLATEFORME = {"vinted": "Vinted", "leboncoin": "Leboncoin"}


class ErreurRadar(ValueError):
    """Paramètre de requête invalide (répondu en 400)."""

    code_http = 400


def _sans_accents(texte) -> str:
    brut = unicodedata.normalize("NFKD", str(texte or ""))
    return "".join(c for c in brut if not unicodedata.combining(c)).lower()


def _euros(cts) -> str:
    if cts is None:
        return "—"
    cts = int(cts)
    signe = "-" if cts < 0 else ""
    cts = abs(cts)
    return f"{signe}{cts // 100},{cts % 100:02d} €"


def url_sure(url) -> str:
    """URL http(s) uniquement, sans espace ni caractère de contrôle ; '' sinon."""
    u = str(url or "").strip()
    if not re.match(r"^https?://[^\s<>\"'\\]+$", u, re.I):
        return ""
    return u[:500]


def plateforme_de(url, item=None) -> str:
    u = str(url or "").lower()
    if "leboncoin." in u:
        return "leboncoin"
    if "vinted." in u:
        return "vinted"
    p = str((item or {}).get("plateforme") or "").strip().lower()
    return p if p in LIBELLES_PLATEFORME else "vinted"


def _prix_cts(item) -> int:
    """Prix d'annonce en centimes (events.data : entier = centimes)."""
    from flux_crm import _prix_centimes_annonce

    try:
        return max(0, int(_prix_centimes_annonce(item)))
    except Exception:
        return 0


def _ouvrir_ro(chemin: Path):
    if not chemin.is_file():
        return None
    return sqlite3.connect(chemin.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)


def _tables(db) -> set:
    return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


@lru_cache(maxsize=2 * LECTURE_MAX)
def _lire_json(brut):
    return json.loads(brut)


def _lire_events(root: Path) -> list[dict]:
    lignes = []
    try:
        db = _ouvrir_ro(root / "ram.sqlite")
        if db is None:
            return []
        with closing(db):
            if "events" not in _tables(db):
                return []
            rows = db.execute(
                "SELECT id, data, ts FROM events ORDER BY id DESC LIMIT ?", (LECTURE_MAX,)
            ).fetchall()
    except (sqlite3.Error, OSError):
        return []
    for ident, brut, ts in rows:
        try:
            item = _lire_json(brut)
        except (TypeError, ValueError):
            continue
        if isinstance(item, dict):
            item = dict(item)
            item["_brut_radar"] = brut
            item["_source_radar"] = "events"
            item["_id_radar"] = ident
            item["_ts_radar"] = ts
            lignes.append(item)
    return lignes


def _lire_flux(root: Path) -> list[dict]:
    try:
        db = _ouvrir_ro(root / "crm.sqlite")
        if db is None:
            return []
        with closing(db):
            db.row_factory = sqlite3.Row
            if "flux_annonces" not in _tables(db):
                return []
            rows = db.execute(
                "SELECT * FROM flux_annonces ORDER BY id DESC LIMIT ?", (LECTURE_MAX,)
            ).fetchall()
    except (sqlite3.Error, OSError):
        return []
    lignes = []
    for r in rows:
        d = dict(r)
        lignes.append(
            dict(
                url=d.get("url") or "",
                titre=d.get("titre") or "",
                description="",
                prix_annonce_cts=d.get("prix_cts"),
                niche=d.get("niche") or "",
                go=d.get("go"),
                decision=d.get("decision") or "",
                raison=d.get("raison") or "",
                _source_radar="flux",
                _id_radar=d.get("id"),
                _ts_radar=d.get("ts"),
            )
        )
    return lignes


def _cle_url(url) -> str:
    u = str(url or "").strip().split("#", 1)[0].split("?", 1)[0].rstrip("/").lower()
    return u


def charger_annonces(root) -> list[dict]:
    """Annonces locales dédupliquées par URL (events prioritaire : il a la description)."""
    root = Path(root)
    events = _lire_events(root)
    flux = _lire_flux(root)
    par_url = {}
    for it in events:
        cle = _cle_url(it.get("url"))
        if cle:
            par_url[cle] = it
    sortie = list(events)
    for it in flux:
        cle = _cle_url(it.get("url"))
        if cle and cle in par_url:
            # Complète le prix si l'event ne l'a pas.
            base = par_url[cle]
            if base.get("prix") in (None, "") and base.get("prix_annonce_cts") in (None, ""):
                base["prix_annonce_cts"] = it.get("prix_annonce_cts")
            continue
        if cle:
            par_url[cle] = it
        sortie.append(it)
    return sortie


def _indisponible(item) -> bool:
    v = item.get("disponible")
    if v is None:
        return False
    if isinstance(v, str):
        return v.strip().lower() in ("false", "0", "non", "vendu")
    return not bool(v)


def _budget(root) -> int:
    try:
        from tresorerie_resell import resume_tresorerie

        return max(0, int(resume_tresorerie(root)["budget_prochain_achat_cts"]))
    except Exception:
        return 0


def _taux_urssaf(root, cfg) -> float:
    try:
        from fiscalite_resell import resoudre_taux_urssaf

        return max(0.0, float(resoudre_taux_urssaf(root=root, cfg=cfg) or 0))
    except Exception:
        return 0.0


def _cotisation(revente: int, taux: float) -> int:
    if taux <= 0 or revente <= 0:
        return 0
    from decimal import ROUND_HALF_UP, Decimal

    return int((Decimal(revente) * Decimal(str(taux))).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _couts_fournisseurs(root) -> dict:
    try:
        from fournisseurs_pieces import couts_reels

        return couts_reels(root) or {}
    except Exception:
        return {}


def _offre_ouverture(titre, description, prix, plateforme, niche, root, cfg):
    try:
        from assistant_nego import calculer_plan_nego

        plan = calculer_plan_nego(
            str(titre or "")[:300],
            str(description or "")[:5000],
            prix_annonce_centimes=int(prix),
            plateforme=plateforme,
            niche=niche,
            root=root,
            cfg=cfg,
        )
    except Exception:
        return None, ""
    if not plan.get("faisable"):
        return None, str(plan.get("motif_refus") or "")[:160]
    offre = plan.get("offre_ouverture_centimes")
    return (int(offre) if offre is not None else None), str(plan.get("statut_prix") or "")


_RE_DDR4 = re.compile(r"\bddr\s*-?\s*4\b|\bpc4\b")
_RE_DDR5 = re.compile(r"\bddr\s*-?\s*5\b|\bpc5\b")
_RE_RAM_HORS_SUJET = re.compile(
    r"\b(?:cable|cables|strimer|cache|caches|dissipateur|heatsink|boite seule|boite vide|"
    r"solo scatola|scatola vuota|empty box|box only|onboard|soudee|ventirad|support ram)\b"
)


def _generation_ram(item) -> str:
    texte = _sans_accents(f"{item.get('titre') or ''} {item.get('description') or ''}")
    d4, d5 = bool(_RE_DDR4.search(texte)), bool(_RE_DDR5.search(texte))
    if d4 and not d5:
        return "ddr4"
    if d5 and not d4:
        return "ddr5"
    if d4 and d5:
        return ""
    niche = str(item.get("niche") or "").strip().lower()
    if niche == "ddr4":
        return "ddr4"
    return ""


def _est_iphone(item) -> bool:
    try:
        from reparation_crm import est_telephone

        return bool(est_telephone(item))
    except Exception:
        texte = _sans_accents(f"{item.get('titre') or ''}")
        return "iphone" in texte


def _pepite_iphone(item, couts, taux, root, cfg):
    from diagnostic_reparation import SOURCE_GRILLE, diagnostiquer_annonce_iphone

    titre = str(item.get("titre") or "")
    description = str(item.get("description") or "")
    prix = _prix_cts(item)
    if prix <= 0:
        return None
    url = url_sure(item.get("url"))
    plateforme = plateforme_de(item.get("url"), item)
    diag = diagnostiquer_annonce_iphone(
        titre, description, prix, plateforme=plateforme, couts_reels=couts
    )
    # Exclusions strictes : iCloud, IMEI / opérateur, carte mère HS, et les autres blocages.
    if diag.get("exclu") or not diag.get("modele"):
        return None
    pannes = list(diag.get("pannes") or [])
    if not pannes:
        return None  # téléphone sans panne : pas une opportunité de réparation
    pieces = int(diag.get("cout_pieces_estime_cts") or 0)
    frais = int(diag.get("frais_estimes_cts") or 0)
    cout_total = prix + frais + pieces
    revente = int(diag.get("prix_revente_estime_cts") or 0)
    cotis = _cotisation(revente, taux)
    marge = revente - cotis - cout_total
    if marge <= 0:
        return None
    roi = round(marge * 100.0 / cout_total, 2) if cout_total > 0 else 0.0
    source = str(diag.get("source_pieces") or "")
    libelle_source = str(diag.get("source_pieces_libelle") or "") or SOURCE_GRILLE
    if source == "fournisseur":
        source_courte = "Tarif fournisseur réel"
    elif source == "mixte":
        source_courte = "Tarif fournisseur réel + grille fixe"
    else:
        source_courte = SOURCE_GRILLE
    offre, statut = _offre_ouverture(titre, description, prix, plateforme, "iphone", root, cfg)
    pepite = dict(
        categorie="reparation",
        categorie_libelle=LIBELLES_CATEGORIE["reparation"],
        titre=titre[:240],
        modele=diag.get("modele") or "",
        url=url,
        plateforme=plateforme,
        plateforme_libelle=LIBELLES_PLATEFORME.get(plateforme, plateforme),
        prix_annonce_cts=prix,
        frais_cts=frais,
        cout_pieces_cts=pieces,
        cout_total_cts=cout_total,
        prix_revente_estime_cts=revente,
        cotisation_urssaf_cts=cotis,
        marge_nette_cts=marge,
        roi_pct=roi,
        pannes=pannes,
        pannes_libelles=list(diag.get("pannes_libelles") or []),
        score_confiance=int(diag.get("score_confiance") or 0),
        est_pepite_reparation=bool(diag.get("est_pepite_reparation")),
        source_cout_pieces=source_courte,
        source_cout_pieces_detail=libelle_source,
        offre_ouverture_cts=offre,
        statut_nego=statut,
        description=description[:5000],
        niche="iphone",
    )
    # Ajout : temps estimé, difficulté, rentabilité horaire (sur la marge nette après URSSAF) et guide.
    from guides_reparation import enrichir as _enrichir_guide

    return _enrichir_guide(pepite, pannes, marge)


def _pepite_ram(item, generation, taux, root, cfg):
    from diagnostic_reparation import estimer_frais_cts
    from niches import revente_ram_cts

    titre = str(item.get("titre") or "")
    description = str(item.get("description") or "")
    prix = _prix_cts(item)
    if prix <= 0:
        return None
    try:
        from assistant_nego import _analyse_ram

        analyse = _analyse_ram(titre, description, generation)
    except Exception:
        analyse = dict(go=0, exclusions=[])
    if analyse.get("exclusions"):
        return None
    # Génération écrite dans le titre (pas seulement en mot-clé de description),
    # et jamais un accessoire, une boîte seule ou de la RAM soudée.
    titre_n = _sans_accents(titre)
    if not (_RE_DDR4.search(titre_n) or _RE_DDR5.search(titre_n)):
        return None
    if _RE_RAM_HORS_SUJET.search(_sans_accents(f"{titre} {description}")):
        return None
    try:
        go = int(item.get("go") or 0)
    except (TypeError, ValueError):
        go = 0
    if not go:
        go = int(analyse.get("go") or 0)
    revente = int(revente_ram_cts(generation, go) or 0)
    if revente <= 0:
        return None
    url = url_sure(item.get("url"))
    plateforme = plateforme_de(item.get("url"), item)
    frais = int(estimer_frais_cts(prix, plateforme=plateforme))
    cout_total = prix + frais
    cotis = _cotisation(revente, taux)
    marge = revente - cotis - cout_total
    if marge <= 0:
        return None
    roi = round(marge * 100.0 / cout_total, 2) if cout_total > 0 else 0.0
    offre, statut = _offre_ouverture(titre, description, prix, plateforme, generation, root, cfg)
    return dict(
        categorie=generation,
        categorie_libelle=LIBELLES_CATEGORIE[generation],
        titre=titre[:240],
        modele=f"{generation.upper()} {go} Go",
        ram_go=go,
        url=url,
        plateforme=plateforme,
        plateforme_libelle=LIBELLES_PLATEFORME.get(plateforme, plateforme),
        prix_annonce_cts=prix,
        frais_cts=frais,
        cout_pieces_cts=0,
        cout_total_cts=cout_total,
        prix_revente_estime_cts=revente,
        cotisation_urssaf_cts=cotis,
        marge_nette_cts=marge,
        roi_pct=roi,
        pannes=[],
        pannes_libelles=[],
        source_cout_pieces="",
        source_cout_pieces_detail="",
        offre_ouverture_cts=offre,
        statut_nego=statut,
        description=description[:5000],
        niche=generation,
    )


def _avis_vendeur(item):
    for cle in ("avis_vendeur", "vendeur_avis", "nb_avis_vendeur"):
        v = item.get(cle)
        if v not in (None, "") and not isinstance(v, bool):
            try:
                return int(v)
            except (TypeError, ValueError):
                return None
    return None


def evaluer_risque_pepite(p, item=None) -> dict:
    """Risque d'arnaque d'une pépite (anti_arnaque). Ne lève jamais."""
    from anti_arnaque import evaluer_risque_annonce, risque_public

    item = item or {}
    categorie = "iphone" if p.get("categorie") == "reparation" else str(p.get("categorie") or "iphone")
    try:
        risque = evaluer_risque_annonce(
            p.get("titre") or "",
            p.get("description") or item.get("description") or "",
            prix_cts=int(p.get("prix_annonce_cts") or 0),
            prix_revente_cts=int(p.get("prix_revente_estime_cts") or 0),
            pannes=list(p.get("pannes") or []),
            categorie=categorie,
            avis_vendeur=_avis_vendeur(item),
        )
    except Exception:
        risque = dict(niveau="ambre", score_risque=30, signaux=["Analyse de risque indisponible : vérifie l'annonce à la main"], questions_vendeur=[], message_verif="")
    return risque_public(risque)


def _cle_dedup(p) -> tuple:
    cle = _cle_url(p.get("url"))
    if cle:
        return ("url", cle)
    return ("titre", _sans_accents(p.get("titre")).strip(), int(p.get("prix_annonce_cts") or 0))


def _score(p) -> int:
    """Score d'action 0–100 lisible : marge, ROI, confiance, bonus cash libre."""
    marge = max(0, int(p.get("marge_nette_cts") or 0))
    roi = max(0.0, float(p.get("roi_pct") or 0))
    s = min(45, marge * 45 // 8000) + min(30, int(roi * 30 // 60))
    if p.get("categorie") == "reparation":
        s += int(p.get("score_confiance") or 0) * 15 // 100
    else:
        s += 12
    if p.get("financable_cash"):
        s += 10
    return max(0, min(100, int(s)))


def valider_query(query) -> dict:
    q = dict(query or {})
    filtre = str(q.get("filtre", "tout") or "tout").strip().lower()
    if filtre not in FILTRES:
        raise ErreurRadar("filtre doit être tout, reparation ou ram.")
    brut_cash = str(q.get("cash_only", "0") if q.get("cash_only") not in (None, "") else "0").strip().lower()
    if brut_cash in ("0", "false", "non"):
        cash_only = False
    elif brut_cash in ("1", "true", "oui"):
        cash_only = True
    else:
        raise ErreurRadar("cash_only doit être 0 ou 1.")
    brut_limite = q.get("limite", LIMITE_DEFAUT)
    if brut_limite in (None, ""):
        brut_limite = LIMITE_DEFAUT
    if isinstance(brut_limite, bool):
        raise ErreurRadar("limite doit être un entier.")
    try:
        limite = int(str(brut_limite).strip())
    except (TypeError, ValueError):
        raise ErreurRadar("limite doit être un entier.")
    limite = max(1, min(LIMITE_MAX, limite))
    brut_risques = str(q.get("inclure_risques", "0") if q.get("inclure_risques") not in (None, "") else "0").strip().lower()
    if brut_risques in ("0", "false", "non"):
        inclure_risques = False
    elif brut_risques in ("1", "true", "oui"):
        inclure_risques = True
    else:
        raise ErreurRadar("inclure_risques doit être 0 ou 1.")
    brut_tri = str(q.get("tri", "") if q.get("tri") is not None else "").strip().lower()
    if brut_tri in ("", "defaut"):
        tri = ""  # tri historique : finançables d'abord, puis marge nette
    elif brut_tri in TRIS:
        tri = brut_tri
    else:
        raise ErreurRadar("tri doit être score, marge ou horaire.")
    return dict(filtre=filtre, cash_only=cash_only, limite=limite, inclure_risques=inclure_risques, tri=tri)


TRIS = ("score", "marge", "horaire")


def _cle_tri(tri):
    if tri == "score":
        return lambda p: (
            0 if p["financable_cash"] else 1,
            -int(p.get("score_action") or 0),
            -int(p["marge_nette_cts"]),
        )
    if tri == "horaire":
        return lambda p: (
            -int(p.get("rentabilite_horaire_cts") or 0),
            -int(p["marge_nette_cts"]),
        )
    return lambda p: (
        0 if p["financable_cash"] else 1,
        -int(p["marge_nette_cts"]),
        -float(p["roi_pct"]),
        -int(p["score_action"]),
    )


def _evaluer(item, couts, taux, root, cfg, contexte):
    """Pépite calculée, ou None. Une annonce déjà jugée sans intérêt n'est pas rejugée."""
    cle = (contexte, item.get("_brut_radar") or tuple(
        str(item.get(k)) for k in ("url", "titre", "niche", "go", "decision", "raison")), item.get("prix_annonce_cts"))
    if cle in _SANS_INTERET:
        return None
    try:
        if _est_iphone(item):
            p = _pepite_iphone(item, couts, taux, root, cfg)
        else:
            gen = _generation_ram(item)
            p = _pepite_ram(item, gen, taux, root, cfg) if gen else None
    except Exception:
        return None  # panne peut-être passagère : l'annonce sera rejugée
    if p is None:
        if len(_SANS_INTERET) >= _SANS_INTERET_MAX:
            _SANS_INTERET.clear()
        _SANS_INTERET.add(cle)
    return p


def radar_pepites(root, cfg=None, query=None) -> dict:
    """GET /api/radar/pepites : meilleures pépites actives, lecture seule."""
    from recap_reparation import mention_marge_urssaf

    params = valider_query(query)
    root = Path(root)
    budget = _budget(root)
    taux = _taux_urssaf(root, cfg)
    mention = mention_marge_urssaf(taux)
    couts = _couts_fournisseurs(root)
    contexte = repr((taux, couts))  # les tarifs ont des clés (modèle, pièce)
    pepites = []
    vus = set()
    for item in charger_annonces(root):
        if _indisponible(item):
            continue
        p = _evaluer(item, couts, taux, root, cfg, contexte)
        if not p:
            continue
        cle = _cle_dedup(p)
        if cle in vus:
            continue
        vus.add(cle)
        p["financable_cash"] = int(p["cout_total_cts"]) <= budget
        p["manque_cash_cts"] = max(0, int(p["cout_total_cts"]) - budget)
        p["mention_marge_urssaf"] = mention if taux <= 0 else ""
        p["score_action"] = _score(p)
        p["risque"] = evaluer_risque_pepite(p, item)
        for cle_cts in ("prix_annonce_cts", "cout_total_cts", "marge_nette_cts", "offre_ouverture_cts", "cout_pieces_cts"):
            p[cle_cts.replace("_cts", "_texte")] = _euros(p.get(cle_cts))
        pepites.append(p)

    total_avant_filtre = len(pepites)
    if params["filtre"] == "reparation":
        pepites = [p for p in pepites if p["categorie"] == "reparation"]
    elif params["filtre"] == "ram":
        pepites = [p for p in pepites if p["categorie"] in ("ddr4", "ddr5")]
    if params["cash_only"]:
        pepites = [p for p in pepites if p["financable_cash"]]
    nb_risques_exclus = 0
    if not params["inclure_risques"]:
        avant = len(pepites)
        pepites = [p for p in pepites if (p.get("risque") or {}).get("niveau") != "rouge"]
        nb_risques_exclus = avant - len(pepites)
    pepites.sort(key=_cle_tri(params["tri"]))
    nb_financables = sum(1 for p in pepites if p["financable_cash"])
    retenues = pepites[: params["limite"]]
    for i, p in enumerate(retenues, 1):
        p["rang"] = i
        # La description reste disponible pour les questions de vérification de la modale Négocier.
        p["description"] = str(p.get("description") or "")[:1500]
    return dict(
        ok=True,
        lecture_seule=True,
        filtre=params["filtre"],
        cash_only=params["cash_only"],
        inclure_risques=params["inclure_risques"],
        tri=params["tri"] or "marge",
        nb_risques_exclus=nb_risques_exclus,
        limite=params["limite"],
        budget_prochain_achat_cts=budget,
        budget_prochain_achat_texte=_euros(budget),
        taux_urssaf=taux,
        mention_marge_urssaf=mention,
        nb=len(retenues),
        nb_total=len(pepites),
        nb_avant_filtre=total_avant_filtre,
        nb_financables=nb_financables,
        pepites=retenues,
    )


def _temps_discord(p) -> str:
    """« · ~40 min · 90 €/h » pour une pépite réparation, vide sinon."""
    if p.get("categorie") != "reparation" or not p.get("temps_estime_min"):
        return ""
    from guides_reparation import euros_horaire

    texte = f" · ~{int(p['temps_estime_min'])} min"
    horaire = euros_horaire(p.get("rentabilite_horaire_cts"))
    return texte + (f" · {horaire}" if horaire else "")


def embed_pepites(payload: dict):
    """Embed Discord du Top 5 /pepites."""
    from style_discord import embed_systeme

    libelles = {"tout": "Tout", "reparation": "Réparation iPhone", "ram": "RAM DDR4/DDR5"}
    carte = embed_systeme(
        "💎 Pépites du jour",
        f"Filtre : {libelles.get(payload.get('filtre'), 'Tout')} · Budget cash libre pour le prochain achat : "
        f"**{payload.get('budget_prochain_achat_texte') or _euros(payload.get('budget_prochain_achat_cts'))}**\n"
        "Lecture seule : aucun achat, aucun message envoyé.",
        niche="systeme",
    )
    lignes = []
    for p in (payload.get("pepites") or [])[:5]:
        offre = _euros(p["offre_ouverture_cts"]) if p.get("offre_ouverture_cts") is not None else "aucune offre rentable"
        cash = "💵 finançable cash libre" if p.get("financable_cash") else f"hors cash libre (manque {_euros(p.get('manque_cash_cts'))})"
        titre = str(p.get("titre") or "Annonce").replace("[", "(").replace("]", ")")[:90]
        lien = f"[{titre}]({p['url']})" if p.get("url") else titre
        detail = (
            f"**{p.get('rang')}. [{p.get('plateforme_libelle')}] {p.get('categorie_libelle')}** · {lien}\n"
            f"Prix {_euros(p.get('prix_annonce_cts'))} · tout compris {_euros(p.get('cout_total_cts'))} · "
            f"marge nette estimée **{_euros(p.get('marge_nette_cts'))}** (ROI {str(p.get('roi_pct')).replace('.', ',')} %)"
            + _temps_discord(p) + "\n"
            f"Offre d'ouverture conseillée : **{offre}** · {cash}"
        )
        if p.get("source_cout_pieces"):
            detail += f"\nPièces : {p['source_cout_pieces']}"
        risque = p.get("risque") or {}
        if risque.get("niveau") == "ambre":
            motif = (risque.get("signaux") or ["à vérifier avant achat"])[0]
            detail += f"\n⚠️ Vigilance : {motif}"
        elif risque.get("niveau") == "rouge":
            motif = (risque.get("signaux") or ["risque élevé"])[0]
            detail += f"\n🔴 Risque élevé : {motif}"
        lignes.append(detail)
    texte = "\n\n".join(lignes) if lignes else "Aucune pépite active pour ce filtre."
    carte.add_field(name="Top 5 des meilleures affaires actives", value=texte[:1024], inline=False)
    if payload.get("mention_marge_urssaf") and float(payload.get("taux_urssaf") or 0) <= 0:
        carte.add_field(name="URSSAF", value=str(payload["mention_marge_urssaf"])[:1024], inline=False)
    return carte


def enregistrer_commande_pepites(client, owner_getter, root_getter, cfg_getter=None, guild=None):
    """Commande /pepites [filtre], propriétaire uniquement, lecture seule."""
    import asyncio

    import discord
    from discord import app_commands

    portee = {} if guild is None else {"guild": guild}
    tree = getattr(client, "tree", None)
    if tree is None:
        tree = app_commands.CommandTree(client)
        client.tree = tree
    if tree.get_command("pepites", guild=guild) is not None:
        return tree
    from securite_discord import (
        REFUS_PROPRIETAIRE,
        cfg_pour_garde,
        est_proprietaire_discord,
        journal_refus_securite,
    )

    @tree.command(
        name="pepites",
        description="Top 5 des pépites du jour : iPhone à réparer et RAM DDR4/DDR5",
        **portee,
    )
    @app_commands.describe(filtre="tout, reparation ou ram (défaut tout)")
    @app_commands.choices(
        filtre=[
            app_commands.Choice(name="Tout", value="tout"),
            app_commands.Choice(name="Réparation iPhone", value="reparation"),
            app_commands.Choice(name="RAM DDR4/DDR5", value="ram"),
        ]
    )
    @app_commands.default_permissions(administrator=True)
    async def pepites(interaction: discord.Interaction, filtre: str = "tout"):
        owner = owner_getter() if callable(owner_getter) else owner_getter
        cfg = cfg_getter() if callable(cfg_getter) else (cfg_getter or {})
        cfg = dict(cfg or {})
        if not est_proprietaire_discord(interaction.user.id, cfg_pour_garde(cfg, owner)):
            journal_refus_securite(interaction.user.id, "commande_pepites")
            await interaction.response.send_message(REFUS_PROPRIETAIRE, ephemeral=True)
            return
        root = root_getter() if callable(root_getter) else root_getter
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            payload = await asyncio.to_thread(
                radar_pepites, root, cfg, dict(filtre=filtre or "tout", limite=5)
            )
            carte = embed_pepites(payload)
        except Exception:
            await interaction.followup.send("Radar des pépites indisponible pour le moment.", ephemeral=True)
            return
        await interaction.followup.send(embed=carte, ephemeral=True)

    return tree


# ---- Auto-contrôle du schéma CRM (lecture seule) ----

TABLES_CLES = (
    "inventaire",
    "pieces_posees",
    "qc_points",
    "tarifs_pieces",
    "fournisseurs",
    "tresorerie_reglages",
)
COLONNES_CLES = (
    ("inventaire", "imei"),
    ("inventaire", "plateforme_vente"),
    ("pieces_posees", "recue_at"),
    ("pieces_posees", "port_cts"),
    ("pieces_posees", "commande"),
)


def schema_crm(root) -> dict:
    """Présence des tables et colonnes clés du CRM. N'écrit rien, ne lève jamais."""
    tables_manquantes = []
    colonnes_manquantes = []
    try:
        db = _ouvrir_ro(Path(root) / "crm.sqlite")
        presentes = set()
        colonnes = {}
        if db is not None:
            with closing(db):
                presentes = _tables(db)
                for t in TABLES_CLES:
                    if t in presentes:
                        colonnes[t] = {r[1] for r in db.execute(f"PRAGMA table_info({t})")}
        tables_manquantes = [t for t in TABLES_CLES if t not in presentes]
        for t, c in COLONNES_CLES:
            if t not in presentes or c not in colonnes.get(t, set()):
                colonnes_manquantes.append(f"{t}.{c}")
    except Exception:
        tables_manquantes = tables_manquantes or list(TABLES_CLES)
        colonnes_manquantes = colonnes_manquantes or [f"{t}.{c}" for t, c in COLONNES_CLES]
    return dict(
        ok=not tables_manquantes and not colonnes_manquantes,
        tables_manquantes=tables_manquantes,
        colonnes_manquantes=colonnes_manquantes,
    )
