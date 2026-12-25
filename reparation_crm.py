"""Onglet Réparation du CRM : téléphones à réparer, coût, temps, risque, bénéfice.

Réutilise les barèmes pièces (`couts_reparation`), la détection de pannes
(`filtre_iphone`), le stock de pièces (`stock_pieces`), les diagnostics
iPhone et le taux URSSAF configurable (défaut 0 %). Aucun secret, aucun
appel réseau. Bases absentes ou vides : listes vides, jamais d'exception.
"""
from __future__ import annotations

import json
import math
import os
import re
from functools import lru_cache
from pathlib import Path

import couts_reparation
import filtre_iphone
from fiscalite_resell import TAUX_URSSAF_DEFAUT, resoudre_taux_urssaf, valider_taux_urssaf

_CACHE_ANALYSE = {}
_CACHE_ANALYSE_MAX = 4096
_FLAGS_VENDEUR = frozenset({"vendeur_suspect", "vendeur_scoring"})

SOURCES = ("tout", "annonces", "stock")
NIVEAUX_RISQUE = ("faible", "moyen", "eleve")
TRIS = ("benefice_net", "euro_heure", "risque", "cout_total")
STATUTS_HISTORIQUE = frozenset({"vendu", "annule"})
STATUTS_ATELIER = frozenset({"achete", "en_transit", "recu", "en_reparation", "en_vente"})

MINUTES_DIAGNOSTIC = 15
MINUTES_PANNE = {
    "ecran_casse": 35,
    "batterie_faible": 25,
    "dos_casse": 50,
    "connecteur_charge": 30,
    "camera_hs": 25,
    "face_id_hs": 45,
    "micro_hp_hs": 20,
    "ecran_non_officiel": 20,
    "cosmetique": 15,
    "pour_pieces": 40,
}

LIBELLES_PANNES = {
    "ecran_casse": "Écran cassé",
    "batterie_faible": "Batterie faible",
    "dos_casse": "Dos / vitre arrière",
    "connecteur_charge": "Connecteur de charge",
    "camera_hs": "Caméra HS",
    "face_id_hs": "Face ID HS",
    "micro_hp_hs": "Micro / haut-parleur HS",
    "ecran_non_officiel": "Écran non officiel",
    "cosmetique": "Cosmétique / châssis",
    "pour_pieces": "Pour pièces / panne non précisée",
}

_ALIAS_PANNE = {
    "ecran_casse": "ecran_casse",
    "ecran": "ecran_casse",
    "écran": "ecran_casse",
    "ecran casse": "ecran_casse",
    "batterie_faible": "batterie_faible",
    "batterie": "batterie_faible",
    "dos_casse": "dos_casse",
    "dos": "dos_casse",
    "vitre_arriere": "dos_casse",
    "vitre arriere": "dos_casse",
    "connecteur_charge": "connecteur_charge",
    "connecteur": "connecteur_charge",
    "charge": "connecteur_charge",
    "camera_hs": "camera_hs",
    "camera": "camera_hs",
    "caméra": "camera_hs",
    "face_id_hs": "face_id_hs",
    "face_id": "face_id_hs",
    "face id": "face_id_hs",
    "micro_hp_hs": "micro_hp_hs",
    "micro": "micro_hp_hs",
    "hp": "micro_hp_hs",
    "haut-parleur": "micro_hp_hs",
    "ecran_non_officiel": "ecran_non_officiel",
    "cosmetique": "cosmetique",
    "cosmétique": "cosmetique",
    "pour_pieces": "pour_pieces",
    "pour pieces": "pour_pieces",
}

_DIAG_VERS_PANNE = {
    "face_id": "face_id_hs",
    "ecran_tactile": "ecran_casse",
    "cameras": "camera_hs",
    "micros_hp": "micro_hp_hs",
    "charge_port": "connecteur_charge",
    "batterie_ok": "batterie_faible",
}

_FLAGS_CARTE = frozenset(
    {"carte_mere", "bootloop", "ne_demarre_plus", "oxyde", "court_circuit"}
)
_FLAGS_ICLOUD = frozenset(
    {"icloud", "activation", "compte_apple", "mdm", "code_oublie"}
)
_FLAGS_VOL = frozenset({"simlock", "blacklist", "vole"})

_ICLOUD_OK = re.compile(
    r"\b(?:icloud (?:debloque|ok|clean|off)|sans icloud|pas bloque(?:e)?(?:\s+icloud)?|"
    r"fmi (?:off|desactive)|localiser desactive)\b"
)
_ICLOUD_BLOQUE = re.compile(
    r"\b(?:(?:bloque(?:e)?|verrouill\w*)\s+(?:icloud|fmi|compte apple)|"
    r"(?:icloud|fmi|compte apple)\s+(?:bloque(?:e)?|verrouill\w*|lock)|"
    r"activation lock|compte apple bloque)\b"
)
_ICLOUD_INCONNU = re.compile(r"\b(?:icloud|fmi)\s+(?:inconnu|inconnue|\?)\b")
_CHASSIS = re.compile(r"\b(?:chassis tordu|chassis plie|chassis abime|cadre tordu)\b")
_DDR5 = re.compile(r"\bddr\s*5\b|\bram\b|\bbarrette\b")
_LIMITE_DEFAUT = 80
_LIMITE_MAX = 200


