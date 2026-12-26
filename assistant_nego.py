"""Assistant de négociation intelligent Vinted + Leboncoin (préparation locale uniquement).

Calcule un plan de négociation en centimes entiers pour une annonce iPhone à
réparer (diagnostic_reparation.py / couts_reparation.py) ou une barrette RAM
DDR4 / DDR5 (searcher.py). Génère trois messages prêts à copier-coller.

Aucun envoi de message, aucun achat, aucun appel réseau : tout reste local.
Les messages destinés au vendeur ne contiennent jamais de marge, de prix de
revente, ni aucune note interne.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
import unicodedata
from contextlib import closing
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

from diagnostic_reparation import (
    LIBELLES_PANNES,
    MARGE_MIN_PEPITE_DEFAUT_CTS,
    PANNES_CANONIQUES,
    PLAFOND_TOTAL_DEFAUT_CTS,
    diagnostiquer_annonce_iphone,
    estimer_cout_pieces_cts,
    estimer_frais_cts,
    estimer_malus_revente_cts,
    sources_pieces,
)
from recap_reparation import euros_cts, mention_marge_urssaf

BUDGET_DEFAUT_CTS = PLAFOND_TOTAL_DEFAUT_CTS  # 230,00 € tout compris
MARGE_CIBLE_DEFAUT_CTS = MARGE_MIN_PEPITE_DEFAUT_CTS  # 55,00 € net
PLATEFORMES = ("vinted", "leboncoin")
PRIX_MAX_CTS = 1_000_000  # 10 000 €
PAS_ARRONDI_CTS = 500  # 5 €
RATIO_OUVERTURE_PCT = 82  # -18 % sous le plafond (fourchette -15 % / -20 %)
RATIO_PLANCHER_PCT = 80  # jamais plus de -20 % sous le plafond
SEUIL_TROP_CHER_PCT = 35
PRIX_MINIMUM_CTS = 100  # 1 € : en dessous, aucune offre crédible
BLOC_CODE = chr(96) * 3

LIBELLES_STATUT = {
    "deja_pepite": "Déjà pépite",
    "negociable": "Négociable",
    "trop_cher": "Trop cher",
    "a_eviter": "À éviter",
}

TONS = (
    ("poli", "Poli & courtois"),
    ("rapide", "Rapide / paiement immédiat"),
    ("argumente", "Argumenté sur la panne"),
)

# Mots interdits dans un message destiné au vendeur (anti-fuite).
MOTS_INTERDITS_MESSAGES = (
    "marge",
    "revente",
    "revendre",
    "revend",
    "resell",
    "bénéfice",
    "benefice",
    "urssaf",
    "cotisation",
    "profit",
    "rentab",
    "plafond",
    "budget",
    "interne",
)

# Cotes de revente prudentes RAM (centimes), par capacité totale en Go.
REVENTE_RAM_CTS = {
    "ddr5": {16: 5500, 32: 9000, 64: 17000},
    "ddr4": {8: 1500, 16: 2800, 32: 5000, 64: 9000},
}

_PANNES_ALIAS = {
    "ecran": "ecran",
    "ecran casse": "ecran",
    "vitre_arriere": "vitre_arriere",
    "vitre arriere": "vitre_arriere",
    "dos": "vitre_arriere",
    "batterie": "batterie",
    "chassis": "chassis",
    "face_id": "face_id",
    "face id": "face_id",
    "camera": "camera",
    "connecteur_charge": "connecteur_charge",
    "connecteur de charge": "connecteur_charge",
    "charge": "connecteur_charge",
}

_PANNES_TEXTE = {
    "ecran": "un écran fissuré",
    "vitre_arriere": "une vitre arrière abîmée",
    "batterie": "une batterie faible",
    "chassis": "un châssis marqué",
    "face_id": "un Face ID à vérifier",
    "camera": "une caméra à revoir",
    "connecteur_charge": "un connecteur de charge capricieux",
}


class ErreurNego(ValueError):
    """Entrée invalide : répondue en 400 par le CRM."""


def _sans_accents(texte) -> str:
    t = unicodedata.normalize("NFKD", str(texte or ""))
    return "".join(c for c in t if not unicodedata.combining(c)).lower()


def euros_message(cts: int) -> str:
    """Montant écrit comme à la main : 8000 -> « 80 », 8050 -> « 80,50 »."""
    n = max(0, int(cts))
    if n % 100 == 0:
        return str(n // 100)
    return f"{n // 100},{n % 100:02d}"


def _decimal_en_centimes(valeur, nom: str) -> int:
    if isinstance(valeur, bool) or valeur is None or isinstance(valeur, (list, dict)):
        raise ErreurNego(f"{nom} invalide")
    texte = str(valeur).strip().replace("€", "").replace(" ", "").replace("\u00a0", "").replace(",", ".")
    if not re.fullmatch(r"\d{1,7}(?:\.\d{1,2})?", texte):
        raise ErreurNego(f"{nom} invalide")
    try:
        d = Decimal(texte)
    except InvalidOperation:
        raise ErreurNego(f"{nom} invalide")
    return int((d * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _centimes_stricts(valeur, nom: str, *, mini: int = 0, maxi: int = PRIX_MAX_CTS) -> int:
    if isinstance(valeur, bool) or not isinstance(valeur, int):
        raise ErreurNego(f"{nom} doit être un entier en centimes")
    if not mini <= valeur <= maxi:
        raise ErreurNego(f"{nom} hors limites")
    return valeur


def _texte(valeur, nom, maxi):
    if valeur is None:
        return ""
    if not isinstance(valeur, str):
        raise ErreurNego(f"{nom} doit être du texte")
    if len(valeur) > maxi:
        raise ErreurNego(f"{nom} trop long")
    return valeur.strip()


def normaliser_plateforme(valeur) -> str:
    if valeur in (None, ""):
        return "vinted"
    if not isinstance(valeur, str):
        raise ErreurNego("plateforme invalide")
    p = valeur.strip().lower()
    if p not in PLATEFORMES:
        raise ErreurNego("plateforme inconnue (vinted ou leboncoin)")
    return p


def _normaliser_pannes_explicites(pannes):
    if pannes in (None, ""):
        return None
    if isinstance(pannes, str):
        pannes = [p for p in re.split(r"[,;/]", pannes) if p.strip()]
    if not isinstance(pannes, (list, tuple)):
        raise ErreurNego("pannes doit être une liste")
    if len(pannes) > 12:
        raise ErreurNego("trop de pannes")
    sortie = []
    for p in pannes:
        if not isinstance(p, str):
            raise ErreurNego("panne invalide")
        cle = " ".join(_sans_accents(p).replace("-", " ").split())
        code = _PANNES_ALIAS.get(cle) or _PANNES_ALIAS.get(cle.replace(" ", "_"))
        if code is None:
            raise ErreurNego("panne inconnue")
        if code not in sortie:
            sortie.append(code)
    return [p for p in PANNES_CANONIQUES if p in sortie]


def detecter_type_annonce(titre: str, description: str = "", niche: str | None = None) -> str:
    """« ddr4 », « ddr5 » ou « iphone »."""
    n = str(niche or "").strip().lower()
    if n in ("ddr4", "ddr5"):
        return n
    texte = _sans_accents(f"{titre} {description}")
    if "iphone" in texte or n == "iphone":
        return "iphone"
    if re.search(r"\bddr[ -]?4\b|\bpc4\b", texte):
        return "ddr4"
    if re.search(r"\bddr[ -]?5\b|\bpc5\b", texte):
        return "ddr5"
    return "iphone"


def _arrondir_ouverture(plafond: int, prix_annonce: int) -> int:
    """Offre d'ouverture : environ -18 % sous le plafond, arrondie aux 5 EUR
    inferieurs, en restant entre -15 % et -20 % quand le pas de 5 EUR le permet.

    Pour les petits plafonds (RAM), le pas de 5 EUR est trop grossier : on
    arrondit alors a l'euro. Jamais au-dessus du plafond ni du prix affiche."""
    if plafond <= 0:
        return 0
    cible = plafond * RATIO_OUVERTURE_PCT // 100
    bas = plafond * RATIO_PLANCHER_PCT // 100
    haut = plafond * 85 // 100
    candidats = []
    for pas in (PAS_ARRONDI_CTS, 100):
        candidats.append(cible // pas * pas)
        candidats.append(-(-bas // pas) * pas)
    candidats = [c for c in candidats if 0 < c <= plafond]
    dans_bande = [c for c in candidats if bas <= c <= haut]
    if dans_bande:
        multiples = [c for c in dans_bande if c % PAS_ARRONDI_CTS == 0]
        offre = max(multiples) if multiples else max(dans_bande)
    elif candidats:
        offre = min(candidats, key=lambda c: (abs(c - cible), -c))
    else:
        offre = plafond
    return int(min(offre, plafond, prix_annonce))


def _prix_max_sous_limite(limite_cts: int, couts_fixes_cts: int, plateforme: str, frais_fixes, prix_annonce: int) -> int:
    """Plus grand prix p <= prix_annonce tel que p + frais(p) + coûts fixes <= limite."""
    bas, haut, meilleur = 0, max(0, int(prix_annonce)), -1
    while bas <= haut:
        milieu = (bas + haut) // 2
        frais = frais_fixes if frais_fixes is not None else estimer_frais_cts(milieu, plateforme)
        if milieu + frais + couts_fixes_cts <= limite_cts:
            meilleur = milieu
            bas = milieu + 1
        else:
            haut = milieu - 1
    return meilleur


def _marge_a(prix: int, revente: int, pieces: int, plateforme: str, frais_fixes, urssaf: int):
    frais = frais_fixes if frais_fixes is not None else estimer_frais_cts(prix, plateforme)
    return revente - prix - frais - pieces - urssaf, frais


def _liste_pannes_texte(pannes) -> str:
    noms = [_PANNES_TEXTE.get(p, LIBELLES_PANNES.get(p, p).lower()) for p in pannes]
    if not noms:
        return ""
    if len(noms) == 1:
        return noms[0]
    return ", ".join(noms[:-1]) + " et " + noms[-1]


def _nettoyer_titre(titre: str) -> str:
    return re.sub(r"\s+", " ", str(titre or "")).strip()[:80]


def generer_messages(*, offre: int, plateforme: str, pannes, cout_pieces: int, objet: str, type_annonce: str) -> list:
    """Trois messages prêts à copier. Aucune donnée interne (marge, revente…)."""
    prix = euros_message(offre)
    poli = (
        f"Bonjour, votre annonce m'intéresse beaucoup. Seriez-vous d'accord pour me le céder à {prix} € ? "
        f"Merci pour votre réponse et bonne journée !"
    )
    if plateforme == "leboncoin":
        rapide = (
            f"Bonjour, je suis très intéressé et disponible rapidement. Je peux venir le récupérer "
            f"et payer immédiatement {prix} € si cela vous convient. Bonne journée !"
        )
    else:
        rapide = (
            f"Bonjour, cela m'intéresse. Je peux acheter dans la foulée à {prix} €, paiement immédiat. "
            f"Est-ce que cela vous irait ? Merci !"
        )
    pannes_txt = _liste_pannes_texte(pannes)
    if type_annonce in ("ddr4", "ddr5"):
        argumente = (
            f"Bonjour, je suis intéressé par votre lot de mémoire. Je vous propose {prix} €, "
            f"avec un paiement rapide. Merci et bonne journée !"
        )
    elif pannes_txt:
        cout = ""
        if cout_pieces > 0:
            arrondi = ((int(cout_pieces) + 99) // 100) * 100
            cout = f" La remise en état (pièces) me coûtera environ {euros_message(arrondi)} €."
        article = "il y a" if not pannes_txt.startswith(("un ", "une ")) else "il y a"
        argumente = (
            f"Bonjour, votre annonce m'intéresse. D'après la description, {article} {pannes_txt}.{cout} "
            f"En tenant compte de ces réparations, je peux vous proposer {prix} €. Merci et bonne journée !"
        )
    else:
        argumente = (
            f"Bonjour, votre annonce m'intéresse. Après avoir regardé l'état décrit, "
            f"je vous propose {prix} €, paiement rapide. Merci et bonne journée !"
        )
    textes = {"poli": poli, "rapide": rapide, "argumente": argumente}
    return [dict(ton=ton, libelle=libelle, texte=textes[ton]) for ton, libelle in TONS]


def message_contient_fuite(texte: str) -> bool:
    t = _sans_accents(texte)
    return any(_sans_accents(mot) in t for mot in MOTS_INTERDITS_MESSAGES)


def _refus(motif: str, base: dict) -> dict:
    sortie = dict(base)
    sortie.update(
        faisable=False,
        motif_refus=motif,
        statut_prix="a_eviter",
        statut_libelle=LIBELLES_STATUT["a_eviter"],
        prix_max_rentable_centimes=None,
        offre_ouverture_centimes=None,
        contre_offre_max_centimes=None,
        marge_ouverture_centimes=None,
        marge_plafond_centimes=None,
        messages=[],
    )
    return sortie


def revente_ram_negociation(generation: str, go: int) -> tuple[int, str]:
    """Cote de revente RAM (centimes) lue dans la grille de niches.py.

    Repli sur l'ancienne table locale uniquement si le kit manque dans la grille.
    Renvoie (cote, source) avec source niches ou repli.
    """
    try:
        from niches import revente_ram_cts

        cote = int(revente_ram_cts(generation, go) or 0)
    except Exception:
        cote = 0
    if cote > 0:
        return cote, "niches"
    return int(REVENTE_RAM_CTS.get(generation, {}).get(go, 0) or 0), "repli"

def _analyse_ram(titre: str, description: str, generation: str) -> dict:
    from searcher import clean, extraire_kit, inferer_format

    t = clean(f"{titre} {description}")
    try:
        total, kit, valide = extraire_kit(t)
    except Exception:
        total, kit, valide = 0, "", False
    try:
        fmt = inferer_format(t) or ""
    except Exception:
        fmt = ""
    go = int(total) if valide and total else 0
    if not go:
        kits = {int(a) * int(b) for a, b in re.findall(r"(\d)\s*x\s*(4|8|16|32)(?!\d)", t)}
        if len(kits) == 1:
            go = kits.pop()
    exclusions = []
    if re.search(r"\b(?:hs|en panne|defectueu\w*|ne fonctionne pas|morte?s?|grillee?s?|pour pieces|non testee?s?)\b", t):
        exclusions.append("RAM en panne, non testée ou pour pièces")
    return dict(go=go, kit=kit or "", format=fmt, exclusions=exclusions, generation=generation)


def _couts_fournisseurs(root) -> dict:
    """Vrais coûts de pièces du CRM ; vide sans base, et la grille fixe s'applique."""
    if root is None:
        return {}
    try:
        from fournisseurs_pieces import couts_reels

        return couts_reels(root)
    except Exception:
        return {}


def calculer_plan_nego(
    titre: str = "",
    description: str = "",
    *,
    modele: str | None = None,
    pannes=None,
    prix_annonce_centimes: int | None = None,
    prix_annonce_euros=None,
    plateforme: str = "vinted",
    budget_max_centimes: int = BUDGET_DEFAUT_CTS,
    marge_nette_cible_centimes: int = MARGE_CIBLE_DEFAUT_CTS,
    taux_urssaf=None,
    frais_port_protection_centimes: int | None = None,
    niche: str | None = None,
    root=None,
    cfg=None,
) -> dict:
    """Plan de négociation complet (centimes entiers)."""
    titre = _texte(titre, "titre", 300)
    description = _texte(description, "description", 5000)
    modele = _texte(modele, "modèle", 60)
    plateforme = normaliser_plateforme(plateforme)
    if prix_annonce_centimes not in (None, ""):
        prix = _centimes_stricts(prix_annonce_centimes, "prix_annonce_centimes", mini=1)
    elif prix_annonce_euros not in (None, ""):
        prix = _decimal_en_centimes(prix_annonce_euros, "prix")
        if not 0 < prix <= PRIX_MAX_CTS:
            raise ErreurNego("prix hors limites")
    else:
        raise ErreurNego("Prix de l'annonce manquant")
    budget = _centimes_stricts(budget_max_centimes, "budget_max_centimes", mini=1)
    marge_cible = _centimes_stricts(marge_nette_cible_centimes, "marge_nette_cible_centimes")
    frais_fixes = None
    if frais_port_protection_centimes not in (None, ""):
        frais_fixes = _centimes_stricts(frais_port_protection_centimes, "frais_port_protection_centimes", maxi=100_000)
    taux = None
    if taux_urssaf not in (None, ""):
        from fiscalite_resell import valider_taux_urssaf

        if isinstance(taux_urssaf, bool):
            raise ErreurNego("taux URSSAF invalide")
        try:
            taux = float(valider_taux_urssaf(taux_urssaf))
        except (TypeError, ValueError):
            raise ErreurNego("taux URSSAF invalide")
    if taux is None:
        from fiscalite_resell import resoudre_taux_urssaf

        try:
            taux = float(resoudre_taux_urssaf(root=root, cfg=cfg))
        except Exception:
            taux = 0.0
    pannes_explicites = _normaliser_pannes_explicites(pannes)

    texte_titre = f"{modele} {titre}".strip() if modele else titre
    type_annonce = detecter_type_annonce(texte_titre, description, niche)
    base = dict(
        type_annonce=type_annonce,
        plateforme=plateforme,
        prix_annonce_centimes=prix,
        prix_annonce_texte=euros_cts(prix),
        budget_max_centimes=budget,
        marge_nette_cible_centimes=marge_cible,
        taux_urssaf=taux,
        mention_marge_urssaf=mention_marge_urssaf(taux),
        envoi_automatique=False,
        achat_automatique=False,
    )

    if type_annonce in ("ddr4", "ddr5"):
        ram = _analyse_ram(texte_titre, description, type_annonce)
        base.update(
            modele=(f"{type_annonce.upper()} {ram['go']} Go" if ram["go"] else type_annonce.upper()),
            pannes=[],
            pannes_libelles=[],
            cout_pieces_centimes=0,
            ram_go=ram["go"],
            ram_format=ram["format"],
        )
        if ram["exclusions"]:
            return _refus("Annonce à éviter : " + ", ".join(ram["exclusions"]) + ".", base)
        revente, source_revente = revente_ram_negociation(type_annonce, ram["go"])
        base["source_revente_ram"] = source_revente
        if not revente:
            return _refus("Capacité de RAM non reconnue : impossible d'estimer un prix rentable.", base)
        pieces = 0
    else:
        couts = _couts_fournisseurs(root)
        diag = diagnostiquer_annonce_iphone(
            texte_titre,
            description,
            prix,
            frais_estimes_cts=frais_fixes,
            plateforme=plateforme,
            plafond_total_cts=budget,
            marge_min_cts=marge_cible,
            couts_reels=couts,
        )
        pannes_retenues = list(diag["pannes"])
        pieces, detail = int(diag["cout_pieces_estime_cts"]), diag["detail_pieces_cts"]
        revente = int(diag["prix_revente_estime_cts"])
        if pannes_explicites is not None and not diag["exclu"]:
            pannes_retenues = pannes_explicites
            pieces, detail = estimer_cout_pieces_cts(diag["modele"], pannes_retenues, couts)
            brut = int(diag["prix_revente_brut_cts"])
            revente = max(0, brut - estimer_malus_revente_cts(brut, pannes_retenues))
        base.update(
            modele=diag["modele"],
            stockage_go=diag["stockage_go"],
            pannes=pannes_retenues,
            pannes_libelles=[LIBELLES_PANNES[p] for p in pannes_retenues],
            cout_pieces_centimes=pieces,
            score_confiance=diag["score_confiance"],
            # Pour toi seul : le fournisseur n'entre dans aucun message au vendeur.
            **sources_pieces(diag["modele"], detail, couts),
        )
        if diag["exclu"]:
            raisons = ", ".join(diag["raisons_exclusion_libelles"]) or "annonce exclue"
            return _refus(f"Annonce à éviter : {raisons}. Aucune offre proposée.", base)
        if not diag["modele"]:
            return _refus("Modèle d'iPhone non reconnu : impossible d'estimer un prix rentable.", base)
        if not revente:
            return _refus("Prix de revente impossible à estimer pour ce modèle.", base)

    if type_annonce in ("ddr4", "ddr5") and marge_cible == MARGE_CIBLE_DEFAUT_CTS:
        # Marge cible telephone (55 EUR) trop haute pour une barrette :
        # pour la RAM, marge cible par defaut = 20 % de la revente estimee (5 EUR min).
        marge_cible = max(500, revente * 20 // 100)
        base["marge_nette_cible_centimes"] = marge_cible
        base["marge_cible_adaptee_ram"] = True
    urssaf = int((Decimal(revente) * Decimal(str(taux))).quantize(Decimal(1), rounding=ROUND_HALF_UP)) if taux > 0 else 0
    base["cout_urssaf_centimes"] = urssaf
    limite = min(budget, revente - urssaf - marge_cible)
    plafond = _prix_max_sous_limite(limite, pieces, plateforme, frais_fixes, prix)
    if plafond < PRIX_MINIMUM_CTS:
        frais_zero = frais_fixes if frais_fixes is not None else estimer_frais_cts(0, plateforme)
        if pieces + frais_zero >= budget:
            motif = "Hors budget irrécupérable : pièces et frais dépassent déjà le budget tout compris."
        else:
            motif = "Aucune offre rentable : la marge cible n'est pas atteignable, même à très bas prix."
        return _refus(motif, base)

    ouverture = _arrondir_ouverture(plafond, prix)
    marge_ouverture, frais_ouverture = _marge_a(ouverture, revente, pieces, plateforme, frais_fixes, urssaf)
    marge_plafond, frais_plafond = _marge_a(plafond, revente, pieces, plateforme, frais_fixes, urssaf)
    frais_annonce = frais_fixes if frais_fixes is not None else estimer_frais_cts(prix, plateforme)

    if prix <= plafond:
        statut = "deja_pepite"
    elif (prix - plafond) * 100 <= prix * SEUIL_TROP_CHER_PCT:
        statut = "negociable"
    else:
        statut = "trop_cher"

    messages = generer_messages(
        offre=ouverture,
        plateforme=plateforme,
        pannes=base.get("pannes") or [],
        cout_pieces=pieces,
        objet=base.get("modele") or "téléphone",
        type_annonce=type_annonce,
    )
    messages = [m for m in messages if not message_contient_fuite(m["texte"])]
    reduction_pct = round(max(0, prix - plafond) * 100 / prix, 1) if prix else 0.0
    base.update(
        faisable=True,
        motif_refus="",
        statut_prix=statut,
        statut_libelle=LIBELLES_STATUT[statut],
        prix_max_rentable_centimes=int(plafond),
        offre_ouverture_centimes=int(ouverture),
        contre_offre_max_centimes=int(plafond),
        marge_ouverture_centimes=int(marge_ouverture),
        marge_plafond_centimes=int(marge_plafond),
        frais_annonce_centimes=int(frais_annonce),
        frais_ouverture_centimes=int(frais_ouverture),
        frais_plafond_centimes=int(frais_plafond),
        cout_total_ouverture_centimes=int(ouverture + frais_ouverture + pieces),
        cout_total_plafond_centimes=int(plafond + frais_plafond + pieces),
        reduction_necessaire_pct=reduction_pct,
        messages=messages,
    )
    for cle in ("prix_max_rentable", "offre_ouverture", "contre_offre_max", "marge_ouverture", "marge_plafond", "cout_pieces"):
        base[f"{cle}_texte"] = euros_cts(base[f"{cle}_centimes"])
    return base


_CHAMPS_AUTORISES = {
    "titre", "description", "annonce", "modele", "pannes", "niche",
    "prix_annonce_centimes", "prix_annonce_euros", "prix_euros", "prix",
    "plateforme", "budget_max_centimes", "budget_max_euros",
    "marge_nette_cible_centimes", "marge_cible_euros", "taux_urssaf",
    "frais_port_protection_centimes", "frais_euros", "url",
}


def _montant_optionnel(donnees, cles_cts, cles_eur, nom, defaut):
    for cle in cles_cts:
        if donnees.get(cle) not in (None, ""):
            return _centimes_stricts(donnees[cle], nom, mini=0)
    for cle in cles_eur:
        if donnees.get(cle) not in (None, ""):
            cts = _decimal_en_centimes(donnees[cle], nom)
            if cts > PRIX_MAX_CTS:
                raise ErreurNego(f"{nom} hors limites")
            return cts
    return defaut



def attacher_risque(plan: dict, titre="", description="") -> dict:
    """Ajoute le risque d'arnaque au plan. Ne change aucun montant, n'envoie rien."""
    from anti_arnaque import evaluer_risque_annonce, risque_public

    titre = str(titre or plan.get("titre_affiche") or "")
    description = str(description or "")
    type_annonce = str(plan.get("type_annonce") or "iphone")
    revente = 0
    try:
        if type_annonce in ("ddr4", "ddr5"):
            revente, _ = revente_ram_negociation(type_annonce, int(plan.get("ram_go") or 0))
        else:
            from diagnostic_reparation import diagnostiquer_annonce_iphone

            texte_titre = titre
            diag = diagnostiquer_annonce_iphone(texte_titre, description, int(plan.get("prix_annonce_centimes") or 0) or 1)
            revente = int(diag.get("prix_revente_estime_cts") or 0)
    except Exception:
        revente = 0
    try:
        risque = risque_public(
            evaluer_risque_annonce(
                titre,
                description,
                prix_cts=int(plan.get("prix_annonce_centimes") or 0),
                prix_revente_cts=int(revente or 0),
                pannes=list(plan.get("pannes") or []),
                categorie=type_annonce if type_annonce in ("ddr4", "ddr5") else "iphone",
            )
        )
    except Exception:
        risque = dict(niveau="ambre", score_risque=30, signaux=["Analyse de risque indisponible : vérifie l'annonce à la main"], questions_vendeur=[], message_verif="")
    plan["risque"] = risque
    if risque.get("niveau") == "rouge":
        plan["verdict_risque"] = "Risque d'arnaque élevé : vérifie l'annonce avant toute offre."
        plan["alerte_risque"] = True
    elif risque.get("niveau") == "ambre":
        plan["verdict_risque"] = "Vigilance : points à vérifier avec le vendeur avant d'acheter."
        plan["alerte_risque"] = False
    else:
        plan["verdict_risque"] = ""
        plan["alerte_risque"] = False
    return plan


def payload_calculer(data, root=None, cfg=None) -> dict:
    """Valide le corps JSON de POST /api/nego/calculer et calcule le plan."""
    if not isinstance(data, dict):
        raise ErreurNego("Corps JSON attendu")
    inconnus = sorted(str(k) for k in set(data) - _CHAMPS_AUTORISES)
    if inconnus:
        raise ErreurNego("Champ inconnu : " + ", ".join(x[:30] for x in inconnus[:3]))
    titre = data.get("titre")
    if titre in (None, "") and data.get("annonce") not in (None, ""):
        titre = data.get("annonce")
    prix_cts = None
    prix_eur = None
    if data.get("prix_annonce_centimes") not in (None, ""):
        prix_cts = data["prix_annonce_centimes"]
    else:
        for cle in ("prix_annonce_euros", "prix_euros", "prix"):
            if data.get(cle) not in (None, ""):
                prix_eur = data[cle]
                break
        if prix_eur is None:
            raise ErreurNego("Prix de l'annonce manquant")
    budget = _montant_optionnel(data, ("budget_max_centimes",), ("budget_max_euros",), "budget", BUDGET_DEFAUT_CTS)
    if not budget:
        raise ErreurNego("budget hors limites")
    marge = _montant_optionnel(data, ("marge_nette_cible_centimes",), ("marge_cible_euros",), "marge cible", MARGE_CIBLE_DEFAUT_CTS)
    frais = _montant_optionnel(data, ("frais_port_protection_centimes",), ("frais_euros",), "frais", None)
    plateforme = data.get("plateforme")
    if plateforme in (None, "") and "leboncoin" in str(data.get("url") or "").lower():
        plateforme = "leboncoin"
    niche = data.get("niche")
    if niche is not None and not isinstance(niche, str):
        raise ErreurNego("niche invalide")
    plan = calculer_plan_nego(
        titre or "",
        data.get("description") or "",
        modele=data.get("modele"),
        pannes=data.get("pannes"),
        prix_annonce_centimes=prix_cts,
        prix_annonce_euros=prix_eur,
        plateforme=plateforme if plateforme not in (None, "") else "vinted",
        budget_max_centimes=budget,
        marge_nette_cible_centimes=marge,
        taux_urssaf=data.get("taux_urssaf"),
        frais_port_protection_centimes=frais,
        niche=niche,
        root=root,
        cfg=cfg,
    )
    plan["ok"] = True
    titre_risque = titre or ""
    if modele_txt := (data.get("modele") or ""):
        titre_risque = f"{modele_txt} {titre_risque}".strip()
    return attacher_risque(plan, titre_risque, data.get("description") or "")


SUIVI_FICHIER = "nego_suivi.sqlite"


def _empreinte(texte: str) -> str:
    return hashlib.sha256(texte.encode("utf-8")).hexdigest()


def _url_propre(valeur) -> str:
    url = str(valeur or "").strip()
    if not url:
        return ""
    if len(url) > 300 or not re.fullmatch(
        r"https://(?:www\.)?(?:vinted\.fr/items/\d+[^\s]*|leboncoin\.fr/ad/[\w/-]+)", url
    ):
        raise ErreurNego("URL d'annonce invalide")
    return url


def suivi_nego(root, demande=None) -> dict:
    """Liste (demande=None) ou enregistre localement une offre préparée. Aucun envoi."""
    root = Path(root)
    with closing(sqlite3.connect(root / SUIVI_FICHIER, timeout=3)) as db, db:
        if demande is not None:
            db.execute("BEGIN IMMEDIATE")
        db.execute(
            """CREATE TABLE IF NOT EXISTS nego_suivi(
                id INTEGER PRIMARY KEY AUTOINCREMENT, cle TEXT UNIQUE, creation REAL,
                contenu TEXT, version INTEGER)"""
        )
        if demande is not None:
            if not isinstance(demande, dict):
                raise ErreurNego("Corps JSON attendu")
            plan = payload_calculer({k: v for k, v in demande.items() if k not in ("url", "ton", "enregistrer")}, root=root)
            if not plan.get("faisable"):
                raise ErreurNego("Annonce à éviter : rien à enregistrer dans le suivi")
            ton = demande.get("ton") or "poli"
            if ton not in dict(TONS):
                raise ErreurNego("ton inconnu")
            url = _url_propre(demande.get("url"))
            message = next((m["texte"] for m in plan["messages"] if m["ton"] == ton), "")
            titre = str(demande.get("titre") or demande.get("annonce") or plan.get("modele") or "Annonce")[:200]
            cle = url or _empreinte(f"{titre}|{plan['prix_annonce_centimes']}|{plan['plateforme']}")[:24]
            fiche = dict(
                titre=titre,
                description=str(demande.get("description") or "")[:5000],
                url=url,
                plateforme=plan["plateforme"],
                type_annonce=plan["type_annonce"],
                prix_annonce_centimes=plan["prix_annonce_centimes"],
                offre_ouverture_centimes=plan["offre_ouverture_centimes"],
                contre_offre_max_centimes=plan["contre_offre_max_centimes"],
                statut_prix=plan["statut_prix"],
                ton=ton,
                message=message,
                etat="préparée",
                envoye=False,
            )
            contenu = json.dumps(fiche, ensure_ascii=False, sort_keys=True)
            ligne = db.execute("SELECT id, version FROM nego_suivi WHERE cle=?", (cle,)).fetchone()
            if ligne:
                db.execute(
                    "UPDATE nego_suivi SET contenu=?, version=?, creation=? WHERE id=?",
                    (contenu, int(ligne[1]) + 1, time.time(), ligne[0]),
                )
            else:
                db.execute(
                    "INSERT INTO nego_suivi(cle, creation, contenu, version) VALUES (?,?,?,1)",
                    (cle, time.time(), contenu),
                )
        offres = []
        for ident, creation, contenu, version in db.execute(
            "SELECT id, creation, contenu, version FROM nego_suivi ORDER BY creation DESC LIMIT 200"
        ):
            try:
                x = json.loads(contenu)
            except ValueError:
                continue
            offres.append(dict(x, id=ident, creation=creation, version=version, empreinte=_empreinte(contenu)))
    return dict(ok=True, offres=offres, envoi_automatique=False)


def embed_nego(plan: dict):
    """Embed Discord du plan de négociation (français)."""
    from style_discord import embed_systeme

    try:
        from discord.utils import escape_markdown
    except Exception:
        def escape_markdown(t):
            return t

    verdict = plan.get("statut_libelle") or LIBELLES_STATUT.get(plan.get("statut_prix"), "À éviter")
    titre_annonce = escape_markdown(_nettoyer_titre(plan.get("titre_affiche") or plan.get("modele") or "Annonce"))
    plateforme = "Leboncoin" if plan.get("plateforme") == "leboncoin" else "Vinted"
    carte = embed_systeme(
        f"🤝 Négociation · {verdict}",
        f"{titre_annonce} · {plateforme} · prix affiché {plan.get('prix_annonce_texte')}",
        niche="systeme",
    )
    carte.set_footer(text="Préparation locale uniquement · aucun message envoyé")
    if not plan.get("faisable"):
        carte.add_field(name="⛔ À éviter", value=str(plan.get("motif_refus") or "Annonce exclue")[:1024], inline=False)
        _champ_risque(carte, plan)
        return carte
    if plan.get("type_annonce") in ("ddr4", "ddr5"):
        pannes = "RAM " + str(plan.get("ram_go") or "") + " Go"
    else:
        pannes = ", ".join(plan.get("pannes_libelles") or []) or "aucune panne détectée"
    # Nom de fournisseur saisi à la main : ni mise en forme, ni lien déguisé.
    source = escape_markdown(str(plan.get("source_pieces_libelle") or "").replace("](", "] ("))
    source = f" · {source}" if source else ""
    carte.add_field(
        name="🔎 Diagnostic",
        value=(
            f"Pannes : {pannes}\n"
            f"Pièces estimées : {plan.get('cout_pieces_texte')}{source}\n"
            f"Frais estimés : {euros_cts(plan.get('frais_annonce_centimes'))}"
        )[:1024],
        inline=False,
    )
    carte.add_field(name="🎯 Plafond rentable", value=plan.get("prix_max_rentable_texte", "—"), inline=True)
    carte.add_field(name="💬 Offre d'ouverture", value=plan.get("offre_ouverture_texte", "—"), inline=True)
    carte.add_field(
        name="📈 Marge nette estimée",
        value=(
            f"À l'ouverture : {plan.get('marge_ouverture_texte')}\n"
            f"Au plafond : {plan.get('marge_plafond_texte')}\n"
            f"{plan.get('mention_marge_urssaf')}"
        )[:1024],
        inline=False,
    )
    argumente = next((m["texte"] for m in plan.get("messages") or [] if m["ton"] == "argumente"), "")
    if argumente:
        carte.add_field(
            name="📋 Message argumenté (copier-coller)",
            value=f"{BLOC_CODE}\n{argumente[:900]}\n{BLOC_CODE}",
            inline=False,
        )
    _champ_risque(carte, plan)
    return carte


def _champ_risque(carte, plan) -> None:
    """Champ Discord « 🛡️ Risque / Vérif » si vigilance ou risque élevé."""
    risque = plan.get("risque") or {}
    niveau = risque.get("niveau")
    if niveau not in ("rouge", "ambre"):
        return
    tete = "🔴 Risque élevé" if niveau == "rouge" else "⚠️ Vigilance"
    lignes = [tete]
    for sig in (risque.get("signaux") or [])[:3]:
        lignes.append("• " + str(sig))
    questions = risque.get("questions_vendeur") or []
    if questions:
        lignes.append("Question à poser : " + str(questions[0]))
    carte.add_field(name="🛡️ Risque / Vérif", value="\n".join(lignes)[:1024], inline=False)


def plan_depuis_commande(prix, annonce, plateforme=None, root=None, cfg=None) -> dict:
    prix_cts = _decimal_en_centimes(prix, "prix")
    if not 0 < prix_cts <= PRIX_MAX_CTS:
        raise ErreurNego("prix hors limites")
    annonce = _texte(annonce, "annonce", 300)
    if not annonce:
        raise ErreurNego("annonce vide")
    plan = calculer_plan_nego(
        annonce,
        "",
        prix_annonce_centimes=prix_cts,
        plateforme=plateforme or "vinted",
        root=root,
        cfg=cfg,
    )
    plan["titre_affiche"] = annonce
    return attacher_risque(plan, annonce, "")


def enregistrer_commande_nego(client, owner_getter, root_getter, cfg_getter=None, guild=None):
    global app_commands
    from discord import app_commands
    """Commande /nego, propriétaire uniquement, lecture seule."""
    import asyncio

    import discord
    from discord import app_commands

    portee = {} if guild is None else {"guild": guild}
    tree = getattr(client, "tree", None)
    if tree is None:
        tree = app_commands.CommandTree(client)
        client.tree = tree
    if tree.get_command("nego", guild=guild) is not None:
        return tree
    from securite_discord import (
        REFUS_PROPRIETAIRE,
        cfg_pour_garde,
        est_proprietaire_discord,
        journal_refus_securite,
    )

    @tree.command(
        name="nego",
        description="Plan de négociation : plafond rentable, offre d'ouverture et message prêt à copier",
        **portee,
    )
    @app_commands.describe(
        prix="Prix affiché en euros (ex. 120 ou 120,50)",
        annonce="Modèle + panne (ex. iPhone 12 écran cassé)",
        plateforme="Plateforme de l'annonce",
    )
    @app_commands.choices(
        plateforme=[
            app_commands.Choice(name="Vinted", value="vinted"),
            app_commands.Choice(name="Leboncoin", value="leboncoin"),
        ]
    )
    @app_commands.default_permissions(administrator=True)
    async def nego(
        interaction: discord.Interaction,
        prix: str,
        annonce: str,
        plateforme: app_commands.Choice[str] | None = None,
    ):
        owner = owner_getter() if callable(owner_getter) else owner_getter
        cfg = cfg_getter() if callable(cfg_getter) else (cfg_getter or {})
        cfg = dict(cfg or {})
        if not est_proprietaire_discord(interaction.user.id, cfg_pour_garde(cfg, owner)):
            journal_refus_securite(interaction.user.id, "commande_nego")
            await interaction.response.send_message(REFUS_PROPRIETAIRE, ephemeral=True)
            return
        root = root_getter() if callable(root_getter) else root_getter
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            plan = await asyncio.to_thread(
                plan_depuis_commande,
                prix,
                annonce,
                plateforme.value if plateforme is not None else "vinted",
                root,
                cfg,
            )
            carte = embed_nego(plan)
        except ErreurNego as exc:
            await interaction.followup.send(f"Négociation impossible : {exc}", ephemeral=True)
            return
        except Exception:
            await interaction.followup.send("Plan de négociation indisponible.", ephemeral=True)
            return
        await interaction.followup.send(embed=carte, ephemeral=True)

    return tree
