"""Allocation intelligente du capital et plan d'achat quotidien.

Analyse la trésorerie libre, le capital immobilisé en stock CRM, la
vitesse de rotation et le ROI observé par niche (RAM DDR5, iPhone réparé).
Calcule la réserve de sécurité, la répartition anti-concentration, le
plan d'achat du jour (plafond anti-ban) et un indice de liquidité 0–100.
Aucun secret, aucun appel réseau. SQLite fermé via le CRM.
"""
from __future__ import annotations

import math
from datetime import datetime
from pathlib import Path

from securite_vinted import FUSEAU

NICHES = ("ram_ddr5", "iphone_repare")
STATUTS_STOCK = ("achete", "en_transit", "recu", "en_reparation", "en_vente")
JOURS_DORMANT = 14
MAX_AUTOCOPS_DEFAUT = 2
RESERVE_PCT = 0.18
RESERVE_MIN_EUR = 25.0
CONCENTRATION_MAX = 0.70
STOCK_MIN_CONCENTRATION = 3  # en dessous, un seul achat ferait sonner l'alerte
LIBELLES_NICHES = {"ram_ddr5": "la RAM DDR5", "iphone_repare": "les iPhone"}
TICKET_RAM_EUR = 45.0
TICKET_IPHONE_EUR = 120.0
PLAFOND_UNITAIRE_IPHONE_EUR = 150.0
ROTATION_DEFAUT = {"ram_ddr5": 5.0, "iphone_repare": 12.0}
ROI_DEFAUT = {"ram_ddr5": 35.0, "iphone_repare": 40.0}
BUDGET_JOUR_DEFAUT = 50.0
CAPITAL_MAX = 1_000_000.0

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
            "".join(str(valeur).split())
            .replace(",", ".")
            .replace("€", "")
            .replace("%", "")
        )
    except (TypeError, ValueError):
        return defaut
    if math.isnan(n) or math.isinf(n):
        return defaut
    return n


def _arrondi(valeur, decimales=2):
    return round(float(valeur or 0.0), decimales)


def _borne(valeur, mini, maxi):
    return max(mini, min(maxi, float(valeur)))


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
    return brut or "autre"


def _cts_depuis(item, cles_cts, cles_eur):
    item = item or {}
    for cle in cles_cts:
        if item.get(cle) not in (None, ""):
            try:
                return int(round(float(item[cle])))
            except (TypeError, ValueError, OverflowError):
                continue
    for cle in cles_eur:
        if item.get(cle) not in (None, ""):
            return int(round(_nombre(item.get(cle), 0.0) * 100.0))
    return 0


def cout_total_cts(item):
    if item.get("cout_total_cts") not in (None, ""):
        try:
            return max(0, int(round(float(item["cout_total_cts"]))))
        except (TypeError, ValueError, OverflowError):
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


def _ts_champ(item, cles):
    item = item or {}
    for cle in cles:
        brut = item.get(cle)
        if brut in (None, ""):
            continue
        if isinstance(brut, datetime):
            dt = brut if brut.tzinfo else brut.replace(tzinfo=FUSEAU)
            try:
                return dt.timestamp()
            except (OverflowError, OSError, ValueError):
                continue
        try:
            n = float(brut)
            if n > 1e12:
                n = n / 1000.0
            if 0 < n < math.inf:
                return n
        except (TypeError, ValueError):
            pass
        texte = str(brut).strip().replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(texte)
        except ValueError:
            parsed = None
            for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%Y-%m-%d %H:%M:%S"):
                try:
                    parsed = datetime.strptime(texte[:19], fmt)
                    break
                except ValueError:
                    continue
        if parsed is None:
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=FUSEAU)
        try:
            return parsed.timestamp()
        except (OverflowError, OSError, ValueError):
            continue
    return None


def _est_vendu(item):
    statut = str((item or {}).get("statut") or "").strip().lower()
    if statut in ("annule", "annulé"):
        return False
    if statut == "vendu":
        return True
    if statut:
        return False
    return (item or {}).get("prix_revente_reel_cts") not in (None, "")


def _est_stock(item):
    statut = str((item or {}).get("statut") or "").strip().lower()
    if statut in ("vendu", "annule", "annulé"):
        return False
    if statut in STATUTS_STOCK or not statut:
        return True
    return statut not in ("vendu", "annule", "annulé")


def charger_inventaire(root=None, inventaire=None):
    """Inventaire fourni, ou CRM sqlite. Base absente => []."""
    return _charger(root, inventaire)[0]