def _nombre(valeur, defaut=None):
    if valeur in (None, ""):
        return defaut
    if isinstance(valeur, bool):
        return defaut
    try:
        n = float(str(valeur).strip().replace(",", ".").replace("€", "").replace(" ", ""))
    except (TypeError, ValueError):
        return defaut
    return n if math.isfinite(n) else defaut


def _arrondi(valeur, decimales=2):
    return round(float(valeur or 0.0), decimales)


def _vrai(valeur):
    if isinstance(valeur, bool):
        return valeur
    if valeur in (None, "", 0, "0"):
        return False
    return str(valeur).strip().lower() in ("1", "true", "oui", "yes", "vrai", "ok")


def normaliser_panne(valeur):
    brut = str(valeur or "").strip().lower().replace("-", "_")
    if brut in MINUTES_PANNE:
        return brut
    espace = " ".join(brut.replace("_", " ").split())
    if brut in _ALIAS_PANNE:
        return _ALIAS_PANNE[brut]
    if espace in _ALIAS_PANNE:
        return _ALIAS_PANNE[espace]
    return ""


def normaliser_pannes(valeurs):
    if valeurs in (None, ""):
        return []
    if isinstance(valeurs, str):
        valeurs = [p.strip() for p in valeurs.split(",") if p.strip()]
    if not isinstance(valeurs, (list, tuple)):
        raise ValueError("defauts doit être une liste")
    vus = []
    for brut in list(valeurs)[:20]:
        cle = normaliser_panne(brut)
        if not cle:
            raise ValueError(f"Panne inconnue : {brut!r}")
        if cle not in vus:
            vus.append(cle)
    return vus


def _texte_item(item):
    item = item or {}
    morceaux = [
        item.get("titre"),
        item.get("description"),
        item.get("notes"),
        item.get("raison"),
        item.get("etat"),
    ]
    return " ".join(str(x) for x in morceaux if x)


# « Coque iPhone 13 » n'est pas un téléphone ; « iPhone 13 cassé + coque » en est un.
_ACCESSOIRE_TITRE = re.compile(
    r"^(?:(?!iphone).)*\b(?:coque|etui|verre trempe|protection ecran|film protection|chargeur|cable)\b.*iphone"
)


def est_ddr5(item):
    niche = str((item or {}).get("niche") or "").strip().lower()
    texte = filtre_iphone.normaliser(_texte_item(item))
    if niche in ("ddr5", "ram", "ram_ddr5"):
        # Anciennes lignes : un iPhone refusé était noté niche=ddr5 par défaut.
        # Sans mention DDR5 et avec un modèle iPhone lu, c'est un téléphone.
        return bool(_DDR5.search(texte)) or not filtre_iphone.detecter_modele(texte)
    if filtre_iphone.detecter_modele(texte):
        return False
    return bool(_DDR5.search(texte))


def detecter_modele_item(item):
    item = item or {}
    for cle in ("modele", "modele_iphone"):
        brut = item.get(cle)
        if brut:
            try:
                return couts_reparation.normaliser_modele(brut)
            except ValueError:
                pass
    return filtre_iphone.detecter_modele(_texte_item(item))


def est_telephone(item):
    if est_ddr5(item):
        return False
    if _ACCESSOIRE_TITRE.search(filtre_iphone.normaliser((item or {}).get("titre") or "")):
        return False
    niche = str((item or {}).get("niche") or "").strip().lower()
    if niche == "iphone":
        return True
    return bool(detecter_modele_item(item))


def _icloud_statut(texte, flags):
    flags = set(flags or [])
    t = filtre_iphone.normaliser(texte)
    if _ICLOUD_OK.search(t):
        return "ok"
    if _ICLOUD_INCONNU.search(t):
        return "inconnu"
    if _ICLOUD_BLOQUE.search(t) or (flags & _FLAGS_ICLOUD and re.search(r"\b(?:bloque|verrouill|lock)\b", t)):
        return "bloque"
    if flags & {"activation", "compte_apple", "mdm", "code_oublie"}:
        return "bloque"
    if "icloud" in t or "fmi" in t or flags & _FLAGS_ICLOUD:
        return "inconnu"
    return "inconnu"


def _pannes_depuis_diagnostic(diag):
    pannes = []
    points = (diag or {}).get("points") or (diag or {}).get("controles") or {}
    if isinstance(points, dict):
        for cle, panne in _DIAG_VERS_PANNE.items():
            val = points.get(cle)
            if val in (False, 0, "0", "ko", "hs", "fail", "non"):
                pannes.append(panne)
        if points.get("icloud_off") in (False, 0, "0", "ko", "hs", "fail", "non"):
            pannes.append("icloud")
    for brut in (diag or {}).get("defauts") or []:
        cle = normaliser_panne(brut)
        if cle:
            pannes.append(cle)
    sante = (diag or {}).get("batterie_pct")
    try:
        if sante is not None and float(sante) < 80:
            pannes.append("batterie_faible")
    except (TypeError, ValueError):
        pass
    vus = []
    for p in pannes:
        if p not in vus:
            vus.append(p)
    return vus


