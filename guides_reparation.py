"""Guides de réparation iPhone : temps, difficulté, outils, vigilances et rentabilité horaire.

Module pur Python, sans dépendance externe. Le temps d'ouverture / fermeture est
mutualisé : il n'est compté qu'une seule fois, même si plusieurs pièces sont
remplacées ensemble (écran + batterie, par exemple). Les montants sont en
centimes entiers (*_cts). Aucun appel réseau, aucun secret.
"""
from __future__ import annotations

import math
import unicodedata

# Ouverture + fermeture + tests, comptés une seule fois par téléphone.
MINUTES_OUVERTURE_FERMETURE = 15

NIVEAUX_DIFFICULTE = ("facile", "moyen", "avance")
LIBELLES_DIFFICULTE = {"facile": "Facile", "moyen": "Moyen", "avance": "Avancé"}

_OUTILS_BASE = (
    "Tournevis Pentalobe P2",
    "Tournevis Tri-point Y000",
    "Spatule plastique",
)

# temps = minutes ajoutées par l'intervention (hors ouverture / fermeture).
GUIDES = {
    "ecran": dict(
        libelle="Écran",
        temps=15,
        difficulte="moyen",
        outils=("Ventouse", "Pincette antistatique", "Joint d'étanchéité"),
        vigilances=(
            "Toujours débrancher la batterie avant toute autre nappe",
            "Transférer la nappe écouteur / Face ID sans la plier ni toucher le capteur",
            "Reprogrammer ou conserver la pièce d'origine pour True Tone si possible",
        ),
    ),
    "batterie": dict(
        libelle="Batterie",
        temps=10,
        difficulte="facile",
        outils=("Pincette antistatique", "Alcool isopropylique"),
        vigilances=(
            "Toujours débrancher la batterie avant toute autre nappe",
            "Tirer les languettes adhésives à plat, sans percer la batterie",
            "Ne jamais forcer sur une batterie gonflée : la décoller à l'alcool isopropylique",
        ),
    ),
    "connecteur_charge": dict(
        libelle="Connecteur de charge",
        temps=45,
        difficulte="moyen",
        outils=("Tournevis cruciforme PH000", "Pincette antistatique", "Joint d'étanchéité"),
        vigilances=(
            "Retirer la carte mère et le Taptic Engine pour accéder à la nappe de charge",
            "Photographier chaque vis avant démontage : leurs longueurs diffèrent",
            "Tester la charge, le micro et le haut-parleur avant de refermer",
        ),
    ),
    "camera_arriere": dict(
        libelle="Caméra arrière",
        temps=15,
        difficulte="moyen",
        outils=("Pincette antistatique",),
        vigilances=(
            "Toujours débrancher la batterie avant toute autre nappe",
            "Ne pas toucher les lentilles ni laisser entrer de poussière",
            "Vérifier la mise au point et l'absence de tremblement après remontage",
        ),
    ),
    "camera_avant": dict(
        libelle="Caméra avant",
        temps=15,
        difficulte="moyen",
        outils=("Pincette antistatique",),
        vigilances=(
            "Toujours débrancher la batterie avant toute autre nappe",
            "Transférer la nappe écouteur / Face ID sans la plier ni toucher le capteur",
            "Tester Face ID et la caméra avant après remontage",
        ),
    ),
    "vitre_arriere": dict(
        libelle="Vitre arrière",
        temps=75,
        difficulte="avance",
        outils=("Pistolet air chaud", "Ventouse", "Pincette antistatique", "Joint d'étanchéité"),
        vigilances=(
            "Sans laser : chauffer par petites zones et retirer les éclats un par un",
            "Protéger les nappes et la bobine de charge sous la vitre arrière",
            "Retirer tous les débris de verre avant de poser la nouvelle vitre",
        ),
    ),
    "chassis": dict(
        libelle="Châssis complet",
        temps=110,
        difficulte="avance",
        outils=("Pistolet air chaud", "Tournevis cruciforme PH000", "Pincette antistatique", "Joint d'étanchéité"),
        vigilances=(
            "Transférer chaque composant (carte mère, Face ID, caméras, Taptic Engine) un par un",
            "Photographier chaque vis avant démontage : leurs longueurs diffèrent",
            "Vérifier l'IMEI et le numéro de série du châssis avant la revente",
        ),
    ),
    "haut_parleur": dict(
        libelle="Haut-parleur",
        temps=20,
        difficulte="facile",
        outils=("Tournevis cruciforme PH000", "Pincette antistatique"),
        vigilances=(
            "Toujours débrancher la batterie avant toute autre nappe",
            "Nettoyer la grille du haut-parleur sans enfoncer de débris",
        ),
    ),
    "ecouteur": dict(
        libelle="Écouteur interne",
        temps=20,
        difficulte="moyen",
        outils=("Pincette antistatique", "Ventouse"),
        vigilances=(
            "Transférer la nappe écouteur / Face ID sans la plier ni toucher le capteur",
            "Ne pas perdre la petite grille ni le joint de l'écouteur",
        ),
    ),
    "micro": dict(
        libelle="Micro",
        temps=20,
        difficulte="moyen",
        outils=("Tournevis cruciforme PH000", "Pincette antistatique"),
        vigilances=(
            "Toujours débrancher la batterie avant toute autre nappe",
            "Tester l'enregistrement vocal et les appels avant de refermer",
        ),
    ),
    "bouton": dict(
        libelle="Bouton",
        temps=25,
        difficulte="moyen",
        outils=("Pincette antistatique", "Pistolet air chaud"),
        vigilances=(
            "Toujours débrancher la batterie avant toute autre nappe",
            "Ne pas déchirer la nappe des boutons de volume en la décollant",
        ),
    ),
    "face_id": dict(
        libelle="Face ID",
        temps=30,
        difficulte="avance",
        outils=("Pincette antistatique", "Ventouse"),
        vigilances=(
            "Le module Face ID est appairé à la carte mère : une pièce neuve ne le rétablit pas",
            "Transférer la nappe écouteur / Face ID sans la plier ni toucher le capteur",
        ),
    ),
}