def _charger(root, inventaire):
    """(articles, lisible) : une base occupée ou abîmée n'est pas un stock vide."""
    if inventaire is not None:
        if isinstance(inventaire, dict):
            inventaire = (
                inventaire.get("inventaire")
                or inventaire.get("stock")
                or inventaire.get("items")
                or []
            )
        if not isinstance(inventaire, (list, tuple)):
            return [], True
        return [dict(x) for x in inventaire if isinstance(x, dict)], True
    if root is None:
        return [], True
    racine = Path(root)
    if not (racine / "crm.sqlite").is_file():
        return [], True
    try:
        import crm

        return list(crm.lister_inventaire(racine) or []), True
    except Exception:
        return [], False


def _jours_entre(debut_ts, fin_ts):
    if debut_ts is None or fin_ts is None:
        return None
    delta = (float(fin_ts) - float(debut_ts)) / 86400.0
    if delta < 0:
        return 0.0
    return delta


def stats_niches(inventaire, maintenant=None):
    """Rotation, ROI et capital immobilisé par niche."""
    maintenant = maintenant_paris(maintenant)
    maintenant_ts = maintenant.timestamp()
    fiches = {
        nom: dict(
            niche=nom,
            nb_stock=0,
            nb_vendus=0,
            capital_immobilise_eur=0.0,
            capital_dormant_eur=0.0,
            jours_stock=[],
            jours_rotation=[],
            rois=[],
        )
        for nom in NICHES
    }
    for item in inventaire or []:
        if not isinstance(item, dict):
            continue
        niche = normaliser_niche(item.get("niche") or item.get("categorie"), item.get("titre"))
        if niche not in fiches:
            continue
        fiche = fiches[niche]
        cout = cout_total_cts(item) / 100.0
        if _est_vendu(item):
            fiche["nb_vendus"] += 1
            vente_cts = _cts_depuis(
                item,
                ("prix_revente_reel_cts", "prix_vente_cts"),
                ("prix_revente_reel", "prix_vente"),
            )
            if cout > 0 and vente_cts > 0:
                fiche["rois"].append(((vente_cts / 100.0) - cout) / cout * 100.0)
            debut = _ts_champ(item, ("created_at", "date_achat", "achete_at"))
            fin = _ts_champ(item, ("date_vente", "vendu_at", "updated_at"))
            jours = _jours_entre(debut, fin)
            if jours is not None:
                fiche["jours_rotation"].append(jours)
            continue
        if not _est_stock(item):
            continue
        fiche["nb_stock"] += 1
        fiche["capital_immobilise_eur"] += cout
        debut = _ts_champ(item, ("created_at", "date_achat", "achete_at"))
        jours = _jours_entre(debut, maintenant_ts)
        if jours is None:
            jours = 0.0
        fiche["jours_stock"].append(jours)
        if jours > JOURS_DORMANT:
            fiche["capital_dormant_eur"] += cout
    out = {}
    for nom, fiche in fiches.items():
        rotations = fiche["jours_rotation"]
        stocks = fiche["jours_stock"]
        rois = fiche["rois"]
        rotation = (
            sum(rotations) / len(rotations)
            if rotations
            else (sum(stocks) / len(stocks) if stocks else ROTATION_DEFAUT[nom])
        )
        roi = sum(rois) / len(rois) if rois else ROI_DEFAUT[nom]
        jours_stock = sum(stocks) / len(stocks) if stocks else 0.0
        out[nom] = dict(
            niche=nom,
            nb_stock=fiche["nb_stock"],
            nb_vendus=fiche["nb_vendus"],
            capital_immobilise_eur=_arrondi(fiche["capital_immobilise_eur"]),
            capital_dormant_eur=_arrondi(fiche["capital_dormant_eur"]),
            rotation_jours=_arrondi(rotation, 2),
            jours_stock_moyens=_arrondi(jours_stock, 2),
            roi_pct=_arrondi(roi, 2),
            roi_observe=bool(rois),
            rotation_observee=bool(rotations or stocks),
        )
    return out


def reserve_securite(capital_total, budget_libre=None):
    """Réserve pièces / frais / imprévus. Plancher 25 €, 18 % du capital."""
    capital_total = max(0.0, _nombre(capital_total, 0.0))
    reserve = max(RESERVE_MIN_EUR, capital_total * RESERVE_PCT)
    if capital_total <= 0 and (budget_libre is None or _nombre(budget_libre, 0.0) <= 0):
        reserve = RESERVE_MIN_EUR
    return _arrondi(reserve)


