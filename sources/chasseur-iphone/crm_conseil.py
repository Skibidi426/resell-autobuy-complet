"""Contrôles du téléphone, négociation et annonce. Des textes à copier : rien n'est envoyé ni publié.

Les règles de Vinted citées ici sont résumées, avec leurs liens, dans recherche/regles_vinted.md."""

import math
import re
import time
from datetime import date
from functools import lru_cache

import brouillons
import nego
from analyse import diagnostiquer, normaliser
from expert_mobile import calcul, euros, montant

TELEPHONE = re.compile(
    r"\b(iphone|samsung|galaxy|pixel|xiaomi|redmi|huawei|oppo|honor|oneplus)", re.I
)
# clé : (libellé, formule de l'annonce si tout va bien, sinon, bloquant pour acheter ou vendre)
CONTROLES = {
    "icloud": (
        "Compte iCloud ou Google déconnecté",
        "",
        "Compte encore verrouillé",
        True,
    ),
    "imei": (
        "IMEI propre : ni volé, ni bloqué opérateur",
        "",
        "IMEI bloqué",
        True,
    ),
    "mdm": ("Aucun profil d’entreprise (MDM)", "", "Géré par une entreprise", True),
    "allume": ("S’allume et démarre", "", "Ne démarre pas", False),
    "ecran": ("Affichage et tactile partout", "écran", "Défaut d’écran", False),
    "biometrie": (
        "Face ID ou Touch ID",
        "déverrouillage biométrique",
        "Face ID ou Touch ID ne fonctionne pas",
        False,
    ),
    "cameras": (
        "Caméras avant et arrière, flash",
        "caméras et flash",
        "Défaut de caméra ou de flash",
        False,
    ),
    "son": (
        "Haut-parleurs, écouteur et micros",
        "haut-parleurs et micros",
        "Défaut de son ou de micro",
        False,
    ),
    "reseau": (
        "Réseau et appel avec une carte SIM",
        "réseau et appels",
        "Problème de réseau",
        False,
    ),
    "wifi": (
        "Wi-Fi, Bluetooth et GPS",
        "Wi-Fi et Bluetooth",
        "Défaut de Wi-Fi ou de Bluetooth",
        False,
    ),
    "boutons": (
        "Boutons, vibreur et capteur de proximité",
        "boutons et vibreur",
        "Défaut de bouton ou de vibreur",
        False,
    ),
    "charge": ("Charge par câble", "charge", "Problème de charge", False),
    "humidite": (
        "Aucune trace d’humidité",
        "",
        "Trace d’humidité à l’intérieur",
        False,
    ),
    "efface": ("Effacé, prêt pour l’acheteur", "", "Pas encore effacé", False),
}
PIECES = ("Compatible, non d’origine", "Origine Apple", "Origine inconnue")
DELAI_RECLAMATION = 2  # jours après la livraison pour « J'ai un problème »
REMISE_VINTED = 0.40  # une offre plus basse est refusée par le site
PHOTOS = (
    "Face avant allumée",
    "Dos et objectifs",
    "Les quatre tranches",
    "Chaque rayure ou choc, de près",
    "Réglages : stockage et état de la batterie, sans numéro de série ni IMEI",
)
AVANT_ACHAT = ("icloud", "imei", "mdm", "allume", "biometrie", "reseau", "humidite")
QUESTIONS = {
    "icloud": "le compte iCloud est-il bien déconnecté",
    "imei": "l’IMEI est-il propre, sans blocage opérateur",
    "mdm": "le téléphone a-t-il appartenu à une entreprise",
    "allume": "s’allume-t-il et charge-t-il",
    "biometrie": "Face ID ou Touch ID fonctionne-t-il",
    "reseau": "capte-t-il le réseau avec une carte SIM",
    "humidite": "a-t-il pris l’eau ou déjà été ouvert",
}