def _stock_pieces_index(root):
    try:
        from stock_pieces import charger_stock

        data = charger_stock(root)
    except Exception:
        return {}
    articles = data.get("articles") if isinstance(data, dict) else {}
    if not isinstance(articles, dict):
        return {}
    index = {}
    for cle, fiche in articles.items():
        if not isinstance(fiche, dict):
            continue
        modele = fiche.get("modele")
        piece = fiche.get("piece")
        if not modele or not piece:
            if isinstance(cle, str) and "|" in cle:
                modele, piece = cle.split("|", 1)
            else:
                continue
        try:
            qte = int(fiche.get("quantite") or 0)
        except (TypeError, ValueError):
            qte = 0
        index[(str(modele), str(piece))] = max(0, qte)
    return index


@lru_cache(maxsize=32)
def _type_ecran(modele):
    try:
        from stock_pieces import type_ecran

        return type_ecran(modele)
    except Exception:
        return "ecran_lcd" if modele == "iPhone 11" else "ecran_oled"


def _piece_pour_panne(modele, panne):
    if panne == "ecran_casse":
        return _type_ecran(modele)
    return {
        "batterie_faible": "batterie",
        "dos_casse": "vitre_arriere",
        "connecteur_charge": "connecteur_charge",
        "camera_hs": "camera",
    }.get(panne)


def _detail_pieces(modele, pannes, stock_index):
    details = []
    rupture = False
    for panne in pannes:
        piece = _piece_pour_panne(modele, panne)
        if not piece:
            details.append(
                dict(
                    panne=panne,
                    libelle=LIBELLES_PANNES.get(panne, panne),
                    piece=None,
                    disponibilite="atelier",
                    quantite=None,
                )
            )
            continue
        qte = int((stock_index or {}).get((modele, piece), 0) or 0)
        dispo = "en_stock" if qte > 0 else "a_commander"
        if dispo == "a_commander":
            rupture = True
        details.append(
            dict(
                panne=panne,
                libelle=LIBELLES_PANNES.get(panne, panne),
                piece=piece,
                disponibilite=dispo,
                quantite=qte,
            )
        )
    return details, rupture


def _minutes(pannes):
    total = MINUTES_DIAGNOSTIC
    for panne in pannes or []:
        total += int(MINUTES_PANNE.get(panne) or 20)
    return total


def _niveau_risque(score):
    if score >= 65:
        return "eleve", "Élevé"
    if score >= 35:
        return "moyen", "Moyen"
    return "faible", "Faible"


def calculer_risque(
    *,
    pannes,
    flags,
    texte,
    pieces,
    prix_achat,
    prix_revente,
    benefice_net,
    piece_rupture,
):
    score = 8
    facteurs = []
    pannes = list(pannes or [])
    flags = list(flags or [])
    icloud = _icloud_statut(texte, flags)
    a_eviter = False

    if "face_id_hs" in pannes:
        score += 25
        facteurs.append("Face ID / TrueDepth à reprendre")
    carte = [f for f in flags if f in _FLAGS_CARTE]
    if carte:
        score += 40
        facteurs.append("Soupçon carte mère, oxydation ou téléphone qui ne démarre plus")
        a_eviter = True
    if icloud == "bloque":
        score += 50
        facteurs.append("iCloud / FMI bloqué")
        a_eviter = True
    elif icloud == "inconnu":
        score += 18
        facteurs.append("iCloud / FMI inconnu")
    if any(f in _FLAGS_VOL for f in flags):
        score += 45
        facteurs.append("Téléphone signalé volé, blacklisté ou simlock")
        a_eviter = True
    t = filtre_iphone.normaliser(texte)
    if _CHASSIS.search(t) or "cosmetique" in pannes:
        score += 12
        facteurs.append("Châssis tordu ou cosmétique lourde")
    if len(pannes) >= 3:
        score += 20
        facteurs.append("Cumul de 3 pannes ou plus")
    if piece_rupture:
        score += 12
        facteurs.append("Pièce en rupture de stock")
    if prix_revente and prix_achat and prix_achat >= 0.7 * prix_revente:
        score += 15
        facteurs.append("Prix d'achat élevé par rapport à la marge")
    if benefice_net is not None and benefice_net <= 0:
        score += 22
        facteurs.append("Non rentable après réparation")
        a_eviter = True
    if "pour_pieces" in pannes:
        score += 10
        facteurs.append("Vendu pour pièces ou panne non précisée")

    score = max(0, min(100, int(score)))
    if a_eviter:
        score = max(score, 70)
    niveau, libelle = _niveau_risque(score)
    if not facteurs:
        facteurs.append("Aucun facteur bloquant détecté")
    return dict(
        score_risque=score,
        niveau_risque=niveau,
        niveau_risque_libelle=libelle,
        facteurs_risque=facteurs,
        icloud=icloud,
        a_eviter=a_eviter,
    )


