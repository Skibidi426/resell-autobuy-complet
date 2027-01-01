"""Simulateur URSSAF micro-BIC achat-revente et bénéfice net-net.

Lit les opérations vendues du CRM (``crm.sqlite``) ou une liste passée en
paramètre. Règle URSSAF : le chiffre d'affaires est le montant encaissé
(CA brut), pas la marge. Aucun secret, aucun appel réseau.

Taux micro-BIC vente de marchandises :
- cotisations URSSAF configurables (défaut 0 %, soit 0.0)
- versement libératoire optionnel 1,0 %
Les barèmes 12,3 % et ACRE 6,2 % restent des repères saisissables.

Plafonds France : micro-BIC marchandises selon l'année (188 700 € jusqu'en 2025,
203 100 € depuis 2026) et 85 000 € (franchise en base de TVA).
"""
from __future__ import annotations

import csv
import io
import math
import re
from datetime import datetime
from pathlib import Path

from fichiers import ecrire_json, lire_json
from securite_vinted import FUSEAU

BOM_UTF8 = b"\xef\xbb\xbf"

# Défaut demandé : aucune cotisation tant que l'utilisateur n'a pas réglé le taux.
TAUX_URSSAF_DEFAUT = 0.0
# Repères micro-BIC (saisie libre, plus appliqués d'office).
TAUX_COTISATIONS = 0.123
TAUX_ACRE = 0.062
TAUX_VERSEMENT_LIBERATOIRE = 0.010
FICHIER_FISCALITE = Path("simulation") / "fiscalite.json"
PLAFOND_MICRO_BIC_EUR = 203_100.0  # depuis 2026, source impots.gouv.fr
PLAFOND_MICRO_BIC_AVANT_2026_EUR = 188_700.0
SEUIL_FRANCHISE_TVA_EUR = 85_000.0

NICHES = ("ram_ddr5", "iphone_repare", "autre")

_MOIS_RX = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")
_TRIM_RX = re.compile(r"^(\d{4})-[TtQq]([1-4])$")
_ANNEE_RX = re.compile(r"^(\d{4})$")
_FORMULE_CSV = frozenset("=+-@|\t\r")


def _vrai(valeur):
    if isinstance(valeur, bool):
        return valeur
    if valeur in (None, "", 0, "0"):
        return False
    return str(valeur).strip().lower() in ("1", "true", "oui", "yes", "vrai", "ok")


def valider_taux_urssaf(valeur, *, pourcent=False):
    """Normalise un taux URSSAF en fraction dans [0, 1].

    ``pourcent=True`` attend 0 à 100. Sinon : fraction 0–1, ou pourcentage
    1–100 si la valeur dépasse 1 (ex. 6.2 → 0.062). Refuse le négatif,
    au-delà de 100 %, le non numérique, NaN et les booléens.
    """
    if isinstance(valeur, bool) or valeur is None:
        raise ValueError("Taux URSSAF invalide (0 % à 100 %)")
    if isinstance(valeur, str):
        texte = (
            valeur.strip()
            .replace(",", ".")
            .replace("%", "")
            .replace("€", "")
            .replace(" ", "")
        )
        if not texte:
            raise ValueError("Taux URSSAF invalide (0 % à 100 %)")
        try:
            n = float(texte)
        except ValueError:
            raise ValueError("Taux URSSAF invalide (0 % à 100 %)") from None
    else:
        try:
            n = float(valeur)
        except (TypeError, ValueError):
            raise ValueError("Taux URSSAF invalide (0 % à 100 %)") from None
    if not math.isfinite(n):
        raise ValueError("Taux URSSAF invalide (0 % à 100 %)")
    if pourcent:
        if n < 0.0 or n > 100.0:
            raise ValueError("Taux URSSAF : entre 0 % et 100 %")
        return round(n / 100.0, 6)
    if n < 0.0:
        raise ValueError("Taux URSSAF : entre 0 % et 100 %")
    if n <= 1.0:
        return round(n, 6)
    if n <= 100.0:
        return round(n / 100.0, 6)
    raise ValueError("Taux URSSAF : entre 0 % et 100 %")


