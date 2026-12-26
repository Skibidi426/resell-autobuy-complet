# -*- coding: utf-8 -*-
"""Mode Terrain : contrôle d'un iPhone en main propre et recalcul du prix sur place.

Checklist de 60 secondes avant de payer (3 contrôles éliminatoires, 5 contrôles
rapides de prix) et recalculateur d'offre quand un défaut surprise apparaît
devant le vendeur. Montants en centimes entiers. Calcul pur : aucun achat,
aucun message envoyé, aucun appel réseau. La phrase destinée au vendeur ne
contient jamais de marge, de prix de revente, de fournisseur ni « resell ».
"""
from __future__ import annotations

import re
import unicodedata

from couts_reparation import COUTS_PIECES, normaliser_modele
from diagnostic_iphone import valider_imei
from diagnostic_reparation import (
    MARGE_MIN_PEPITE_DEFAUT_CTS,
    PANNES_CANONIQUES,
    PLAFOND_TOTAL_DEFAUT_CTS,
    _prix_revente_reference_reparation,
    estimer_cout_pieces_cts,
    estimer_malus_revente_cts,
)

MARGE_MIN_CTS = MARGE_MIN_PEPITE_DEFAUT_CTS  # 55,00 € net minimum
BUDGET_TOTAL_CTS = PLAFOND_TOTAL_DEFAUT_CTS  # 230,00 € tout compris
PAS_ARRONDI_CTS = 500  # prix max arrondi au multiple de 5 € inférieur
PRIX_MAX_SAISIE_CTS = 1_000_000

BLOQUANTS = ("icloud_off", "imei_ok", "sans_mdm")
LIBELLES_BLOQUANTS = {
    "icloud_off": "iCloud / Localiser encore actif",
    "imei_ok": "IMEI incohérent ou invalide",
    "sans_mdm": "Blocage opérateur ou profil MDM (« Gestion à distance »)",
}
DEFAUTS = tuple(PANNES_CANONIQUES)
LIBELLES_DEFAUTS = {
    "batterie": "la batterie",
    "face_id": "Face ID",
    "ecran": "l'écran",
    "camera": "la caméra",
    "connecteur_charge": "le connecteur de charge",
    "vitre_arriere": "la vitre arrière",
    "chassis": "le châssis",
}
LIBELLES_COURTS = {
    "batterie": "Batterie",
    "face_id": "Face ID",
    "ecran": "Écran",
    "camera": "Caméra",
    "connecteur_charge": "Connecteur de charge",
    "vitre_arriere": "Vitre arrière",
    "chassis": "Châssis",
}
_ALIAS_DEFAUTS = {
    "batterie_faible": "batterie",
    "batterie_ok": "batterie",
    "face_id_hs": "face_id",
    "ecran_casse": "ecran",
    "ecran_origine": "ecran",
    "camera_hs": "camera",
    "cameras_audio": "camera",
    "charge_chassis": "connecteur_charge",
    "charge": "connecteur_charge",
    "dos_casse": "vitre_arriere",
    "vitre": "vitre_arriere",
    "châssis": "chassis",
}
_ALIAS_BLOQUANTS = {
    "icloud": "icloud_off",
    "icloud_on": "icloud_off",
    "imei": "imei_ok",
    "imei_ko": "imei_ok",
    "mdm": "sans_mdm",
    "operateur": "sans_mdm",
}