def calculer_fiche(
    *,
    modele,
    pannes,
    prix_achat,
    prix_revente=None,
    frais_annexes=None,
    texte="",
    flags=None,
    taux_urssaf=None,
    stock_index=None,
    stockage_go=0,
    source="simulateur",
    ident=None,
    titre="",
    statut="",
    url="",
    historique=False,
):
    """Calcule coût, temps, risque et bénéfice net d'un téléphone."""
    nom = couts_reparation.normaliser_modele(modele)
    pannes = normaliser_pannes(pannes)
    achat_inconnu = prix_achat in (None, "")
    achat = None if achat_inconnu else _nombre(prix_achat, None)
    if not achat_inconnu and (achat is None or achat < 0):
        raise ValueError("Prix d'achat invalide")
    stockage = int(stockage_go or 0) or filtre_iphone.detecter_stockage(texte or titre)
    cote_marche = _arrondi(filtre_iphone.prix_revente_conseille(nom, stockage))
    if prix_revente in (None, ""):
        # Décision sur la cote prudente ; la cote marché n'est qu'affichée.
        revente = filtre_iphone.prix_revente(nom, stockage)
    else:
        revente = _nombre(prix_revente, None)
        if revente is None or revente < 0:
            raise ValueError("Prix de revente invalide")
    if frais_annexes in (None, ""):
        if achat_inconnu:
            frais_vinted = None
            frais_port = float(couts_reparation.FRAIS_PORT)
            annexes = _arrondi(frais_port)
        else:
            frais_vinted = _arrondi(
                achat * couts_reparation.FRAIS_VINTED_PCT / 100.0
                + couts_reparation.FRAIS_VINTED_FIXE
            )
            frais_port = float(couts_reparation.FRAIS_PORT)
            annexes = _arrondi(frais_vinted + frais_port)
    else:
        annexes = _nombre(frais_annexes, None)
        if annexes is None or annexes < 0:
            raise ValueError("Frais annexes invalides")
        frais_vinted = None
        frais_port = None
    taux = (
        TAUX_URSSAF_DEFAUT
        if taux_urssaf in (None, "")
        else valider_taux_urssaf(taux_urssaf)
    )
    pieces = couts_reparation.cout_pieces(nom, pannes)
    details, rupture = _detail_pieces(nom, pannes, stock_index or {})
    minutes = _minutes(pannes)
    heures = minutes / 60.0
    urssaf = _arrondi(revente * float(taux))
    if achat_inconnu:
        investi = _arrondi(pieces + annexes)
        benefice = None
        marge_pct = None
        euro_heure = None
    else:
        investi = _arrondi(achat + pieces + annexes)
        benefice = _arrondi(revente - achat - pieces - annexes - urssaf)
        marge_pct = _arrondi(benefice / investi * 100.0, 2) if investi else 0.0
        euro_heure = _arrondi(benefice / heures, 2) if heures else 0.0
    flags = list(flags if flags is not None else filtre_iphone.red_flags(texte or titre))
    if _icloud_statut(texte or titre, flags) != "bloque":
        flags = [f for f in flags if f not in _FLAGS_ICLOUD]
    risque = calculer_risque(
        pannes=pannes,
        flags=flags,
        texte=texte or titre,
        pieces=details,
        prix_achat=achat,
        prix_revente=revente,
        benefice_net=benefice,
        piece_rupture=rupture,
    )
    pieces_en_stock = all(
        d.get("disponibilite") in ("en_stock", "atelier") for d in details
    ) if details else True
    return dict(
        id=ident,
        source=source,
        titre=titre or nom,
        modele=nom,
        statut=statut or "",
        url=url or "",
        historique=bool(historique),
        pannes=pannes,
        pannes_libelles=[LIBELLES_PANNES.get(p, p) for p in pannes],
        pieces=details,
        pieces_en_stock=pieces_en_stock,
        prix_achat_eur=None if achat_inconnu else _arrondi(achat),
        prix_achat_inconnu=achat_inconnu,
        cout_pieces_eur=_arrondi(pieces),
        frais_annexes_eur=_arrondi(annexes),
        frais_vinted_eur=frais_vinted,
        frais_port_eur=frais_port,
        cout_total_eur=investi,
        temps_minutes=minutes,
        temps_heures=_arrondi(heures, 2),
        prix_revente_eur=_arrondi(revente),
        cote_marche_eur=cote_marche,
        taux_urssaf=float(taux),
        urssaf_eur=urssaf,
        benefice_net_eur=benefice,
        marge_nette_pct=marge_pct,
        euro_par_heure=euro_heure,
        **risque,
    )


def _prix_achat_item(item, source):
    item = item or {}
    if source == "stock":
        cts = item.get("prix_achat_cts")
        if cts not in (None, ""):
            return _arrondi(float(cts) / 100.0)
    for cle in ("prix_euros", "prix_achat", "prix"):
        if item.get(cle) not in (None, ""):
            n = _nombre(item.get(cle), None)
            if n is None:
                continue
            # events.prix est en centimes ; un prix déjà en euros reste < 10000 en pratique
            if cle == "prix" and n >= 1000 and float(n).is_integer():
                return _arrondi(n / 100.0)
            if cle == "prix" and n > 2000:
                return _arrondi(n / 100.0)
            return _arrondi(n)
    if item.get("prix_cts") not in (None, ""):
        return _arrondi(float(item.get("prix_cts") or 0) / 100.0)
    return None


def _frais_stock(item):
    cts = (item or {}).get("frais_vinted_cts")
    if cts in (None, ""):
        return None
    try:
        return _arrondi(float(cts) / 100.0)
    except (TypeError, ValueError):
        return None


def _revente_stock(item):
    cts = (item or {}).get("prix_revente_estime_cts")
    if cts in (None, "", 0, "0"):
        return None
    try:
        val = float(cts) / 100.0
    except (TypeError, ValueError):
        return None
    return val if val > 0 else None