def chemin_fiscalite(root=None, chemin=None):
    if chemin:
        return Path(chemin)
    if root is None:
        return FICHIER_FISCALITE
    return Path(root) / FICHIER_FISCALITE


def charger_reglages_fiscalite(root=None, chemin=None):
    """Overlay local du taux. Fichier absent => {}. Fichier abîmé => erreur."""
    cible = chemin_fiscalite(root, chemin)
    try:
        data = lire_json(cible)
    except FileNotFoundError:
        return {}
    except (OSError, TypeError, ValueError):
        raise ValueError("Réglages fiscaux illisibles") from None
    if not isinstance(data, dict):
        raise ValueError("Réglages fiscaux illisibles")
    out = {}
    if "taux_urssaf" in data:
        out["taux_urssaf"] = valider_taux_urssaf(data.get("taux_urssaf"))
    return out


def enregistrer_taux_urssaf(data, root=None, chemin=None):
    """Enregistre le taux URSSAF (fraction ou ``taux_pct``)."""
    if not isinstance(data, dict):
        raise ValueError("Corps JSON attendu")
    if "taux_pct" in data:
        taux = valider_taux_urssaf(data.get("taux_pct"), pourcent=True)
    elif "taux_urssaf" in data:
        taux = valider_taux_urssaf(data.get("taux_urssaf"))
    elif "taux" in data:
        taux = valider_taux_urssaf(data.get("taux"))
    else:
        raise ValueError("Taux URSSAF manquant")
    cible = chemin_fiscalite(root, chemin)
    cible.parent.mkdir(parents=True, exist_ok=True)
    actuel = charger_reglages_fiscalite(root, chemin)
    actuel["taux_urssaf"] = taux
    ecrire_json(cible, actuel, indent=2)
    return dict(
        ok=True,
        taux_urssaf=taux,
        taux_urssaf_pct=round(taux * 100.0, 4),
        configurable=True,
    )


def resoudre_taux_urssaf(root=None, cfg=None, taux=None):
    """Taux effectif : argument explicite, overlay UI, config.toml, puis 0 %."""
    if taux is not None and taux != "":
        return valider_taux_urssaf(taux)
    overlay = charger_reglages_fiscalite(root) if root is not None else {}
    if "taux_urssaf" in overlay:
        return overlay["taux_urssaf"]
    cfg = cfg or {}
    if cfg.get("taux_urssaf") not in (None, ""):
        return valider_taux_urssaf(cfg.get("taux_urssaf"))
    return TAUX_URSSAF_DEFAUT


def _nombre(valeur, defaut=0.0):
    if valeur in (None, ""):
        return defaut
    if isinstance(valeur, bool):
        return defaut
    try:
        n = float(str(valeur).strip().replace(",", ".").replace("€", "").replace("%", ""))
    except (TypeError, ValueError):
        return defaut
    return n if math.isfinite(n) else defaut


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


def _arrondi_eur(valeur):
    return round(float(valeur or 0.0), 2)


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


def _ts_operation(item):
    item = item or {}
    for cle in (
        "date_encaissement",
        "date_vente",
        "vendu_at",
        "encaisse_at",
        "updated_at",
        "created_at",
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
            dt = datetime.fromisoformat(iso)
        except ValueError:
            dt = None
            for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%Y-%m-%d %H:%M:%S"):
                try:
                    dt = datetime.strptime(texte[:19], fmt)
                    break
                except ValueError:
                    continue
        if dt is None:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=FUSEAU)
        try:
            return dt.timestamp()
        except (OverflowError, OSError, ValueError):
            continue
    return None


