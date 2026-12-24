"""Lecture d'une annonce collée par le propriétaire. Tout se passe ici : ni IA, ni requête, ni quota."""

import re

import analyse
import crm_conseil
from expert_mobile import evaluer, montant, protection

LIMITE = 20000
UTILE = 6000  # au-delà, ce n'est plus l'annonce mais le reste de la page
# Ce qui suit l'annonce sur une page copiée en entier : d'autres articles, avec d'autres prix.
SUITE = re.compile(
    r"^\s*(?:articles? similaires?|dressing d|(?:autres|plus d.)\s*(?:articles|annonces)|les membres|"
    r"tu pourrais aussi|vous aimerez|ces annonces|annonces similaires|voir tous? les articles|"
    r"questions? fréquentes?|à propos de vinted|découvrir\s*$)",
    re.I | re.M,
)
PRIX = re.compile(
    r"(?<![\d.,])(\d{1,3}(?:[ \u00a0\u202f]\d{3})+|\d{1,5})(?:[.,](\d{1,2}))?\s*(?:€|euros?\b|eur\b)"
    r"|€\s*(\d{1,5})(?:[.,](\d{1,2}))?",
    re.I,
)
# « 120e », « prix : 150 » : lu seulement si aucun montant n'a son symbole, et toujours à vérifier
PRIX_SANS_SYMBOLE = re.compile(
    r"\bprix\s*(?:de\s+vente\s*)?:?\s*(\d{2,4})\b(?!\s*(?:go|gb|%))|(?<![\d.,/])(\d{2,4})\s?e\b(?!\s*(?:g[ée]n|main|[ée]tage|jour|'))", re.I
)
# Des montants qui ne sont pas le prix demandé : « port 5 € », « réparation à 60 € », « acheté 900 € ».
PAS_LE_PRIX = re.compile(
    r"\b(?:port|livraison|envoi|exp[ée]di\w*|r[ée]par\w*|remplace\w*|changer|achet[ée]\w*|pay[ée]\w*|"
    r"valeur|valait|factur\w*|au lieu|protection|frais|co[ûu]t\w*)\b[^.!?\n]*$",
    re.I,
)
PAS_LE_PRIX_APRES = re.compile(
    r"\s*(?:de\s+(?:frais|port|livraison)|neuf|[àa]\s+(?:neuf|l.achat))\b", re.I
)
BATTERIE = re.compile(r"batterie\D{0,25}(\d{2,3})\s*%", re.I)
FIN_DU_NOM = re.compile(
    r"\s*(?:[,;|(–]|\s-\s|\b(?:\d+\s*(?:go|gb|to)|[ée]cran|vitre|cass|fissur|hs\b|pour|avec|sans|tr[èe]s|bon|[ée]tat))",
    re.I,
)
LIEN = re.compile(r"https?://(?:www\.)?vinted\.[a-z.]{2,6}/items/(\d{1,15})", re.I)
COULEUR = re.compile(r"^\s*couleurs?\s*:?\s*\n?\s*([a-zà-ÿ ,]{3,30})\s*$", re.I | re.M)
LIBRE = re.compile(
    r"d[ée]simlock\w*|tou(?:t|s)\s+(?:les\s+)?op[ée]rateurs?|"
    r"^\s*(?:simlockage|verrouillage\s\w+)\s*:?\s*\n?\s*d[ée]verrouill",
    re.I | re.M,
)
# Ce que le vendeur annonce lui-même devient un contrôle négatif. Un « tout va bien » reste à vérifier.
def lire_prix(texte):
    """(prix demandé ou None, certain). Le prix protégé affiché à côté confirme le bon montant."""
    vus, places, debut = [], [], 0
    for ligne in texte.splitlines(keepends=True):
        for m in PRIX.finditer(ligne):
            entier, cents = (m[1], m[2]) if m[1] else (m[3], m[4])
            v = int(re.sub(r"\D", "", entier)) * 100 + int((cents or "0").ljust(2, "0"))
            if v:
                autre = PAS_LE_PRIX.search(ligne[max(0, m.start() - 30) : m.start()])
                vus.append((v, bool(autre or PAS_LE_PRIX_APRES.match(ligne, m.end()))))
                places.append(debut + m.start())
        debut += len(ligne)
    totaux = {v for v, _ in vus}
    for v, _ in vus:
        if v + protection(v) in totaux:
            return v / 100, True
    # Seul le montant protection comprise est visible : on retrouve le prix demandé.
    simples = [v for v, autre in vus if not autre]
    mention = re.search(r"(?:inclut|inclus|incl\.?|avec)\W[^\n]{0,30}protection", texte, re.I)
    if simples and mention:
        # Le montant écrit le plus près de la mention : c'est lui, et pas les frais de port ni le prix du neuf.
        total = min((abs(p - mention.start()), v) for p, (v, autre) in zip(places, vus) if not autre)[1]
        exact = next(
            (p for p in range(max(0, total * 100 // 105 - 80), total) if p + protection(p) == total),
            None,
        )
        if exact:
            return exact / 100, len(set(simples)) == 1
    if simples:
        return simples[0] / 100, len(set(simples)) == 1
    for ligne in [] if vus else texte.splitlines():
        for m in PRIX_SANS_SYMBOLE.finditer(ligne):
            if not PAS_LE_PRIX.search(ligne[max(0, m.start() - 30) : m.start()]):
                return float(m[1] or m[2]), False
    return None, False


def lire_modele(lignes):
    """(titre, modèle, doute). Une ligne qui ne contient que le modèle est un champ, pas le titre."""
    titre = champ = ""
    for ligne in lignes:
        if not (trouve := analyse.modele_depuis_texte(ligne)):
            continue
        reste = re.sub(r"\b(?:apple|mod[èe]le)\b|\W", "", ligne, flags=re.I)
        if len(reste) <= len(re.sub(r"\W", "", trouve)):
            champ = champ or ligne
        else:
            titre = titre or ligne
    modele = analyse.trouver_modele(titre, champ)
    du_champ = analyse.modele_depuis_texte(champ)
    doute = ""
    if titre and du_champ and not (modele.startswith(du_champ) or du_champ == modele):
        doute = f"Le titre dit {modele} mais la fiche dit {du_champ}"
    if not modele:
        titre = next((x for x in lignes if crm_conseil.TELEPHONE.search(x)), "")
        modele = FIN_DU_NOM.split(titre, maxsplit=1)[0].strip()[:90]
    return titre or champ, modele, doute


def plusieurs(titre):
    """Un lot, ou plusieurs modèles au choix : un seul prix pour plusieurs téléphones ne se chiffre pas."""
    noms = {analyse.modele_depuis_texte(x) for x in re.split(r"(?=iphone)", titre, flags=re.I)}
    return len(noms - {None}) > 1 or bool(
        re.search(r"\blots?\b|\b(?:[2-9]|1\d|deux|trois|quatre|cinq)\s+(?:iphones?|t[ée]l[ée]phones?|smartphones?)\b|\biphones\b", titre, re.I)
    )


def lire(base, texte):
    """Prépare une piste, avec tout ce qui reste à vérifier. Rien n'est enregistré."""
    if not isinstance(texte, str) or len(texte) > LIMITE:
        raise ValueError("Texte trop long : colle seulement l’annonce")
    brut = texte.replace("\r", "").replace("\u00a0", " ").replace("\u202f", " ")
    lien = LIEN.search(brut)
    lignes = [x.strip() for x in brut.splitlines() if x.strip()]
    titre, modele, doute = lire_modele(lignes[:200])
    if not modele:
        raise ValueError(
            "Colle le texte de l’annonce : le lien seul ne suffit pas"
            if lien
            else "Aucun téléphone reconnu dans ce texte"
        )
    # L'annonce commence à son titre et s'arrête avant les articles proposés ensuite.
    annonce = "\n".join(lignes[lignes.index(titre) :])
    if fin := SUITE.search(annonce):
        annonce = annonce[: fin.start()]
    annonce = annonce[:UTILE]
    prix, certain = lire_prix(annonce)
    go = analyse.trouver_stockage(annonce)
    diag = analyse.diagnostiquer(annonce)
    lot = plusieurs(titre)
    f, _ = evaluer(
        base,
        {
            "modele": modele,
            "stockage": str(go or ""),
            "prix": str(prix or ""),
            "defauts": annonce,
            "risques": "",
            "questions": "",
            "negociation": "",
            "delai": "",
            "revente_estimee": "",
            "pieces_estimees": "",
        },
    )
    del f["a_verifier"]  # les alertes ci-dessous sont plus complètes
    alertes = [
        doute,
        "" if certain else "Prix à vérifier" if prix else "Prix non trouvé",
        "Plusieurs téléphones pour un seul prix : chiffre chacun à part" if lot else "",
        "Réservé à quelqu’un" if analyse.reserve_pour(annonce) else "",
        "Ce n’est peut-être pas un téléphone complet"
        if analyse.pas_un_telephone(titre, annonce)
        else "",
        "L’écran posé n’est pas d’origine" if analyse.ecran_non_original(annonce) else "",
        *[f"Paiement ou contact risqué : {a}" for a in diag.arnaques],
        *[x for x in f["note"].splitlines() if x not in diag.arnaques],
    ]
    if not diag.reparations:
        alertes.append("Aucune panne précise trouvée : la réparation reste à chiffrer")
    alertes = [
        x
        for x in dict.fromkeys(filter(None, alertes))
        if not x.startswith("À compléter")
    ]
    # Une réparation inconnue ou un gros risque : pas de marge affichée, elle serait trompeuse.
    chiffrable = (
        bool(diag.reparations)
        and not (lot or diag.risques or diag.bloque or diag.arnaques)
        and not any(x.startswith("Coût à confirmer") for x in alertes)
    )
    avis = (
        "À écarter"
        if diag.bloque or diag.arnaques
        else "À vérifier"
        if not chiffrable or not prix or not certain or doute
        else "Chiffré"
    )
    couleur, batterie = COULEUR.search(annonce), BATTERIE.search(annonce)
    batterie = diag.batterie_pourcent or (int(batterie[1]) if batterie else 0)
    f |= {
        "cible": f["cible"] if chiffrable else 0,
        "panne": ", ".join(x for _, x in diag.reparations)[:200] or "À préciser",
        "note": ("\n".join(alertes) + "\n\n" + annonce)[:1800],
        "batterie": str(batterie) if 0 < batterie <= 100 else "",
        "couleur": couleur[1].strip().capitalize() if couleur else "",
        "sim": "Verrouillé"
        if "Bloqué opérateur" in diag.risques
        else "Déverrouillé"
        if LIBRE.search(annonce)
        else "",
        "reference": lien[1] if lien else "",
        "origine": "article" + lien[1] if lien else "",
        "cible_indicative": montant(f["cible"]) / 100,
    }
    return {"fiche": f, "avis": avis, "alertes": alertes}