def vider_cache_analyse():
    """Vide le cache d'analyse iPhone (tests / invalidation)."""
    _CACHE_ANALYSE.clear()
    _type_ecran.cache_clear()


def _texte_analyse(item):
    item = item or {}
    return (
        item.get("titre") or "",
        item.get("description") or item.get("notes") or item.get("raison") or "",
        _prix_achat_item(item, "annonces") or 0,
    )


def _flags_comme_filtre(titre, description):
    """Red flags de ``analyser_iphone``, y compris le complément lecture.

    Le filet « À lire » ne change pas le verdict refus ni les flags CRM.
    """
    brut = f"{titre or ''} {description or ''}"
    flags = list(filtre_iphone.red_flags(brut))
    batterie = filtre_iphone.detecter_batterie(brut)
    defauts = [] if flags else list(filtre_iphone.defauts_reparables(brut, batterie) or [])
    from lecture_description import lire

    lecture = lire(titre, description, "iphone", filet=False)
    trouves = [
        d
        for d in lecture.get("defauts") or []
        if d in filtre_iphone.DEFAUTS and d not in defauts
    ]
    if lecture.get("verdict") == "refus" and (
        lecture.get("graves")
        or "autre_panne" in (lecture.get("defauts") or [])
        or not (trouves or defauts)
    ):
        flags = flags + ["description"]
    return flags, batterie, filtre_iphone.detecter_modele(brut), filtre_iphone.detecter_stockage(brut)


def _flags_produit(flags):
    """Retire les drapeaux vendeur ajoutés par l'ingest / l'autocop."""
    return [f for f in (flags or []) if f not in _FLAGS_VENDEUR]


def _red_flags_reutilisables(item):
    """Les flags stockés ne sont réutilisés que s'ils ne portent pas de drapeau vendeur."""
    stockes = (item or {}).get("red_flags") if isinstance(item, dict) else None
    if not isinstance(stockes, list):
        return False
    return not any(f in _FLAGS_VENDEUR for f in stockes)


def _analyse_crm(item):
    """Même signaux que ``analyser_iphone``, sans recalculer le superflu.

    Les events déjà ingérés portent ``red_flags`` issus du même filtre.
    Si l'ingest y a ajouté ``vendeur_suspect`` / ``vendeur_scoring``, on
    recalcule : ces drapeaux vendeur ne doivent pas changer le verdict.
    Batterie, modèle et stockage restent recalculés comme ``analyser_iphone``.
    """
    titre, description, prix = _texte_analyse(item)
    brut = f"{titre} {description}"
    if _red_flags_reutilisables(item):
        return dict(
            red_flags=_flags_produit(item.get("red_flags")),
            batterie_pct=filtre_iphone.detecter_batterie(brut),
            modele=filtre_iphone.detecter_modele(brut),
            stockage_go=filtre_iphone.detecter_stockage(brut),
        )
    cle = (titre, description, float(prix or 0))
    cached = _CACHE_ANALYSE.get(cle)
    if cached is not None:
        return dict(cached)
    flags, batterie, modele, stockage = _flags_comme_filtre(titre, description)
    slim = dict(
        red_flags=flags,
        batterie_pct=batterie,
        modele=modele or "",
        stockage_go=stockage or 0,
    )
    if len(_CACHE_ANALYSE) >= _CACHE_ANALYSE_MAX:
        _CACHE_ANALYSE.clear()
    _CACHE_ANALYSE[cle] = slim
    return dict(slim)


def _prechauffer_analyses(items):
    """Analyse en parallèle les annonces sans ``red_flags`` déjà stockés."""
    candidats = []
    vus = set()
    for item in items or []:
        if not isinstance(item, dict):
            continue
        if _red_flags_reutilisables(item):
            continue
        titre, description, prix = _texte_analyse(item)
        cle = (titre, description, float(prix or 0))
        if cle in _CACHE_ANALYSE or cle in vus:
            continue
        vus.add(cle)
        candidats.append(item)
    workers = min(4, max(1, os.cpu_count() or 1))
    if len(candidats) < 32 or workers < 2:
        return
    try:
        from concurrent.futures import ProcessPoolExecutor

        with ProcessPoolExecutor(max_workers=workers) as pool:
            resultats = list(pool.map(_analyse_crm, candidats, chunksize=8))
        for item, slim in zip(candidats, resultats):
            titre, description, prix = _texte_analyse(item)
            _CACHE_ANALYSE[(titre, description, float(prix or 0))] = slim
    except Exception:
        return


def _pannes_item(item, diagnostic=None):
    texte = _texte_item(item)
    analyse = _analyse_crm(item)
    flags = list(analyse.get("red_flags") or [])
    pannes = list(
        filtre_iphone.defauts_reparables(
            texte, analyse.get("batterie_pct") if analyse else None
        )
        or []
    )
    if diagnostic:
        for p in _pannes_depuis_diagnostic(diagnostic):
            if p == "icloud":
                if "icloud" not in flags:
                    flags.append("icloud")
            elif p not in pannes:
                pannes.append(p)
    extra = item.get("defauts") or item.get("pannes") or item.get("reparations")
    if extra:
        try:
            if isinstance(extra, list) and extra and isinstance(extra[0], (list, tuple)):
                extra = [x[0] for x in extra]
            for p in normaliser_pannes(extra):
                if p not in pannes:
                    pannes.append(p)
        except ValueError:
            pass
    statut = str(item.get("statut") or "")
    cout_rep = item.get("cout_reparation_cts") or 0
    try:
        cout_rep = int(cout_rep)
    except (TypeError, ValueError):
        cout_rep = 0
    if not pannes and (statut == "en_reparation" or cout_rep > 0):
        pannes = ["pour_pieces"]
    return pannes, flags, analyse, texte


