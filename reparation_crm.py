"""Onglet Réparation du CRM : téléphones à réparer, coût, temps, risque, bénéfice.

Réutilise la barème pièces unique (`couts_reparation`), la détection de pannes
(`filtre_iphone`), le stock de pièces (`stock_pieces`), les diagnostics
iPhone et le taux URSSAF configurable (défaut 0 %). Donne aussi, pour chaque
fiche, le prix d'achat maximum à payer et, pour un téléphone à la carte mère
morte, une estimation prudente de ses pièces récupérables (donneur) — sans
jamais déclencher d'achat. Aucun secret, aucun appel réseau. Bases absentes
ou vides : listes vides, jamais d'exception.
"""
from __future__ import annotations

import json
import math
import os
import re
import time
from functools import lru_cache
from pathlib import Path

import couts_reparation
import filtre_iphone
from diagnostic_reparation import resumer_sources
from fiscalite_resell import TAUX_URSSAF_DEFAUT, resoudre_taux_urssaf, valider_taux_urssaf

_CACHE_ANALYSE = {}
_CACHE_ANALYSE_MAX = 4096
# Sous Windows, lancer le pool (spawn + imports dans chaque processus) coûte plusieurs
# secondes et la sortie du ``with`` l'attend : sous ce budget, finir sur place est plus court.
_BUDGET_SEQUENTIEL_S = 2.75 if os.name == "nt" else 1.5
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


# Bénéfice net visé par défaut par téléphone réparé (€).
BENEFICE_NET_CIBLE = 40.0


def _benefice_pour(achat, revente, pieces, taux, annexes):
    """Bénéfice net tel que ``calculer_fiche`` le calcule (mêmes arrondis)."""
    urssaf = _arrondi(revente * float(taux))
    if annexes is None:
        frais = (
            _arrondi(
                achat * couts_reparation.FRAIS_VINTED_PCT / 100.0
                + couts_reparation.FRAIS_VINTED_FIXE
            )
            + float(couts_reparation.FRAIS_PORT)
        )
    else:
        frais = float(annexes)
    return _arrondi(revente - achat - pieces - frais - urssaf)


def _plafond_achat(revente, pieces, taux, cible, annexes=None):
    """Prix d'achat maximum en euros entiers, arrondi vers le bas.

    ``annexes`` à None : frais Vinted (5 % + 0,70 €) et port (4,99 €) calculés
    sur le prix d'achat. Sinon : frais annexes fixes. Renvoie 0 si le bénéfice
    ``cible`` est impossible.
    """
    urssaf = _arrondi(revente * float(taux))
    reste = revente - urssaf - pieces - cible
    if annexes is None:
        brut = (
            reste
            - float(couts_reparation.FRAIS_VINTED_FIXE)
            - float(couts_reparation.FRAIS_PORT)
        ) / (1.0 + couts_reparation.FRAIS_VINTED_PCT / 100.0)
    else:
        brut = reste - float(annexes)
    if brut < 1:
        return 0
    plafond = int(math.floor(brut + 1e-9))
    # Les arrondis au centime des frais Vinted peuvent coûter un euro : on baisse
    # jusqu'à ce que le bénéfice calculé par calculer_fiche atteigne la cible.
    while plafond > 0 and _benefice_pour(plafond, revente, pieces, taux, annexes) < cible:
        plafond -= 1
    return max(0, plafond)


def _couts_fournisseurs(root):
    """Vrais coûts de pièces du carnet des fournisseurs ; vide sans base, et la grille s'applique."""
    if root is None:
        return {}
    try:
        from fournisseurs_pieces import couts_reels

        return couts_reels(root)
    except Exception:
        return {}


def _chiffrer_pieces(nom, pannes, couts_reels=None):
    """(centimes, sources) des pièces : tarif fournisseur réel si connu, sinon grille, pièce par pièce."""
    lignes = []
    for panne in pannes:
        reel = (couts_reels or {}).get((nom, couts_reparation._DEFAUT_PIECE.get(panne)))
        cts = reel["cout_cts"] if reel else int(round(couts_reparation.prix_piece(nom, panne) * 100))
        if cts:
            lignes.append((LIBELLES_PANNES.get(panne, panne), cts, reel))
    return sum(cts for _, cts, _ in lignes), resumer_sources(lignes)