def lire_controles(texte, strict=False):
    """« icloud:ok;son:ko » vers un dictionnaire. À l'enregistrement, une clé inconnue est refusée ;
    à la lecture elle est ignorée, pour qu'une vieille fiche ne bloque jamais tout le CRM."""
    resultat = {}
    for morceau in filter(None, str(texte or "").split(";")):
        cle, _, etat = morceau.partition(":")
        if cle in CONTROLES and etat in ("ok", "ko"):
            resultat[cle] = etat
        elif strict:
            raise ValueError("Contrôle du téléphone inconnu")
    return resultat


def bloquants(f):
    """Défauts connus qui rendent le téléphone invendable."""
    etats = lire_controles(f.get("controles"))
    return [v[2] for k, v in CONTROLES.items() if v[3] and etats.get(k) == "ko"]


def chiffrable(f):
    """Faux quand une marge affichée tromperait : réparation inconnue, ou piste invendable."""
    if f.get("pieces_inconnues") == "partiel" and f.get("statut") != "Vendu":
        return False
    if f.get("pieces_inconnues") and not montant(f.get("pieces") or 0):
        return False
    return f.get("statut") not in ("Piste", "Écarté", None) or not bloquants(f)


def sur_vinted(f):
    return str(f.get("plateforme") or "vinted").strip().lower() == "vinted"


def catalogue_controles():
    return [
        {"cle": k, "libelle": v[0], "bloquant": v[3], "achat": k in AVANT_ACHAT}
        for k, v in CONTROLES.items()
    ]


def nom_complet(f):
    go = str(f.get("stockage") or "")
    modele = str(f.get("modele") or "").strip()
    return modele + (f" {go} Go" if go and f"{go} Go" not in modele else "")


def negociation(f):
    """Offre d'ouverture, plafond et message pour une piste."""
    prix, cible = montant(f.get("achat") or 0) / 100, montant(f.get("cible") or 0)
    nom = nom_complet(f)
    if bloque := bloquants(f):
        return {
            "avis": "À écarter",
            "detail": f"{bloque[0]} : sans preuve du contraire, ce téléphone est invendable.",
        }
    if not prix or not cible:
        manque = "le prix demandé" if not prix else "la revente estimée"
        return {
            "avis": "À chiffrer",
            "detail": f"Renseigne {manque} pour calculer une offre.",
        }
    if not chiffrable(f):
        return {
            "avis": "À chiffrer",
            "detail": "Le coût des pièces est inconnu : renseigne-le (0 s’il n’y a rien à changer) pour calculer une offre.",
        }
    maximum = math.floor(calcul(f)["maximum"])
    if maximum <= 0:
        return {
            "avis": "À éviter",
            "detail": "Même très bas, ce prix ne laisse pas le bénéfice souhaité.",
        }
    r = {"plafond": maximum}
    recue, emise = (
        montant(f.get(k) or 0) / 100 for k in ("offre_recue", "offre_emise")
    )
    # Vinted refuse une offre plus basse : la conseiller ne servirait à rien.
    minimum = math.ceil(round(prix * (1 - REMISE_VINTED), 2)) if sur_vinted(f) else 0
    if recue:
        if recue > prix and prix <= maximum:
            offre = {
                "avis": "Reste au prix affiché",
                "offre": prix,
                "message": f"Bonjour, votre annonce est à {euros(prix)} : je le prends à ce prix. Est-ce que cela vous convient ?",
            }
        elif recue <= maximum:
            offre = {
                "avis": "Tu peux accepter",
                "offre": recue,
                "message": f"Bonjour, c’est d’accord pour {euros(recue)}. Merci !",
            }
        elif emise and emise >= maximum or maximum < minimum:
            offre = {
                "avis": "Trop cher",
                "message": f"Merci pour votre réponse. Je ne peux pas aller au-dessus de {euros(maximum)}. Si vous changez d’avis, je suis toujours intéressé.",
            }
        else:
            contre = max(minimum, min(maximum, math.floor(((emise or recue * 0.8) + recue) / 2)))
            offre = {
                "avis": "Fais une contre-offre",
                "offre": contre,
                "message": f"Merci pour votre réponse. Avec la réparation à prévoir, je peux monter à {euros(contre)}. Est-ce que cela vous convient ?",
            }
        detail = f"Ne dépasse pas {euros(min(maximum, prix))}."
        if recue > prix:
            detail = f"Le vendeur demande {euros(recue)}, plus que son annonce à {euros(prix)}. " + detail
        if maximum < minimum:
            detail += f" Vinted refuse une offre sous {euros(minimum)} : attends une baisse, ou laisse passer."
        elif recue <= maximum:
            detail += " Un accord ne réserve pas l’article : d’autres peuvent l’acheter tant que tu n’as pas payé."
        return r | offre | {"detail": detail}
    if maximum < prix * (1 - nego.REMISE_MAX):
        return r | {
            "avis": "Trop cher",
            "detail": f"Il faudrait descendre à {euros(maximum)}, soit {round(100 - 100 * maximum / prix)} % de moins. "
            + (
                "Vinted limite une offre à 40 % sous le prix affiché"
                if maximum < prix * (1 - REMISE_VINTED)
                else "Un vendeur refuse presque toujours"
            )
            + " : surveille plutôt une baisse.",
        }
    ouverture = max(
        math.ceil(prix * (1 - nego.REMISE_MAX)),
        math.floor(min(maximum * 0.92, prix * 0.85)),
    )
    return r | {
        "avis": "Le prix passe, propose moins" if prix <= maximum else "À négocier",
        "offre": min(ouverture, maximum),
        "detail": f"Commence à {euros(min(ouverture, maximum))} et ne dépasse pas {euros(min(maximum, prix))}.",
        "message": f"Bonjour, votre {nom} m’intéresse. En comptant la réparation à prévoir, est-ce que {euros(min(ouverture, maximum))} vous conviendrait ? Merci !",
    }