CHECKLIST_ELIMINATOIRES = (
    {
        "code": "icloud_off",
        "libelle": "Localiser / iCloud désactivé",
        "comment": "Réglages : aucun identifiant Apple en haut, ou écran « Bonjour » après effacement. Le vendeur se déconnecte devant toi.",
        "besoin_ecran": True,
    },
    {
        "code": "imei_ok",
        "libelle": "IMEI cohérent et valide",
        "comment": "Tape *#06# : l'IMEI doit être identique à celui du tiroir SIM et de la boîte, et sa clé de Luhn valide.",
        "besoin_ecran": False,
    },
    {
        "code": "sans_mdm",
        "libelle": "Aucun blocage opérateur ni profil MDM",
        "comment": "Réglages > Général > Informations : pas de « Gestion à distance ». Mets ta SIM : un réseau doit apparaître.",
        "besoin_ecran": True,
    },
)
CHECKLIST_RAPIDES = (
    {
        "code": "face_id",
        "libelle": "Face ID / Touch ID fonctionnel",
        "comment": "Réglages > Face ID et code : configure un visage devant toi.",
        "defaut_si_ko": "face_id",
        "besoin_ecran": True,
    },
    {
        "code": "ecran_origine",
        "libelle": "Écran d'origine bien posé",
        "comment": "True Tone présent dans le centre de contrôle, dalle bien ajustée, tactile sur toute la surface.",
        "defaut_si_ko": "ecran",
        "besoin_ecran": True,
    },
    {
        "code": "batterie_ok",
        "libelle": "Santé batterie >= 80 %",
        "comment": "Réglages > Batterie > État de la batterie. Sous 80 %, batterie à changer.",
        "defaut_si_ko": "batterie",
        "besoin_ecran": True,
    },
    {
        "code": "cameras_audio",
        "libelle": "Caméras, micro et haut-parleur OK",
        "comment": "Photo avant/arrière, vidéo avec son, appel ou dictaphone, haut-parleur au volume max.",
        "defaut_si_ko": "camera",
        "besoin_ecran": True,
    },
    {
        "code": "charge_chassis",
        "libelle": "Charge réactive, vis et châssis sains",
        "comment": "Branche un câble : la charge démarre tout de suite. Vis du bas présentes, châssis droit, pas de traces d'ouverture.",
        "defaut_si_ko": "connecteur_charge",
        "besoin_ecran": False,
    },
)

# Mots interdits dans la phrase dite au vendeur (anti-fuite).
MOTS_INTERDITS_VENDEUR = (
    "marge", "revente", "revendre", "revend", "resell", "bénéfice", "benefice",
    "profit", "rentab", "fournisseur", "urssaf", "budget", "plafond", "interne",
)


def _erreur(message, code=400):
    exc = ValueError(message)
    exc.code_http = code
    return exc


def _sans_accents(texte):
    return "".join(c for c in unicodedata.normalize("NFD", str(texte or "")) if unicodedata.category(c) != "Mn").lower()


def phrase_contient_fuite(texte):
    t = _sans_accents(texte)
    return any(_sans_accents(mot) in t for mot in MOTS_INTERDITS_VENDEUR)


def euros_cts(cts):
    cts = int(cts or 0)
    signe = "-" if cts < 0 else ""
    euros, centimes = divmod(abs(cts), 100)
    texte = f"{euros:,}".replace(",", " ")
    return f"{signe}{texte}" + (f",{centimes:02d}" if centimes else "") + " €"


def imei_valide(imei):
    """True si l'IMEI a 15 chiffres et une clé de Luhn valide (espaces et tirets tolérés)."""
    try:
        valider_imei(imei)
        return True
    except ValueError:
        return False


def checklist_terrain(ecran_allume=True):
    """Checklist de contrôle en 60 secondes avant de payer un iPhone en main propre."""
    allume = bool(ecran_allume)

    def item(base, eliminatoire):
        d = dict(base)
        d["eliminatoire"] = eliminatoire
        d["consequence"] = "STOP achat immédiat si échec" if eliminatoire else "Décote automatique si KO"
        if not allume and d.get("besoin_ecran"):
            d["note"] = "Téléphone éteint : demande au vendeur de l'allumer avant ce contrôle."
        return d

    return {
        "duree_secondes": 60,
        "ecran_allume": allume,
        "eliminatoires": [item(c, True) for c in CHECKLIST_ELIMINATOIRES],
        "rapides": [item(c, False) for c in CHECKLIST_RAPIDES],
        "regle": "Un seul contrôle éliminatoire en échec = STOP, on n'achète pas.",
    }


def normaliser_modele_terrain(modele):
    texte = " ".join(str(modele or "").split())
    if not texte:
        raise _erreur("Modèle manquant")
    try:
        return normaliser_modele(texte)
    except ValueError:
        pass
    from filtre_iphone import detecter_modele

    trouve = detecter_modele(texte if "iphone" in texte.lower() else "iphone " + texte)
    if trouve and trouve in COUTS_PIECES:
        return trouve
    raise _erreur("Modèle iPhone inconnu. Modèles gérés : " + ", ".join(COUTS_PIECES))


def _liste(valeur, nom, maximum=20):
    if valeur in (None, ""):
        return []
    if isinstance(valeur, str):
        valeur = [v for v in re.split(r"[,;/+]|\s+et\s+", valeur) if v.strip()]
    if not isinstance(valeur, (list, tuple)):
        raise _erreur(f"{nom} : liste attendue")
    if len(valeur) > maximum:
        raise _erreur(f"{nom} : trop d'éléments")
    return [str(v or "").strip().lower() for v in valeur if str(v or "").strip()]