def _poids_niche(stats):
    poids = {}
    for nom in NICHES:
        fiche = stats.get(nom) or {}
        roi = max(0.1, _nombre(fiche.get("roi_pct"), ROI_DEFAUT[nom]))
        rotation = max(0.5, _nombre(fiche.get("rotation_jours"), ROTATION_DEFAUT[nom]))
        # RAM : flips rapides ; iPhone : marge. Score = ROI / jours de rotation.
        poids[nom] = roi / rotation
    return poids


def repartir_budget(budget_investissable, stats):
    """Répartit le budget libre investissable avec garde-fou anti-concentration."""
    budget = max(0.0, _nombre(budget_investissable, 0.0))
    poids = _poids_niche(stats or {})
    total = sum(poids.values()) or 1.0
    parts = {nom: poids[nom] / total for nom in NICHES}
    # Aucune niche au-delà de 70 % tant que les deux restent éligibles.
    for nom in NICHES:
        if parts[nom] > CONCENTRATION_MAX:
            parts[nom] = CONCENTRATION_MAX
            autre = "iphone_repare" if nom == "ram_ddr5" else "ram_ddr5"
            parts[autre] = 1.0 - CONCENTRATION_MAX
    budgets = {nom: _arrondi(budget * parts[nom]) for nom in NICHES}
    # Recolle l'arrondi sur la niche majoritaire.
    ecart = _arrondi(budget - sum(budgets.values()))
    if abs(ecart) >= 0.01:
        gagnante = max(NICHES, key=lambda n: parts[n])
        budgets[gagnante] = _arrondi(budgets[gagnante] + ecart)
    return dict(
        parts={nom: _arrondi(parts[nom] * 100.0, 1) for nom in NICHES},
        budgets_eur=budgets,
        poids={nom: _arrondi(poids[nom], 4) for nom in NICHES},
        concentration_max_pct=_arrondi(CONCENTRATION_MAX * 100.0, 1),
        anti_concentration=True,
    )


def _plafond_unitaire(cfg, niche):
    cfg = cfg or {}
    if niche == "ram_ddr5":
        plafond = _nombre(cfg.get("plafond_euros"), 50.0)
        if plafond <= 0:
            plafond = 50.0
        return _arrondi(plafond)
    return PLAFOND_UNITAIRE_IPHONE_EUR


def plan_achat_jour(budget_par_niche, cfg=None, stats=None):
    """Plan concret : au plus 2 autocops / jour, budget max unitaire par niche."""
    cfg = cfg or {}
    stats = stats or {}
    try:
        max_achats = int(cfg.get("max_autocops_par_jour", MAX_AUTOCOPS_DEFAUT))
    except (TypeError, ValueError):
        max_achats = MAX_AUTOCOPS_DEFAUT
    max_achats = max(0, min(MAX_AUTOCOPS_DEFAUT, max_achats if max_achats > 0 else MAX_AUTOCOPS_DEFAUT))
    # Défaut strict anti-ban : 2, même si la config autorise jusqu'à 10.
    max_achats = min(MAX_AUTOCOPS_DEFAUT, max(0, max_achats))
    restes = {nom: max(0.0, _nombre((budget_par_niche or {}).get(nom), 0.0)) for nom in NICHES}
    tickets = {"ram_ddr5": TICKET_RAM_EUR, "iphone_repare": TICKET_IPHONE_EUR}
    achats = []
    for _ in range(max_achats):
        candidats = []
        for nom in NICHES:
            plafond = _plafond_unitaire(cfg, nom)
            ticket = tickets[nom]
            besoin = min(ticket, plafond)
            if restes[nom] + 1e-9 >= besoin:
                score = restes[nom] / max(ticket, 1.0)
                # Légère préférence à la niche la plus rapide si scores proches.
                rotation = _nombre((stats.get(nom) or {}).get("rotation_jours"), ROTATION_DEFAUT[nom])
                candidats.append((score, -rotation, nom, plafond, besoin))
        if not candidats:
            break
        candidats.sort(reverse=True)
        _score, _rot, nom, plafond, besoin = candidats[0]
        budget_max = _arrondi(min(plafond, restes[nom]))
        achats.append(
            dict(
                rang=len(achats) + 1,
                niche=nom,
                budget_max_unitaire_eur=budget_max,
                ticket_cible_eur=tickets[nom],
                motif=(
                    "flip rapide RAM DDR5"
                    if nom == "ram_ddr5"
                    else "flip iPhone cassé à réparer, marge plus haute"
                ),
            )
        )
        restes[nom] = _arrondi(max(0.0, restes[nom] - besoin))
    return dict(
        max_achats=max_achats,
        max_autocops_par_jour=MAX_AUTOCOPS_DEFAUT,
        nb_achats_recommandes=len(achats),
        achats=achats,
        budget_restant_eur={nom: _arrondi(restes[nom]) for nom in NICHES},
        anti_ban=True,
    )


