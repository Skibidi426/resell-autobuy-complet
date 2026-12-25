"""Suivi des objectifs mensuels et projection de fin de mois.

Persiste les cibles (profit net, CA, flips, ROI) en JSON atomique.
Lit les ventes du CRM (``crm.sqlite``) ou une liste de test, sur le mois
courant Europe/Paris (repli CET/CEST sans tzdata). Aucun secret, aucun
appel réseau.
"""
from __future__ import annotations

import math
import threading
from calendar import monthrange
from datetime import datetime
from pathlib import Path

from fichiers import ecrire_json, lire_json
from securite_vinted import FUSEAU

FICHIER_DEFAUT = Path("simulation") / "objectifs_resell.json"

CLES_OBJECTIFS = (
    "objectif_profit_net",
    "objectif_ca",
    "objectif_flips",
    "objectif_roi_pct",
)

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


def _iso(maintenant=None):
    return maintenant_paris(maintenant).isoformat()


def _nombre(valeur, defaut=0.0):
    if valeur in (None, ""):
        return defaut
    if isinstance(valeur, bool):
        return defaut
    try:
        n = float(
            "".join(str(valeur).split()).replace(",", ".").replace("€", "").replace("%", "")
        )
    except (TypeError, ValueError):
        return defaut
    # « nan » et « inf » produiraient un JSON illisible par le tableau.
    return n if math.isfinite(n) else defaut


def _entier(valeur, defaut=0):
    if valeur in (None, ""):
        return defaut
    if isinstance(valeur, bool):
        return defaut
    try:
        return int(round(float("".join(str(valeur).split()).replace(",", "."))))
    except (TypeError, ValueError, OverflowError):
        return defaut


def _arrondi(valeur, decimales=2):
    return round(float(valeur or 0.0), decimales)


def _eur_depuis_cts(cts):
    return _arrondi(int(cts or 0) / 100.0)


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


def chemin_stockage(root=None, chemin=None):
    if chemin:
        return Path(chemin)
    if root is None:
        return FICHIER_DEFAUT
    return Path(root) / FICHIER_DEFAUT


def objectifs_vides():
    return dict(
        objectif_profit_net=0.0,
        objectif_ca=0.0,
        objectif_flips=0,
        objectif_roi_pct=0.0,
        maj_at="",
        fuseau="Europe/Paris",
    )


def valider_objectifs(data, partiel=False):
    """Normalise les quatre cibles. Montants et ROI >= 0, flips entier >= 0."""
    if not isinstance(data, dict):
        raise ValueError("Objectifs invalides")
    out = {}
    if not partiel or "objectif_profit_net" in data or "profit_net" in data:
        brut = data.get("objectif_profit_net", data.get("profit_net", 0.0))
        n = _nombre(brut, None)
        if n is None:
            raise ValueError("objectif_profit_net invalide")
        if n < 0:
            raise ValueError("objectif_profit_net négatif")
        out["objectif_profit_net"] = _arrondi(n)
    if not partiel or "objectif_ca" in data or "ca" in data:
        brut = data.get("objectif_ca", data.get("ca", 0.0))
        n = _nombre(brut, None)
        if n is None:
            raise ValueError("objectif_ca invalide")
        if n < 0:
            raise ValueError("objectif_ca négatif")
        out["objectif_ca"] = _arrondi(n)
    if not partiel or "objectif_flips" in data or "flips" in data:
        brut = data.get("objectif_flips", data.get("flips", 0))
        n = _entier(brut, None)
        if n is None:
            raise ValueError("objectif_flips invalide")
        if n < 0:
            raise ValueError("objectif_flips négatif")
        out["objectif_flips"] = int(n)
    if not partiel or "objectif_roi_pct" in data or "roi_pct" in data or "roi" in data:
        brut = data.get("objectif_roi_pct", data.get("roi_pct", data.get("roi", 0.0)))
        n = _nombre(brut, None)
        if n is None:
            raise ValueError("objectif_roi_pct invalide")
        if n < 0:
            raise ValueError("objectif_roi_pct négatif")
        out["objectif_roi_pct"] = _arrondi(n)
    if not out:
        raise ValueError("Aucun objectif fourni")
    return out


