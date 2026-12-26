"""Détecteur de signaux d'arnaque et questions de vérification pré-achat.

Bibliothèque standard uniquement, heuristiques explicables en français,
centimes entiers. Lecture seule : n'achète rien, n'envoie aucun message.
Les questions et le message de vérification sont destinés au vendeur :
ils ne contiennent jamais de marge, de prix de revente ni de note interne.
"""
from __future__ import annotations

import re
import unicodedata

NIVEAUX = ("rouge", "ambre", "vert")

# Mots internes interdits dans tout texte destiné au vendeur (anti-fuite).
MOTS_INTERNES = (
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
    "cash libre",
    "roi",
)

PRIX_COURT_MIN_CTS = 8000  # 80 € : description trop courte = vigilance
PRIX_SANS_AVIS_MIN_CTS = 10000  # 100 € : vendeur sans avis = vigilance
RATIO_PRIX_BAS = 0.40
LONGUEUR_DESC_COURTE = 25


def _sans_accents(texte) -> str:
    brut = unicodedata.normalize("NFKD", str(texte or ""))
    return "".join(c for c in brut if not unicodedata.combining(c)).lower()


def _entier(valeur) -> int:
    if isinstance(valeur, bool) or valeur in (None, ""):
        return 0
    try:
        return max(0, int(valeur))
    except (TypeError, ValueError):
        return 0


def contient_mot_interne(texte) -> bool:
    t = _sans_accents(texte)
    return any(_sans_accents(mot) in t for mot in MOTS_INTERNES)


def filtrer_texte_vendeur(texte) -> str:
    """Retire toute ligne contenant un mot interne. Ne lève jamais."""
    lignes = [l for l in str(texte or "").splitlines() if not contient_mot_interne(l)]
    return "\n".join(lignes).strip()


# ---- Signaux rouges -------------------------------------------------------

_ROUGES_HORS_PLATEFORME = (
    (r"paypal[^\n]{0,40}\b(?:entre\s+proches|entre\s+amis|proches|amis|friends)\b|\b(?:entre\s+proches|entre\s+amis)\b[^\n]{0,30}paypal",
     "Demande de paiement PayPal « entre proches / amis » (sans protection acheteur)"),
    (r"\blydia\b", "Paiement par Lydia demandé ou proposé hors plateforme"),
    (r"\bwero\b", "Paiement par Wero demandé ou proposé hors plateforme"),
    (r"\bvirement\b", "Paiement par virement bancaire évoqué"),
    (r"\bwhats\s*app\b|\bwhatsapp\b", "Contact par WhatsApp proposé (hors messagerie de la plateforme)"),
    (r"\btelegram\b", "Contact par Telegram proposé (hors messagerie de la plateforme)"),
    (r"\bsnap(?:chat)?\b", "Contact par Snapchat proposé (hors messagerie de la plateforme)"),
    (r"hors\s+(?:de\s+)?(?:vinted|leboncoin|la\s+plateforme|plateforme)|paiement\s+(?:direct|externe|en\s+dehors)",
     "Paiement ou transaction hors Vinted / hors Leboncoin proposé"),
)

_ROUGES_CONTREFACON = (
    (r"\breplique\b", "Mention « réplique » : possible contrefaçon"),
    (r"\bclone\b", "Mention « clone » : possible contrefaçon"),
    (r"\bcopie\b", "Mention « copie » : possible contrefaçon"),
    (r"\b1\s*:\s*1\b", "Mention « 1:1 » : possible contrefaçon"),
    (r"\baaa\s*\+", "Mention « AAA+ » : possible contrefaçon"),
)

_ROUGES_BLOCAGE = (
    (r"trouv\w*\s+(?:dans\s+la\s+rue|dans\s+le\s+train|par\s+terre)", "Appareil « trouvé » (rue / train) : origine douteuse"),
    (r"code\s+(?:de\s+)?(?:verrouillage\s+)?oublie", "Code oublié : risque de blocage"),
    (r"mot\s+de\s+passe\s+oublie", "Mot de passe oublié : risque de blocage"),
    (r"compte\s+oublie", "Compte oublié : risque de blocage iCloud"),
    (r"bloque\w*\s+(?:sur|a)\s+(?:bonjour|l.activation|activation)|bloque\s+bonjour", "Bloqué sur Bonjour / activation"),
    (r"\bmdm\b", "Mention MDM : appareil possiblement géré par une entreprise"),
    (r"blacklist", "Mention de liste noire (blacklist) : IMEI possiblement bloqué"),
    (r"operateur\s+bloque|bloque\s+operateur|sim\s*lock", "Opérateur bloqué"),
)