def indice_liquidite(budget_libre, capital_total, capital_immobilise, jours_stock_moyens, capital_dormant):
    """Indice 0–100 : cash, rotation du stock, capital dormant > 14 jours."""
    budget_libre = max(0.0, _nombre(budget_libre, 0.0))
    capital_total = max(0.0, _nombre(capital_total, 0.0))
    capital_immobilise = max(0.0, _nombre(capital_immobilise, 0.0))
    capital_dormant = max(0.0, _nombre(capital_dormant, 0.0))
    jours = max(0.0, _nombre(jours_stock_moyens, 0.0))
    if capital_total <= 0:
        score_cash = 100.0 if budget_libre > 0 else 0.0
    else:
        score_cash = _borne(budget_libre / capital_total * 100.0, 0.0, 100.0)
    if capital_immobilise <= 0:
        score_rotation = 100.0
        score_dormant = 100.0
    else:
        if jours <= 7:
            score_rotation = 100.0
        else:
            score_rotation = _borne(100.0 - (jours - 7.0) * 10.0, 0.0, 100.0)
        ratio_dormant = _borne(capital_dormant / capital_immobilise, 0.0, 1.0)
        score_dormant = (1.0 - ratio_dormant) * 100.0
    indice = 0.45 * score_cash + 0.25 * score_rotation + 0.30 * score_dormant
    return int(round(_borne(indice, 0.0, 100.0)))


def _alertes(indice, stock_items, maintenant, reserve, budget_libre, stats, capital_immobilise):
    alertes = []
    maintenant_ts = maintenant_paris(maintenant).timestamp()
    dormants = []
    for item in stock_items:
        debut = _ts_champ(item, ("created_at", "date_achat", "achete_at"))
        jours = _jours_entre(debut, maintenant_ts) or 0.0
        if jours > JOURS_DORMANT:
            dormants.append(
                dict(
                    id=item.get("id"),
                    titre=str(item.get("titre") or "Article")[:80],
                    niche=normaliser_niche(item.get("niche"), item.get("titre")),
                    jours_en_stock=_arrondi(jours, 1),
                    capital_eur=_arrondi(cout_total_cts(item) / 100.0),
                )
            )
    if dormants:
        alertes.append(
            dict(
                code="stock_dormant",
                niveau="attention",
                message=(
                    f"{len(dormants)} article(s) dorment en stock depuis plus de "
                    f"{JOURS_DORMANT} jours : le capital ne tourne plus."
                ),
                articles=dormants,
            )
        )
    if indice < 40:
        alertes.append(
            dict(
                code="liquidite_basse",
                niveau="urgent",
                message=f"Indice de liquidité bas ({indice}/100) : trop de capital immobilisé.",
            )
        )
    if budget_libre + 1e-9 < reserve:
        alertes.append(
            dict(
                code="reserve_insuffisante",
                niveau="attention",
                message=(
                    "La trésorerie libre ne couvre pas la réserve de sécurité "
                    f"recommandée ({_arrondi(reserve):.2f} €).".replace(".", ",", 1)
                ),
            )
        )
    # Sur le stock réel : la répartition conseillée, elle, est déjà plafonnée à 70 %.
    if capital_immobilise > 0 and len(stock_items) >= STOCK_MIN_CONCENTRATION:
        for nom in NICHES:
            part = _nombre((stats.get(nom) or {}).get("capital_immobilise_eur")) / capital_immobilise * 100.0
            if part > CONCENTRATION_MAX * 100.0 + 0.05:
                alertes.append(
                    dict(
                        code="concentration",
                        niveau="attention",
                        message=(
                            f"{part:.0f} % du capital en stock est sur {LIBELLES_NICHES[nom]} : "
                            "varier limite le risque si ce marché ralentit."
                        ),
                    )
                )
    return alertes