def charger_objectifs(root=None, chemin=None):
    cible = chemin_stockage(root, chemin)
    if not cible.is_file():
        return objectifs_vides()
    try:
        brut = lire_json(cible)
    except (OSError, ValueError, FileNotFoundError):
        return objectifs_vides()
    if not isinstance(brut, dict):
        return objectifs_vides()
    fiche = objectifs_vides()
    try:
        fiche.update(valider_objectifs(brut, partiel=True))
    except ValueError:
        pass
    fiche["maj_at"] = str(brut.get("maj_at") or "")
    fiche["fuseau"] = "Europe/Paris"
    return fiche


def definir_objectifs(data, root=None, chemin=None, maintenant=None):
    """Écrit les objectifs en JSON atomique. Fusionne avec l'existant."""
    propre = valider_objectifs(data, partiel=True)
    cible = chemin_stockage(root, chemin)
    cible.parent.mkdir(parents=True, exist_ok=True)
    with _VERROU:
        actuel = charger_objectifs(root, chemin)
        actuel.update(propre)
        actuel["maj_at"] = _iso(maintenant)
        actuel["fuseau"] = "Europe/Paris"
        ecrire_json(cible, actuel, indent=2)
    actuel["ok"] = True
    actuel["fichier"] = str(cible)
    return actuel


def bornes_mois(maintenant=None):
    """Début inclus, fin exclusive, jours du mois, fraction écoulée, jour courant."""
    dt = maintenant_paris(maintenant)
    debut = dt.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    jours = monthrange(debut.year, debut.month)[1]
    if debut.month == 12:
        fin = debut.replace(year=debut.year + 1, month=1)
    else:
        fin = debut.replace(month=debut.month + 1)
    total = (fin - debut).total_seconds()
    ecoule = max(0.0, (dt - debut).total_seconds())
    fraction = min(1.0, ecoule / total) if total else 0.0
    return dict(
        maintenant=dt,
        debut=debut,
        fin=fin,
        debut_ts=debut.timestamp(),
        fin_ts=fin.timestamp(),
        jours_dans_mois=jours,
        jour=dt.day,
        fraction_ecoulee=fraction,
        jours_ecoules=max(ecoule / 86400.0, 1.0 / 24.0),
        mois=debut.strftime("%Y-%m"),
        fuseau="Europe/Paris",
    )


def _ts_vente(item):
    item = item or {}
    for cle in (
        "date_vente",
        "vendu_at",
        "date_encaissement",
        "updated_at",
        "created_at",
        "ts",
    ):
        brut = item.get(cle)
        if brut in (None, ""):
            continue
        if isinstance(brut, datetime):
            dt = brut if brut.tzinfo else brut.replace(tzinfo=FUSEAU)
            return dt.timestamp()
        if isinstance(brut, (int, float)) and not isinstance(brut, bool):
            n = float(brut)
            if n > 1e12:
                n = n / 1000.0
            if n > 0:
                return n
        texte = str(brut).strip()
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
            parsed = datetime.fromisoformat(iso)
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


def _est_vendue(item):
    item = item or {}
    statut = str(item.get("statut") or "").strip().lower()
    if statut in ("annule", "annulé"):
        return False
    if statut == "vendu":
        return True
    if statut:
        return False
    if item.get("prix_revente_reel_cts") not in (None, ""):
        return True
    if item.get("prix_revente_reel") not in (None, "") or item.get("prix_vente") not in (None, ""):
        return True
    return False


def ca_cts(item):
    return max(
        0,
        _cts_depuis(
            item,
            ("prix_revente_reel_cts", "prix_vente_cts", "ca_cts"),
            ("prix_revente_reel", "prix_vente", "ca_eur", "prix_revente"),
        ),
    )