def _est_a_reparer(item, pannes, flags, historique=False):
    if not est_telephone(item):
        return False
    statut = str(item.get("statut") or "").strip().lower()
    if statut in STATUTS_HISTORIQUE and not historique:
        return False
    if pannes:
        return True
    if flags:
        return True
    if statut == "en_reparation":
        return True
    try:
        if int(item.get("cout_reparation_cts") or 0) > 0:
            return True
    except (TypeError, ValueError):
        pass
    return False


def _charger_inventaire(root):
    try:
        import crm

        return list(crm.lister_inventaire(root) or [])
    except Exception:
        return []


def _charger_flux(root):
    try:
        import crm

        return list(crm.lister_flux(root, limite=400) or [])
    except Exception:
        return []


def _charger_events(root, limite=200):
    rows = []
    try:
        from searcher import database

        with database(root) as db:
            data = db.execute(
                "SELECT data FROM events ORDER BY id DESC LIMIT ?",
                (int(limite),),
            ).fetchall()
        for (brut,) in data:
            try:
                item = json.loads(brut)
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
            if isinstance(item, dict):
                rows.append(item)
    except Exception:
        return []
    return rows


def _charger_diagnostics(root):
    try:
        from diagnostic_iphone import lister_diagnostics

        payload = lister_diagnostics(root)
        return list(payload.get("diagnostics") or [])
    except Exception:
        return []


def _diagnostics_pour_item(item, diagnostics, modele=""):
    """Diagnostics de CE téléphone, récent d'abord : référence lot = id CRM, ou IMEI / n° cité.

    Un contrôle échoué ne s'applique jamais aux autres téléphones du même modèle.
    """
    item = item or {}
    ident = str(item.get("id") or "").strip()
    texte = _texte_item(item).lower()
    trouves = []
    for diag in diagnostics or []:
        if not isinstance(diag, dict):
            continue
        modele_diag = str(diag.get("modele") or "")
        if modele and modele_diag and modele_diag != modele:
            continue
        ref = str(diag.get("reference_lot") or "").strip().lstrip("#")
        if ident and ref and ref == ident:
            trouves.append(diag)
            continue
        numero = str(diag.get("identifiant") or "").strip().lower()
        if len(numero) >= 8 and re.search(r"(?<![0-9a-z])" + re.escape(numero) + r"(?![0-9a-z])", texte):
            trouves.append(diag)
    return trouves


def _cle_dedup(item, source, ident):
    url = str((item or {}).get("url") or "").strip()
    if url:
        return ("url", url)
    titre = filtre_iphone.normaliser((item or {}).get("titre") or "")
    return (source, str(ident or ""), titre)


def _fiche_depuis_item(
    item,
    *,
    source,
    taux,
    stock_index,
    diagnostic=None,
    historique=False,
):
    if not isinstance(item, dict):
        return None
    statut_brut = str(item.get("statut") or "").strip().lower()
    if statut_brut in STATUTS_HISTORIQUE and not historique:
        return None
    if diagnostic is None and not est_telephone(item):
        return None
    pannes, flags, analyse, texte = _pannes_item(item, diagnostic)
    if not _est_a_reparer(item, pannes, flags, historique=historique):
        return None
    modele = detecter_modele_item(item) or (analyse.get("modele") if analyse else "")
    if not modele:
        return None
    try:
        modele = couts_reparation.normaliser_modele(modele)
    except ValueError:
        return None
    statut = str(item.get("statut") or "")
    hist = statut in STATUTS_HISTORIQUE
    frais = _frais_stock(item) if source == "stock" else None
    revente = _revente_stock(item) if source == "stock" else None
    try:
        fiche = calculer_fiche(
            modele=modele,
            pannes=pannes,
            prix_achat=_prix_achat_item(item, source),
            prix_revente=revente,
            frais_annexes=frais,
            texte=texte,
            flags=flags,
            taux_urssaf=taux,
            stock_index=stock_index,
            stockage_go=(analyse or {}).get("stockage_go") or 0,
            source=source,
            ident=item.get("id") or item.get("annonce_id"),
            titre=item.get("titre") or modele,
            statut=statut,
            url=item.get("url") or "",
            historique=hist,
        )
    except ValueError:
        return None
    fiche["red_flags"] = flags
    fiche["stockage_go"] = (analyse or {}).get("stockage_go") or 0
    return fiche