def questions(f, etats):
    """Message au vendeur avec les seuls points qui ne sont pas encore vérifiés."""
    reste = [QUESTIONS[k] for k in AVANT_ACHAT if k not in etats]
    if not reste or not TELEPHONE.search(str(f.get("modele") or "")):
        return ""
    return (
        f"Bonjour, avant d’acheter votre {nom_complet(f)}, pouvez-vous me dire :\n"
        + "\n".join(f"- {q} ?" for q in reste)
        + "\nMerci beaucoup !"
    )


def vente(f):
    """Prix sous lequel la vente perd de l'argent, et prix qui atteint le bénéfice souhaité."""
    c = calcul(dict(f, statut="À vendre", cible=0))
    part = 1 - montant(f.get("taux") or 0) / 10000
    perte = math.ceil(round(c["cout"] / part, 2))
    plancher = math.ceil(
        round((c["cout"] + montant(f.get("objectif") or 0) / 100) / part, 2)
    )
    # Un peu au-dessus de la revente estimée, pour garder de quoi négocier.
    cible = montant(f.get("cible") or 0) / 100
    affiche = math.ceil(cible * 1.08) if cible else None
    a_perte = bool(cible and affiche < perte)
    return {
        "perte": perte,
        "plancher": plancher,
        # Aucun prix conseillé s'il fait perdre de l'argent : c'est à toi de décider de limiter la perte.
        "affiche": None if a_perte else affiche,
        "a_perte": a_perte,
        "serre": bool(cible and plancher > cible),
    }


def alertes(f, etats):
    """Ce qui doit être réglé avant d'acheter ou de mettre en vente."""
    if not TELEPHONE.search(str(f.get("modele") or "")):
        return []
    suite = "n’achète pas" if f.get("statut") in ("Piste", None) else "à régler avant de vendre"
    lignes = [f"{x} : {suite}" for x in bloquants(f)]
    if f.get("statut") in ("Commandé", "À réparer") and any(
        k not in etats for k in AVANT_ACHAT
    ):
        lignes.append(
            "À la réception, teste tout avant de démonter."
            + (
                f" Vinted laisse {DELAI_RECLAMATION} jours après la livraison pour cliquer sur « J’ai un problème »."
                if sur_vinted(f)
                else ""
            )
        )
    if f.get("statut") in ("À vendre", "En ligne"):
        reste = [CONTROLES[k][0] for k in CONTROLES if k not in etats]
        batterie = str(f.get("batterie") or "")
        if batterie.isdecimal() and int(batterie) < 80:
            lignes.append(
                "Batterie sous 80 % : à remplacer, ou à annoncer clairement avec un prix plus bas"
            )
        if reste:
            lignes.append(
                f"{len(reste)} contrôle{'s' if len(reste) > 1 else ''} à faire avant la vente"
            )
    return lignes