# Numéro de téléphone français, éventuellement espacé, pointé ou tireté, ou +33.
_RE_TELEPHONE = re.compile(
    r"(?:\+33|0033)[\s.\-/]*[1-9](?:[\s.\-/]*\d){8}"
    r"|(?<!\d)0[\s.\-/]*[1-9](?:[\s.\-/]*\d){8}(?!\d)"
)

_QUESTIONS_ROUGE = {
    "hors": "Le paiement peut-il se faire uniquement via la plateforme, avec sa protection acheteur ?",
    "contrefacon": "Pouvez-vous confirmer que c'est un appareil Apple d'origine et m'envoyer une photo du numéro de série dans Réglages ?",
    "blocage": "Le téléphone est-il bien déconnecté de tout compte iCloud et démarre-t-il jusqu'à l'écran d'accueil ?",
    "prix": "Pouvez-vous préciser l'état exact de l'appareil et la raison de ce prix ?",
    "telephone": "Pouvons-nous continuer l'échange uniquement dans la messagerie de la plateforme ?",
}

_QUESTIONS_AMBRE = {
    "description": "Pouvez-vous décrire l'état général, l'écran et la batterie ?",
    "icloud": "Le compte iCloud est-il bien déconnecté et « Localiser » désactivé ?",
    "faceid": "Face ID et True Tone fonctionnent-ils encore ?",
    "batterie": "Quelle est la capacité de la batterie affichée dans Réglages ?",
    "avis": "Pouvez-vous m'envoyer une photo récente de l'appareil, allumé ?",
}

QUESTION_VERTE = "Pouvez-vous confirmer que l'article correspond bien aux photos et à la description ?"


def _pannes_liste(pannes) -> list:
    if not pannes:
        return []
    if isinstance(pannes, str):
        return [pannes] if pannes.strip() else []
    try:
        return [p for p in pannes if p]
    except TypeError:
        return []


def _est_telephone(categorie, titre_n, texte_n) -> bool:
    cat = str(categorie or "").strip().lower()
    if cat in ("iphone", "reparation", "telephone"):
        return True
    if cat in ("ddr4", "ddr5", "ram"):
        return False
    return "iphone" in titre_n or "telephone" in titre_n or "iphone" in texte_n


