"""Scoring de fiabilité vendeur et détection d'arnaque.

Calcule un score 0..100 et un niveau (fiable, correct, prudent, suspect)
à partir des métadonnées déjà extraites. Aucun appel réseau, aucun secret.
Le scoring est optionnel : une annonce sans métadonnées reste évaluable.
"""
from __future__ import annotations

import unicodedata

NIVEAUX = ("fiable", "correct", "prudent", "suspect")
SEUIL_SUSPECT = 35

# Paiement hors plateforme : blocage immédiat de l'achat auto.
MOTS_PAIEMENT_HORS_VINTED = (
    "paiement hors vinted",
    "hors vinted",
    "paypal amis",
    "paypal friends",
    "paypal friend",
    "paypal entre amis",
    "en dehors de vinted",
    "hors plateforme",
    "virement bancaire",
    "virement iban",
    "western union",
    "mandat cash",
    "pcs mastercard",
    "transcash",
    "ne passe pas par vinted",
    "pas par vinted",
    "evite les frais vinted",
    "eviter les frais vinted",
)

MOTS_CONTACT_HORS_VINTED = (
    "whatsapp",
    "whats app",
    "telegram",
    "snapchat",
    "contacte moi sur",
    "ecris moi sur",
    "discord prive",
)


def _norm(texte):
    brut = unicodedata.normalize("NFKD", str(texte or "").lower())
    return "".join(c for c in brut if not unicodedata.combining(c))


def _nombre(valeur):
    if valeur in (None, ""):
        return None
    try:
        return float(str(valeur).strip().replace(",", ".").replace("%", ""))
    except (TypeError, ValueError):
        return None


def _entier(valeur):
    n = _nombre(valeur)
    if n is None:
        return None
    return int(n)


def _texte_annonce(annonce):
    if not isinstance(annonce, dict):
        return ""
    return " ".join(
        str(annonce.get(k) or "")
        for k in ("titre", "description", "texte", "commentaire")
    )


def detecter_paiement_hors_vinted(annonce):
    """Retourne les motifs suspects trouvés (paiement hors Vinted / contact)."""
    texte = _norm(_texte_annonce(annonce) if isinstance(annonce, dict) else annonce)
    if isinstance(annonce, dict):
        extra = " ".join(
            str(annonce.get(k) or "")
            for k in ("vendeur", "notes", "message_vendeur")
        )
        texte = f"{texte} {_norm(extra)}"
    trouves = []
    for mot in MOTS_PAIEMENT_HORS_VINTED:
        if mot in texte and mot not in trouves:
            trouves.append(mot)
    contacts = []
    for mot in MOTS_CONTACT_HORS_VINTED:
        if mot in texte and mot not in contacts:
            contacts.append(mot)
    return dict(
        paiement_hors_vinted=bool(trouves),
        contact_hors_vinted=bool(contacts),
        motifs=trouves + contacts,
    )


def _prix_vs_marche(annonce):
    if not isinstance(annonce, dict):
        return None
    brut = annonce.get("prix_vs_marche")
    if brut in (None, ""):
        return None
    n = _nombre(brut)
    if n is None:
        return None
    # 0.72 = 72 % du marché ; 72 = déjà un pourcentage.
    if n > 3:
        return n / 100.0
    return n


def _meta(annonce):
    d = annonce if isinstance(annonce, dict) else {}
    note = _nombre(d.get("note_vendeur", d.get("note", d.get("seller_rating"))))
    if note is not None and note > 5:
        note = note / 20.0 if note <= 100 else 5.0
    avis = _entier(d.get("nb_avis", d.get("avis_vendeur", d.get("avis", d.get("seller_reviews")))))
    ventes = _entier(d.get("nb_ventes", d.get("ventes", d.get("seller_sales"))))
    anciennete = _entier(
        d.get("anciennete_jours", d.get("anciennete", d.get("account_age_days")))
    )
    return dict(
        note_vendeur=note,
        nb_avis=avis,
        nb_ventes=ventes,
        anciennete_jours=anciennete,
        prix_vs_marche=_prix_vs_marche(d),
        vendeur=str(d.get("vendeur") or d.get("vendeur_login") or "").strip(),
    )


