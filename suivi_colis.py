"""Suivi colis multi-transporteurs (entrants et sortants) pour Vinted France.

Génère les URL officielles de suivi, persiste en JSON atomique et détecte
les retards (non déposé, transit long, trop longtemps en point relais).
Aucun appel réseau, aucun secret. Fuseau Europe/Paris avec repli Windows
sans tzdata (``securite_vinted.FUSEAU``).
"""
from __future__ import annotations

import re
import threading
import uuid
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from fichiers import ecrire_json, lire_json
from securite_vinted import FUSEAU

FICHIER_DEFAUT = Path("simulation") / "suivi_colis.json"

TRANSPORTEURS = (
    "mondial_relay",
    "vinted_go",
    "chronopost_shop2shop",
    "colissimo",
    "relais_colis",
    "autre",
)
STATUTS = (
    "etiquette_creee",
    "depose",
    "en_transit",
    "disponible_relais",
    "livre",
    "litige",
    "retour",
)
SENS = ("entrant", "sortant")
STATUTS_ACTIFS = frozenset(
    ("etiquette_creee", "depose", "en_transit", "disponible_relais", "litige")
)

HEURES_NON_DEPOSE = 48
JOURS_TRANSIT = 7
JOURS_RELAIS = 5

_ALIAS_TRANSPORTEUR = {
    "mondial_relay": "mondial_relay",
    "mondialrelay": "mondial_relay",
    "mondial relay": "mondial_relay",
    "mondial-relay": "mondial_relay",
    "mr": "mondial_relay",
    "vinted_go": "vinted_go",
    "vintedgo": "vinted_go",
    "vinted go": "vinted_go",
    "vinted-go": "vinted_go",
    "chronopost_shop2shop": "chronopost_shop2shop",
    "shop2shop": "chronopost_shop2shop",
    "shop2shop_chronopost": "chronopost_shop2shop",
    "chronopost": "chronopost_shop2shop",
    "chrono": "chronopost_shop2shop",
    "colissimo": "colissimo",
    "laposte": "colissimo",
    "la_poste": "colissimo",
    "la poste": "colissimo",
    "relais_colis": "relais_colis",
    "relaiscolis": "relais_colis",
    "relais colis": "relais_colis",
    "autre": "autre",
    "other": "autre",
}

_ALIAS_STATUT = {
    "etiquette_creee": "etiquette_creee",
    "etiquette": "etiquette_creee",
    "label": "etiquette_creee",
    "cree": "etiquette_creee",
    "depose": "depose",
    "déposé": "depose",
    "deposé": "depose",
    "en_transit": "en_transit",
    "transit": "en_transit",
    "en_chemin": "en_transit",
    "disponible_relais": "disponible_relais",
    "relais": "disponible_relais",
    "disponible": "disponible_relais",
    "livre": "livre",
    "livré": "livre",
    "livreé": "livre",
    "litige": "litige",
    "retour": "retour",
}

# URL officielles de suivi (pages transporteur, numéro injecté après nettoyage).
_URLS = {
    "mondial_relay": "https://www.mondialrelay.fr/suivi-de-colis/?numeroExpedition={num}",
    "vinted_go": "https://www.vintedgo.com/fr/tracking/{num}",
    "chronopost_shop2shop": "https://www.chronoshop2shop.fr/tracking/#/numlt/{num}",
    "colissimo": "https://www.laposte.fr/outils/suivre-vos-envois?code={num}",
    "relais_colis": "https://www.relaiscolis.com/colis/suivre?num_colis={num}",
    "autre": "",
}

_NUMERO_OK = re.compile(r"^[A-Z0-9]{6,32}$")
_PATTERNS = {
    "mondial_relay": re.compile(r"^\d{8,12}$"),
    "vinted_go": re.compile(r"^[A-Z0-9]{8,32}$"),
    "chronopost_shop2shop": re.compile(r"^[A-Z]{2}\d{9}[A-Z]{2}$"),
    "colissimo": re.compile(r"^[A-Z0-9]{11,15}$"),
    "relais_colis": re.compile(r"^[A-Z0-9]{10,16}$"),
    "autre": _NUMERO_OK,
}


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


def _iso(maintenant=None):
    return maintenant_paris(maintenant).isoformat()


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
        for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%Y-%m-%d %H:%M:%S"):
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


