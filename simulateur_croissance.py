"""Moteur d'opportunités (score 0–100) et simulateur de croissance composée.

Module autonome, sans dépendance externe, compatible Python 3.10 / 3.11.
Aucun appel réseau, aucun secret. Les lectures de stock et d'annonces sont
tolérantes : fichier ou base absents => listes vides, jamais d'exception.
"""
from __future__ import annotations

import json
import math
import sqlite3
from pathlib import Path

# --- Bornes sûres de la simulation ------------------------------------------------
CAPITAL_DEFAUT = 300.0
CAPITAL_MIN = 0.0
CAPITAL_MAX = 1_000_000.0
HORIZON_DEFAUT = 90
HORIZON_MIN = 1
HORIZON_MAX = 365
MARGE_DEFAUT = 28.0
MARGE_MIN = 0.0
MARGE_MAX = 5_000.0
ROTATION_DEFAUT = 5.0
ROTATION_MIN = 0.5
ROTATION_MAX = 90.0
FLIPS_DEFAUT = 8
FLIPS_MIN = 1
FLIPS_MAX = 40
# En dessous, une moyenne de ventes relève du hasard : rien n'est projeté.
VENTES_MIN_PROJECTION = 10
PERIODE_MIN_RYTHME_J = 30.0
LIMITE_OPPORTUNITES_DEFAUT = 25
LIMITE_OPPORTUNITES_MAX = 200
TICKET_DDR5_EUR = 45.0
TICKET_IPHONE_EUR = 120.0
JOURS_PAR_MOIS = 30.0

VERDICTS = ("pepite", "interessant", "a_verifier", "eviter")
SEUIL_PEPITE = 80
SEUIL_INTERESSANT = 60
SEUIL_A_VERIFIER = 40

_STATUTS_VENDU = frozenset(("vendu", "vendue", "sold", "termine", "terminée", "terminee"))
_MOTS_PIEGE = (
    "icloud",
    "compte apple bloque",
    "apple id bloque",
    "mdm",
    "imei bloque",
    "liste noire",
    "blackliste",
    "paiement hors vinted",
    "paypal amis",
    "hors plateforme",
    "pour pieces",
    "ne s'allume plus",
    "carte mere hs",
    "oxyde",
    "tombe dans l'eau",
)
_MOTS_DEFAUT_LOURD = (
    "ecran casse",
    "ecran hs",
    "face id hs",
    "batterie hs",
    "vitre arriere",
)


def _nombre(valeur, defaut=None):
    """Convertit une valeur en float, ou ``defaut`` si illisible."""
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
        texte = (
            str(valeur)
            .strip()
            .replace("€", "")
            .replace("%", "")
            .replace(" ", "")
            .replace(",", ".")
        )
        if not texte:
            return defaut
        n = float(texte)
        if math.isnan(n) or math.isinf(n):
            return defaut
        return n
    except (TypeError, ValueError):
        return defaut


def _entier(valeur, defaut=0):
    n = _nombre(valeur, None)
    if n is None:
        return defaut
    try:
        return int(n)
    except (TypeError, ValueError, OverflowError):
        return defaut


def _arrondi(valeur, decimales=2):
    try:
        return round(float(valeur), decimales)
    except (TypeError, ValueError):
        return 0.0


def _borner(valeur, mini, maxi, defaut):
    n = _nombre(valeur, None)
    if n is None:
        n = float(defaut)
    if n < mini:
        return float(mini)
    if n > maxi:
        return float(maxi)
    return float(n)


def _borner_int(valeur, mini, maxi, defaut):
    n = _nombre(valeur, None)
    if n is None:
        n = float(defaut)
    i = int(n)
    if i < mini:
        return int(mini)
    if i > maxi:
        return int(maxi)
    return i


def _vrai(valeur, defaut=True):
    if valeur is None:
        return bool(defaut)
    if isinstance(valeur, bool):
        return valeur
    if isinstance(valeur, (int, float)) and not isinstance(valeur, bool):
        return bool(valeur)
    texte = str(valeur).strip().lower()
    if texte in ("1", "true", "oui", "yes", "vrai", "on"):
        return True
    if texte in ("0", "false", "non", "no", "faux", "off"):
        return False
    return bool(defaut)


def _texte(valeur, maxi=250):
    return " ".join(str(valeur or "").split())[:maxi]


def _norm(texte):
    brut = str(texte or "").lower()
    remplacements = (
        ("é", "e"),
        ("è", "e"),
        ("ê", "e"),
        ("à", "a"),
        ("ù", "u"),
        ("ô", "o"),
        ("î", "i"),
        ("ç", "c"),
        ("'", "'"),
    )
    for a, b in remplacements:
        brut = brut.replace(a, b)
    return brut