def niveau_depuis_score(score):
    n = int(score)
    if n >= 75:
        return "fiable"
    if n >= 55:
        return "correct"
    if n >= 35:
        return "prudent"
    return "suspect"


def evaluer_vendeur(annonce):
    """Évalue une annonce. Toujours un dict, jamais d'exception métier.

    Retour :
      score (0..100), niveau, bloquer_autocop, paiement_hors_vinted,
      motif, details, meta.
    """
    meta = _meta(annonce)
    signaux = detecter_paiement_hors_vinted(annonce)
    details = []
    score = 52.0  # inconnu : prudent ; l'achat auto exige une confirmation
    meta_presente = any(
        meta[k] not in (None, "")
        for k in ("note_vendeur", "nb_avis", "nb_ventes", "anciennete_jours")
    ) or bool(meta.get("vendeur"))

    note = meta["note_vendeur"]
    if note is not None:
        if note >= 4.8:
            score += 20
            details.append("note excellente")
        elif note >= 4.5:
            score += 12
            details.append("note solide")
        elif note >= 4.0:
            score += 5
            details.append("note correcte")
        elif note >= 3.5:
            score -= 8
            details.append("note moyenne")
        else:
            score -= 22
            details.append("note faible")

    avis = meta["nb_avis"]
    if avis is not None:
        if avis >= 50:
            score += 15
            details.append("beaucoup d'avis")
        elif avis >= 20:
            score += 10
            details.append("avis nombreux")
        elif avis >= 5:
            score += 4
            details.append("quelques avis")
        elif avis >= 1:
            score -= 4
            details.append("peu d'avis")
        else:
            score -= 12
            details.append("aucun avis")

    ventes = meta["nb_ventes"]
    if ventes is not None:
        if ventes >= 50:
            score += 10
            details.append("vendeur expérimenté")
        elif ventes >= 10:
            score += 6
            details.append("ventes régulières")
        elif ventes >= 1:
            score += 2
        else:
            score -= 8
            details.append("aucune vente")

    age = meta["anciennete_jours"]
    if age is not None:
        if age >= 365:
            score += 10
            details.append("compte ancien")
        elif age >= 90:
            score += 5
            details.append("compte établi")
        elif age >= 30:
            details.append("compte récent")
        elif age >= 7:
            score -= 10
            details.append("compte très récent")
        else:
            score -= 18
            details.append("compte créé cette semaine")

    ratio = meta["prix_vs_marche"]
    if ratio is not None:
        if ratio <= 0.55:
            score -= 16
            details.append("prix anormalement bas")
        elif ratio <= 0.75:
            score -= 6
            details.append("prix sous le marché")
        elif ratio <= 1.15:
            score += 4
            details.append("prix aligné marché")
        elif ratio > 1.35:
            score -= 4
            details.append("prix au-dessus du marché")

    if signaux["contact_hors_vinted"]:
        score -= 12
        details.append("contact hors Vinted : " + ", ".join(
            m for m in signaux["motifs"] if m in MOTS_CONTACT_HORS_VINTED
        ))
    if signaux["paiement_hors_vinted"]:
        score = min(score, 18)
        details.append("paiement hors Vinted détecté")

    score_i = int(max(0, min(100, round(score))))
    if signaux["paiement_hors_vinted"]:
        score_i = min(score_i, 18)
    niveau = niveau_depuis_score(score_i)
    inconnu = not meta_presente
    bloquer = score_i < SEUIL_SUSPECT or bool(signaux["paiement_hors_vinted"])
    confirmation = bool(inconnu) and not bloquer
    if bloquer:
        niveau = "suspect"
        if signaux["paiement_hors_vinted"]:
            motif = (
                f"Vendeur suspect (score {score_i}) : paiement hors Vinted détecté"
            )
        else:
            motif = f"Vendeur suspect (score {score_i})"
    elif confirmation:
        motif = "Vendeur inconnu : validation manuelle requise"
    else:
        motif = ""
    return dict(
        score=score_i,
        niveau=niveau,
        bloquer_autocop=bloquer,
        confirmation_manuelle=confirmation,
        paiement_hors_vinted=bool(signaux["paiement_hors_vinted"]),
        contact_hors_vinted=bool(signaux["contact_hors_vinted"]),
        motifs_suspects=list(signaux["motifs"]),
        motif=motif,
        details=details,
        meta=meta,
    )