def prix_max_a_payer(
    modele,
    pannes,
    benefice_net_cible=BENEFICE_NET_CIBLE,
    prix_revente=None,
    taux_urssaf=None,
    stockage_go=0,
    couts_reels=None,
):
    """Prix d'achat maximum (€, entier, jamais négatif) pour garder le bénéfice net cible.

    Par défaut la revente est la cote PRUDENTE du modèle (``filtre_iphone.prix_revente``),
    les pièces celles de la grille unique, les frais Vinted (5 % + 0,70 €) et le
    port (4,99 €) ceux de ``calculer_fiche``, l'URSSAF au taux donné (0 % sinon).
    ``couts_reels`` remplace la grille pour chaque pièce qui a un tarif fournisseur.
    Le résultat est arrondi vers le bas : on ne dépasse jamais le plafond.
    """
    nom = couts_reparation.normaliser_modele(modele)
    pannes = normaliser_pannes(pannes)
    cible = _nombre(benefice_net_cible, None)
    if cible is None or cible < 0:
        raise ValueError("Bénéfice net cible invalide")
    if prix_revente in (None, ""):
        revente = filtre_iphone.prix_revente(nom, int(stockage_go or 0))
    else:
        revente = _nombre(prix_revente, None)
        if revente is None or revente < 0:
            raise ValueError("Prix de revente invalide")
    taux = (
        TAUX_URSSAF_DEFAUT
        if taux_urssaf in (None, "")
        else valider_taux_urssaf(taux_urssaf)
    )
    pieces = _chiffrer_pieces(nom, pannes, couts_reels)[0] / 100
    return _plafond_achat(revente, pieces, taux, cible)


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


def _texte_identite(item):
    """Seul texte qui dit QUEL téléphone c'est : titre et description publique.

    Jamais les notes privées (« échangé contre un iPhone 12 64 Go »), ni la raison d'une
    décision, qui peut citer une règle. Elles restent lues pour les pannes et l'iCloud.
    """
    item = item or {}
    return " ".join(str(x) for x in (item.get("titre"), item.get("description")) if x)


# « Coque iPhone 13 » n'est pas un téléphone ; « iPhone 13 cassé + coque » en est un.
_ACCESSOIRE_TITRE = re.compile(
    r"^(?:(?!iphone).)*\b(?:coque|etui|verre trempe|protection ecran|film protection|chargeur|cable)\b.*iphone"
)