def _prix_euros(valeur):
    """Prix en euros. Un entier large (>= 1000) sans décimale est lu en centimes."""
    n = _nombre(valeur, None)
    if n is None:
        return None
    if isinstance(valeur, int) and not isinstance(valeur, bool) and abs(valeur) >= 1000:
        return _arrondi(n / 100.0)
    if isinstance(valeur, str) and valeur.strip().isdigit() and abs(n) >= 1000:
        return _arrondi(n / 100.0)
    return _arrondi(n)


def _euros_cts(valeur):
    n = _nombre(valeur, None)
    if n is None:
        return None
    return _arrondi(n / 100.0)


def _statut(article):
    return _norm((article or {}).get("statut") or "").strip()


def _est_vente_terminee(article):
    if not isinstance(article, dict):
        return False
    statut = _statut(article)
    if statut in ("annule", "annulee", "ecarte"):
        return False
    if statut:
        return statut in _STATUTS_VENDU  # un prix saisi d'avance ne fait pas une vente
    if article.get("prix_revente_reel_cts") not in (None, "", 0, "0"):
        return True
    if article.get("prix_revente_reel") not in (None, "") or article.get("vente") not in (
        None,
        "",
    ):
        return True
    return False


def _cout_achat_eur(article):
    article = article or {}
    if article.get("cout_total_eur") not in (None, ""):
        n = _nombre(article.get("cout_total_eur"), None)
        if n is not None:
            return _arrondi(n)
    if article.get("cout_total_cts") not in (None, ""):
        n = _euros_cts(article.get("cout_total_cts"))
        if n is not None:
            return n
    cts = 0
    vu_cts = False
    for cle in ("prix_achat_cts", "frais_vinted_cts", "cout_reparation_cts"):
        if article.get(cle) not in (None, ""):
            cts += _entier(article.get(cle), 0)
            vu_cts = True
    if vu_cts:
        return _arrondi(cts / 100.0)
    total = 0.0
    vu = False
    for cle in (
        "prix_achat_eur",
        "prix_achat",
        "achat",
        "frais_eur",
        "frais_vinted",
        "cout_reparation_eur",
        "cout_reparation",
    ):
        if article.get(cle) not in (None, ""):
            n = _prix_euros(article.get(cle))
            if n is not None:
                total += n
                vu = True
    return _arrondi(total) if vu else None


def _prix_revente_eur(article):
    article = article or {}
    if article.get("prix_revente_reel_cts") not in (None, ""):
        n = _euros_cts(article.get("prix_revente_reel_cts"))
        if n is not None:
            return n
    for cle in ("prix_revente_reel", "vente", "prix_vente", "prix_revente"):
        if article.get(cle) not in (None, ""):
            n = _prix_euros(article.get(cle))
            if n is not None:
                return n
    return None


def _marge_vente_eur(article):
    article = article or {}
    if article.get("marge_realisee_cts") not in (None, ""):
        n = _euros_cts(article.get("marge_realisee_cts"))
        if n is not None:
            return n
    for cle in ("marge_nette_eur", "marge_nette", "marge_eur", "marge"):
        if article.get(cle) not in (None, ""):
            n = _nombre(article.get(cle), None)
            if n is not None:
                return _arrondi(n)
    revente = _prix_revente_eur(article)
    cout = _cout_achat_eur(article)
    if revente is None or cout is None:
        return None
    return _arrondi(revente - cout)


def _ts(valeur):
    n = _nombre(valeur, None)
    if n is None:
        return None
    if n > 1e12:
        n = n / 1000.0
    return n if n > 0 else None


def _dates_vente(article):
    """(achat, vente) en secondes ; ``None`` pour une date absente."""
    achat = (_ts(article.get(c)) for c in ("date_achat", "achete_at", "created_at"))
    vente = (_ts(article.get(c)) for c in ("date_vente", "vendu_at", "updated_at"))
    return next((t for t in achat if t is not None), None), next((t for t in vente if t is not None), None)


def _rotation_vente_jours(article):
    article = article or {}
    for cle in ("rotation_jours", "jours_rotation", "duree_flip_jours", "jours_en_stock"):
        n = _nombre(article.get(cle), None)
        if n is not None and n > 0:
            return float(n)
    debut, fin = _dates_vente(article)
    if debut is None or fin is None or fin < debut:
        return None
    jours = (fin - debut) / 86400.0
    return jours if jours > 0 else None


def _normaliser_historique(historique):
    if historique is None:
        return []
    if isinstance(historique, dict):
        for cle in ("articles", "stock", "inventaire", "ventes"):
            if isinstance(historique.get(cle), list):
                historique = historique.get(cle)
                break
        else:
            historique = [historique]
    if not isinstance(historique, (list, tuple)):
        return []
    return [x for x in historique if isinstance(x, dict)]


def _ventes_exploitables(historique_stock):
    ventes = []
    for article in _normaliser_historique(historique_stock):
        if not _est_vente_terminee(article):
            continue
        marge = _marge_vente_eur(article)
        if marge is None:
            continue
        ventes.append(
            dict(
                marge=marge,
                rotation=_rotation_vente_jours(article),
                ticket=_cout_achat_eur(article),
                dates=_dates_vente(article),
            )
        )
    return ventes


