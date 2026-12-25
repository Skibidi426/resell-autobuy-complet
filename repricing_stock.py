"""Suivi colis/stock et propositions de repricing doux.

Analyse le stock local (``stock.json`` ou inventaire CRM) :
- articles en ligne trop longtemps sans vente → baisse de prix douce ;
- colis ``en_transit`` en retard → alerte Mundial Relay / Intermarché Le Val d'Hazey ;
- articles ``a_reparer`` prêts pour le Studio Photo, avec temps et capital immobilisés.

Aucune écriture de prix, aucun appel réseau, aucun secret.
Compatible Python 3.10 / 3.11.
"""
from __future__ import annotations

import json
import math
import time
from datetime import datetime
from pathlib import Path

JOURS_STAGNATION_DEFAUT = 5
JOURS_RETARD_COLIS_DEFAUT = 7
MARGE_MIN_EUR_DEFAUT = 10.0
BAISSE_MIN_PCT = 5.0
BAISSE_MAX_PCT = 12.0
POINT_RELAIS_DEFAUT = "Mundial Relay / Intermarché Le Val d'Hazey"

_STATUTS_EN_LIGNE = frozenset(("en_ligne", "en_vente"))
_STATUTS_TRANSIT = frozenset(("en_transit",))
_STATUTS_A_REPARER = frozenset(("a_reparer", "recu", "en_reparation"))
_STATUTS_PRET_STUDIO = frozenset(("pret_studio",))
_STATUTS_HORS_STOCK = frozenset(("vendu", "annule"))
_STATUTS_REPARATION_EN_COURS = frozenset(("en_reparation",))


def _entier(valeur, defaut=0):
    if valeur in (None, ""):
        return defaut
    try:
        return int(valeur)
    except (TypeError, ValueError, OverflowError):
        return int(_nombre(valeur, defaut))


def _nombre(valeur, defaut=None):
    if valeur in (None, ""):
        return defaut
    if isinstance(valeur, bool):
        return defaut
    try:
        n = float("".join(str(valeur).split()).replace(",", ".").replace("€", "").replace("%", ""))
    except (TypeError, ValueError):
        return defaut
    return n if math.isfinite(n) else defaut


def _euros_depuis_cts(valeur):
    n = _nombre(valeur, None)
    if n is None:
        return None
    return round(n / 100.0, 2)


def _arrondi_eur(valeur):
    return round(float(valeur or 0.0), 2)


def _texte(valeur, maxi=250):
    return " ".join(str(valeur or "").split())[:maxi]


def _statut(article):
    return str((article or {}).get("statut") or "").strip().lower()


def _vrai(valeur):
    if isinstance(valeur, bool):
        return valeur
    if valeur in (None, "", 0, "0"):
        return False
    texte = str(valeur).strip().lower()
    return texte in ("1", "true", "oui", "yes", "vrai", "ok")


def _ts(valeur):
    """Convertit un timestamp Unix, une date ISO ou None en epoch secondes."""
    if valeur in (None, ""):
        return None
    if isinstance(valeur, (int, float)) and not isinstance(valeur, bool):
        n = float(valeur)
        if n > 1e12:  # millisecondes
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
        for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%Y-%m-%d %H:%M:%S"):
            try:
                dt = datetime.strptime(texte[:19], fmt)
                break
            except ValueError:
                dt = None
        if dt is None:
            return None
    try:
        return dt.timestamp()
    except (OverflowError, OSError, ValueError):
        return None


def _jours_depuis(debut, maintenant):
    ts = _ts(debut)
    if ts is None:
        return None
    delta = float(maintenant) - float(ts)
    if delta < 0:
        return 0.0
    return delta / 86400.0


def _cout_total_eur(article):
    article = article or {}
    if article.get("cout_total_eur") not in (None, ""):
        n = _nombre(article.get("cout_total_eur"), None)
        if n is not None:
            return max(0.0, _arrondi_eur(n))
    if article.get("cout_total_cts") not in (None, ""):
        n = _euros_depuis_cts(article.get("cout_total_cts"))
        if n is not None:
            return max(0.0, n)
    cts = 0
    vu_cts = False
    for cle in ("prix_achat_cts", "frais_vinted_cts", "cout_reparation_cts"):
        if article.get(cle) not in (None, ""):
            cts += max(0, _entier(article.get(cle), 0))
            vu_cts = True
    if vu_cts:
        return _arrondi_eur(cts / 100.0)
    total = 0.0
    vu = False
    for cle in ("prix_achat_eur", "prix_achat", "frais_eur", "frais_vinted", "cout_reparation_eur", "cout_reparation"):
        if article.get(cle) not in (None, ""):
            total += max(0.0, _nombre(article.get(cle), 0.0))
            vu = True
    return _arrondi_eur(total) if vu else 0.0