def niche_fiscale(item):
    """Ventile une opération vers ram_ddr5 / iphone_repare / autre."""
    brut = str((item or {}).get("niche") or (item or {}).get("categorie") or "").strip().lower()
    brut = brut.replace("-", "_").replace(" ", "_")
    if brut in ("ram_ddr5", "ddr5", "ram", "ddr"):
        return "ram_ddr5"
    if brut in ("iphone_repare", "iphone", "iphone_réparé", "telephone"):
        return "iphone_repare"
    titre = str((item or {}).get("titre") or "").lower()
    if "ddr5" in titre or "ram " in titre:
        return "ram_ddr5"
    if "iphone" in titre:
        return "iphone_repare"
    return "autre"


def _est_vendue(item):
    item = item or {}
    statut = str(item.get("statut") or "").strip().lower()
    if statut in ("annule", "annulé"):
        return False
    if statut:
        return statut == "vendu"  # un prix saisi d'avance n'est pas un encaissement
    return any(item.get(k) not in (None, "") for k in ("prix_revente_reel_cts", "prix_revente_reel", "prix_vente"))


_CLES_CA = (
    ("prix_revente_reel_cts", "prix_vente_cts", "ca_cts", "encaisse_cts"),
    ("prix_revente_reel", "prix_vente", "ca_eur", "encaisse_eur", "prix_revente"),
)


def ca_cts(item):
    return max(0, _cts_depuis(item, *_CLES_CA))


def _prix_connu(item):
    return any(item.get(cle) not in (None, "") for cles in _CLES_CA for cle in cles)


def cout_achat_cts(item):
    return max(
        0,
        _cts_depuis(
            item,
            ("prix_achat_cts", "cout_achat_cts"),
            ("prix_achat", "cout_achat", "prix_achat_eur"),
        ),
    )


def cout_pieces_cts(item):
    return max(
        0,
        _cts_depuis(
            item,
            ("cout_reparation_cts", "cout_pieces_cts"),
            ("cout_reparation", "cout_pieces", "cout_reparation_eur"),
        ),
    )


def frais_port_emballage_cts(item):
    item = item or {}
    explicite = 0
    vu = False
    for cle_cts, cle_eur in (
        ("frais_port_cts", "frais_port"),
        ("frais_emballage_cts", "frais_emballage"),
        ("frais_port_emballage_cts", "frais_port_emballage"),
    ):
        if item.get(cle_cts) not in (None, "") or item.get(cle_eur) not in (None, ""):
            explicite += max(0, _cts_depuis(item, (cle_cts,), (cle_eur,)))
            vu = True
    if vu:
        return explicite
    return max(
        0,
        _cts_depuis(
            item,
            ("frais_vinted_cts", "frais_cts"),
            ("frais_vinted", "frais", "frais_eur"),
        ),
    )


def charger_operations(root=None, operations=None):
    """Opérations CRM vendues, ou liste fournie. Base absente => [].

    Base présente mais illisible, verrouillée ou corrompue => ValueError, jamais
    [] : sinon le résumé (et la déclaration) sortirait à 0 € sans prévenir.
    """
    if operations is not None:
        if isinstance(operations, dict):
            operations = (
                operations.get("operations")
                or operations.get("inventaire")
                or operations.get("ventes")
                or []
            )
        if not isinstance(operations, (list, tuple)):
            return []
        return [dict(x) for x in operations if isinstance(x, dict)]
    if root is None:
        return []
    racine = Path(root)
    if not (racine / "crm.sqlite").is_file():
        return []
    try:
        import crm

        return list(crm.lister_inventaire(racine) or [])
    except Exception as exc:
        raise ValueError("Base CRM illisible ou occupée, réessayez") from exc