def evaluer_risque_annonce(
    titre,
    description="",
    *,
    prix_cts=0,
    prix_revente_cts=0,
    pannes=None,
    categorie="iphone",
    avis_vendeur=None,
) -> dict:
    """Évalue le risque d'arnaque d'une annonce. Renvoie niveau, score, signaux, questions."""
    titre = str(titre or "")
    description = str(description or "")
    titre_n = _sans_accents(titre)
    texte_n = _sans_accents(titre + "\n" + description)
    prix = _entier(prix_cts)
    revente = _entier(prix_revente_cts)
    liste_pannes = _pannes_liste(pannes)
    telephone = _est_telephone(categorie, titre_n, texte_n)
    iphone = "iphone" in titre_n or str(categorie or "").lower() in ("iphone", "reparation")

    rouges: list[tuple[str, str]] = []  # (famille, motif)
    ambres: list[tuple[str, str]] = []

    for motif, libelle in _ROUGES_HORS_PLATEFORME:
        if re.search(motif, texte_n):
            rouges.append(("hors", libelle))
    if _RE_TELEPHONE.search(titre + "\n" + description):
        rouges.append(("telephone", "Numéro de téléphone indiqué dans l'annonce : contact hors plateforme possible"))
    for motif, libelle in _ROUGES_CONTREFACON:
        if re.search(motif, texte_n):
            rouges.append(("contrefacon", libelle))
    if iphone and re.search(r"\bandroid\b", titre_n):
        rouges.append(("contrefacon", "« Android » dans un titre iPhone : possible clone"))
    for motif, libelle in _ROUGES_BLOCAGE:
        if re.search(motif, texte_n):
            rouges.append(("blocage", libelle))
    if telephone and prix > 0 and revente > 0 and not liste_pannes and prix < RATIO_PRIX_BAS * revente:
        rouges.append(("prix", "Prix anormalement bas sans panne déclarée — risque arnaque ou défaut caché"))

    # ---- Signaux ambre ----
    utiles = re.sub(r"\s+", " ", description).strip()
    if telephone and prix >= PRIX_COURT_MIN_CTS and len(utiles) < LONGUEUR_DESC_COURTE:
        ambres.append(("description", "Description absente ou très courte pour un téléphone affiché à 80 € ou plus"))
    if iphone and liste_pannes:
        if not re.search(r"icloud|localiser|find\s*my", texte_n):
            ambres.append(("icloud", "Statut iCloud / « Localiser » non précisé"))
        pannes_n = _sans_accents(" ".join(str(p) for p in liste_pannes))
        ecran_casse = "ecran" in pannes_n or re.search(r"ecran\s+(?:casse|fissure|fendu|hs)|vitre\s+(?:cassee|fissuree)", texte_n)
        if ecran_casse and not re.search(r"face\s*id|true\s*tone", texte_n):
            ambres.append(("faceid", "Écran cassé sans précision sur Face ID / True Tone"))
        if not re.search(r"batterie|\b\d{2,3}\s*%|sante", texte_n):
            ambres.append(("batterie", "Aucune mention de l'état de la batterie"))
    if avis_vendeur is not None and not isinstance(avis_vendeur, bool):
        try:
            avis = int(avis_vendeur)
        except (TypeError, ValueError):
            avis = None
        if avis == 0 and prix >= PRIX_SANS_AVIS_MIN_CTS:
            ambres.append(("avis", "Vendeur sans aucun avis pour un article à 100 € ou plus"))

    # Dédoublonne en gardant l'ordre.
    def _dedup(paires):
        vus, sortie = set(), []
        for fam, lib in paires:
            if lib not in vus:
                vus.add(lib)
                sortie.append((fam, lib))
        return sortie

    rouges = _dedup(rouges)
    ambres = _dedup(ambres)

    if rouges:
        niveau = "rouge"
        score = min(100, 70 + 10 * (len(rouges) - 1) + 5 * len(ambres))
    elif ambres:
        niveau = "ambre"
        score = min(65, 30 + 10 * (len(ambres) - 1))
    else:
        niveau = "vert"
        score = 0

    signaux = [lib for _, lib in rouges] + [lib for _, lib in ambres]
    questions = []
    for fam, _ in rouges + ambres:
        q = _QUESTIONS_ROUGE.get(fam) or _QUESTIONS_AMBRE.get(fam)
        if q and q not in questions:
            questions.append(q)
        if len(questions) == 3:
            break
    if not questions:
        questions.append(QUESTION_VERTE)
    questions = [q for q in questions if not contient_mot_interne(q)][:3] or [QUESTION_VERTE]

    if len(questions) == 1:
        message = "Bonjour, avant d'acheter, j'aimerais vérifier un point : " + questions[0] + " Merci et bonne journée !"
    else:
        message = (
            "Bonjour, avant d'acheter, j'aimerais vérifier quelques points :\n"
            + "\n".join("- " + q for q in questions)
            + "\nMerci et bonne journée !"
        )
    message = filtrer_texte_vendeur(message)

    return dict(
        niveau=niveau,
        score_risque=int(score),
        signaux=signaux[:6],
        questions_vendeur=questions,
        message_verif=message,
    )


def risque_public(risque: dict) -> dict:
    """Sous-ensemble attaché aux pépites : niveau, signaux, message de vérification."""
    risque = risque or {}
    return dict(
        niveau=risque.get("niveau") or "vert",
        score_risque=int(risque.get("score_risque") or 0),
        signaux=list(risque.get("signaux") or []),
        questions_vendeur=[q for q in (risque.get("questions_vendeur") or []) if not contient_mot_interne(q)],
        message_verif=filtrer_texte_vendeur(risque.get("message_verif") or ""),
    )