def _prix_actuel_eur(article):
    article = article or {}
    for cle in (
        "prix_affiche_eur",
        "prix_en_ligne_eur",
        "prix_vente_eur",
        "prix_affiche",
        "prix_en_ligne",
    ):
        if article.get(cle) not in (None, ""):
            n = _nombre(article.get(cle), None)
            if n is not None:
                return _arrondi_eur(n)
    if article.get("prix_revente_estime_cts") not in (None, ""):
        n = _euros_depuis_cts(article.get("prix_revente_estime_cts"))
        if n is not None:
            return n
    for cle in ("prix_revente_estime_eur", "prix_revente_estime", "prix"):
        if article.get(cle) not in (None, ""):
            n = _nombre(article.get(cle), None)
            if n is None:
                continue
            # Un entier large sans suffixe _eur vient souvent du CRM en centimes.
            if cle == "prix" and n >= 1000:
                return _arrondi_eur(n / 100.0)
            return _arrondi_eur(n)
    return 0.0


def _prix_estime_eur(article):
    article = article or {}
    if article.get("prix_revente_estime_cts") not in (None, ""):
        n = _euros_depuis_cts(article.get("prix_revente_estime_cts"))
        if n is not None:
            return n
    for cle in ("prix_revente_estime_eur", "prix_revente_estime"):
        if article.get(cle) not in (None, ""):
            n = _nombre(article.get(cle), None)
            if n is not None:
                return _arrondi_eur(n)
    actuel = _prix_actuel_eur(article)
    return actuel


def _jours_en_ligne(article, maintenant):
    article = article or {}
    explicite = _nombre(article.get("jours_en_ligne"), None)
    if explicite is not None:
        return max(0.0, explicite)
    for cle in ("date_mise_en_ligne", "mis_en_ligne_at", "en_ligne_depuis"):
        jours = _jours_depuis(article.get(cle), maintenant)
        if jours is not None:
            return jours
    if _statut(article) in _STATUTS_EN_LIGNE:
        for cle in ("updated_at", "created_at"):
            jours = _jours_depuis(article.get(cle), maintenant)
            if jours is not None:
                return jours
    return 0.0


def _jours_en_transit(article, maintenant):
    article = article or {}
    explicite = _nombre(article.get("jours_en_transit"), None)
    if explicite is not None:
        return max(0.0, explicite)
    for cle in ("date_expedition", "expedie_at", "en_transit_depuis"):
        jours = _jours_depuis(article.get(cle), maintenant)
        if jours is not None:
            return jours
    if _statut(article) in _STATUTS_TRANSIT:
        for cle in ("updated_at", "created_at"):
            jours = _jours_depuis(article.get(cle), maintenant)
            if jours is not None:
                return jours
    return 0.0


def _jours_immobilise(article, maintenant):
    article = article or {}
    explicite = _nombre(article.get("jours_immobilise"), None)
    if explicite is not None:
        return max(0.0, explicite)
    for cle in ("date_reception", "recu_at", "updated_at", "created_at"):
        jours = _jours_depuis(article.get(cle), maintenant)
        if jours is not None:
            return jours
    return 0.0


def _baisse_pct(jours, jours_stagnation):
    extra = max(0.0, float(jours) - float(jours_stagnation))
    frac = min(1.0, extra / 10.0)
    pct = BAISSE_MIN_PCT + (BAISSE_MAX_PCT - BAISSE_MIN_PCT) * frac
    return round(min(BAISSE_MAX_PCT, max(BAISSE_MIN_PCT, pct)), 2)


def _pret_pour_studio(article):
    """True si l'article a_reparer / pret_studio peut passer au Studio Photo."""
    article = article or {}
    statut = _statut(article)
    if statut in _STATUTS_PRET_STUDIO:
        return True
    if statut not in _STATUTS_A_REPARER:
        return False
    if (
        _vrai(article.get("pret_studio"))
        or _vrai(article.get("pret_photo"))
        or _vrai(article.get("reparation_terminee"))
        or _vrai(article.get("repare"))
    ):
        return True
    notes = (_texte(article.get("notes"), 2000) + " " + _texte(article.get("titre"))).lower()
    if "pret studio" in notes or "prêt studio" in notes or "pret_studio" in notes:
        return True
    # Reçu sans réparation en cours : photographiable.
    if statut == "recu" and statut not in _STATUTS_REPARATION_EN_COURS:
        return True
    # a_reparer sans coût de pièce restant : considéré prêt.
    if statut == "a_reparer":
        cout_rep = article.get("cout_reparation_cts")
        if cout_rep in (None, "", 0, "0"):
            if article.get("cout_reparation") in (None, "", 0, "0", 0.0):
                return True
    return False