def resoudre_periode(periode=None, maintenant=None):
    """Retourne (debut_ts, fin_ts, label). ``fin_ts`` est exclusive."""
    dt = maintenant_paris(maintenant)
    brut = str(periode or "tout").strip().lower()
    if brut in ("", "tout", "all", "toutes", "*"):
        return None, None, "tout"
    if brut in ("mois", "month", "mensuel"):
        debut = dt.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        if debut.month == 12:
            fin = debut.replace(year=debut.year + 1, month=1)
        else:
            fin = debut.replace(month=debut.month + 1)
        return debut.timestamp(), fin.timestamp(), debut.strftime("%Y-%m")
    if brut in ("trimestre", "quarter", "trimestriel"):
        q = (dt.month - 1) // 3 + 1
        mois = (q - 1) * 3 + 1
        debut = dt.replace(month=mois, day=1, hour=0, minute=0, second=0, microsecond=0)
        if q == 4:
            fin = debut.replace(year=debut.year + 1, month=1)
        else:
            fin = debut.replace(month=mois + 3)
        return debut.timestamp(), fin.timestamp(), f"{debut.year}-T{q}"
    if brut in ("annee", "année", "year", "annuel"):
        debut = dt.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
        fin = debut.replace(year=debut.year + 1)
        return debut.timestamp(), fin.timestamp(), str(debut.year)
    m = _MOIS_RX.match(brut)
    if m:
        annee, mois = int(m.group(1)), int(m.group(2))
        debut = datetime(annee, mois, 1, tzinfo=FUSEAU)
        if mois == 12:
            fin = datetime(annee + 1, 1, 1, tzinfo=FUSEAU)
        else:
            fin = datetime(annee, mois + 1, 1, tzinfo=FUSEAU)
        return debut.timestamp(), fin.timestamp(), f"{annee:04d}-{mois:02d}"
    m = _TRIM_RX.match(brut)
    if m:
        annee, q = int(m.group(1)), int(m.group(2))
        mois = (q - 1) * 3 + 1
        debut = datetime(annee, mois, 1, tzinfo=FUSEAU)
        if q == 4:
            fin = datetime(annee + 1, 1, 1, tzinfo=FUSEAU)
        else:
            fin = datetime(annee, mois + 3, 1, tzinfo=FUSEAU)
        return debut.timestamp(), fin.timestamp(), f"{annee}-T{q}"
    m = _ANNEE_RX.match(brut)
    if m:
        annee = int(m.group(1))
        debut = datetime(annee, 1, 1, tzinfo=FUSEAU)
        fin = datetime(annee + 1, 1, 1, tzinfo=FUSEAU)
        return debut.timestamp(), fin.timestamp(), str(annee)
    raise ValueError("Période invalide (mois, trimestre, annee, tout, YYYY-MM, YYYY-Tn, YYYY)")


def _dans_periode(item, debut, fin):
    if debut is None and fin is None:
        return True
    ts = _ts_operation(item)
    if ts is None:
        return debut is None
    if debut is not None and ts < debut:
        return False
    if fin is not None and ts >= fin:
        return False
    return True


def _mois_de(item):
    ts = _ts_operation(item)
    if ts is None:
        return "—"
    return datetime.fromtimestamp(ts, FUSEAU).strftime("%Y-%m")


def _vide_totaux():
    return dict(
        nb_ventes=0,
        ca_cts=0,
        cout_achat_cts=0,
        cout_pieces_cts=0,
        frais_cts=0,
        cotis_par_vente_cts=0,
    )


def _ajouter(totaux, item, taux=0.0):
    totaux["nb_ventes"] += 1
    totaux["ca_cts"] += ca_cts(item)
    totaux["cout_achat_cts"] += cout_achat_cts(item)
    totaux["cout_pieces_cts"] += cout_pieces_cts(item)
    totaux["frais_cts"] += frais_port_emballage_cts(item)
    # Arrondi au centime vente par vente, comme la trésorerie et le livre de police.
    totaux["cotis_par_vente_cts"] += int(round(ca_cts(item) * float(taux)))