@lru_cache(4096)
def ecran_casse(panne):
    """Vrai si le diagnostic noté demande un écran neuf. Le calculateur écrit seulement « Écran »."""
    return normaliser(panne).strip(" .") == "écran" or any(
        cle == "ecran" for cle, _ in diagnostiquer(panne).reparations
    )


def a_commander(f):
    """« Écran » ou « Pièce » s'il en manque une que personne n'a encore commandée, sinon « ».

    Un téléphone encore en route n'y est que si tu le demandes : mieux vaut le vérifier avant de payer son écran."""
    etape = f.get("commande_piece")
    ecran = ecran_casse(f.get("panne") or "")
    if f.get("lot") or etape in ("Commandée", "Reçue") or bloquants(f):
        return ""
    if etape == "À commander" and f["statut"] in ("Commandé", "À réparer", "En réparation"):
        return "Écran" if ecran else "Pièce"
    if f["statut"] == "À réparer" and ecran and not ecran_change(f.get("travaux") or ""):
        return "Écran"
    return ""


def a_faire(f, maintenant=None):
    """Prochaine action utile sur cette fiche : (urgence de 0 à 3, texte), ou None."""
    maintenant = maintenant or time.time()
    jour = date.fromtimestamp(maintenant)
    statut = f["statut"]
    if statut == "Vendu" and f.get("sav") in ("Retour demandé", "Litige"):
        return 0, f["sav"] + " en cours sur une vente"
    if statut in ("Vendu", "Écarté"):
        return None
    jours = int((maintenant - (f.get("depuis") or f.get("date") or maintenant)) / 86400)
    depuis = f"depuis {jours} jour{'s' if jours > 1 else ''}"
    # Un téléphone verrouillé se réclame dans les jours qui suivent la livraison : c'est le plus urgent.
    recu = statut in ("À réparer", "En réparation") or (
        statut == "Commandé" and f.get("livraison") in ("Reçu", "Livré")
    )
    if recu and not f.get("lot") and TELEPHONE.search(f["modele"]):
        etats = lire_controles(f.get("controles"))
        urgent = sur_vinted(f) and jours <= DELAI_RECLAMATION
        if bloque := bloquants(f):
            return 0, bloque[0] + (
                f" : réclame tout de suite, Vinted laisse {DELAI_RECLAMATION} jours après la livraison"
                if urgent
                else " : réclamation ou remboursement à régler"
            )
        if any(k not in etats for k in ("icloud", "imei", "mdm")):
            return 0, "Vérifie le compte, l’IMEI et le MDM" + (
                f" : {DELAI_RECLAMATION} jours pour réclamer après la livraison"
                if urgent
                else ""
            )
    if f.get("relance") and date.fromisoformat(f["relance"]) <= jour:
        prevu = date.fromisoformat(f["relance"])
        return 0, "Relance prévue " + (
            "aujourd’hui" if prevu == jour else f"le {prevu:%d/%m}"
        )
    if f.get("negociation") == "Offre reçue":
        return 0, "Offre reçue, réponse à donner"
    if f.get("sav") in ("Retour demandé", "Litige"):
        return 0, f["sav"] + " en cours"
    if statut == "Piste":
        return (3, f"Piste {depuis}, à trancher") if jours >= 3 else None
    if f.get("lot"):
        return (2, f"Lot en stock {depuis}") if jours >= 30 else None
    if not f.get("version"):
        return 1, "Achat Discord à compléter"
    if statut == "Commandé" and jours >= 7:
        return 1, f"Colis attendu {depuis}"
    if statut in ("À réparer", "En réparation"):
        if piece := a_commander(f):
            return 1, piece + " à commander"
        if jours >= 7:
            return 1, ("Pièce commandée, " + statut.lower() if f.get("commande_piece") == "Commandée" else statut) + f" {depuis}"
    if statut == "À vendre":
        return 1, "Prêt, pas encore en ligne"
    if statut == "En ligne" and jours >= 14:
        prix = f.get("prix_affiche") or f.get("cible") or 0
        v = vente(f)
        baisse = max(math.floor(prix * 0.93), v["perte"])
        if prix and baisse < prix:
            suite = "" if baisse >= v["plancher"] else ", sous ton bénéfice souhaité"
            return 2, f"En ligne {depuis} : essaie {euros(baisse)}{suite}"
        return 2, f"En ligne {depuis}, déjà au prix le plus bas sans perte"
    return None