def est_ddr5(item):
    niche = str((item or {}).get("niche") or "").strip().lower()
    texte = filtre_iphone.normaliser(_texte_identite(item))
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
    return filtre_iphone.detecter_modele(_texte_identite(item))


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
    texte_identite=None,
    couts_reels=None,
):
    """Calcule coût, temps, risque et bénéfice net d'un téléphone.

    ``texte`` peut contenir des notes privées (pannes, iCloud) : la capacité, donc la
    cote, se lit alors dans ``texte_identite``. ``couts_reels`` : vrais coûts des fournisseurs,
    la grille fixe s'appliquant à chaque pièce sans tarif.
    """
    nom = couts_reparation.normaliser_modele(modele)
    pannes = normaliser_pannes(pannes)
    achat_inconnu = prix_achat in (None, "")
    achat = None if achat_inconnu else _nombre(prix_achat, None)
    if not achat_inconnu and (achat is None or achat < 0):
        raise ValueError("Prix d'achat invalide")
    if texte_identite is None:
        texte_identite = texte or titre
    stockage = int(stockage_go or 0) or filtre_iphone.detecter_stockage(texte_identite)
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
    pieces_cts, sources = _chiffrer_pieces(nom, pannes, couts_reels)
    pieces = pieces_cts / 100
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
        # Ajout : prix d'achat maximum pour garder le bénéfice cible, calculé
        # sur la même revente, les mêmes pièces, frais et taux que cette fiche.
        benefice_net_cible_eur=BENEFICE_NET_CIBLE,
        prix_max_a_payer_eur=_plafond_achat(
            revente,
            pieces,
            taux,
            BENEFICE_NET_CIBLE,
            None if frais_annexes in (None, "") else annexes,
        ),
        **sources,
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
    _defauts_texte.cache_clear()
    _signaux_donneur.cache_clear()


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

    Modèle et capacité ne passent jamais par le cache : sa clé confond une description
    publique et des notes privées au même texte.
    """
    slim = _analyse_etat(item)
    identite = _texte_identite(item)
    slim["modele"] = filtre_iphone.detecter_modele(identite)
    slim["stockage_go"] = filtre_iphone.detecter_stockage(identite)
    return slim


def _analyse_etat(item):
    """Drapeaux et batterie ; les notes comptent ici, elles décrivent les pannes."""
    titre, description, prix = _texte_analyse(item)
    if _red_flags_reutilisables(item):
        return dict(
            red_flags=_flags_produit(item.get("red_flags")),
            batterie_pct=filtre_iphone.detecter_batterie(f"{titre} {description}"),
        )
    cle = (titre, description, float(prix or 0))
    cached = _CACHE_ANALYSE.get(cle)
    if cached is not None:
        return dict(cached)
    flags, batterie, _, _ = _flags_comme_filtre(titre, description)
    slim = dict(red_flags=flags, batterie_pct=batterie)
    if len(_CACHE_ANALYSE) >= _CACHE_ANALYSE_MAX:
        _CACHE_ANALYSE.clear()
    _CACHE_ANALYSE[cle] = slim
    return dict(slim)


def _analyser_lot(items):
    return [_analyse_etat(item) for item in items]


def _prechauffer_analyses(items):
    """Choisit un traitement local ou parallèle pour les annonces sans ``red_flags`` déjà stockés."""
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
        lots = [candidats[i : i + 8] for i in range(0, len(candidats), 8)]
        # Le premier lot paie les imports et compilations paresseux ; le second sert
        # d'étalon. Même fonction, même cache : seul le lieu du calcul change.
        _analyser_lot(lots[0])
        debut = time.perf_counter()
        _analyser_lot(lots[1])
        lots = lots[2:]
        # Sous Windows, lancer puis fermer quatre interpréteurs prend plusieurs
        # secondes. Pour les fiches courtes, finir localement évite ce coût
        # même si l'étalonnage a été ralenti par une autre tâche.
        court = os.name == "nt" and sum(
            len(str(v)) for item in candidats for v in _texte_analyse(item)[:2]
        ) <= 32000
        estimation = (time.perf_counter() - debut) * len(lots)
        if estimation <= _BUDGET_SEQUENTIEL_S * (2 if court else 1):
            for lot in lots:
                _analyser_lot(lot)
            return
        from concurrent.futures import ProcessPoolExecutor

        with ProcessPoolExecutor(max_workers=workers) as pool:
            taches = [pool.submit(_analyser_lot, lot) for lot in lots]
            # Démarrer un processus est long sous Windows : au lieu d'attendre, celui-ci
            # reprend les lots pas encore distribués, en partant de la fin.
            for tache, lot in zip(reversed(taches), reversed(lots)):
                if tache.cancel():
                    _analyser_lot(lot)  # range lui-même ses résultats dans le cache
            for tache, lot in zip(taches, lots):
                if tache.cancelled():
                    continue
                for item, slim in zip(lot, tache.result()):
                    titre, description, prix = _texte_analyse(item)
                    _CACHE_ANALYSE[(titre, description, float(prix or 0))] = slim
    except Exception:
        return


@lru_cache(maxsize=_CACHE_ANALYSE_MAX)
def _defauts_texte(texte, batterie_pct):
    return tuple(filtre_iphone.defauts_reparables(texte, batterie_pct) or ())


def _pannes_item(item, diagnostic=None):
    texte = _texte_item(item)
    analyse = _analyse_crm(item)
    flags = list(analyse.get("red_flags") or [])
    pannes = list(_defauts_texte(texte, analyse.get("batterie_pct") if analyse else None))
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


def _est_a_reparer(item, pannes, flags):
    """Le type et le statut historique sont déjà vérifiés par _fiche_depuis_item."""
    statut = str(item.get("statut") or "").strip().lower()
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


# ---- Téléphones donneurs de pièces ----
# Un iPhone à la carte mère morte vaut ses pièces récupérables. Cette estimation
# éclaire une décision humaine : elle ne déclenche aucun achat et ne change
# aucune règle d'achat.

# Part du prix de la grille retenue pour une pièce d'occasion démontée
# (dépose, test, revente en pièce détachée, panne non visible).
TAUX_RECUPERATION_DONNEUR = 0.5
# Un téléphone mort ne vaut jamais plus qu'une fraction de la cote prudente
# d'un exemplaire du même modèle remis en état.
PLAFOND_DONNEUR_PCT = 60.0
PIECES_DONNEUR = (
    ("ecran", "Écran"),
    ("batterie", "Batterie"),
    ("vitre_arriere", "Vitre arrière"),
    ("connecteur_charge", "Connecteur de charge"),
    ("camera", "Caméra"),
)
# Défaut qui retire une pièce de la valeur d'un donneur (cassée, faible, ou déjà
# remplacée par un écran non officiel, sans valeur de revente).
_DEFUT_PIECE_DONNEUR = {
    "ecran_casse": "ecran",
    "ecran_non_officiel": "ecran",
    "dos_casse": "vitre_arriere",
    "batterie_faible": "batterie",
    "camera_hs": "camera",
    "connecteur_charge": "connecteur_charge",
}
# Signaux d'un téléphone donneur, lus dans le texte (négations ignorées).
_DONNEUR_MOTIFS = (
    (
        "carte_mere",
        re.compile(r"\b(?:carte mere\s*(?:hs|morte|grillee|ko)|hs carte mere|motherboard)\b"),
        False,
    ),
    (
        "pour_pieces",
        re.compile(r"\b(?:pour pieces?|a demonter|pour demontage|vendu hs)\b"),
        False,
    ),
    (
        "ne_demarre_plus",
        re.compile(r"\b(?:ne s allume plus|ne demarre plus|no power)\b"),
        True,
    ),
)
_DONNEUR_FLAGS = frozenset({"carte_mere", "ne_demarre_plus", "bootloop"})
# Blocages qui excluent un téléphone du statut de donneur, quoi que dise l'annonce.
_EXCLUS_DONNEUR = {
    "icloud": "iCloud / FMI bloqué",
    "activation": "verrouillage d'activation",
    "compte_apple": "compte Apple bloqué",
    "code_oublie": "code oublié",
    "mdm": "MDM (entreprise)",
    "simlock": "simlock / bloqué opérateur",
    "blacklist": "IMEI blacklisté",
    "vole": "volé, perdu ou trouvé",
    "clone": "clone ou contrefaçon",
}
# Eau ou court-circuit : les pièces sont indignes de confiance, on ne chiffre pas.
_DONNEUR_NON_FIABLE = frozenset({"oxyde", "court_circuit"})
# Refus de la lecture compatibles avec un donneur : la panne attendue, rien d'autre.
_GRAVES_DONNEUR = (
    "carte mere",
    "ne s allume pas",
    "ne fonctionne pas",
    "panne non precisee",
)
# Blocages formulés autrement que par les motifs du filtre.
_BLOCAGE_DONNEUR = re.compile(
    r"\b(?:(?:verrouill\w*|bloque(?:e)?)\s+(?:activation|apple|compte)|"
    r"find my iphone\s+(?:actif|active|on)|(?:localiser|fmi)\s+(?:actif|active|on))\b"
)
_MOT_PIECE = re.compile(
    r"\b(?:ecran|vitre|batterie|camera|micro|haut parleur|hp|tactile|dos|"
    r"charge|chargeur|connecteur|face id|capteur|bouton|coque|etui|cable|accessoire)\b"
)
_MOT_HS = re.compile(r"\bhs\b")
# Négation rapprochée uniquement : « pas pour pièces », « jamais vendu HS ».
# « Carte mère morte, pas bloqué iCloud » reste un signe de donneur.
_NEGATION_DONNEUR = re.compile(
    r"\b(?:pas|sans|non|aucun|aucune|jamais|ni)\b(?:\s+\w+){0,2}\s*$"
)


def _mentions(t, motif, piece_avant=False):
    """Occurrences d'un motif non annulées par une négation qui le précède.

    ``piece_avant`` : ignore l'occurrence quand une pièce est nommée juste avant
    (« écran HS », « l'écran ne s'allume plus ») : ce n'est pas le téléphone.
    """
    trouves = []
    for m in motif.finditer(t):
        avant = t[max(0, m.start() - 24) : m.start()]
        if _NEGATION_DONNEUR.search(avant):
            continue
        if piece_avant and _MOT_PIECE.search(avant[-16:]):
            continue
        trouves.append(m)
    return trouves


def _hs_telephone(t):
    """Vrai si « HS » qualifie le téléphone lui-même (« vendu HS », « iPhone 13 HS »)."""
    return bool(_mentions(t, _MOT_HS, piece_avant=True))


def valeur_donneur(modele, pannes=(), batterie_pct=None):
    """Valeur prudente (€) des pièces récupérables d'un téléphone donneur.

    Prudence, en trois temps : (1) une pièce signalée cassée, une batterie sous
    80 % ou un écran déjà remplacé par un non officiel ne compte pas ; (2) chaque
    pièce restante est comptée pour ``TAUX_RECUPERATION_DONNEUR`` de son prix
    dans la grille unique ; (3) le total est plafonné à ``PLAFOND_DONNEUR_PCT``
    de la cote prudente du modèle remis en état. Main-d'œuvre et frais de
    revente ne sont pas déduits ici (ils le sont dans ``prix_max_donneur_eur``).
    """
    nom = couts_reparation.normaliser_modele(modele)
    grille = couts_reparation.COUTS_PIECES[nom]
    hs = {_DEFUT_PIECE_DONNEUR[p] for p in pannes or [] if p in _DEFUT_PIECE_DONNEUR}
    if batterie_pct not in (None, ""):
        try:
            if float(batterie_pct) < 80:
                hs.add("batterie")
        except (TypeError, ValueError):
            pass
    pieces = [
        dict(
            piece=piece,
            libelle=libelle,
            prix_grille_eur=float(grille[piece]),
            recupere=piece not in hs,
        )
        for piece, libelle in PIECES_DONNEUR
    ]
    brute = _arrondi(sum(p["prix_grille_eur"] for p in pieces if p["recupere"]))
    plafond = _arrondi(filtre_iphone.prix_revente(nom, 0) * PLAFOND_DONNEUR_PCT / 100.0)
    valeur = min(_arrondi(brute * TAUX_RECUPERATION_DONNEUR), plafond)
    return dict(
        pieces=pieces,
        valeur_brute_eur=brute,
        plafond_eur=plafond,
        valeur_pieces_eur=valeur,
        prix_max_donneur_eur=_plafond_achat(
            valeur, 0.0, TAUX_URSSAF_DEFAUT, BENEFICE_NET_CIBLE
        ),
    )


@lru_cache(maxsize=_CACHE_ANALYSE_MAX)
def _signaux_donneur(t):
    signaux = tuple(
        nom_signal
        for nom_signal, motif, piece_avant in _DONNEUR_MOTIFS
        if _mentions(t, motif, piece_avant)
    )
    return signaux + ("hs",) if _hs_telephone(t) else signaux


def classer_donneur(item, modele=None, flags=None, texte="", batterie_pct=None):
    """Classe un téléphone face au statut de donneur de pièces.

    ``classe`` vaut ``"donneur"`` (carte mère morte ou équivalent, iCloud propre),
    ``"a_verifier"`` (donneur probable mais iCloud non précisé ou description
    douteuse : pas achetable en l'état), ``"exclu"`` (iCloud, MDM, volé,
    blacklisté, simlock, clone, eau) ou ``""`` (pas un donneur). Négations
    (« pas bloqué iCloud », « pas pour pièces ») ne sont jamais des signaux.
    """
    item = item or {}
    texte = texte or _texte_item(item)
    if flags is None:
        flags = list((_analyse_crm(item) or {}).get("red_flags") or [])
    flags = list(flags)
    t = filtre_iphone.normaliser(texte)
    if modele is None:
        modele = detecter_modele_item(item)
    try:
        nom = couts_reparation.normaliser_modele(modele) if modele else ""
    except ValueError:
        nom = ""
    signaux = list(_signaux_donneur(t))
    signaux += [f for f in flags if f in _DONNEUR_FLAGS and f not in signaux]
    for brut in item.get("defauts") or item.get("pannes") or []:
        if normaliser_panne(brut) == "pour_pieces" and "pour_pieces" not in signaux:
            signaux.append("pour_pieces")
    icloud = _icloud_statut(texte, flags)
    exclusions = [_EXCLUS_DONNEUR[f] for f in flags if f in _EXCLUS_DONNEUR]
    # Le texte est aussi relu directement : un blocage n'est jamais raté, même si
    # les drapeaux stockés sont incomplets (« volé, pas bloqué iCloud »).
    for nom_flag, motif in filtre_iphone._HARD:
        if nom_flag == "icloud":
            continue
        if (nom_flag in _EXCLUS_DONNEUR or nom_flag in _DONNEUR_NON_FIABLE) and _mentions(t, motif):
            libelle = _EXCLUS_DONNEUR.get(nom_flag, "oxydation ou court-circuit, pièces non fiables")
            if libelle not in exclusions:
                exclusions.append(libelle)
    if _mentions(t, _ICLOUD_BLOQUE) and _EXCLUS_DONNEUR["icloud"] not in exclusions:
        exclusions.append(_EXCLUS_DONNEUR["icloud"])
    if _mentions(t, _BLOCAGE_DONNEUR) and _EXCLUS_DONNEUR["icloud"] not in exclusions:
        exclusions.append(_EXCLUS_DONNEUR["icloud"])
    if icloud == "bloque" and _EXCLUS_DONNEUR["icloud"] not in exclusions:
        exclusions.append(_EXCLUS_DONNEUR["icloud"])
    if any(f in _DONNEUR_NON_FIABLE for f in flags):
        libelle = "oxydation ou court-circuit, pièces non fiables"
        if libelle not in exclusions:
            exclusions.append(libelle)
    resultat = dict(
        classe="",
        donneur=False,
        a_verifier=False,
        motif="",
        signaux=signaux,
        exclusions=exclusions,
        icloud=icloud,
        pieces=[],
        valeur_brute_eur=0.0,
        valeur_pieces_eur=0.0,
        prix_max_donneur_eur=0,
    )
    if exclusions:
        resultat.update(classe="exclu", motif="Jamais donneur : " + ", ".join(exclusions))
        return resultat
    if not signaux or "accessoire" in flags:
        return resultat
    if not nom:
        resultat.update(motif="Modèle iPhone hors liste 11–15 : pièces non chiffrables")
        return resultat
    # Défauts signalés, lus avec la négation rapprochée : « écran cassé, iCloud
    # débloqué » retire bien l'écran de la valeur du donneur.
    pannes = [
        nom_panne for nom_panne, motif in filtre_iphone._DEFAUT_MOTIFS if _mentions(t, motif)
    ]
    for brut in item.get("defauts") or item.get("pannes") or []:
        cle = normaliser_panne(brut)
        if cle and cle not in pannes:
            pannes.append(cle)
    resultat.update(valeur_donneur(nom, pannes, batterie_pct))
    doute = ""
    if icloud != "ok":
        doute = "iCloud / FMI non précisé"
    elif "description" in flags:
        doute = _doute_lecture(texte)
    if doute:
        resultat.update(
            classe="a_verifier",
            a_verifier=True,
            motif=f"Donneur probable ({doute}) : à vérifier avant tout achat",
        )
    else:
        resultat.update(
            classe="donneur",
            donneur=True,
            motif="Donneur de pièces : " + ", ".join(signaux),
        )
    return resultat


def _doute_lecture(texte):
    """Raison du refus de la lecture quand elle dépasse la panne d'un donneur, sinon ''."""
    try:
        from lecture_description import lire

        graves = [
            filtre_iphone.normaliser(g)
            for g in (lire("", texte, "iphone", filet=False).get("graves") or [])
        ]
    except Exception:
        return "lecture de la description indisponible"
    if all(any(ok in g for ok in _GRAVES_DONNEUR) for g in graves):
        return ""
    return "description refusée par la lecture" + (f" ({', '.join(graves)})" if graves else "")