def _finaliser(totaux, acre=False, versement_liberatoire=False, taux=TAUX_URSSAF_DEFAUT):
    ca = int(totaux.get("ca_cts") or 0)
    taux = float(taux)
    cotis = int(totaux.get("cotis_par_vente_cts") or 0)
    vl = int(round(ca * TAUX_VERSEMENT_LIBERATOIRE)) if versement_liberatoire else 0
    urssaf = cotis + vl
    achat = int(totaux.get("cout_achat_cts") or 0)
    pieces = int(totaux.get("cout_pieces_cts") or 0)
    frais = int(totaux.get("frais_cts") or 0)
    net = ca - achat - pieces - frais - urssaf
    marge = round((net / ca) * 100.0, 2) if ca else 0.0
    return dict(
        nb_ventes=int(totaux.get("nb_ventes") or 0),
        ca_encaisse_cts=ca,
        ca_encaisse_eur=_eur(ca),
        taux_cotisations=taux,
        acre=bool(acre),
        versement_liberatoire=bool(versement_liberatoire),
        cotisations_cts=cotis,
        cotisations_eur=_eur(cotis),
        versement_liberatoire_cts=vl,
        versement_liberatoire_eur=_eur(vl),
        total_urssaf_cts=urssaf,
        total_urssaf_eur=_eur(urssaf),
        cout_achat_cts=achat,
        cout_achat_eur=_eur(achat),
        cout_pieces_cts=pieces,
        cout_pieces_eur=_eur(pieces),
        frais_port_emballage_cts=frais,
        frais_port_emballage_eur=_eur(frais),
        benefice_net_net_cts=net,
        benefice_net_net_eur=_eur(net),
        marge_nette_pct=marge,
    )


def _plafond(ca_eur, plafond):
    ca_eur = float(ca_eur or 0.0)
    plafond = float(plafond)
    reste = max(0.0, plafond - ca_eur)
    pct = round((ca_eur / plafond) * 100.0, 2) if plafond else 0.0
    return dict(
        plafond_eur=plafond,
        ca_eur=_arrondi_eur(ca_eur),
        reste_eur=_arrondi_eur(reste),
        progression_pct=pct,
        depasse=ca_eur > plafond + 1e-9,
    )


def calculer_fiscalite(
    root=None,
    operations=None,
    periode=None,
    acre=False,
    versement_liberatoire=False,
    maintenant=None,
    taux_urssaf=None,
    cfg=None,
):
    """Calcule CA encaissé, URSSAF, bénéfice net-net et plafonds."""
    acre = _vrai(acre)
    versement_liberatoire = _vrai(versement_liberatoire)
    taux = resoudre_taux_urssaf(root=root, cfg=cfg, taux=taux_urssaf)
    debut, fin, label = resoudre_periode(periode, maintenant=maintenant)
    lignes = [
        op
        for op in charger_operations(root, operations)
        if _est_vendue(op) and _dans_periode(op, debut, fin)
    ]
    # Vendu sans prix saisi : à compléter, pas une perte (même règle que la page Rentabilité).
    sans_prix = [op for op in lignes if not _prix_connu(op)]
    lignes = [op for op in lignes if _prix_connu(op)]
    totaux = _vide_totaux()
    par_mois = {}
    par_niche = {n: _vide_totaux() for n in NICHES}
    for op in lignes:
        _ajouter(totaux, op, taux)
        mois = _mois_de(op)
        par_mois.setdefault(mois, _vide_totaux())
        _ajouter(par_mois[mois], op, taux)
        niche = niche_fiscale(op)
        _ajouter(par_niche[niche], op, taux)

    resume = _finaliser(
        totaux, acre=acre, versement_liberatoire=versement_liberatoire, taux=taux
    )

    # Plafonds : CA de l'année civile de la période (ou année en cours).
    dt = maintenant_paris(maintenant)
    annee_plafond = dt.year
    if label not in ("tout",) and label[:4].isdigit():
        annee_plafond = int(label[:4])
    debut_an, fin_an, _ = resoudre_periode(str(annee_plafond), maintenant=maintenant)
    ca_annuel_cts = 0
    for op in charger_operations(root, operations):
        if _est_vendue(op) and _dans_periode(op, debut_an, fin_an):
            ca_annuel_cts += ca_cts(op)
    ca_annuel_eur = _eur(ca_annuel_cts)

    ventilation_mois = []
    for mois in sorted(par_mois):
        fiche = _finaliser(
            par_mois[mois],
            acre=acre,
            versement_liberatoire=versement_liberatoire,
            taux=taux,
        )
        fiche["mois"] = mois
        ventilation_mois.append(fiche)
    ventilation_niche = []
    for niche in NICHES:
        fiche = _finaliser(
            par_niche[niche],
            acre=acre,
            versement_liberatoire=versement_liberatoire,
            taux=taux,
        )
        fiche["niche"] = niche
        ventilation_niche.append(fiche)

    return dict(
        ok=True,
        regime="micro-BIC achat-revente",
        periode=label,
        periode_demandee=str(periode or "tout"),
        annee_plafonds=annee_plafond,
        nb_ventes_sans_prix=len(sans_prix),
        **resume,
        ca_annuel_cts=ca_annuel_cts,
        ca_annuel_eur=ca_annuel_eur,
        plafond_micro_bic=_plafond(
            ca_annuel_eur, PLAFOND_MICRO_BIC_EUR if annee_plafond >= 2026 else PLAFOND_MICRO_BIC_AVANT_2026_EUR
        ),
        seuil_franchise_tva=_plafond(ca_annuel_eur, SEUIL_FRANCHISE_TVA_EUR),
        par_mois=ventilation_mois,
        par_niche=ventilation_niche,
        taux_urssaf=taux,
        taux_urssaf_pct=round(taux * 100.0, 4),
        mention_marge_urssaf=(
            "Marge avant URSSAF (taux à 0 % — à configurer)"
            if float(taux) <= 0
            else "Marge nette après cotisations URSSAF"
        ),
        urssaf_a_configurer=float(taux) <= 0,
        taux_configurable=True,
        taux_standard=taux,
        taux_acre=taux,
        taux_versement_liberatoire=TAUX_VERSEMENT_LIBERATOIRE,
        reperes_taux=dict(standard=TAUX_COTISATIONS, acre=TAUX_ACRE),
        genere_at=maintenant_paris(maintenant).isoformat(),
        fuseau="Europe/Paris",
    )