def normaliser_transporteur(valeur):
    brut = str(valeur or "autre").strip().lower().replace("-", "_")
    brut_espace = " ".join(str(valeur or "autre").strip().lower().replace("_", " ").split())
    if brut in _ALIAS_TRANSPORTEUR:
        return _ALIAS_TRANSPORTEUR[brut]
    if brut_espace in _ALIAS_TRANSPORTEUR:
        return _ALIAS_TRANSPORTEUR[brut_espace]
    compact = brut.replace("_", "").replace(" ", "")
    if compact in _ALIAS_TRANSPORTEUR:
        return _ALIAS_TRANSPORTEUR[compact]
    raise ValueError("Transporteur inconnu")


def normaliser_statut(valeur, defaut="etiquette_creee"):
    if valeur in (None, ""):
        return defaut
    brut = str(valeur).strip().lower().replace("-", "_").replace(" ", "_")
    if brut in STATUTS:
        return brut
    if brut in _ALIAS_STATUT:
        return _ALIAS_STATUT[brut]
    raise ValueError("Statut colis inconnu")


def normaliser_sens(valeur, defaut="entrant"):
    if valeur in (None, ""):
        return defaut
    brut = str(valeur).strip().lower()
    if brut in ("entrant", "achat", "in", "entree", "entrée"):
        return "entrant"
    if brut in ("sortant", "vente", "out", "sortie"):
        return "sortant"
    raise ValueError("Sens colis inconnu (entrant/sortant)")


def nettoyer_numero(numero, transporteur=None):
    """Nettoyage strict : alphanumérique, sans injection d'URL ni de formule."""
    texte = str(numero or "").strip().upper()
    texte = texte.replace(" ", "").replace("-", "").replace(".", "")
    if not texte:
        raise ValueError("Numéro de suivi requis")
    if any(c in texte for c in "/\\?&=#%+<>\"'`|;$(){}[]"):
        raise ValueError("Numéro de suivi invalide")
    if not _NUMERO_OK.fullmatch(texte):
        raise ValueError("Numéro de suivi invalide")
    if transporteur:
        motif = _PATTERNS.get(transporteur, _NUMERO_OK)
        if not motif.fullmatch(texte):
            raise ValueError("Numéro de suivi incompatible avec le transporteur")
    return texte


def url_suivi(transporteur, numero):
    """URL officielle de suivi, ou chaîne vide pour « autre »."""
    transp = normaliser_transporteur(transporteur)
    propre = nettoyer_numero(numero, transp)
    modele = _URLS.get(transp) or ""
    if not modele:
        return ""
    return modele.format(num=quote(propre, safe=""))


def chemin_stockage(root=None, chemin=None):
    if chemin:
        return Path(chemin)
    if root is None:
        return FICHIER_DEFAUT
    return Path(root) / FICHIER_DEFAUT


def _vide():
    return {"version": 1, "colis": []}


_VERROU = threading.Lock()


class ColisIntrouvable(ValueError):
    code_http = 404


class FichierColisIllisible(ValueError):
    code_http = 409


def _stock_pour_ecrire(root, chemin):
    """Stock à fusionner ; un fichier existant mais illisible n'est jamais remplacé."""
    cible = chemin_stockage(root, chemin)
    if cible.is_file() and cible.stat().st_size:
        try:
            data = lire_json(cible)
        except (OSError, ValueError, TypeError) as exc:
            raise FichierColisIllisible(cible.name + " illisible, rien n'a été enregistré") from exc
        if not isinstance(data, dict) or not isinstance(data.get("colis"), list):
            raise FichierColisIllisible(cible.name + " illisible, rien n'a été enregistré")
    try:
        return charger_colis(root, chemin)
    except (OSError, ValueError, TypeError) as exc:
        raise FichierColisIllisible(cible.name + " illisible, rien n'a été enregistré") from exc


def charger_colis(root=None, chemin=None):
    cible = chemin_stockage(root, chemin)
    if not cible.is_file():
        return _vide()
    try:
        data = lire_json(cible)
    except FileNotFoundError:
        return _vide()
    except (OSError, ValueError, TypeError):
        return _vide()
    if not isinstance(data, dict):
        return _vide()
    colis = data.get("colis")
    if not isinstance(colis, list):
        colis = []
    propres = [c for c in colis if isinstance(c, dict)]
    return {"version": int(data.get("version") or 1), "colis": propres}


def sauver_colis(data, root=None, chemin=None):
    cible = chemin_stockage(root, chemin)
    cible.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "colis": list((data or {}).get("colis") or []),
    }
    ecrire_json(cible, payload, indent=2)
    return payload


def _texte(valeur, maxi=180):
    return " ".join(str(valeur or "").split())[:maxi]