def _fiche_depuis_item(
    item,
    *,
    source,
    taux,
    stock_index,
    diagnostic=None,
    historique=False,
    couts_reels=None,
    telephone_confirme=False,
):
    if not isinstance(item, dict):
        return None
    statut_brut = str(item.get("statut") or "").strip().lower()
    if statut_brut in STATUTS_HISTORIQUE and not historique:
        return None
    telephone = telephone_confirme or est_telephone(item)
    if diagnostic is None and not telephone:
        return None
    pannes, flags, analyse, texte = _pannes_item(item, diagnostic)
    modele = detecter_modele_item(item)
    donneur = classer_donneur(item, modele=modele, flags=flags, texte=texte)
    # Un donneur de pièces (ou un probable donneur à vérifier) a sa place dans la
    # liste même sans panne chiffrable ; les autres fiches sont inchangées.
    if (
        not (telephone and _est_a_reparer(item, pannes, flags))
        and donneur["classe"] not in ("donneur", "a_verifier")
    ):
        return None
    if not modele:
        return None
    try:
        modele = couts_reparation.normaliser_modele(modele)
    except ValueError:
        return None
    # Un téléphone à la carte mère morte reste « à éviter » comme réparation :
    # les signaux du donneur complètent les drapeaux quand le filtre les a ratés
    # (« carte mère HS, pas bloqué iCloud »).
    for signal in donneur["signaux"]:
        if signal in _DONNEUR_FLAGS and signal not in flags:
            flags.append(signal)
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
            texte_identite=_texte_identite(item),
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
            couts_reels=couts_reels,
        )
    except ValueError:
        return None
    fiche["red_flags"] = flags
    fiche["stockage_go"] = (analyse or {}).get("stockage_go") or 0
    fiche["donneur"] = donneur
    # Un donneur ne se révise pas : son plafond est celui de ses pièces.
    if donneur["classe"] in ("donneur", "a_verifier"):
        fiche["prix_max_a_payer_eur"] = donneur["prix_max_donneur_eur"]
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
        "horaire": "euro_heure",
        "marge": "benefice_net",
        "score": "score",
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
    if tri == "score":
        # Score d'action : bénéfice net élevé et risque faible d'abord.
        return sorted(
            fiches,
            key=lambda f: (
                f.get("benefice_net_eur") is None,
                -(float(f.get("benefice_net_eur") or 0) * (100 - int(f.get("score_risque") or 0)) / 100.0),
                f.get("titre") or "",
            ),
        )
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
    donneurs = 0
    for f in fiches:
        niv = f.get("niveau_risque")
        if niv in repartition:
            repartition[niv] += 1
        if f.get("a_eviter"):
            a_eviter += 1
        if (f.get("donneur") or {}).get("donneur"):
            donneurs += 1
    return dict(
        nb_telephones=n,
        budget_total_eur=budget,
        temps_total_minutes=minutes,
        temps_total_heures=_arrondi(minutes / 60.0, 2),
        benefice_net_cumule_eur=benefice,
        risque=repartition,
        nb_a_eviter=a_eviter,
        nb_donneurs=donneurs,
    )