def _valider_query(query):
    query = dict(query or {})
    source = str(query.get("source") or "tout").strip().lower()
    alias = {
        "tout": "tout",
        "all": "tout",
        "annonces": "annonces",
        "annonce": "annonces",
        "detectees": "annonces",
        "détectées": "annonces",
        "stock": "stock",
        "atelier": "stock",
    }
    if source not in alias:
        raise ValueError("source invalide (tout / annonces / stock)")
    source = alias[source]
    modele = str(query.get("modele") or "").strip()
    if modele:
        modele = couts_reparation.normaliser_modele(modele)
    risque_max = str(query.get("risque_max") or query.get("risque") or "").strip().lower()
    alias_r = {
        "": "",
        "faible": "faible",
        "moyen": "moyen",
        "eleve": "eleve",
        "élevé": "eleve",
        "élevée": "eleve",
    }
    if risque_max not in alias_r:
        raise ValueError("risque_max invalide (faible / moyen / eleve)")
    risque_max = alias_r[risque_max]
    tri = str(query.get("tri") or "benefice_net").strip().lower()
    alias_t = {
        "benefice_net": "benefice_net",
        "benefice": "benefice_net",
        "euro_heure": "euro_heure",
        "eur_h": "euro_heure",
        "€/h": "euro_heure",
        "risque": "risque",
        "cout_total": "cout_total",
        "cout": "cout_total",
    }
    if tri not in alias_t:
        raise ValueError("tri invalide (benefice_net / euro_heure / risque / cout_total)")
    tri = alias_t[tri]
    benefice_min = query.get("benefice_net_min", query.get("benefice_min"))
    if benefice_min not in (None, ""):
        benefice_min = _nombre(benefice_min, None)
        if benefice_min is None:
            raise ValueError("benefice_net_min invalide")
    else:
        benefice_min = None
    temps_max = query.get("temps_max")
    if temps_max not in (None, ""):
        temps_max = _nombre(temps_max, None)
        if temps_max is None or temps_max < 0:
            raise ValueError("temps_max invalide")
    else:
        temps_max = None
    limite = query.get("limite", _LIMITE_DEFAUT)
    try:
        limite = int(limite)
    except (TypeError, ValueError):
        raise ValueError("limite invalide") from None
    if limite < 1 or limite > _LIMITE_MAX:
        raise ValueError("limite hors bornes (1–200)")
    historique = _vrai(query.get("historique"))
    taux = query.get("taux_urssaf", query.get("taux"))
    if taux in (None, ""):
        taux = None
    else:
        taux = valider_taux_urssaf(taux)
    return dict(
        source=source,
        modele=modele,
        risque_max=risque_max,
        tri=tri,
        benefice_net_min=benefice_min,
        temps_max=temps_max,
        limite=limite,
        historique=historique,
        taux_urssaf=taux,
    )


def _trier(fiches, tri):
    if tri == "euro_heure":
        return sorted(fiches, key=lambda f: (-float(f.get("euro_par_heure") or 0), f.get("titre") or ""))
    if tri == "risque":
        return sorted(fiches, key=lambda f: (int(f.get("score_risque") or 0), -(f.get("benefice_net_eur") or 0)))
    if tri == "cout_total":
        return sorted(fiches, key=lambda f: (float(f.get("cout_total_eur") or 0), f.get("titre") or ""))
    return sorted(
        fiches,
        key=lambda f: (
            f.get("benefice_net_eur") is None,
            -float(f.get("benefice_net_eur") or 0),
            f.get("titre") or "",
        ),
    )


def _kpis(fiches):
    n = len(fiches)
    budget = _arrondi(sum(float(f.get("cout_total_eur") or 0) for f in fiches))
    minutes = int(sum(int(f.get("temps_minutes") or 0) for f in fiches))
    benefice = _arrondi(
        sum(
            float(f.get("benefice_net_eur"))
            for f in fiches
            if f.get("benefice_net_eur") is not None
        )
    )
    repartition = {k: 0 for k in NIVEAUX_RISQUE}
    a_eviter = 0
    for f in fiches:
        niv = f.get("niveau_risque")
        if niv in repartition:
            repartition[niv] += 1
        if f.get("a_eviter"):
            a_eviter += 1
    return dict(
        nb_telephones=n,
        budget_total_eur=budget,
        temps_total_minutes=minutes,
        temps_total_heures=_arrondi(minutes / 60.0, 2),
        benefice_net_cumule_eur=benefice,
        risque=repartition,
        nb_a_eviter=a_eviter,
    )