def payload_resume(root, query=None, cfg=None, operations=None, maintenant=None):
    query = query or {}
    cfg = cfg or {}
    resultat = calculer_fiscalite(
        root=root,
        operations=operations,
        periode=query.get("periode"),
        acre=query.get("acre", 0),
        versement_liberatoire=query.get("vl", query.get("versement_liberatoire", 0)),
        maintenant=maintenant,
        taux_urssaf=query.get("taux", query.get("taux_urssaf")),
        cfg=cfg,
    )
    resultat["dry_run"] = bool(cfg.get("dry_run", True))
    resultat["source_annonces"] = str(cfg.get("source_annonces", "dossier"))
    resultat["autocop"] = bool(cfg.get("autocop", False))
    return resultat


def cellule_csv(valeur):
    """Neutralise l'injection de formule CSV (Excel / LibreOffice)."""
    if valeur is None:
        return ""
    if isinstance(valeur, bool):
        return "1" if valeur else "0"
    if isinstance(valeur, int) and not isinstance(valeur, bool):
        return str(valeur)
    if isinstance(valeur, float):
        return f"{valeur:.2f}"
    texte = str(valeur).replace("\x00", "")
    if texte[:1] in _FORMULE_CSV:
        return "'" + texte
    return texte


def _taux_csv(taux):
    """Taux exact pour le CSV : 4 décimales au moins, 6 au plus (précision du réglage).

    6,25 % s'écrit 0.0625 et non 0.062 ; 6,2 % s'écrit 0.0620 et 12,3 % 0.1230.
    """
    valeur = float(taux)
    for decimales in (4, 5, 6):
        texte = f"{valeur:.{decimales}f}"
        if float(texte) == valeur:
            return texte
    return texte