def _identite(article):
    article = article or {}
    ident = article.get("id")
    if ident in (None, ""):
        ident = article.get("sku") or article.get("url") or ""
    return ident


def _fiche_base(article):
    article = article or {}
    return {
        "id": _identite(article),
        "titre": _texte(article.get("titre") or article.get("nom") or "Article"),
        "statut": _statut(article),
        "niche": _texte(article.get("niche") or "", 40),
    }


def _proposition_repricing(article, jours_stagnation, marge_min_eur, maintenant):
    statut = _statut(article)
    if statut not in _STATUTS_EN_LIGNE:
        return None
    if article.get("prix_revente_reel_cts") not in (None, "") or _vrai(article.get("vendu")):
        return None
    jours = _jours_en_ligne(article, maintenant)
    if jours <= float(jours_stagnation):
        return None
    prix = _prix_actuel_eur(article)
    if prix <= 0:
        return None
    cout = _cout_total_eur(article)
    marge_min = float(marge_min_eur)
    plancher = _arrondi_eur(cout + marge_min)
    baisse = _baisse_pct(jours, jours_stagnation)
    prix_cible = _arrondi_eur(prix * (1.0 - baisse / 100.0))
    prix_propose = prix_cible if prix_cible >= plancher else plancher
    if prix_propose >= prix:
        return None
    baisse_reelle = round((prix - prix_propose) / prix * 100.0, 2)
    marge_actuelle = _arrondi_eur(prix - cout)
    marge_proposee = _arrondi_eur(prix_propose - cout)
    if marge_proposee + 1e-9 < marge_min:
        return None
    fiche = _fiche_base(article)
    fiche.update(
        jours_en_ligne=round(jours, 2),
        prix_actuel_eur=prix,
        baisse_pct=baisse_reelle,
        baisse_cible_pct=baisse,
        prix_propose_eur=prix_propose,
        cout_total_eur=cout,
        marge_actuelle_eur=marge_actuelle,
        marge_proposee_eur=marge_proposee,
        marge_min_eur=_arrondi_eur(marge_min),
        plancher_eur=plancher,
        plafond_baisse_pct=BAISSE_MAX_PCT,
        motif=(
            "En ligne depuis "
            + str(int(jours))
            + " jours sans vente — baisse douce proposée"
        ),
        application_auto=False,
    )
    return fiche


def _alerte_colis(article, jours_retard_colis, maintenant, point_relais):
    if _statut(article) not in _STATUTS_TRANSIT:
        return None
    jours = _jours_en_transit(article, maintenant)
    if jours <= float(jours_retard_colis):
        return None
    relais = _texte(
        article.get("point_relais") or article.get("relais") or point_relais,
        180,
    ) or POINT_RELAIS_DEFAUT
    fiche = _fiche_base(article)
    fiche.update(
        jours_en_transit=round(jours, 2),
        capital_immobilise_eur=_cout_total_eur(article),
        transporteur=_texte(article.get("transporteur") or "Mundial Relay", 80),
        point_relais=relais,
        alerte=(
            "Colis en transit depuis "
            + str(int(jours))
            + " jours — vérifier "
            + POINT_RELAIS_DEFAUT
        ),
        a_verifier=True,
    )
    return fiche


def _fiche_studio(article, maintenant):
    if not _pret_pour_studio(article):
        return None
    jours = _jours_immobilise(article, maintenant)
    capital = _cout_total_eur(article)
    fiche = _fiche_base(article)
    fiche.update(
        pret_studio=True,
        jours_immobilise=round(jours, 2),
        temps_immobilise_jours=round(jours, 2),
        capital_immobilise_eur=capital,
        estimation=(
            "Prêt Studio Photo · "
            + str(int(jours))
            + " j immobilisé · "
            + ("%.2f" % capital)
            + " €"
        ),
    )
    return fiche


def _normaliser_articles(articles):
    if articles is None:
        return []
    if isinstance(articles, dict):
        if isinstance(articles.get("articles"), list):
            articles = articles.get("articles")
        elif isinstance(articles.get("stock"), list):
            articles = articles.get("stock")
        elif isinstance(articles.get("inventaire"), list):
            articles = articles.get("inventaire")
        else:
            articles = [articles]
    if not isinstance(articles, (list, tuple)):
        return []
    out = []
    for item in articles:
        if isinstance(item, dict):
            out.append(item)
    return out