def _resoudre_budgets(query, cfg, capital_immobilise):
    query = query or {}
    cfg = cfg or {}
    capital_total_q = query.get("capital_total")
    budget_libre_q = query.get("budget_libre")
    capital_total = None
    budget_libre = None
    if capital_total_q not in (None, ""):
        capital_total = _borne(_nombre(capital_total_q, 0.0), 0.0, CAPITAL_MAX)
    if budget_libre_q not in (None, ""):
        budget_libre = _borne(_nombre(budget_libre_q, 0.0), 0.0, CAPITAL_MAX)
    if budget_libre is None and capital_total is not None:
        budget_libre = max(0.0, capital_total - capital_immobilise)
    if budget_libre is None:
        budget_libre = _nombre(cfg.get("budget_jour"), BUDGET_JOUR_DEFAUT)
        if budget_libre < 0:
            budget_libre = BUDGET_JOUR_DEFAUT
    if capital_total is None:
        capital_total = budget_libre + capital_immobilise
    return _arrondi(budget_libre), _arrondi(capital_total)


def calculer_allocation(
    inventaire=None,
    *,
    budget_libre=None,
    capital_total=None,
    cfg=None,
    maintenant=None,
    root=None,
):
    """Calcule réserve, répartition, plan du jour et indice de liquidité."""
    cfg = cfg or {}
    maintenant = maintenant_paris(maintenant)
    items, lisible = _charger(root, inventaire)
    stats = stats_niches(items, maintenant=maintenant)
    stock = [x for x in items if isinstance(x, dict) and _est_stock(x)]
    capital_immobilise = _arrondi(sum(cout_total_cts(x) for x in stock) / 100.0)
    capital_dormant = _arrondi(sum(stats[n]["capital_dormant_eur"] for n in NICHES))
    jours_vals = []
    maintenant_ts = maintenant.timestamp()
    for item in stock:
        debut = _ts_champ(item, ("created_at", "date_achat", "achete_at"))
        jours = _jours_entre(debut, maintenant_ts)
        if jours is not None:
            jours_vals.append(jours)
    jours_stock_moyens = _arrondi(sum(jours_vals) / len(jours_vals), 2) if jours_vals else 0.0
    query = {}
    if budget_libre is not None:
        query["budget_libre"] = budget_libre
    if capital_total is not None:
        query["capital_total"] = capital_total
    budget_libre, capital_total = _resoudre_budgets(query, cfg, capital_immobilise)
    reserve = reserve_securite(capital_total, budget_libre)
    budget_investissable = _arrondi(max(0.0, budget_libre - reserve))
    repartition = repartir_budget(budget_investissable, stats)
    plan = plan_achat_jour(repartition["budgets_eur"], cfg=cfg, stats=stats)
    indice = indice_liquidite(
        budget_libre,
        capital_total,
        capital_immobilise,
        jours_stock_moyens,
        capital_dormant,
    )
    alertes = _alertes(
        indice,
        stock,
        maintenant,
        reserve,
        budget_libre,
        stats,
        capital_immobilise,
    )
    if not lisible:
        alertes.insert(
            0,
            dict(
                code="inventaire_illisible",
                niveau="urgent",
                message=(
                    "Inventaire illisible pour le moment : ces chiffres ne tiennent pas "
                    "compte de ton stock. Réessaie dans un instant."
                ),
            ),
        )
    return dict(
        ok=True,
        fuseau="Europe/Paris",
        calcule_at=maintenant.isoformat(),
        tresorerie=dict(
            budget_libre_eur=budget_libre,
            capital_immobilise_eur=capital_immobilise,
            capital_total_eur=capital_total,
            capital_dormant_eur=capital_dormant,
            reserve_securite_eur=reserve,
            budget_investissable_eur=budget_investissable,
        ),
        niches=stats,
        jours_stock_moyens=jours_stock_moyens,
        reserve_securite_eur=reserve,
        repartition=repartition,
        plan_achat=plan,
        indice_liquidite=indice,
        alertes=alertes,
        nb_alertes=len(alertes),
        stock_nb=len(stock),
    )


def payload_allocation(root, cfg=None, query=None, inventaire=None, maintenant=None):
    """GET /api/capital/allocation — lecture seule, CRM tolérant."""
    cfg = cfg or {}
    query = query or {}
    payload = calculer_allocation(
        inventaire=inventaire,
        budget_libre=query.get("budget_libre"),
        capital_total=query.get("capital_total"),
        cfg=cfg,
        maintenant=maintenant,
        root=root,
    )
    payload["dry_run"] = bool(cfg.get("dry_run", True))
    payload["source_annonces"] = str(cfg.get("source_annonces", "dossier"))
    payload["autocop"] = bool(cfg.get("autocop", False))
    return payload