def cout_total_cts(item):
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
    if item.get("cout_total_cts") not in (None, ""):
        try:
            return max(0, int(round(float(item["cout_total_cts"]))))
        except (TypeError, ValueError, OverflowError):
            pass
    return achat + pieces + frais


def profit_cts(item):
    if item.get("marge_realisee_cts") not in (None, "") and _est_vendue(item):
        try:
            return int(round(float(item["marge_realisee_cts"])))
        except (TypeError, ValueError, OverflowError):
            pass
    if item.get("profit_net") not in (None, ""):
        return int(round(_nombre(item.get("profit_net"), 0.0) * 100.0))
    if item.get("profit_net_cts") not in (None, ""):
        try:
            return int(round(float(item["profit_net_cts"])))
        except (TypeError, ValueError, OverflowError):
            pass
    return ca_cts(item) - cout_total_cts(item)


def niche_vente(item):
    brut = str((item or {}).get("niche") or (item or {}).get("categorie") or "").strip().lower()
    brut = brut.replace("-", "_").replace(" ", "_")
    if brut in ("ram_ddr5", "ddr5", "ram", "ddr"):
        return "ddr5"
    if brut in ("iphone_repare", "iphone", "iphone_réparé", "telephone"):
        return "iphone"
    titre = str((item or {}).get("titre") or "").lower()
    if "ddr5" in titre or "ram " in titre:
        return "ddr5"
    if "iphone" in titre:
        return "iphone"
    return brut or "autre"


def charger_ventes(root=None, ventes=None):
    """Ventes fournies, ou inventaire CRM. Base absente => []."""
    return _charger(root, ventes)[0]


def _charger(root, ventes):
    """(ventes, lisible) : une base occupée ou abîmée n'est pas un mois sans vente."""
    if ventes is not None:
        if isinstance(ventes, dict):
            ventes = (
                ventes.get("ventes")
                or ventes.get("operations")
                or ventes.get("inventaire")
                or []
            )
        if not isinstance(ventes, (list, tuple)):
            return [], True
        return [dict(x) for x in ventes if isinstance(x, dict)], True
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


def ventes_du_mois(ventes, maintenant=None):
    bornes = bornes_mois(maintenant)
    debut, fin = bornes["debut_ts"], bornes["fin_ts"]
    retenues = []
    for item in ventes or []:
        if not _est_vendue(item):
            continue
        ts = _ts_vente(item)
        if ts is None:
            continue
        if debut <= ts < fin:
            retenues.append(item)
    return retenues


def _pct(realise, objectif):
    objectif = float(objectif or 0.0)
    if objectif <= 0:
        return None
    return _arrondi((float(realise or 0.0) / objectif) * 100.0)


def _rythme(realise, objectif, bornes):
    objectif = float(objectif or 0.0)
    realise = float(realise or 0.0)
    fraction = float(bornes.get("fraction_ecoulee") or 0.0)
    jours = int(bornes.get("jours_dans_mois") or 0) or 1
    attendu = objectif * fraction
    avance_eur = realise - attendu
    rythme_jour = objectif / jours if objectif else 0.0
    avance_jours = (avance_eur / rythme_jour) if rythme_jour else 0.0
    if objectif <= 0:
        statut = "non_defini"
    elif avance_eur > 0.005:
        statut = "avance"
    elif avance_eur < -0.005:
        statut = "retard"
    else:
        statut = "dans_les_temps"
    return dict(
        attendu=_arrondi(attendu),
        realise=_arrondi(realise),
        avance_retard_eur=_arrondi(avance_eur),
        avance_retard_jours=_arrondi(avance_jours),
        statut=statut,
    )


def _projection(realise, bornes):
    realise = float(realise or 0.0)
    fraction = float(bornes.get("fraction_ecoulee") or 0.0)
    if fraction <= 0:
        return _arrondi(realise)
    return _arrondi(realise / fraction)