def _flips_simultanes_reels(ventes, rotation):
    """Achats en cours en même temps, d'après le rythme de vente constaté.

    Sans cela, la projection supposait 8 achats toujours en cours : dix ventes en
    deux mois devenaient 143 ventes en trois mois.
    """
    fins = [v["dates"][1] for v in ventes if v["dates"][1]]
    if not fins:
        return FLIPS_MIN
    debut = min([v["dates"][0] for v in ventes if v["dates"][0]] + fins)
    periode = max(PERIODE_MIN_RYTHME_J, (max(fins) - debut) / 86400.0)
    return max(FLIPS_MIN, min(FLIPS_MAX, int(round(len(ventes) / periode * rotation))))


def calibrer_depuis_historique(historique_stock):
    """Estime marge nette, rotation, ticket et rythme à partir des ventes terminées.

    Retourne ``None`` sous ``VENTES_MIN_PROJECTION`` ventes exploitables.
    """
    ventes = _ventes_exploitables(historique_stock)
    if len(ventes) < VENTES_MIN_PROJECTION:
        return None
    marges = [v["marge"] for v in ventes]
    rotations = [v["rotation"] for v in ventes if v["rotation"]]
    tickets = [v["ticket"] for v in ventes if v["ticket"] and v["ticket"] > 0]
    rotation = (
        _arrondi(sum(rotations) / len(rotations), 2) if rotations else ROTATION_DEFAUT
    )
    rotation = max(ROTATION_MIN, min(ROTATION_MAX, rotation))
    ticket = _arrondi(sum(tickets) / len(tickets), 2) if tickets else None
    return dict(
        active=True,
        nb_ventes=len(ventes),
        marge_nette_moyenne_eur=_arrondi(sum(marges) / len(marges), 2),
        rotation_jours=rotation,
        ticket_moyen_eur=ticket,
        flips_simultanes=_flips_simultanes_reels(ventes, rotation),
    )


def _ticket_moyen(calibration, historique_stock):
    if calibration and calibration.get("ticket_moyen_eur"):
        ticket = float(calibration["ticket_moyen_eur"])
        if ticket > 0:
            return max(5.0, ticket)
    niches = []
    for article in _normaliser_historique(historique_stock):
        niche = _norm(article.get("niche") or article.get("categorie") or "")
        if niche:
            niches.append(niche)
    if niches and all("iphone" in n for n in niches):
        return TICKET_IPHONE_EUR
    return TICKET_DDR5_EUR


def _jours_rotation_entiers(rotation_jours):
    return max(1, int(round(float(rotation_jours))))


def _simuler_courbe(
    capital_depart,
    horizon_jours,
    marge,
    rotation_jours,
    flips_max,
    reinvestir,
    ticket,
):
    """Projection jour par jour. Le capital nul ne lance aucun flip."""
    cash = float(capital_depart)
    ticket = max(0.01, float(ticket))
    rotation = _jours_rotation_entiers(rotation_jours)
    en_cours = []  # (jour_fin, ticket_immobilise)
    profit = 0.0
    flips = 0
    courbe = []
    jours_pour_doubler = None
    cible_double = float(capital_depart) * 2.0

    def _equity():
        immobilise = sum(t for _, t in en_cours)
        if reinvestir:
            return cash + immobilise
        return float(capital_depart) + profit

    for jour in range(0, int(horizon_jours) + 1):
        restants = []
        for fin, immobilise in en_cours:
            if jour >= fin:
                profit += float(marge)
                flips += 1
                if reinvestir:
                    cash += immobilise + float(marge)
                else:
                    cash += immobilise
            else:
                restants.append((fin, immobilise))
        en_cours = restants

        if jour < int(horizon_jours) and cash + 1e-9 >= ticket:
            places = int(flips_max) - len(en_cours)
            while places > 0 and cash + 1e-9 >= ticket:
                cash -= ticket
                en_cours.append((jour + rotation, ticket))
                places -= 1

        capital_eur = _arrondi(_equity())
        roi = (
            _arrondi((profit / capital_depart) * 100.0, 2) if capital_depart > 0 else 0.0
        )
        courbe.append(
            dict(
                jour=jour,
                capital_eur=capital_eur,
                profit_cumule_eur=_arrondi(profit),
                flips_cumules=int(flips),
                roi_pct=roi,
            )
        )
        if (
            jours_pour_doubler is None
            and capital_depart > 0
            and (capital_depart + profit) + 1e-9 >= cible_double
        ):
            jours_pour_doubler = jour

    dernier = courbe[-1]
    capital_final = dernier["capital_eur"]
    if not reinvestir:
        capital_final = _arrondi(capital_depart + dernier["profit_cumule_eur"])
        dernier = dict(dernier, capital_eur=capital_final)
        courbe[-1] = dernier
        # Recalcule la courbe hors réinvestissement : capital = départ + profit.
        for point in courbe:
            point["capital_eur"] = _arrondi(
                capital_depart + point["profit_cumule_eur"]
            )
    multiplicateur = (
        _arrondi(capital_final / capital_depart, 4) if capital_depart > 0 else 0.0
    )
    profit_mensuel = (
        _arrondi(dernier["profit_cumule_eur"] / horizon_jours * JOURS_PAR_MOIS, 2)
        if horizon_jours
        else 0.0
    )
    return dict(
        courbe=courbe,
        capital_final_eur=_arrondi(capital_final),
        profit_cumule_eur=dernier["profit_cumule_eur"],
        flips_cumules=dernier["flips_cumules"],
        roi_pct=dernier["roi_pct"],
        multiplicateur=multiplicateur,
        jours_pour_doubler=jours_pour_doubler,
        profit_mensuel_estime_eur=profit_mensuel,
    )