def analyser_repricing_et_alertes(
    articles,
    jours_stagnation=5,
    jours_retard_colis=7,
    marge_min_eur=10.0,
    maintenant=None,
    point_relais=None,
):
    """Analyse le stock et retourne un JSON propre (propositions, alertes, totaux).

    ``articles`` : liste de dicts (stock.json ou inventaire CRM).
    Les prix ne sont jamais écrits : uniquement des propositions.
    """
    try:
        jours_stagnation = int(jours_stagnation)
    except (TypeError, ValueError, OverflowError):
        jours_stagnation = JOURS_STAGNATION_DEFAUT
    try:
        jours_retard_colis = int(jours_retard_colis)
    except (TypeError, ValueError, OverflowError):
        jours_retard_colis = JOURS_RETARD_COLIS_DEFAUT
    marge = _nombre(marge_min_eur, MARGE_MIN_EUR_DEFAUT)
    if marge is None or marge < 0:
        marge = MARGE_MIN_EUR_DEFAUT
    if jours_stagnation < 0:
        jours_stagnation = JOURS_STAGNATION_DEFAUT
    if jours_retard_colis < 0:
        jours_retard_colis = JOURS_RETARD_COLIS_DEFAUT
    maintenant = time.time() if maintenant is None else float(maintenant)
    relais = point_relais or POINT_RELAIS_DEFAUT

    propositions = []
    colis = []
    prets = []
    capital = 0.0
    profit = 0.0

    for article in _normaliser_articles(articles):
        statut = _statut(article)
        if statut in _STATUTS_HORS_STOCK:
            continue
        cout = _cout_total_eur(article)
        capital += cout
        estime = _prix_estime_eur(article)
        if estime:
            profit += estime - cout
        prop = _proposition_repricing(article, jours_stagnation, marge, maintenant)
        if prop:
            propositions.append(prop)
        alerte = _alerte_colis(article, jours_retard_colis, maintenant, relais)
        if alerte:
            colis.append(alerte)
        studio = _fiche_studio(article, maintenant)
        if studio:
            prets.append(studio)

    propositions.sort(key=lambda x: (-float(x.get("jours_en_ligne") or 0), str(x.get("id"))))
    colis.sort(key=lambda x: (-float(x.get("jours_en_transit") or 0), str(x.get("id"))))
    prets.sort(key=lambda x: (-float(x.get("capital_immobilise_eur") or 0), str(x.get("id"))))

    return {
        "propositions_repricing": propositions,
        "colis_en_retard": colis,
        "prets_studio": prets,
        "capital_immobilise_eur": _arrondi_eur(capital),
        "profit_latent_eur": _arrondi_eur(profit),
        "jours_stagnation": jours_stagnation,
        "jours_retard_colis": jours_retard_colis,
        "marge_min_eur": _arrondi_eur(marge),
        "baisse_min_pct": BAISSE_MIN_PCT,
        "baisse_max_pct": BAISSE_MAX_PCT,
        "point_relais": relais,
        "application_auto": False,
    }


def _lire_stock_json(chemin):
    chemin = Path(chemin)
    if not chemin.is_file():
        return None
    try:
        brut = json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return None
    articles = _normaliser_articles(brut)
    return articles


def charger_articles_stock(root):
    """Charge ``stock.json`` (racine puis ``simulation/``), sinon l'inventaire CRM."""
    racine = Path(root)
    for candidat in (racine / "stock.json", racine / "simulation" / "stock.json"):
        articles = _lire_stock_json(candidat)
        if articles is not None:
            return articles, str(candidat)
    try:
        import crm

        if (racine / "crm.sqlite").is_file():
            return list(crm.lister_inventaire(racine) or []), "crm"
    except Exception:
        # Base occupée ou abîmée : rien à proposer, mais ce n'est pas un stock vide.
        return [], "crm_illisible"
    return [], "vide"


def analyser_stock(
    root,
    jours_stagnation=5,
    jours_retard_colis=7,
    marge_min_eur=10.0,
    maintenant=None,
    point_relais=None,
):
    """Charge le stock local puis lance ``analyser_repricing_et_alertes``."""
    articles, source = charger_articles_stock(root)
    resultat = analyser_repricing_et_alertes(
        articles,
        jours_stagnation=jours_stagnation,
        jours_retard_colis=jours_retard_colis,
        marge_min_eur=marge_min_eur,
        maintenant=maintenant,
        point_relais=point_relais,
    )
    resultat["source"] = source
    resultat["nb_articles"] = len(articles)
    return resultat