def pieces_a_commander_depuis_fiches(fiches, root=None, avec_sav=False):
    """R5 : pièces manquantes des téléphones achetés encore à l'atelier, groupées.

    Seules les fiches du stock atelier (téléphones achetés) comptent, pas les
    annonces pas encore achetées. Un donneur de pièces n'est pas réparé : il
    n'ajoute aucun besoin. Un téléphone testé ou en vente non plus, ni une pièce
    déjà notée dans son carnet d'atelier. Une pièce du carnet en panne ne compte pas :
    il en faut une autre. ``avec_sav`` ajoute aussi celles dont aucune panne n'est écrite
    dans la fiche ; il faut alors toutes les fiches du stock.
    """
    from atelier_crm import etat_carnets
    from stock_pieces import liste_pieces_a_commander

    besoins, vus, donneurs = [], set(), set()
    prevues, a_remplacer = etat_carnets(root)
    for fiche in fiches or []:
        if fiche.get("source") != "stock" or fiche.get("historique"):
            continue
        donneur = fiche.get("donneur") or {}
        if donneur.get("classe") in ("donneur", "a_verifier"):
            donneurs.add(fiche.get("id"))
            continue
        carnet = prevues.get(fiche.get("id"), ())
        if fiche.get("statut") == "en_vente" or carnet is None:
            continue
        for detail in fiche.get("pieces") or []:
            piece = detail.get("piece")
            # Le stock distingue écran LCD et OLED, pas le carnet.
            if not piece or ("ecran" if piece.startswith("ecran_") else piece) in carnet:
                continue
            ident = fiche.get("id")
            # Un diagnostic sans deal a un identifiant en texte : aucun carnet où noter sa pièce.
            telephone = ident if type(ident) is int else None
            besoins.append(dict(modele=fiche.get("modele"), piece=piece, telephone=telephone))
            vus.add((ident, piece))
    if avec_sav:
        for ident, (modele, types) in a_remplacer.items():
            for type_ in sorted(types):
                # Châssis et visserie n'existent pas dans le stock : ils restent au bloc SAV.
                piece = _type_ecran(modele) if type_ == "ecran" else type_
                if ident not in donneurs and (ident, piece) not in vus:
                    besoins.append(dict(modele=modele, piece=piece, telephone=ident))
    return liste_pieces_a_commander(besoins, root=root)