INTERVENTIONS = tuple(GUIDES)

# Noms venant du diagnostic réparation, du CRM réparation ou du carnet atelier.
_ALIAS = {
    "ecran": "ecran",
    "ecran casse": "ecran",
    "ecran non officiel": "ecran",
    "vitre": "ecran",
    "batterie": "batterie",
    "batterie faible": "batterie",
    "connecteur charge": "connecteur_charge",
    "connecteur de charge": "connecteur_charge",
    "charge": "connecteur_charge",
    "camera": "camera_arriere",
    "camera hs": "camera_arriere",
    "camera arriere": "camera_arriere",
    "camera avant": "camera_avant",
    "vitre arriere": "vitre_arriere",
    "dos casse": "vitre_arriere",
    "dos": "vitre_arriere",
    "chassis": "chassis",
    "haut parleur": "haut_parleur",
    "hp": "haut_parleur",
    "micro hp hs": "haut_parleur",
    "ecouteur": "ecouteur",
    "micro": "micro",
    "bouton": "bouton",
    "boutons": "bouton",
    "face id": "face_id",
    "face id hs": "face_id",
}

# Panne générique (pour pièces, cosmétique, libellé inconnu) : temps moyen prudent.
_GENERIQUE = dict(temps=20, difficulte="moyen", outils=(), vigilances=())


def _cle(valeur) -> str:
    brut = unicodedata.normalize("NFKD", str(valeur or ""))
    brut = "".join(c for c in brut if not unicodedata.combining(c)).lower()
    brut = brut.replace("-", " ").replace("_", " ").replace("'", " ").replace("\u2019", " ")
    return " ".join(brut.split())


def normaliser_intervention(valeur) -> str:
    """Code d'intervention connu, « generique » pour une panne non répertoriée, « » si vide."""
    cle = _cle(valeur)
    if not cle:
        return ""
    if cle.replace(" ", "_") in GUIDES:
        return cle.replace(" ", "_")
    return _ALIAS.get(cle, "generique")


def _liste_pannes(pannes):
    if pannes in (None, ""):
        return []
    if isinstance(pannes, str):
        pannes = pannes.split(",")
    if isinstance(pannes, dict):
        pannes = list(pannes)
    try:
        return list(pannes)
    except TypeError:
        return [pannes]