def tranche_batterie(batterie):
    """Tranche demandée par Vinted pour un iPhone."""
    if not batterie.isdecimal():
        return "Inconnu"
    n = int(batterie)
    return next(
        (f"{b} à {h} %" for b, h in ((95, 100), (90, 94), (85, 89), (80, 84)) if n >= b),
        "Moins de 80 %",
    )


# Une réparation d'écran citée, mais pas un écran changé.
ECRAN_GARDE = re.compile(
    r"\b(?:non|pas|sans|jamais|aucun|[àa] (?:changer|remplacer|pr[ée]voir|refaire))\b"
    r"|nettoy|verre tremp|film|protection|prot[èe]ge|test|v[ée]rifi|contr[ôo]l|conserv|gard[ée]|recoll|joint|nappe",
    re.I,
)


# « Écran d'origine intact » : l'écran va bien, il n'a pas été changé. Mais « écran d'origine remplacé », si.
ECRAN_INTACT = re.compile(r"intact|d['’]origine|nickel|parfait|impeccable|\bok\b|bon [ée]tat|fonctionn|marche", re.I)
ECRAN_POSE = re.compile(r"remplac|chang[ée]|pos[ée]|mont[ée]|neuf|nouvel|refait|r[ée]par", re.I)


def ecran_change(travaux):
    """Vrai si les travaux disent que l'écran a été remplacé, et pas seulement nettoyé ou vérifié."""
    return any(
        re.search(r"[ée]cran", x, re.I)
        and not ECRAN_GARDE.search(x)
        and (ECRAN_POSE.search(x) or not ECRAN_INTACT.search(x))
        for x in re.split(r"[,;.:\n+·/&]| et | mais | puis ", travaux)
    )