def _pieces_reelles_par_deal(root):
    """{id du deal: coût réel des pièces du carnet, remboursements déduits, en centimes}.

    Vide si l'atelier (table pieces_posees) n'est pas encore présent.
    """
    if root is None:
        return {}
    chemin = Path(root) / "crm.sqlite"
    if not chemin.is_file():
        return {}
    reels = {}
    try:
        import sqlite3
        from contextlib import closing

        from crm import cout_net_cts

        with closing(sqlite3.connect(f"file:{chemin.as_posix()}?mode=ro", uri=True, timeout=5)) as db:
            tables = {x[0] for x in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "pieces_posees" not in tables:
                return {}
            db.row_factory = sqlite3.Row
            for piece in db.execute("SELECT * FROM pieces_posees"):
                deal_id = int(piece["deal_id"])
                reels[deal_id] = reels.get(deal_id, 0) + cout_net_cts(piece)
    except Exception:
        return {}
    return reels


def _cts(valeur):
    return int(round(float(valeur or 0) * 100))


def appliquer_couts_pieces_reels(fiches, root):
    """Pour les téléphones du stock dont le carnet d'atelier a des pièces posées,
    remplace le coût pièces estimé (grille) par le coût réel, en centimes entiers.
    Indique source_cout_pieces = reel ou estime.
    """
    reels = _pieces_reelles_par_deal(root)
    for fiche in fiches or []:
        estime_cts = _cts(fiche.get("cout_pieces_eur"))
        fiche["cout_pieces_estime_cts"] = estime_cts
        fiche["source_cout_pieces"] = "estime"
        fiche["cout_pieces_retenu_cts"] = estime_cts
        ident = fiche.get("id")
        if fiche.get("source") != "stock" or not reels:
            continue
        try:
            ident = int(ident)
        except (TypeError, ValueError):
            continue
        if ident not in reels:
            continue
        reel_cts = reels[ident]
        fiche["source_cout_pieces"] = "reel"
        fiche["cout_pieces_reel_cts"] = reel_cts
        fiche["cout_pieces_retenu_cts"] = reel_cts
        ecart = reel_cts - estime_cts
        fiche["cout_pieces_eur"] = _arrondi(reel_cts / 100.0)
        total_cts = _cts(fiche.get("cout_total_eur")) + ecart
        fiche["cout_total_eur"] = _arrondi(total_cts / 100.0)
        if fiche.get("benefice_net_eur") is not None:
            benef_cts = _cts(fiche.get("benefice_net_eur")) - ecart
            fiche["benefice_net_eur"] = _arrondi(benef_cts / 100.0)
            investi = float(fiche.get("cout_total_eur") or 0)
            fiche["marge_nette_pct"] = _arrondi(benef_cts / 100.0 / investi * 100.0, 2) if investi else 0.0
            heures = float(fiche.get("temps_heures") or 0)
            if heures:
                fiche["euro_par_heure"] = _arrondi(benef_cts / 100.0 / heures, 2)
    return fiches


def _mention_urssaf(taux):
    from recap_reparation import mention_marge_urssaf

    return mention_marge_urssaf(taux)


def collecter_opportunites(root, cfg=None, query=None):
    """Liste filtrée des téléphones à réparer (annonces + stock atelier)."""
    filtres = _valider_query(query)
    taux = resoudre_taux_urssaf(root=root, cfg=cfg, taux=filtres["taux_urssaf"])
    stock_index = _stock_pieces_index(root)
    couts_reels = _couts_fournisseurs(root)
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
    # Les annonces n'ont pas de diagnostic d'atelier. On vérifie leur type une
    # seule fois, en gardant la priorité des événements sur le journal du flux.
    from hors_cible import est_accessoire, est_hors_cible

    def _a_sa_place(item):
        # Un téléphone pour pièces peut être très bon marché : seul l'accessoire est alors retiré.
        if est_accessoire(item):
            return False
        return not est_hors_cible(item) or bool(_signaux_donneur(filtre_iphone.normaliser(_texte_item(item))))

    annonces = [item for item in [*events, *flux] if est_telephone(item) and _a_sa_place(item)]
    stock_eligible = [item for item in inventaire if est_telephone(item)]
    _prechauffer_analyses([
        item for item in [*stock_eligible, *annonces]
        if filtres["historique"] or str(item.get("statut") or "").strip().lower() not in STATUTS_HISTORIQUE
    ])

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
                    couts_reels=couts_reels,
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
                        couts_reels=couts_reels,
                    )
                )

    if filtres["source"] in ("tout", "annonces"):
        for item in annonces:
            if _url_deja_retenue(item):
                continue
            _ajouter(
                _fiche_depuis_item(
                    item,
                    source="annonces",
                    telephone_confirme=True,
                    taux=taux,
                    stock_index=stock_index,
                    historique=filtres["historique"],
                    couts_reels=couts_reels,
                )
            )

    appliquer_couts_pieces_reels(fiches, root)
    # Ajout : temps estimé (ouverture mutualisée), difficulté, rentabilité horaire et guide.
    from guides_reparation import enrichir as _enrichir_guide

    for fiche in fiches:
        benef = fiche.get("benefice_net_eur")
        _enrichir_guide(fiche, fiche.get("pannes") or [], 0 if benef is None else int(round(float(benef) * 100)))
    # Avant les filtres et la limite d'affichage : ils ne changent pas ce qu'il faut acheter.
    commandes = pieces_a_commander_depuis_fiches(fiches, root, avec_sav=filtres["source"] != "annonces")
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
        mention_marge_urssaf=_mention_urssaf(taux),
        urssaf_a_configurer=float(taux) <= 0,
        kpis=kpis,
        nb=len(fiches),
        opportunites=fiches,
        pieces_a_commander=commandes,
        modeles=list(couts_reparation.COUTS_PIECES),
        pannes=[
            dict(cle=cle, libelle=LIBELLES_PANNES[cle], minutes=MINUTES_PANNE[cle])
            for cle in MINUTES_PANNE
        ],
        filtres=filtres,
    )


def payload_opportunites(root, cfg=None, query=None):
    return collecter_opportunites(root, cfg=cfg, query=query)


def payload_pieces_a_commander(root, cfg=None, query=None):
    """GET /api/reparations/pieces-a-commander : liste groupée R5."""
    payload = collecter_opportunites(root, cfg=cfg, query=query)
    liste = payload.get("pieces_a_commander") or {}
    return dict(ok=True, pieces_a_commander=liste)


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
        texte_identite=_texte_identite(data),
        flags=flags,
        taux_urssaf=taux,
        stock_index=stock_index,
        stockage_go=data.get("stockage_go") or 0,
        source="simulateur",
        titre=data.get("titre") or str(modele),
        couts_reels=_couts_fournisseurs(root),
    )
    fiche["ok"] = True
    return fiche


def catalogue_pannes():
    return [
        dict(cle=cle, libelle=LIBELLES_PANNES[cle], minutes=MINUTES_PANNE[cle])
        for cle in MINUTES_PANNE
    ]