def meilleur_flip(ventes):
    meilleur = None
    for item in ventes or []:
        profit = profit_cts(item)
        if meilleur is None or profit > meilleur["profit_cts"]:
            meilleur = dict(
                id=item.get("id"),
                titre=str(item.get("titre") or "Flip"),
                niche=niche_vente(item),
                profit_cts=profit,
                profit_eur=_eur_depuis_cts(profit),
                ca_eur=_eur_depuis_cts(ca_cts(item)),
            )
    return meilleur


def meilleure_niche(ventes):
    totaux = {}
    for item in ventes or []:
        nom = niche_vente(item)
        fiche = totaux.setdefault(nom, dict(niche=nom, profit_cts=0, ca_cts=0, flips=0))
        fiche["profit_cts"] += profit_cts(item)
        fiche["ca_cts"] += ca_cts(item)
        fiche["flips"] += 1
    if not totaux:
        return None
    gagnante = max(totaux.values(), key=lambda x: (x["profit_cts"], x["ca_cts"], x["flips"]))
    return dict(
        niche=gagnante["niche"],
        profit_eur=_eur_depuis_cts(gagnante["profit_cts"]),
        ca_eur=_eur_depuis_cts(gagnante["ca_cts"]),
        flips=int(gagnante["flips"]),
    )