def _normaliser_defauts(valeur, nom):
    resultat = []
    for brut in _liste(valeur, nom):
        cle = _sans_accents(brut).replace("-", "_").replace(" ", "_")
        cle = _ALIAS_DEFAUTS.get(cle, _ALIAS_DEFAUTS.get(brut, cle))
        if cle not in DEFAUTS:
            raise _erreur(f"{nom} : défaut inconnu « {brut[:40]} »")
        if cle not in resultat:
            resultat.append(cle)
    return [d for d in DEFAUTS if d in resultat]


def _normaliser_bloquants(valeur):
    resultat = []
    for brut in _liste(valeur, "bloquants_ko", maximum=10):
        cle = _sans_accents(brut).replace("-", "_").replace(" ", "_")
        cle = _ALIAS_BLOQUANTS.get(cle, cle)
        if cle not in BLOQUANTS:
            raise _erreur(f"bloquants_ko : contrôle inconnu « {brut[:40]} »")
        if cle not in resultat:
            resultat.append(cle)
    return [b for b in BLOQUANTS if b in resultat]


def _centimes(valeur, nom):
    if isinstance(valeur, bool) or valeur in (None, ""):
        raise _erreur(f"{nom} manquant")
    if isinstance(valeur, float):
        if not valeur.is_integer():
            raise _erreur(f"{nom} : centimes entiers attendus")
        valeur = int(valeur)
    if isinstance(valeur, str):
        texte = valeur.strip()
        if not re.fullmatch(r"\d{1,9}", texte):
            raise _erreur(f"{nom} : centimes entiers attendus")
        valeur = int(texte)
    if not isinstance(valeur, int):
        raise _erreur(f"{nom} : centimes entiers attendus")
    if not 0 <= valeur <= PRIX_MAX_SAISIE_CTS:
        raise _erreur(f"{nom} hors limites")
    return valeur


def euros_vers_centimes(valeur, nom="prix"):
    """« 95 », « 95,50 », « 95.5 € » -> centimes entiers."""
    if isinstance(valeur, bool) or valeur in (None, ""):
        raise _erreur(f"{nom} manquant")
    if isinstance(valeur, int):
        cts = valeur * 100
    elif isinstance(valeur, float):
        cts = int(round(valeur * 100))
    else:
        texte = str(valeur).strip().lower().replace("€", "").replace(" ", "").replace(",", ".")
        if not re.fullmatch(r"\d{1,6}(\.\d{1,2})?", texte):
            raise _erreur(f"{nom} invalide")
        entier, _, dec = texte.partition(".")
        cts = int(entier) * 100 + int((dec + "00")[:2])
    if not 0 <= cts <= PRIX_MAX_SAISIE_CTS:
        raise _erreur(f"{nom} hors limites")
    return cts