def valider_colis(data, partiel=False):
    if not isinstance(data, dict):
        raise ValueError("Colis invalide")
    out = {}
    if data.get("id") not in (None, ""):
        ident = _texte(data.get("id"), 64)
        if not ident or any(c in ident for c in "/\\"):
            raise ValueError("Identifiant colis invalide")
        out["id"] = ident
    if not partiel or "transporteur" in data:
        out["transporteur"] = normaliser_transporteur(data.get("transporteur") or "autre")
    if not partiel or "numero" in data or "numero_suivi" in data:
        transp = out.get("transporteur")
        numero = data.get("numero", data.get("numero_suivi"))
        out["numero"] = nettoyer_numero(numero, transp)
    if not partiel or "sens" in data:
        out["sens"] = normaliser_sens(data.get("sens") or "entrant")
    if not partiel or "statut" in data:
        out["statut"] = normaliser_statut(data.get("statut") or "etiquette_creee")
    if "titre" in data or not partiel:
        out["titre"] = _texte(data.get("titre") or data.get("libelle") or "", 180)
    if "niche" in data or not partiel:
        out["niche"] = _texte(data.get("niche") or "", 40)
    if "point_relais" in data or "relais" in data or not partiel:
        out["point_relais"] = _texte(data.get("point_relais") or data.get("relais") or "", 180)
    if "deal_id" in data:
        try:
            out["deal_id"] = int(data.get("deal_id"))
        except (TypeError, ValueError, OverflowError):
            raise ValueError("deal_id invalide") from None
    if "notes" in data:
        out["notes"] = _texte(data.get("notes") or "", 400)
    return out


def enregistrer_colis(data, root=None, chemin=None, maintenant=None):
    """Ajoute ou met à jour un colis. Lecture, fusion et écriture sous verrou."""
    with _VERROU:
        return _enregistrer_colis(data, root, chemin, maintenant)


def _enregistrer_colis(data, root=None, chemin=None, maintenant=None):
    """Écriture JSON atomique ; à appeler sous ``_VERROU``."""
    stock = _stock_pour_ecrire(root, chemin)
    existants = list(stock.get("colis") or [])
    ident = str((data or {}).get("id") or "").strip()
    actuel = None
    index = None
    if ident:
        for i, item in enumerate(existants):
            if str(item.get("id") or "") == ident:
                actuel = item
                index = i
                break
        if actuel is None:
            raise ColisIntrouvable("Colis introuvable")
        propre = valider_colis(data, partiel=True)
    else:
        propre = valider_colis(data, partiel=False)
        for i, item in enumerate(existants):
            if (
                item.get("transporteur") == propre.get("transporteur")
                and item.get("numero") == propre.get("numero")
                and item.get("sens") == propre.get("sens")
            ):
                actuel = item
                index = i
                break
        if actuel is not None:
            fusion = dict(actuel)
            fusion.update({k: v for k, v in propre.items() if v not in (None, "") or k == "titre"})
            propre = valider_colis(fusion, partiel=False)
            propre["id"] = actuel.get("id")

    maintenant_dt = maintenant_paris(maintenant)
    iso = maintenant_dt.isoformat()
    if actuel is None:
        fiche = dict(propre)
        fiche["id"] = propre.get("id") or uuid.uuid4().hex[:12]
        fiche["url_suivi"] = url_suivi(fiche["transporteur"], fiche["numero"])
        fiche["cree_at"] = iso
        fiche["maj_at"] = iso
        fiche["statut_depuis"] = iso
        existants.append(fiche)
    else:
        fiche = dict(actuel)
        ancien_statut = fiche.get("statut")
        fiche.update(propre)
        if "transporteur" in fiche and "numero" in fiche:
            fiche["numero"] = nettoyer_numero(fiche["numero"], fiche["transporteur"])
            fiche["url_suivi"] = url_suivi(fiche["transporteur"], fiche["numero"])
        fiche["maj_at"] = iso
        if fiche.get("statut") != ancien_statut:
            fiche["statut_depuis"] = iso
        elif not fiche.get("statut_depuis"):
            fiche["statut_depuis"] = fiche.get("cree_at") or iso
        existants[index] = fiche
    stock["colis"] = existants
    sauver_colis(stock, root, chemin)
    return enrichir_colis(fiche, maintenant=maintenant)