def calculer_progression(objectifs=None, ventes=None, maintenant=None):
    """Progression, rythme, projection fin de mois et plan d'action."""
    objectifs = dict(objectifs or objectifs_vides())
    bornes = bornes_mois(maintenant)
    du_mois = ventes_du_mois(ventes or [], maintenant=maintenant)
    profit = sum(profit_cts(v) for v in du_mois)
    ca = sum(ca_cts(v) for v in du_mois)
    cout = sum(cout_total_cts(v) for v in du_mois)
    flips = len(du_mois)
    profit_eur = _eur_depuis_cts(profit)
    ca_eur = _eur_depuis_cts(ca)
    cout_eur = _eur_depuis_cts(cout)
    roi = _arrondi((profit / cout) * 100.0) if cout else 0.0
    profit_moyen = _arrondi(profit_eur / flips) if flips else 0.0

    obj_profit = _nombre(objectifs.get("objectif_profit_net"))
    obj_ca = _nombre(objectifs.get("objectif_ca"))
    obj_flips = _entier(objectifs.get("objectif_flips"))
    obj_roi = _nombre(objectifs.get("objectif_roi_pct"))

    rythme_profit = _rythme(profit_eur, obj_profit, bornes)
    rythme_ca = _rythme(ca_eur, obj_ca, bornes)
    rythme_flips = _rythme(float(flips), float(obj_flips), bornes)

    proj_profit = _projection(profit_eur, bornes)
    proj_ca = _projection(ca_eur, bornes)
    proj_flips = _projection(float(flips), bornes)
    proj_roi = roi

    reste_profit = max(0.0, obj_profit - profit_eur)
    if profit_moyen > 0 and reste_profit > 0:
        # En centimes entiers, sans passer par le profit moyen arrondi, qui
        # ajoutait ou retirait une vente.
        reste_cts = int(round(obj_profit * 100)) - profit
        flips_restants = -(-reste_cts * flips // profit)
    elif reste_profit <= 0 and obj_profit > 0:
        flips_restants = 0
    else:
        flips_restants = None
    jours_restants = max(0, int(bornes["jours_dans_mois"]) - int(bornes["jour"]))
    if obj_profit <= 0:
        plan = "Aucun objectif de profit net fixé pour ce mois."
    elif flips_restants is None and flips:
        plan = "Les ventes du mois ne dégagent pas de profit : impossible d'estimer les ventes restantes."
    elif flips_restants is None:
        plan = (
            "Pas encore de profit moyen observé : réaliser au moins un flip "
            "pour estimer les ventes restantes."
        )
    elif flips_restants == 0:
        plan = "Objectif de profit net déjà atteint pour ce mois."
    else:
        plan = (
            f"Encore {flips_restants} flip(s) au profit moyen observé de "
            f"{profit_moyen:.2f} € pour atteindre {obj_profit:.2f} €.".replace(".", ",", 2)
        )

    return dict(
        ok=True,
        mois=bornes["mois"],
        fuseau="Europe/Paris",
        horodatage=bornes["maintenant"].isoformat(),
        jour=bornes["jour"],
        jours_dans_mois=bornes["jours_dans_mois"],
        jours_restants=jours_restants,
        fraction_ecoulee=_arrondi(bornes["fraction_ecoulee"], 4),
        objectifs=dict(
            objectif_profit_net=_arrondi(obj_profit),
            objectif_ca=_arrondi(obj_ca),
            objectif_flips=obj_flips,
            objectif_roi_pct=_arrondi(obj_roi),
        ),
        realise=dict(
            profit_net_eur=profit_eur,
            ca_eur=ca_eur,
            cout_total_eur=cout_eur,
            flips=flips,
            roi_pct=roi,
            profit_moyen_eur=profit_moyen,
        ),
        progression=dict(
            profit_net_pct=_pct(profit_eur, obj_profit),
            ca_pct=_pct(ca_eur, obj_ca),
            flips_pct=_pct(flips, obj_flips),
            roi_pct=_pct(roi, obj_roi),
        ),
        rythme=dict(
            profit_net=rythme_profit,
            ca=rythme_ca,
            flips=rythme_flips,
            avance_retard_eur=rythme_profit["avance_retard_eur"],
            avance_retard_jours=rythme_profit["avance_retard_jours"],
            statut=rythme_profit["statut"],
        ),
        projection=dict(
            profit_net_eur=proj_profit,
            ca_eur=proj_ca,
            flips=_arrondi(proj_flips),
            roi_pct=proj_roi,
            atteint_profit=bool(obj_profit > 0 and proj_profit + 1e-9 >= obj_profit),
            atteint_ca=bool(obj_ca > 0 and proj_ca + 1e-9 >= obj_ca),
            atteint_flips=bool(obj_flips > 0 and proj_flips + 1e-9 >= obj_flips),
        ),
        plan_action=dict(
            profit_restant_eur=_arrondi(reste_profit),
            profit_moyen_eur=profit_moyen,
            flips_restants=flips_restants,
            jours_restants=jours_restants,
            texte=plan,
        ),
        meilleur_flip=meilleur_flip(du_mois),
        meilleure_niche=meilleure_niche(du_mois),
        nb_ventes=flips,
    )


def payload_progression(root=None, cfg=None, query=None, chemin=None, ventes=None, maintenant=None):
    """GET /api/objectifs/progression."""
    cfg = cfg or {}
    query = query or {}
    objectifs = charger_objectifs(root, chemin)
    liste, lisible = _charger(root, ventes)
    payload = calculer_progression(objectifs, liste, maintenant=maintenant)
    if not lisible:
        payload["plan_action"]["texte"] = (
            "Ventes illisibles pour le moment : ces chiffres sont à zéro par défaut. Réessaie dans un instant."
        )
    payload["dry_run"] = bool(cfg.get("dry_run", True))
    payload["source_annonces"] = str(cfg.get("source_annonces", "dossier"))
    payload["autocop"] = bool(cfg.get("autocop", False))
    payload["fichier"] = str(chemin_stockage(root, chemin))
    if query.get("mois"):
        payload["mois_demande"] = str(query.get("mois"))
    return payload


def payload_definir(data, root=None, cfg=None, chemin=None, maintenant=None):
    """POST /api/objectifs/definir."""
    if not isinstance(data, dict):
        raise ValueError("Corps JSON attendu")
    fiche = definir_objectifs(data, root=root, chemin=chemin, maintenant=maintenant)
    cfg = cfg or {}
    fiche["dry_run"] = bool(cfg.get("dry_run", True))
    return fiche