def annonce(f):
    """Titre et description à partir de ce qui est réellement noté dans la fiche."""
    etats = lire_controles(f.get("controles"))
    nom = nom_complet(f)
    batterie = str(f.get("batterie") or "")
    # L'écran n'est annoncé comme changé que s'il figure dans les travaux terminés.
    travaux = str(f.get("travaux") or "").strip()
    ecran = ecran_change(travaux)
    atouts = [
        "écran remplacé" if ecran else "",
        f"batterie {batterie} %" if batterie else "",
    ]
    titre = " · ".join([nom, *filter(None, atouts)])[:80]
    ok = [v[1] for k, v in CONTROLES.items() if etats.get(k) == "ok" and v[1]]
    ko = [v[2] for k, v in CONTROLES.items() if etats.get(k) == "ko"]
    blocs = [f"Je vends un {nom}."]
    if travaux:
        blocs.append(f"Réparation effectuée : {travaux}.")
    origine = f.get("pieces_origine")
    if travaux and origine == PIECES[0]:
        blocs.append(
            "Pièce compatible, qui n’est pas d’origine."
            + (
                " Un message « pièce inconnue » peut s’afficher dans les réglages."
                if ecran
                else ""
            )
        )
    elif travaux and origine == PIECES[1]:
        blocs.append("Pièce d’origine Apple.")
    if batterie:
        blocs.append(f"Capacité de la batterie : {batterie} %.")
    if ok:
        blocs.append("Testé et fonctionnel : " + ", ".join(ok) + ".")
    if ko:
        blocs.append("À savoir : " + ", ".join(
                # « IMEI » et « Face ID » gardent leur majuscule.
                x if x.startswith(("IMEI", "Face ID")) else x[0].lower() + x[1:]
                for x in ko
            ) + ".")
    if etats.get("icloud") == etats.get("efface") == "ok":
        blocs.append(
            "Compte précédent déconnecté, téléphone effacé et prêt à être configuré."
        )
    if f.get("sim") == "Déverrouillé":
        blocs.append("Déverrouillé, compatible avec tous les opérateurs.")
    elif f.get("sim") == "Verrouillé":
        blocs.append("Verrouillé sur un opérateur, à préciser ici.")
    a_confirmer = [
        texte
        for texte, connu in (
            ("Couleur", f.get("couleur")),
            ("Verrouillage opérateur", f.get("sim")),
            ("Pièce d’origine ou compatible", not travaux or origine in PIECES[:2]),
            ("Capacité de la batterie", batterie),
        )
        if not connu
    ]
    a_confirmer += ["Rayures et traces à montrer en photo"]
    a_confirmer += [v[0] for k, v in CONTROLES.items() if k not in etats]
    return {
        "titre": titre,
        "description": "\n\n".join(blocs),
        "details": "\n".join(
            filter(
                None,
                [
                    f"Modèle : {f.get('modele')}",
                    f"Stockage : {f['stockage']} Go" if f.get("stockage") else "",
                    f"Couleur : {f['couleur']}" if f.get("couleur") else "",
                    f"Carte SIM : {f['sim']}" if f.get("sim") else "",
                    "Batterie à choisir : " + tranche_batterie(batterie)
                    if "iphone" in nom.lower()
                    else "",
                    f"État : {f['etat_vente']}" if f.get("etat_vente") else "",
                ],
            )
        ),
        "a_confirmer": "; ".join(a_confirmer)[:700],
    }


def conseil(f):
    """Tout ce que la fiche peut dire à cette étape. Aucune écriture."""
    etats = lire_controles(f.get("controles"))
    piste = f.get("statut") in ("Piste", None)
    r = {"alertes": alertes(f, etats)}
    if piste:
        r["negociation"] = negociation(f)
        if r["negociation"]["avis"] != "À écarter":
            r["questions"] = questions(f, etats)
    elif f.get("statut") not in ("Vendu", "Écarté"):
        r["vente"] = vente(f)
        if f.get("statut") == "À vendre" and TELEPHONE.search(str(f.get("modele"))):
            r["photos"] = PHOTOS
    return r


def creer_brouillon(base, proprio, ident):
    """Range l'annonce d'une fiche dans les brouillons locaux, avec ses photos, et relie les deux."""
    import crm_stock

    f = next((x for x in crm_stock.liste(base, proprio) if x["id"] == ident), None)
    if not f or f["statut"] in ("Piste", "Vendu", "Écarté") or f.get("lot"):
        raise ValueError("Enregistre d’abord la fiche dans le stock.")
    if f.get("brouillon"):
        raise ValueError("Un brouillon est déjà relié à cette fiche.")
    if bloque := bloquants(f):
        raise ValueError(bloque[0] + " : ce téléphone ne doit pas être vendu ainsi.")
    with base.cnx() as db:
        photos = [
            r[0]
            for r in db.execute(
                "SELECT contenu FROM crm_photo WHERE ref=? AND proprietaire=? ORDER BY id",
                (ident, proprio),
            )
        ]
    if not photos:
        raise ValueError("Ajoute au moins une photo à la fiche, puis enregistre-la.")
    prix = f.get("prix_affiche") or vente(f)["affiche"] or 0
    ref = str(time.time_ns())
    brouillons.creer(
        ref,
        photos,
        choix={
            **annonce(f),
            "prix": f"{prix:.2f}".replace(".", ",") if prix else "",
            "statut": "à relire",
        },
    )
    try:
        crm_stock.sauver(
            base,
            proprio,
            f | {"brouillon": "brouillon" + ref, "publication": "Brouillon"},
        )
    except ValueError:
        # Fiche modifiée entre-temps : le brouillon reste, il se relie à la main.
        return ref
    return ref