def _heures_depuis(colis, maintenant):
    ts = _ts(colis.get("statut_depuis") or colis.get("maj_at") or colis.get("cree_at"))
    if ts is None:
        return 0.0
    delta = maintenant_paris(maintenant).timestamp() - ts
    return max(0.0, delta / 3600.0)


def alertes_colis(colis, maintenant=None):
    """Anomalies de délai pour un colis encore actif."""
    colis = colis or {}
    statut = str(colis.get("statut") or "")
    heures = _heures_depuis(colis, maintenant)
    jours = heures / 24.0
    alertes = []
    if statut == "etiquette_creee" and heures > HEURES_NON_DEPOSE:
        alertes.append(
            dict(
                type="non_depose",
                gravite="haute",
                message=(
                    "Colis non déposé depuis plus de 48 h — déposer le colis "
                    "ou relancer l'acheteur / le vendeur."
                ),
                heures=round(heures, 2),
            )
        )
    if statut in ("depose", "en_transit") and jours > JOURS_TRANSIT:
        alertes.append(
            dict(
                type="transit_long",
                gravite="haute",
                message="Colis en transit depuis plus de 7 jours — vérifier le suivi transporteur.",
                jours=round(jours, 2),
            )
        )
    if statut == "disponible_relais" and jours > JOURS_RELAIS:
        alertes.append(
            dict(
                type="relais_trop_long",
                gravite="critique",
                message=(
                    "Colis disponible en point relais depuis plus de 5 jours — "
                    "risque de retour à l'expéditeur."
                ),
                jours=round(jours, 2),
            )
        )
    return alertes


def enrichir_colis(colis, maintenant=None):
    fiche = dict(colis or {})
    try:
        if fiche.get("transporteur") and fiche.get("numero"):
            fiche["url_suivi"] = url_suivi(fiche["transporteur"], fiche["numero"])
    except ValueError:
        fiche.setdefault("url_suivi", "")
    fiche["alertes"] = alertes_colis(fiche, maintenant=maintenant)
    fiche["actif"] = str(fiche.get("statut") or "") in STATUTS_ACTIFS
    fiche["heures_statut"] = round(_heures_depuis(fiche, maintenant), 2)
    return fiche


def lister_suivi(root=None, chemin=None, maintenant=None, actifs_seulement=False):
    stock = charger_colis(root, chemin)
    fiches = [enrichir_colis(c, maintenant=maintenant) for c in stock.get("colis") or []]
    if actifs_seulement:
        fiches = [c for c in fiches if c.get("actif")]
    fiches.sort(key=lambda c: (0 if c.get("alertes") else 1, str(c.get("maj_at") or "")), reverse=False)
    compteurs = {s: 0 for s in STATUTS}
    par_sens = {s: 0 for s in SENS}
    par_transporteur = {t: 0 for t in TRANSPORTEURS}
    alertes = []
    for fiche in fiches:
        statut = fiche.get("statut")
        if statut in compteurs:
            compteurs[statut] += 1
        sens = fiche.get("sens")
        if sens in par_sens:
            par_sens[sens] += 1
        transp = fiche.get("transporteur")
        if transp in par_transporteur:
            par_transporteur[transp] += 1
        for alerte in fiche.get("alertes") or []:
            alertes.append(
                dict(
                    alerte,
                    id=fiche.get("id"),
                    numero=fiche.get("numero"),
                    transporteur=fiche.get("transporteur"),
                    statut=fiche.get("statut"),
                    sens=fiche.get("sens"),
                    url_suivi=fiche.get("url_suivi") or "",
                    titre=fiche.get("titre") or "",
                )
            )
    actifs = [c for c in fiches if c.get("actif")]
    return dict(
        ok=True,
        colis=fiches,
        nb=len(fiches),
        nb_actifs=len(actifs),
        compteurs=compteurs,
        par_sens=par_sens,
        par_transporteur=par_transporteur,
        alertes=alertes,
        nb_alertes=len(alertes),
        fuseau="Europe/Paris",
        fichier=str(chemin_stockage(root, chemin)),
    )


def payload_suivi(root, cfg=None, query=None, chemin=None, maintenant=None):
    cfg = cfg or {}
    query = query or {}
    actifs = str(query.get("actifs") or "").strip().lower() in ("1", "true", "oui")
    payload = lister_suivi(root, chemin=chemin, maintenant=maintenant, actifs_seulement=actifs)
    payload["dry_run"] = bool(cfg.get("dry_run", True))
    payload["source_annonces"] = str(cfg.get("source_annonces", "dossier"))
    payload["autocop"] = bool(cfg.get("autocop", False))
    return payload