def _arrondi_bas_5(cts):
    return max(0, int(cts) // PAS_ARRONDI_CTS * PAS_ARRONDI_CTS)


def _enum_fr(elements):
    elements = list(elements)
    if len(elements) <= 1:
        return "".join(elements)
    return ", ".join(elements[:-1]) + " et " + elements[-1]


def _phrase(verdict, prix_max_cts, surprises, bloquants, prix_convenu_cts):
    if verdict == "STOP":
        if bloquants:
            if "icloud_off" in bloquants:
                return "Désolé, tant que le compte iCloud n'est pas déconnecté, je ne peux pas acheter le téléphone."
            if "sans_mdm" in bloquants:
                return "Désolé, avec ce blocage je ne peux pas acheter le téléphone."
            return "Désolé, l'IMEI ne correspond pas ou n'est pas valide : je ne peux pas acheter le téléphone."
        return "Merci de m'avoir montré le téléphone, mais à ce prix je ne vais pas pouvoir le prendre."
    if verdict == "RENEGOCIER":
        montant = euros_cts(prix_max_cts)
        if surprises:
            quoi = _enum_fr(LIBELLES_DEFAUTS[d] for d in surprises)
            if surprises == ["face_id"]:
                return f"Comme Face ID ne fonctionne pas, je peux aller jusqu'à {montant} maximum aujourd'hui."
            verbe = "remplacer" if len(surprises) == 1 else "réparer"
            return f"Comme il faut aussi {verbe} {quoi}, je peux aller jusqu'à {montant} maximum aujourd'hui."
        return f"Je peux aller jusqu'à {montant} maximum aujourd'hui."
    return f"C'est bon pour moi, je le prends à {euros_cts(prix_convenu_cts)}."


def evaluer_terrain(
    modele,
    prix_convenu_cts,
    pannes_prevues=None,
    defauts_decouverts=None,
    bloquants_ko=None,
    imei=None,
    *,
    stockage_go=0,
    couts_reels=None,
    marge_min_cts=MARGE_MIN_CTS,
    budget_total_cts=BUDGET_TOTAL_CTS,
):
    """Recalcule l'offre sur place. Renvoie verdict, prix max, marges et phrase vendeur."""
    nom = normaliser_modele_terrain(modele)
    prix = _centimes(prix_convenu_cts, "prix_convenu_cts")
    prevues = _normaliser_defauts(pannes_prevues, "pannes_prevues")
    decouverts = _normaliser_defauts(defauts_decouverts, "defauts_decouverts")
    bloquants = _normaliser_bloquants(bloquants_ko)
    try:
        stockage = int(stockage_go or 0)
    except (TypeError, ValueError):
        raise _erreur("stockage_go invalide")
    if not 0 <= stockage <= 2048:
        raise _erreur("stockage_go hors limites")

    imei_texte = " ".join(str(imei or "").split())
    imei_fourni = bool(imei_texte)
    imei_ok = imei_valide(imei_texte) if imei_fourni else None
    if imei_fourni and not imei_ok and "imei_ok" not in bloquants:
        bloquants = [b for b in BLOQUANTS if b in bloquants or b == "imei_ok"]

    surprises = [d for d in decouverts if d not in prevues]
    toutes = [d for d in DEFAUTS if d in prevues or d in decouverts]
    pieces_prevues_cts, _ = estimer_cout_pieces_cts(nom, prevues, couts_reels)
    pieces_cts, detail = estimer_cout_pieces_cts(nom, toutes, couts_reels)
    revente_brut_cts = int(round(_prix_revente_reference_reparation(nom, stockage) * 100))
    malus_cts = estimer_malus_revente_cts(revente_brut_cts, toutes)
    revente_cts = max(0, revente_brut_cts - malus_cts)

    def marge(p):
        return revente_cts - int(p) - pieces_cts

    base = {
        "modele": nom,
        "stockage_go": stockage,
        "prix_convenu_cts": prix,
        "pannes_prevues": prevues,
        "defauts_decouverts": decouverts,
        "defauts_surprise": surprises,
        "pannes_retenues": toutes,
        "bloquants_ko": bloquants,
        "imei_fourni": imei_fourni,
        "imei_valide": imei_ok,
        "cout_pieces_prevues_cts": int(pieces_prevues_cts),
        "cout_pieces_cts": int(pieces_cts),
        "decote_pieces_cts": int(pieces_cts - pieces_prevues_cts),
        "detail_pieces_cts": {k: int(v) for k, v in detail.items()},
        "prix_revente_estime_cts": int(revente_cts),
        "malus_revente_cts": int(malus_cts),
        "marge_min_cts": int(marge_min_cts),
        "budget_total_cts": int(budget_total_cts),
        "checklist": checklist_terrain(True),
        "achat_automatique": False,
        "envoi_automatique": False,
    }

    if bloquants:
        raisons = [LIBELLES_BLOQUANTS[b] for b in bloquants]
        if imei_fourni and not imei_ok and bloquants == ["imei_ok"]:
            raisons = ["IMEI invalide (15 chiffres et clé de Luhn requis)"]
        verdict = "STOP"
        prix_max = 0
        raison = "STOP achat : " + " ; ".join(raisons) + ". Ne paie pas."
    else:
        # Achat en main propre : pas de frais de protection ni de port à l'achat.
        limite_marge = revente_cts - int(marge_min_cts) - pieces_cts
        limite_budget = int(budget_total_cts) - pieces_cts
        prix_max = _arrondi_bas_5(min(limite_marge, limite_budget))
        if prix_max <= 0:
            prix_max = 0
            verdict = "STOP"
            raison = "STOP : même à très bas prix, la réparation ne laisse pas la marge visée ou dépasse le budget tout compris."
        elif prix <= prix_max:
            verdict = "ACHETER"
            raison = f"Le prix convenu ({euros_cts(prix)}) reste dans le prix max ({euros_cts(prix_max)})."
        else:
            verdict = "RENEGOCIER"
            ecart = prix - prix_max
            if surprises:
                quoi = _enum_fr(LIBELLES_COURTS[d].lower() if d != "face_id" else "Face ID" for d in surprises)
                raison = f"Défaut découvert sur place ({quoi}) : baisse de {euros_cts(ecart)} à négocier, jusqu'à {euros_cts(prix_max)} maximum."
            else:
                raison = f"Prix convenu trop haut de {euros_cts(ecart)} : négocie jusqu'à {euros_cts(prix_max)} maximum."

    phrase = _phrase(verdict, prix_max, surprises, bloquants, prix)
    if phrase_contient_fuite(phrase):
        phrase = "Je préfère ne pas donner suite, merci."
    base.update(
        verdict=verdict,
        verdict_libelle={"ACHETER": "ACHETER", "RENEGOCIER": "RENÉGOCIER", "STOP": "STOP"}[verdict],
        raison=raison,
        prix_max_recommande_cts=int(prix_max),
        marge_au_prix_convenu_cts=int(marge(prix)) if verdict != "STOP" or not bloquants else None,
        marge_au_prix_recommande_cts=int(marge(prix_max)) if prix_max > 0 else None,
        cout_total_au_prix_convenu_cts=int(prix + pieces_cts),
        phrase_vendeur=phrase,
    )
    for cle in ("prix_convenu", "prix_max_recommande", "cout_pieces", "marge_au_prix_convenu", "marge_au_prix_recommande"):
        v = base.get(f"{cle}_cts")
        base[f"{cle}_texte"] = euros_cts(v) if type(v) is int else "—"
    return base


def payload_verifier(data, root=None):
    """POST /api/terrain/verifier : calcul pur à partir d'un corps JSON borné."""
    if not isinstance(data, dict):
        raise _erreur("Corps JSON attendu")
    autorises = {
        "modele", "prix_convenu_cts", "prix_convenu_euros", "prix", "pannes_prevues",
        "defauts_decouverts", "defauts", "bloquants_ko", "imei", "stockage_go",
    }
    inconnus = sorted(set(map(str, data)) - autorises)
    if inconnus:
        raise _erreur("Champ inconnu : " + ", ".join(inconnus)[:80])
    if data.get("prix_convenu_cts") not in (None, ""):
        prix = _centimes(data.get("prix_convenu_cts"), "prix_convenu_cts")
    elif data.get("prix_convenu_euros") not in (None, ""):
        prix = euros_vers_centimes(data.get("prix_convenu_euros"), "prix_convenu_euros")
    elif data.get("prix") not in (None, ""):
        prix = euros_vers_centimes(data.get("prix"), "prix")
    else:
        raise _erreur("prix_convenu_cts manquant")
    imei = data.get("imei")
    if imei is not None and not isinstance(imei, (str, int)):
        raise _erreur("imei : texte attendu")
    if isinstance(imei, str) and len(imei) > 40:
        raise _erreur("imei trop long")
    couts = None
    if root is not None:
        try:
            from fournisseurs_pieces import couts_reels

            couts = couts_reels(root)
        except Exception:
            couts = None
    decouverts = data.get("defauts_decouverts")
    if decouverts in (None, "") and data.get("defauts") not in (None, ""):
        decouverts = data.get("defauts")
    resultat = evaluer_terrain(
        data.get("modele"),
        prix,
        pannes_prevues=data.get("pannes_prevues"),
        defauts_decouverts=decouverts,
        bloquants_ko=data.get("bloquants_ko"),
        imei=imei,
        stockage_go=data.get("stockage_go") or 0,
        couts_reels=couts,
    )
    resultat["ok"] = True
    resultat["modeles"] = list(COUTS_PIECES)
    return resultat


def texte_discord(resultat):
    """Lignes de l'embed /terrain (réservé au propriétaire : marges visibles ici, jamais dans la phrase vendeur)."""
    r = resultat or {}
    lignes_stop = []
    for c in CHECKLIST_ELIMINATOIRES:
        ko = c["code"] in (r.get("bloquants_ko") or [])
        lignes_stop.append(("❌ " if ko else "☐ ") + c["libelle"] + (" — ÉCHEC" if ko else ""))
    return {
        "controles_stop": "\n".join(lignes_stop),
        "prix_max": euros_cts(r.get("prix_max_recommande_cts") or 0),
        "phrase": r.get("phrase_vendeur") or "",
    }


# ------------------------------------------------------------------ Discord /terrain


def evaluer_pour_discord(modele, prix, defauts=None, root=None):
    """(résultat, erreur) pour /terrain : prix en euros saisi sur le téléphone."""
    try:
        data = {"modele": modele, "prix": prix}
        if defauts not in (None, ""):
            data["defauts"] = defauts
        return payload_verifier(data, root=root), None
    except ValueError as exc:
        return None, str(exc)[:160]


def embed_terrain(resultat):
    """Embed Discord /terrain : contrôles STOP, verdict, prix max, phrase vendeur."""
    import discord
    from style_discord import pied

    r = resultat or {}
    verdict = r.get("verdict")
    couleurs = {"ACHETER": 0x10B981, "RENEGOCIER": 0xF59E0B, "STOP": 0xDC3545}
    icones = {"ACHETER": "🟢", "RENEGOCIER": "🟠", "STOP": "🔴"}
    t = texte_discord(r)
    carte = discord.Embed(
        title=f"Mode Terrain · {r.get('modele') or '?'}",
        description=f"{icones.get(verdict, '')} **{r.get('verdict_libelle') or verdict}** — {r.get('raison') or ''}"[:4096],
        color=couleurs.get(verdict, 0x64748B),
    )
    carte.add_field(name="🛑 Contrôles STOP (éliminatoires)", value=t["controles_stop"][:1024], inline=False)
    carte.add_field(name="💶 Prix convenu", value=euros_cts(r.get("prix_convenu_cts") or 0), inline=True)
    carte.add_field(name="🎯 Prix max rentable", value=t["prix_max"], inline=True)
    if verdict != "STOP" or not r.get("bloquants_ko"):
        marge = r.get("marge_au_prix_convenu_cts")
        carte.add_field(
            name="📊 Pour toi seul",
            value=(f"Pièces : {euros_cts(r.get('cout_pieces_cts') or 0)}"
                   + (f" · marge au prix convenu : {euros_cts(marge)}" if type(marge) is int else "")),
            inline=False,
        )
    surprises = r.get("defauts_surprise") or []
    if surprises:
        carte.add_field(name="🔎 Défauts découverts", value=", ".join(LIBELLES_COURTS[d] for d in surprises)[:1024], inline=False)
    carte.add_field(name="🗣️ À dire au vendeur", value=("« " + t["phrase"] + " »")[:1024], inline=False)
    carte.set_footer(text=pied(extra="Owner-only · calcul seulement, aucun achat ni message envoyé"))
    return carte


def enregistrer_commande_terrain(client, owner_getter, root_getter, cfg_getter=None, guild=None):
    """Commande /terrain (modele, prix, defauts facultatif), propriétaire uniquement, calcul pur."""
    import asyncio

    import discord
    from discord import app_commands

    portee = {} if guild is None else {"guild": guild}
    tree = getattr(client, "tree", None)
    if tree is None:
        tree = app_commands.CommandTree(client)
        client.tree = tree
    if tree.get_command("terrain", guild=guild) is not None:
        return tree
    from securite_discord import (
        REFUS_PROPRIETAIRE,
        cfg_pour_garde,
        est_proprietaire_discord,
        journal_refus_securite,
    )

    @tree.command(
        name="terrain",
        description="iPhone en main propre : contrôles STOP, prix max rentable et phrase de renégociation",
        **portee,
    )
    @app_commands.describe(
        modele="Modèle, ex. iPhone 13 ou 13 Pro",
        prix="Prix convenu avec le vendeur, en euros (ex. 120 ou 95,50)",
        defauts="Défauts découverts sur place, séparés par des virgules : batterie, face_id, ecran, camera, connecteur_charge, vitre_arriere, chassis",
    )
    @app_commands.default_permissions(administrator=True)
    async def terrain(interaction: discord.Interaction, modele: str, prix: str, defauts: str = None):
        owner = owner_getter() if callable(owner_getter) else owner_getter
        cfg = cfg_getter() if callable(cfg_getter) else (cfg_getter or {})
        cfg = dict(cfg or {})
        if not est_proprietaire_discord(interaction.user.id, cfg_pour_garde(cfg, owner)):
            journal_refus_securite(interaction.user.id, "commande_terrain")
            await interaction.response.send_message(REFUS_PROPRIETAIRE, ephemeral=True)
            return
        root = root_getter() if callable(root_getter) else root_getter
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            resultat, erreur = await asyncio.to_thread(evaluer_pour_discord, modele, prix, defauts, root)
            if erreur:
                await interaction.followup.send(erreur, ephemeral=True)
                return
            carte = embed_terrain(resultat)
        except Exception:
            await interaction.followup.send("Mode Terrain indisponible pour le moment.", ephemeral=True)
            return
        await interaction.followup.send(embed=carte, ephemeral=True)

    return tree