def collecter_opportunites(root, cfg=None, query=None):
    """Liste filtrée des téléphones à réparer (annonces + stock atelier)."""
    filtres = _valider_query(query)
    taux = resoudre_taux_urssaf(root=root, cfg=cfg, taux=filtres["taux_urssaf"])
    stock_index = _stock_pieces_index(root)
    diagnostics = _charger_diagnostics(root)
    diags_rattaches = set()

    fiches = []
    vus = set()

    def _ajouter(fiche):
        if not fiche:
            return
        cle = _cle_dedup(fiche, fiche.get("source"), fiche.get("id"))
        if cle in vus:
            return
        vus.add(cle)
        fiches.append(fiche)

    def _url_deja_retenue(item):
        url = str((item or {}).get("url") or "").strip()
        return bool(url) and ("url", url) in vus

    inventaire = _charger_inventaire(root) if filtres["source"] in ("tout", "stock") else []
    events = _charger_events(root) if filtres["source"] in ("tout", "annonces") else []
    flux = _charger_flux(root) if filtres["source"] in ("tout", "annonces") else []
    _prechauffer_analyses(list(inventaire) + list(events) + list(flux))

    if filtres["source"] in ("tout", "stock"):
        for item in inventaire:
            if _url_deja_retenue(item):
                continue
            modele = detecter_modele_item(item)
            siens = _diagnostics_pour_item(item, diagnostics, modele or "")
            diags_rattaches.update(str(d.get("id") or "") for d in siens)
            diag = siens[0] if siens else None
            _ajouter(
                _fiche_depuis_item(
                    item,
                    source="stock",
                    taux=taux,
                    stock_index=stock_index,
                    diagnostic=diag,
                    historique=filtres["historique"],
                )
            )
        if filtres["historique"] or True:
            for diag in diagnostics:
                if str(diag.get("id") or "") in diags_rattaches:
                    continue
                if diag.get("statut") != "a_reprendre" and not filtres["historique"]:
                    continue
                if diag.get("statut") == "pret_revente" and not filtres["historique"]:
                    continue
                item = dict(
                    id=diag.get("id"),
                    niche="iphone",
                    titre=diag.get("modele") or "iPhone",
                    modele=diag.get("modele"),
                    notes=" ".join(diag.get("defauts_annonce") or []),
                    statut="en_reparation" if diag.get("statut") == "a_reprendre" else "en_vente",
                    prix_achat_inconnu=True,
                    description=" ".join(
                        str(x) for x in (diag.get("defauts_annonce") or [])
                    ),
                )
                _ajouter(
                    _fiche_depuis_item(
                        item,
                        source="stock",
                        taux=taux,
                        stock_index=stock_index,
                        diagnostic=diag,
                        historique=filtres["historique"],
                    )
                )

    if filtres["source"] in ("tout", "annonces"):
        for item in events:
            if _url_deja_retenue(item):
                continue
            _ajouter(
                _fiche_depuis_item(
                    item,
                    source="annonces",
                    taux=taux,
                    stock_index=stock_index,
                    historique=filtres["historique"],
                )
            )
        for item in flux:
            if _url_deja_retenue(item):
                continue
            _ajouter(
                _fiche_depuis_item(
                    item,
                    source="annonces",
                    taux=taux,
                    stock_index=stock_index,
                    historique=filtres["historique"],
                )
            )

    if filtres["modele"]:
        fiches = [f for f in fiches if f.get("modele") == filtres["modele"]]
    if filtres["risque_max"]:
        ordre = {n: i for i, n in enumerate(NIVEAUX_RISQUE)}
        plafond = ordre[filtres["risque_max"]]
        fiches = [f for f in fiches if ordre.get(f.get("niveau_risque"), 99) <= plafond]
    if filtres["benefice_net_min"] is not None:
        fiches = [
            f
            for f in fiches
            if f.get("benefice_net_eur") is not None
            and float(f.get("benefice_net_eur")) >= filtres["benefice_net_min"]
        ]
    if filtres["temps_max"] is not None:
        fiches = [
            f for f in fiches if float(f.get("temps_minutes") or 0) <= filtres["temps_max"]
        ]
    fiches = _trier(fiches, filtres["tri"])[: filtres["limite"]]
    kpis = _kpis(fiches)
    return dict(
        ok=True,
        source=filtres["source"],
        tri=filtres["tri"],
        historique=filtres["historique"],
        taux_urssaf=float(taux),
        taux_urssaf_pct=_arrondi(float(taux) * 100.0, 4),
        kpis=kpis,
        nb=len(fiches),
        opportunites=fiches,
        modeles=list(couts_reparation.COUTS_PIECES),
        pannes=[
            dict(cle=cle, libelle=LIBELLES_PANNES[cle], minutes=MINUTES_PANNE[cle])
            for cle in MINUTES_PANNE
        ],
        filtres=filtres,
    )


def payload_opportunites(root, cfg=None, query=None):
    return collecter_opportunites(root, cfg=cfg, query=query)


def payload_simuler(data, root=None, cfg=None):
    if not isinstance(data, dict):
        raise ValueError("Corps JSON attendu")
    modele = data.get("modele")
    if not modele:
        raise ValueError("Modèle requis")
    pannes = data.get("defauts", data.get("pannes") or [])
    prix_achat = data.get("prix_achat", data.get("prix"))
    if prix_achat in (None, ""):
        raise ValueError("Prix d'achat requis")
    taux = data.get("taux_urssaf", data.get("taux"))
    taux = resoudre_taux_urssaf(root=root, cfg=cfg, taux=taux if taux not in (None, "") else None)
    stock_index = _stock_pieces_index(root) if root is not None else {}
    texte = " ".join(
        str(x)
        for x in (data.get("titre"), data.get("description"), data.get("notes"), modele)
        if x
    )
    flags = data.get("red_flags")
    if flags is None:
        flags = filtre_iphone.red_flags(texte)
    elif not isinstance(flags, list):
        raise ValueError("red_flags doit être une liste")
    fiche = calculer_fiche(
        modele=modele,
        pannes=pannes,
        prix_achat=prix_achat,
        prix_revente=data.get("prix_revente_estime", data.get("prix_revente")),
        frais_annexes=data.get("frais_annexes"),
        texte=texte,
        flags=flags,
        taux_urssaf=taux,
        stock_index=stock_index,
        stockage_go=data.get("stockage_go") or 0,
        source="simulateur",
        titre=data.get("titre") or str(modele),
    )
    fiche["ok"] = True
    return fiche


def catalogue_pannes():
    return [
        dict(cle=cle, libelle=LIBELLES_PANNES[cle], minutes=MINUTES_PANNE[cle])
        for cle in MINUTES_PANNE
    ]