def _scenario(nom, capital, horizon, marge, rotation, flips, reinvestir, ticket, facteurs):
    marge_s = max(MARGE_MIN, float(marge) * float(facteurs["marge"]))
    rotation_s = min(
        ROTATION_MAX, max(ROTATION_MIN, float(rotation) * float(facteurs["rotation"]))
    )
    flips_s = _borner_int(
        int(round(float(flips) * float(facteurs["flips"]))),
        FLIPS_MIN,
        FLIPS_MAX,
        FLIPS_DEFAUT,
    )
    sim = _simuler_courbe(
        capital, horizon, marge_s, rotation_s, flips_s, reinvestir, ticket
    )
    return dict(
        nom=nom,
        marge_nette_moyenne_eur=_arrondi(marge_s),
        rotation_jours=_arrondi(rotation_s, 2),
        flips_simultanes_max=flips_s,
        capital_final_eur=sim["capital_final_eur"],
        profit_cumule_eur=sim["profit_cumule_eur"],
        flips_cumules=sim["flips_cumules"],
        roi_pct=sim["roi_pct"],
        multiplicateur=sim["multiplicateur"],
        jours_pour_doubler=sim["jours_pour_doubler"],
        profit_mensuel_estime_eur=sim["profit_mensuel_estime_eur"],
        courbe=sim["courbe"],
    )


def simuler_croissance_capital(
    capital_depart: float = 300.0,
    horizon_jours: int = 90,
    marge_nette_moyenne_eur: float | None = None,
    rotation_jours: float | None = None,
    flips_simultanes_max: int | None = None,
    reinvestir: bool = True,
    historique_stock: list[dict] | None = None,
) -> dict:
    """Projette la croissance du capital flip par flip, jour par jour.

    Un paramètre laissé vide vient des ventes réelles (``calibration_reelle``,
    à partir de ``VENTES_MIN_PROJECTION`` ventes), sinon des valeurs par défaut.
    Un paramètre donné est toujours conservé.
    """
    capital = _borner(capital_depart, CAPITAL_MIN, CAPITAL_MAX, CAPITAL_DEFAUT)
    horizon = _borner_int(horizon_jours, HORIZON_MIN, HORIZON_MAX, HORIZON_DEFAUT)
    reinvestir = _vrai(reinvestir, True)

    calibration = calibrer_depuis_historique(historique_stock)
    marge_explicite = marge_nette_moyenne_eur is not None
    rotation_explicite = rotation_jours is not None
    if calibration:
        if not marge_explicite:
            marge_nette_moyenne_eur = calibration["marge_nette_moyenne_eur"]
        if not rotation_explicite:
            rotation_jours = calibration["rotation_jours"]
        if flips_simultanes_max is None:
            flips_simultanes_max = calibration["flips_simultanes"]
    marge = _borner(marge_nette_moyenne_eur, MARGE_MIN, MARGE_MAX, MARGE_DEFAUT)
    rotation = _borner(rotation_jours, ROTATION_MIN, ROTATION_MAX, ROTATION_DEFAUT)
    flips = _borner_int(flips_simultanes_max, FLIPS_MIN, FLIPS_MAX, FLIPS_DEFAUT)

    ticket = _ticket_moyen(calibration, historique_stock)
    principal = _simuler_courbe(
        capital, horizon, marge, rotation, flips, reinvestir, ticket
    )
    scenarios = dict(
        prudent=_scenario(
            "prudent",
            capital,
            horizon,
            marge,
            rotation,
            flips,
            reinvestir,
            ticket,
            dict(marge=0.70, rotation=1.35, flips=0.75),
        ),
        realiste=_scenario(
            "realiste",
            capital,
            horizon,
            marge,
            rotation,
            flips,
            reinvestir,
            ticket,
            dict(marge=1.0, rotation=1.0, flips=1.0),
        ),
        agressif=_scenario(
            "agressif",
            capital,
            horizon,
            marge,
            rotation,
            flips,
            reinvestir,
            ticket,
            dict(marge=1.30, rotation=0.75, flips=1.25),
        ),
    )
    return dict(
        ok=True,
        capital_depart_eur=_arrondi(capital),
        horizon_jours=horizon,
        marge_nette_moyenne_eur=_arrondi(marge),
        rotation_jours=_arrondi(rotation, 2),
        flips_simultanes_max=flips,
        reinvestir=bool(reinvestir),
        ticket_moyen_eur=_arrondi(ticket),
        calibration_reelle=calibration,
        parametres_explicites=dict(
            marge=bool(marge_explicite),
            rotation=bool(rotation_explicite),
        ),
        courbe=principal["courbe"],
        scenarios=scenarios,
        profit_mensuel_estime_eur=principal["profit_mensuel_estime_eur"],
        multiplicateur=principal["multiplicateur"],
        jours_pour_doubler=principal["jours_pour_doubler"],
        capital_final_eur=principal["capital_final_eur"],
        profit_cumule_eur=principal["profit_cumule_eur"],
        flips_cumules=principal["flips_cumules"],
        roi_pct=principal["roi_pct"],
    )