def exporter_declaration_urssaf_csv(
    root=None,
    operations=None,
    periode=None,
    acre=False,
    versement_liberatoire=False,
    maintenant=None,
    taux_urssaf=None,
    cfg=None,
):
    """CSV UTF-8 BOM, séparateur « ; », prêt pour Excel Windows."""
    resume = calculer_fiscalite(
        root=root,
        operations=operations,
        periode=periode if periode not in (None, "") else "mois",
        acre=acre,
        versement_liberatoire=versement_liberatoire,
        maintenant=maintenant,
        taux_urssaf=taux_urssaf,
        cfg=cfg,
    )
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    writer.writerow(
        [
            "periode",
            "ventilation",
            "cle",
            "nb_ventes",
            "ca_encaisse_eur",
            "taux_cotisations",
            "cotisations_eur",
            "versement_liberatoire_eur",
            "total_urssaf_eur",
            "cout_achat_eur",
            "cout_pieces_eur",
            "frais_port_emballage_eur",
            "benefice_net_net_eur",
            "marge_nette_pct",
            "regime",
        ]
    )

    def _ligne(ventilation, cle, fiche):
        writer.writerow(
            [
                cellule_csv(resume["periode"]),
                cellule_csv(ventilation),
                cellule_csv(cle),
                cellule_csv(fiche.get("nb_ventes") or 0),
                cellule_csv(fiche.get("ca_encaisse_eur") or 0.0),
                cellule_csv(
                    _taux_csv(
                        fiche["taux_cotisations"]
                        if fiche.get("taux_cotisations") is not None
                        else resume["taux_cotisations"]
                    )
                ),
                cellule_csv(fiche.get("cotisations_eur") or 0.0),
                cellule_csv(fiche.get("versement_liberatoire_eur") or 0.0),
                cellule_csv(fiche.get("total_urssaf_eur") or 0.0),
                cellule_csv(fiche.get("cout_achat_eur") or 0.0),
                cellule_csv(fiche.get("cout_pieces_eur") or 0.0),
                cellule_csv(fiche.get("frais_port_emballage_eur") or 0.0),
                cellule_csv(fiche.get("benefice_net_net_eur") or 0.0),
                cellule_csv(fiche.get("marge_nette_pct") or 0.0),
                cellule_csv(resume["regime"]),
            ]
        )

    _ligne("total", resume["periode"], resume)
    for fiche in resume.get("par_mois") or []:
        _ligne("mois", fiche.get("mois"), fiche)
    for fiche in resume.get("par_niche") or []:
        _ligne("niche", fiche.get("niche"), fiche)
    writer.writerow(
        [
            cellule_csv(resume["periode"]),
            "plafond",
            "micro_bic_marchandises",
            "",
            cellule_csv(resume["ca_annuel_eur"]),
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            cellule_csv(resume["plafond_micro_bic"]["reste_eur"]),
            cellule_csv(resume["plafond_micro_bic"]["progression_pct"]),
            cellule_csv(
                "plafond %d EUR" % int(round(resume["plafond_micro_bic"]["plafond_eur"]))
            ),
        ]
    )
    writer.writerow(
        [
            cellule_csv(resume["periode"]),
            "plafond",
            "franchise_tva",
            "",
            cellule_csv(resume["ca_annuel_eur"]),
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            cellule_csv(resume["seuil_franchise_tva"]["reste_eur"]),
            cellule_csv(resume["seuil_franchise_tva"]["progression_pct"]),
            cellule_csv("seuil 85000 EUR"),
        ]
    )
    return BOM_UTF8 + buf.getvalue().encode("utf-8")


def declaration_csv_depuis_query(
    root, query=None, operations=None, maintenant=None, cfg=None
):
    query = query or {}
    periode = query.get("periode")
    if periode in (None, ""):
        periode = "mois"
    return exporter_declaration_urssaf_csv(
        root=root,
        operations=operations,
        periode=periode,
        acre=query.get("acre", 0),
        versement_liberatoire=query.get("vl", query.get("versement_liberatoire", 0)),
        maintenant=maintenant,
        taux_urssaf=query.get("taux", query.get("taux_urssaf")),
        cfg=cfg,
    )