def attacher_evaluation(item, source=None):
    """Attache le scoring sur une fiche déjà analysée. Rétro-compatible."""
    if not isinstance(item, dict):
        return item
    fusion = dict(item)
    if isinstance(source, dict):
        for cle in (
            "note_vendeur",
            "nb_avis",
            "avis_vendeur",
            "nb_ventes",
            "anciennete_jours",
            "prix_vs_marche",
            "vendeur",
            "titre",
            "description",
        ):
            if fusion.get(cle) in (None, "") and source.get(cle) not in (None, ""):
                fusion[cle] = source[cle]
    try:
        ev = evaluer_vendeur(fusion)
    except Exception:
        item["score_vendeur"] = 0
        item["niveau_vendeur"] = "suspect"
        item["blocage_autocop"] = True
        item["paiement_hors_vinted"] = False
        item["motif_vendeur"] = "Scoring vendeur indisponible : validation manuelle requise"
        item["confirmation_manuelle_vendeur"] = True
        return item
    item["score_vendeur"] = ev["score"]
    item["niveau_vendeur"] = ev["niveau"]
    item["blocage_autocop"] = bool(ev["bloquer_autocop"] or ev.get("confirmation_manuelle"))
    item["paiement_hors_vinted"] = bool(ev["paiement_hors_vinted"])
    item["motif_vendeur"] = ev["motif"]
    item["confirmation_manuelle_vendeur"] = bool(ev.get("confirmation_manuelle"))
    # Le motif d'analyse historique reste inchangé (filtres vendeur permissifs).
    # L'achat auto est bloqué via blocage_autocop / autorise_achat_auto.
    return item


def autorise_achat_auto(annonce):
    """False si le compte est suspect, inconnu, ou si le scoring échoue.

    Toujours False pour un iPhone : achat manuel uniquement, seule la DDR5 s'achète en auto.
    """
    if isinstance(annonce, dict) and (
        str(annonce.get("niche") or "").strip().lower() == "iphone"
        or "iphone" in _norm(_texte_annonce(annonce)).replace(" ", "")
    ):
        return False
    if isinstance(annonce, dict) and (
        annonce.get("doute_description") or annonce.get("motif")
    ):
        return False
    try:
        ev = evaluer_vendeur(annonce)
    except Exception:
        return False
    if ev.get("confirmation_manuelle"):
        return False
    return not ev["bloquer_autocop"]


def stats_vendeurs(annonces):
    """Agrège les scores d'une liste d'annonces récentes."""
    comptes = {n: 0 for n in NIVEAUX}
    scores = []
    bloques = 0
    hors_vinted = 0
    recents = []
    for brut in annonces or []:
        if not isinstance(brut, dict):
            continue
        ev = evaluer_vendeur(brut)
        comptes[ev["niveau"]] = comptes.get(ev["niveau"], 0) + 1
        scores.append(ev["score"])
        if ev["bloquer_autocop"]:
            bloques += 1
        if ev["paiement_hors_vinted"]:
            hors_vinted += 1
        recents.append(
            dict(
                vendeur=ev["meta"].get("vendeur") or brut.get("vendeur") or "",
                titre=str(brut.get("titre") or "")[:120],
                score=ev["score"],
                niveau=ev["niveau"],
                bloquer_autocop=ev["bloquer_autocop"],
                paiement_hors_vinted=ev["paiement_hors_vinted"],
                motif=ev["motif"],
            )
        )
    moyenne = round(sum(scores) / len(scores), 1) if scores else 0.0
    return dict(
        total=len(scores),
        score_moyen=moyenne,
        par_niveau=comptes,
        bloques_autocop=bloques,
        paiement_hors_vinted=hors_vinted,
        recents=recents[:50],
    )