def _lire_json(chemin):
    chemin = Path(chemin)
    if not chemin.is_file():
        return None
    try:
        return json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return None


def charger_historique_stock(root) -> list[dict]:
    """Charge ``stock.json`` (racine puis ``simulation/``), sinon l'inventaire CRM."""
    racine = Path(root)
    for candidat in (racine / "stock.json", racine / "simulation" / "stock.json"):
        brut = _lire_json(candidat)
        if brut is None:
            continue
        articles = _normaliser_historique(brut)
        if articles or isinstance(brut, (list, dict)):
            return articles
    try:
        import crm

        if (racine / "crm.sqlite").is_file():
            return list(crm.lister_inventaire(racine) or [])
    except Exception:
        pass
    return []


def _lire_sqlite_annonces(chemin, limite):
    chemin = Path(chemin)
    if not chemin.is_file():
        return []
    rows = []
    try:
        uri = "file:" + chemin.as_posix() + "?mode=ro"
        db = sqlite3.connect(uri, uri=True, timeout=5)
    except sqlite3.Error:
        try:
            db = sqlite3.connect(str(chemin), timeout=5)
        except sqlite3.Error:
            return []
    try:
        db.row_factory = sqlite3.Row
        tables = {
            r[0]
            for r in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        if "events" in tables:
            data = db.execute(
                # Annonces Vinted uniquement : Leboncoin exclu.
                "SELECT data FROM events "
                "WHERE coalesce(url,'') NOT LIKE 'https://www.leboncoin.fr/%' "
                "ORDER BY id DESC LIMIT ?",
                (int(limite),),
            ).fetchall()
            for row in data:
                brut = row[0] if not isinstance(row, sqlite3.Row) else row["data"]
                try:
                    item = json.loads(brut)
                except (TypeError, ValueError, json.JSONDecodeError):
                    continue
                if isinstance(item, dict):
                    rows.append(item)
            if rows:
                return rows
        for table in ("annonces", "listings", "items"):
            if table not in tables:
                continue
            try:
                data = db.execute(
                    "SELECT * FROM " + table + " ORDER BY rowid DESC LIMIT ?",
                    (int(limite),),
                ).fetchall()
            except sqlite3.Error:
                continue
            for row in data:
                item = dict(row)
                if "data" in item and isinstance(item.get("data"), str):
                    try:
                        parsed = json.loads(item["data"])
                        if isinstance(parsed, dict):
                            rows.append(parsed)
                            continue
                    except (TypeError, ValueError, json.JSONDecodeError):
                        pass
                rows.append(item)
            if rows:
                return rows
    except sqlite3.Error:
        return []
    finally:
        try:
            db.close()
        except Exception:
            pass
    return rows


def charger_annonces_recentes(root, limite=80) -> list[dict]:
    """Lit les annonces récentes depuis ram.sqlite / annonces.db, sinon le flux CRM."""
    racine = Path(root)
    try:
        n = max(1, min(int(limite), 500))
    except (TypeError, ValueError):
        n = 80
    candidats = (
        racine / "ram.sqlite",
        racine / "annonces.db",
        racine / "simulation" / "ram.sqlite",
        racine / "simulation" / "annonces.db",
    )
    for chemin in candidats:
        rows = _lire_sqlite_annonces(chemin, n)
        if rows:
            return rows
    try:
        import crm

        if (racine / "crm.sqlite").is_file():
            # Marge de lecture : les fiches Leboncoin sont écartées ensuite.
            flux = crm.lister_flux(racine, limite=n * 10) or []
            return [
                x
                for x in flux
                if isinstance(x, dict)
                and not str(x.get("url") or "").startswith("https://www.leboncoin.fr/")
            ][:n]
    except Exception:
        pass
    return []


def _score_vendeur_annonce(annonce):
    brut = annonce.get("score_vendeur")
    n = _nombre(brut, None)
    if n is not None:
        return max(0.0, min(100.0, n))
    try:
        from score_vendeur import evaluer_vendeur

        ev = evaluer_vendeur(annonce)
        return max(0.0, min(100.0, float(ev.get("score") or 50)))
    except Exception:
        return 50.0


def _marge_annonce(annonce):
    for cle in ("marge_estimee", "marge_nette", "marge_eur", "marge"):
        if annonce.get(cle) not in (None, ""):
            n = _nombre(annonce.get(cle), None)
            if n is not None:
                return _arrondi(n)  # toujours en euros : 250 reste 250 €, pas 2,50 €
    prix = None
    if annonce.get("prix_cts") not in (None, ""):
        prix = _euros_cts(annonce.get("prix_cts"))
    if prix is None:
        prix = _prix_euros(annonce.get("prix"))
    argus = None
    for cle in ("argus", "argus_eur", "prix_argus", "prix_revente", "prix_revente_estime"):
        if annonce.get(cle) not in (None, ""):
            argus = _prix_euros(annonce.get(cle))
            if argus is not None:
                break
    if prix is not None and argus is not None:
        return _arrondi(argus - prix)
    titre = _norm(annonce.get("titre") or "")
    if "iphone" in titre or "iphone" in _categorie_annonce(annonce):
        try:
            from filtre_iphone import analyser_iphone

            local = analyser_iphone(
                annonce.get("titre") or "",
                annonce.get("description") or "",
                prix=prix or 0.0,
            )
            if isinstance(local, dict) and local.get("marge_nette") is not None:
                return _arrondi(local.get("marge_nette"))
        except Exception:
            pass
    return None


def _categorie_annonce(annonce):
    for cle in ("categorie", "niche", "score_affaire"):
        val = _norm(annonce.get(cle) or "")
        if val:
            return val
    titre = _norm(annonce.get("titre") or "")
    if "iphone" in titre:
        return "iphone"
    if "ddr5" in titre or "ddr 5" in titre:
        return "ddr5"
    return ""


def _texte_annonce(annonce):
    return _norm(
        " ".join(
            str(annonce.get(k) or "")
            for k in (
                "titre",
                "description",
                "defaut",
                "defauts",
                "notes",
                "categorie",
                "verdict_antipiege",
            )
        )
    )


def _risque_piege(annonce):
    """Risque 0–100 (100 = piège quasi certain)."""
    risque = 8.0
    texte = _texte_annonce(annonce)
    verdict = annonce.get("verdict_antipiege")
    if isinstance(verdict, dict):
        niveau = _norm(verdict.get("risque") or verdict.get("verdict") or "")
        if niveau in ("eleve", "élevé", "piege", "bloque", "danger"):
            risque = max(risque, 88.0)
        elif niveau in ("moyen", "a_verifier"):
            risque = max(risque, 55.0)
        elif niveau in ("faible", "ok"):
            risque = min(risque, 12.0)
        if verdict.get("ok") is False:
            risque = max(risque, 80.0)
    elif verdict not in (None, ""):
        niveau = _norm(verdict)
        if any(m in niveau for m in ("eleve", "piege", "eviter", "bloque")):
            risque = max(risque, 88.0)
        elif "moyen" in niveau or "verif" in niveau:
            risque = max(risque, 55.0)
    cat = _categorie_annonce(annonce)
    if cat in ("risque", "piege", "hs"):
        risque = max(risque, 82.0)
    defaut = _norm(annonce.get("defaut") or annonce.get("defauts") or "")
    if defaut:
        if any(m in defaut for m in _MOTS_PIEGE):
            risque = max(risque, 90.0)
        elif any(m in defaut for m in _MOTS_DEFAUT_LOURD):
            risque = max(risque, 48.0)
        else:
            risque = max(risque, 28.0)
    if any(m in texte for m in _MOTS_PIEGE):
        risque = max(risque, 86.0)
    if annonce.get("trop_beau") or annonce.get("blocage_autocop"):
        risque = max(risque, 70.0)
    niveau_v = _norm(annonce.get("niveau_vendeur") or "")
    if niveau_v == "suspect":
        risque = max(risque, 75.0)
    try:
        from filtre_iphone import analyser_iphone
    except Exception:
        analyser_iphone = None
    if analyser_iphone is not None and "iphone" in (
        cat + " " + _norm(annonce.get("titre") or "")
    ):
        try:
            prix = _prix_euros(annonce.get("prix")) or 0.0
            local = analyser_iphone(
                annonce.get("titre") or "",
                annonce.get("description") or "",
                prix=prix,
            )
            if isinstance(local, dict) and local.get("red_flags"):
                risque = max(risque, 88.0)
        except Exception:
            pass
    return max(0.0, min(100.0, risque))


def _score_marge(marge):
    if marge is None:
        return 42.0
    if marge <= 0:
        return max(0.0, 18.0 + marge)  # marge négative : encore plus bas
    if marge >= 80:
        return 100.0
    if marge >= 50:
        return 88.0
    if marge >= 28:
        return 74.0
    if marge >= 15:
        return 60.0
    if marge >= 8:
        return 48.0
    return 32.0


def _score_rapidite(annonce):
    cat = _categorie_annonce(annonce)
    score_aff = _norm(annonce.get("score_affaire") or "")
    base = 55.0
    if "ddr5" in cat or cat in ("excellente", "bonne", "correcte"):
        base = 82.0
    elif "iphone" in cat:
        base = 64.0
        defaut = _norm(annonce.get("defaut") or annonce.get("defauts") or "")
        if defaut:
            base = 48.0
    if score_aff == "excellente":
        base = max(base, 90.0)
    elif score_aff == "bonne":
        base = max(base, 78.0)
    elif score_aff == "correcte":
        base = max(base, 62.0)
    prix_go = _nombre(annonce.get("prix_par_go"), None)
    if prix_go is not None:
        if prix_go <= 2.0:
            base = max(base, 92.0)
        elif prix_go <= 2.6:
            base = max(base, 80.0)
    return max(0.0, min(100.0, base))


def _verdict_depuis_score(score, risque, confiance):
    if risque >= 75 or confiance < 30 or score < SEUIL_A_VERIFIER:
        return "eviter"
    if score >= SEUIL_PEPITE and risque < 40 and confiance >= 55:
        return "pepite"
    if score >= SEUIL_INTERESSANT:
        return "interessant"
    if score >= SEUIL_A_VERIFIER:
        return "a_verifier"
    return "eviter"


def _cotes_annonce(annonce):
    """Cotes prudente et marché d'un iPhone, à titre d'information : le score n'en dépend pas."""
    vide = dict(cote_prudente_cts=None, cote_marche_cts=None)
    if "iphone" not in _categorie_annonce(annonce) + " " + _norm(annonce.get("titre") or ""):
        return vide
    try:
        from filtre_iphone import cotes_revente, detecter_modele, detecter_stockage

        texte = f"{annonce.get('modele') or ''} {annonce.get('titre') or ''} {annonce.get('description') or ''}"
        return cotes_revente(detecter_modele(texte), detecter_stockage(texte))
    except Exception:
        return vide


def _evaluer_opportunite(annonce):
    marge = _marge_annonce(annonce)
    confiance = _score_vendeur_annonce(annonce)
    rapidite = _score_rapidite(annonce)
    risque = _risque_piege(annonce)
    facteur_marge = _score_marge(marge)
    score = (
        0.40 * facteur_marge
        + 0.25 * confiance
        + 0.20 * rapidite
        + 0.15 * (100.0 - risque)
    )
    if risque >= 75:
        score = min(score, 32.0)
    if confiance < 30 or (marge is not None and marge < 0):
        score = min(score, 35.0)
    score_i = int(max(0, min(100, round(score))))
    verdict = _verdict_depuis_score(score_i, risque, confiance)
    prix = None
    if annonce.get("prix_cts") not in (None, ""):
        prix = _euros_cts(annonce.get("prix_cts"))
    if prix is None:
        prix = _prix_euros(annonce.get("prix"))
    fiche = dict(
        titre=_texte(annonce.get("titre") or annonce.get("nom") or "Annonce"),
        url=_texte(annonce.get("url") or "", 200),
        prix_eur=prix,
        categorie=_categorie_annonce(annonce) or None,
        marge_estimee_eur=marge,
        score_opportunite=score_i,
        verdict=verdict,
        facteurs=dict(
            marge=_arrondi(facteur_marge, 1),
            confiance_vendeur=_arrondi(confiance, 1),
            rapidite_revente=_arrondi(rapidite, 1),
            risque_piege=_arrondi(risque, 1),
        ),
    )
    fiche.update(_cotes_annonce(annonce))
    if annonce.get("id") not in (None, ""):
        fiche["id"] = annonce.get("id")
    if annonce.get("vendeur") not in (None, ""):
        fiche["vendeur"] = _texte(annonce.get("vendeur"), 80)
    return fiche


def classer_opportunites(annonces: list[dict], *, limite: int = 25) -> dict:
    """Classe les annonces DDR5 / iPhone par score d'opportunité décroissant.

    Robuste aux champs manquants et aux modules optionnels absents.
    """
    try:
        n = int(limite)
    except (TypeError, ValueError):
        n = LIMITE_OPPORTUNITES_DEFAUT
    n = max(1, min(n, LIMITE_OPPORTUNITES_MAX))
    evaluees = []
    total = 0
    for brut in annonces or []:
        if not isinstance(brut, dict):
            continue
        total += 1
        try:
            evaluees.append(_evaluer_opportunite(brut))
        except Exception:
            evaluees.append(
                dict(
                    titre=_texte(brut.get("titre") or "Annonce"),
                    url=_texte(brut.get("url") or "", 200),
                    prix_eur=_prix_euros(brut.get("prix")),
                    categorie=_categorie_annonce(brut) or None,
                    marge_estimee_eur=None,
                    score_opportunite=0,
                    verdict="a_verifier",
                    facteurs=dict(
                        marge=0.0,
                        confiance_vendeur=50.0,
                        rapidite_revente=50.0,
                        risque_piege=50.0,
                    ),
                )
            )
    evaluees.sort(
        key=lambda x: (
            -int(x.get("score_opportunite") or 0),
            -float(x.get("marge_estimee_eur") or 0),
            str(x.get("titre") or ""),
        )
    )
    retenues = evaluees[:n]
    pepites = sum(1 for x in evaluees if x.get("verdict") == "pepite")
    marge_tot = 0.0
    for item in evaluees:
        m = item.get("marge_estimee_eur")
        if m is not None and m > 0 and item.get("verdict") != "eviter":
            marge_tot += float(m)
    return dict(
        opportunites=retenues,
        total_analysees=total,
        nb_pepites=pepites,
        marge_potentielle_totale_eur=_arrondi(marge_tot),
        limite=n,
    )


_RESULTATS_PROJETES = (
    "profit_mensuel_estime_eur",
    "multiplicateur",
    "jours_pour_doubler",
    "capital_final_eur",
    "profit_cumule_eur",
    "flips_cumules",
    "roi_pct",
)


def payload_simulation(root, query=None, cfg=None) -> dict:
    """Payload GET /api/croissance/simulation, bornes sûres, stock tolérant."""
    query = query or {}
    cfg = cfg or {}
    historique = []
    source = "vide"
    try:
        historique = charger_historique_stock(root)
        if historique:
            racine = Path(root)
            if (racine / "stock.json").is_file() or (
                racine / "simulation" / "stock.json"
            ).is_file():
                source = "stock.json"
            elif (racine / "crm.sqlite").is_file():
                source = "crm"
    except Exception:
        historique = []
        source = "vide"

    kwargs = dict(historique_stock=historique or None)
    if query.get("capital") not in (None, ""):
        kwargs["capital_depart"] = query.get("capital")
    if query.get("horizon") not in (None, ""):
        kwargs["horizon_jours"] = query.get("horizon")
    if query.get("marge") not in (None, ""):
        kwargs["marge_nette_moyenne_eur"] = query.get("marge")
    if query.get("rotation") not in (None, ""):
        kwargs["rotation_jours"] = query.get("rotation")
    if query.get("flips") not in (None, ""):
        kwargs["flips_simultanes_max"] = query.get("flips")
    if query.get("reinvestir") not in (None, ""):
        kwargs["reinvestir"] = _vrai(query.get("reinvestir"), True)
    try:
        resultat = simuler_croissance_capital(**kwargs)
    except Exception:
        resultat = simuler_croissance_capital()
    # Sans assez de ventes, seule une hypothèse écrite par l'utilisateur est calculée.
    hypothese = all(_nombre(query.get(cle)) is not None for cle in ("marge", "rotation"))
    disponible = bool(resultat["calibration_reelle"]) or hypothese
    if not disponible:
        resultat.update({cle: None for cle in _RESULTATS_PROJETES}, courbe=[], scenarios={})
    resultat["projection_disponible"] = disponible
    resultat["hypothese"] = hypothese
    resultat["nb_ventes_reelles"] = len(_ventes_exploitables(historique))
    resultat["ventes_min_projection"] = VENTES_MIN_PROJECTION
    resultat["ok"] = True
    resultat["source_stock"] = source
    resultat["nb_articles_stock"] = len(historique)
    resultat["dry_run"] = bool(cfg.get("dry_run", True))
    resultat["source_annonces"] = str(cfg.get("source_annonces", "dossier"))
    resultat["autocop"] = bool(cfg.get("autocop", False))
    return resultat


def payload_classement(root, query=None, cfg=None) -> dict:
    """Payload GET /api/opportunites/classement, bases absentes tolérées."""
    query = query or {}
    cfg = cfg or {}
    limite = query.get("limite", LIMITE_OPPORTUNITES_DEFAUT)
    try:
        n = int(limite)
    except (TypeError, ValueError):
        n = LIMITE_OPPORTUNITES_DEFAUT
    n = max(1, min(n, LIMITE_OPPORTUNITES_MAX))
    try:
        from hors_cible import est_hors_cible

        # Lecture plus large : les accessoires et le hors sujet sont retirés avant la coupe.
        recentes = charger_annonces_recentes(root, limite=500)
        annonces = [a for a in recentes if not est_hors_cible(a)][: max(n, 80)]
    except Exception:
        annonces = []
    try:
        resultat = classer_opportunites(annonces, limite=n)
    except Exception:
        resultat = dict(
            opportunites=[],
            total_analysees=0,
            nb_pepites=0,
            marge_potentielle_totale_eur=0.0,
            limite=n,
        )
    resultat["ok"] = True
    resultat["dry_run"] = bool(cfg.get("dry_run", True))
    resultat["source_annonces"] = str(cfg.get("source_annonces", "dossier"))
    resultat["autocop"] = bool(cfg.get("autocop", False))
    return resultat