def _entier(valeur) -> int:
    if isinstance(valeur, bool) or valeur in (None, ""):
        return 0
    try:
        return int(valeur)
    except (TypeError, ValueError, OverflowError):
        try:
            f = float(valeur)
        except (TypeError, ValueError, OverflowError):
            return 0
        return int(f) if math.isfinite(f) else 0


def interventions_normalisees(pannes) -> list:
    """Interventions dédupliquées, dans l'ordre de saisie."""
    vues = []
    for brut in _liste_pannes(pannes)[:30]:
        code = normaliser_intervention(brut)
        if code and code not in vues:
            vues.append(code)
    return vues


def estimer_intervention(pannes, marge_nette_cts=0) -> dict:
    """Temps, difficulté, outils, vigilances et rentabilité horaire d'une réparation.

    temps_estime_min = ouverture / fermeture (une seule fois) + temps de chaque
    intervention distincte. rentabilite_horaire_cts = marge nette par heure, en
    centimes entiers, 0 si la marge ou le temps n'est pas strictement positif.
    """
    codes = interventions_normalisees(pannes)
    if not codes:
        return dict(
            interventions=[],
            temps_estime_min=0,
            difficulte="facile",
            difficulte_libelle=LIBELLES_DIFFICULTE["facile"],
            rentabilite_horaire_cts=0,
            outils=[],
            vigilances=[],
            resume_court="",
            guide=dict(outils=[], vigilances=[], resume_court=""),
        )
    temps = MINUTES_OUVERTURE_FERMETURE
    niveau = 0
    outils = list(_OUTILS_BASE)
    vigilances = []
    for code in codes:
        g = GUIDES.get(code, _GENERIQUE)
        temps += int(g["temps"])
        niveau = max(niveau, NIVEAUX_DIFFICULTE.index(g["difficulte"]))
        for o in g["outils"]:
            if o not in outils:
                outils.append(o)
        for v in g["vigilances"]:
            if v not in vigilances:
                vigilances.append(v)
    difficulte = NIVEAUX_DIFFICULTE[niveau]
    marge = _entier(marge_nette_cts)
    horaire = int(round(marge * 60 / temps)) if temps > 0 and marge > 0 else 0
    resume = "~%d min · %s" % (temps, LIBELLES_DIFFICULTE[difficulte])
    outils = outils[:8]
    vigilances = vigilances[:6]
    return dict(
        interventions=codes,
        temps_estime_min=int(temps),
        difficulte=difficulte,
        difficulte_libelle=LIBELLES_DIFFICULTE[difficulte],
        rentabilite_horaire_cts=horaire,
        outils=outils,
        vigilances=vigilances,
        resume_court=resume,
        guide=dict(outils=list(outils), vigilances=list(vigilances), resume_court=resume),
    )


def euros_horaire(cts) -> str:
    """« 90 €/h » à partir de centimes entiers par heure (arrondi à l'euro)."""
    cts = _entier(cts)
    if cts <= 0:
        return ""
    return "%d €/h" % int(round(cts / 100))


def pastille(estimation) -> str:
    """Pastille sobre « ~40 min · 90 €/h · Facile » (sans €/h si rentabilité nulle)."""
    if not estimation or int(estimation.get("temps_estime_min") or 0) <= 0:
        return ""
    morceaux = ["~%d min" % int(estimation["temps_estime_min"])]
    horaire = euros_horaire(estimation.get("rentabilite_horaire_cts"))
    if horaire:
        morceaux.append(horaire)
    morceaux.append(LIBELLES_DIFFICULTE.get(estimation.get("difficulte"), "Moyen"))
    return " · ".join(morceaux)


def enrichir(cible: dict, pannes, marge_nette_cts=0) -> dict:
    """Ajoute temps, difficulté, rentabilité horaire, guide et pastille à un dictionnaire."""
    if not isinstance(cible, dict):
        return cible
    est = estimer_intervention(pannes, marge_nette_cts)
    cible["temps_estime_min"] = est["temps_estime_min"]
    cible["difficulte"] = est["difficulte"]
    cible["difficulte_libelle"] = est["difficulte_libelle"]
    cible["rentabilite_horaire_cts"] = est["rentabilite_horaire_cts"]
    cible["guide"] = est["guide"]
    cible["pastille_temps"] = pastille(est)
    return cible
