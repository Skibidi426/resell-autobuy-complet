"""Annonces de revente prêtes à poster (Vinted, Leboncoin), paliers de prix et checklist photo.

Module pur (bibliothèque standard uniquement), montants en centimes entiers.
Rien n'est publié ni envoyé : les textes sont faits pour être copiés à la main.
Les textes publics ne reprennent que des constantes et des données structurées
(modèle reconnu, capacité, pièces du carnet, points de contrôle) ; un filtre
anti-fuite retire ensuite toute donnée privée (prix d'achat, coût de pièce,
fournisseur, SAV, IMEI, notes internes, vocabulaire d'achat-revente).
"""
from __future__ import annotations

import re
import unicodedata  # noqa: F401  (réservé aux comparaisons sans accents)

TITRE_MAX = 80
PAS_PRIX_CTS = 500  # arrondi au multiple de 5 €
SEUIL_MARGE_CTS = 3000  # 30 € : sous ce seuil, alerte de marge
RAPIDE_PCT = 92  # environ -8 % sous le marché
PATIENT_PCT = 106  # environ +6 % si état impeccable ou batterie neuve
MONTANT_MAX_CTS = 100_000_000

TYPES_PIECES = {
    "ecran": "Écran",
    "batterie": "Batterie",
    "vitre_arriere": "Vitre arrière",
    "chassis": "Châssis",
    "connecteur_charge": "Connecteur de charge",
    "camera": "Caméra",
}
ETATS_PIECES = {
    "neuve_compatible": "pièce neuve compatible",
    "neuve_origine": "pièce neuve d'origine",
    "occasion": "pièce d'occasion",
}
_TITRE_PIECE = {"ecran": "écran neuf", "batterie": "batterie neuve"}

QC_BLOQUANTS = {
    "icloud": "iCloud désactivé non validé",
    "tactile": "Tactile et affichage non validés",
    "charge": "Charge et connecteur non validés",
}
_QC_PUCE = {
    "biometrie": "Face ID / Touch ID fonctionnel",
    "tactile": "Écran et tactile testés",
    "true_tone": "True Tone fonctionnel",
    "cameras": "Caméras avant et arrière testées",
    "audio": "Micros et haut-parleurs testés",
    "charge": "Charge testée",
    "reseau": "Réseau, Wi-Fi et Bluetooth testés",
    "boutons": "Boutons testés",
    "batterie": "Batterie testée",
}
_COSMETIQUE = {
    "excellent": "comme neuf, sans marque visible",
    "tres_bon": "très bon état, micro-traces d'usage",
    "bon": "bon état, traces légères possibles",
    "correct": "état correct, traces d'usage visibles",
    "use": "traces d'usage marquées",
}

CHECKLIST_IPHONE = (
    "Écran allumé sur l'écran d'accueil, luminosité au maximum, fond neutre",
    "Dos du téléphone et bloc caméras, bien nettoyés",
    "Les quatre tranches et le châssis (boutons, connecteur de charge)",
    "Réglages > Batterie > État de la batterie (santé en %)",
    "Réglages > Général > Informations, en masquant l'IMEI et le numéro de série",
    "Accessoires et boîte s'il y en a (câble, coque)",
)
CHECKLIST_RAM = (
    "Étiquette des caractéristiques lisible (génération, capacité, fréquence)",
    "Contacts dorés propres, en gros plan",
    "Recto de chaque barrette",
    "Verso de chaque barrette",
    "Test mémoire réussi (MemTest ou BIOS) si tu en as un",
    "Emballage antistatique ou boîte d'origine",
)

# ------------------------------------------------------------------ Anti-fuite

_MOTS_INTERDITS = re.compile(
    r"\b(resell\w*|achat[\s-]*revente|fournisseur\w*|marges?\b|marge\w*|sav|rma|imei|"
    r"prix\s+d['’]achat|co[uû]t\s+(?:de\s+(?:la\s+)?)?pi[eè]ces?|notes?\s+internes?|"
    r"grossiste\w*|b[ée]n[ée]fice\w*)",
    re.I,
)
_IMEI_RE = re.compile(r"(?<!\d)(?:\d[\s.-]?){14,17}(?!\d)")
_ESPACES = re.compile(r"[ \t]{2,}")


def _prix_prives(valeurs):
    """Écritures possibles d'un montant privé : 8000 -> « 80 », « 80,00 », « 80.00 »."""
    formes = set()
    for v in valeurs or ():
        if type(v) is not int or v <= 0:
            continue
        euros, cts = divmod(v, 100)
        formes.update({f"{euros},{cts:02d}", f"{euros}.{cts:02d}"})
        if cts == 0:
            formes.add(str(euros))
    return formes


def _cle_mot(mot):
    brut = unicodedata.normalize("NFKD", str(mot or ""))
    return "".join(c for c in brut if not unicodedata.combining(c)).lower()


# Vocabulaire public des pièces : la commande fournisseur note « Écran OLED » dans le carnet,
# ce mot ne doit pas faire disparaître le titre ni la ligne « Écran » de l'annonce.
_MOTS_PUBLICS_PIECES = frozenset({
    "ecran", "ecrans", "oled", "incell", "batterie", "batteries", "vitre", "arriere",
    "chassis", "piece", "pieces", "neuve", "neuves", "neuf", "compatible", "origine",
    "occasion", "iphone",
})


def _motifs_prives(prives):
    motifs = []
    if isinstance(prives, dict):
        textes, montants = prives.get("textes", ()), prives.get("montants_cts", ())
    else:
        textes, montants = (prives or ()), ()
    for brut in textes:
        entier, brut = (brut[1], True) if isinstance(brut, tuple) else (brut, False)
        t = " ".join(str(entier or "").split())
        if len(t) >= 3:
            motifs.append(re.compile(re.escape(t), re.I))
        if brut:
            continue  # titre saisi : seule la phrase entière compte (« iPhone », « écran » sont publics)
        for mot in t.split():
            mot = mot.strip(".,;:!?()[]«»\"'")
            if len(mot) >= 4 and not mot.isdigit() and _cle_mot(mot) not in _MOTS_PUBLICS_PIECES:
                motifs.append(re.compile(r"\b" + re.escape(mot) + r"\b", re.I))
    for forme in _prix_prives(montants):
        motifs.append(re.compile(r"(?<![\d,.])" + re.escape(forme) + r"\s*(?:€|eur\b|euros?\b)", re.I))
    return motifs


def fuites(texte, prives=None):
    """Éléments privés encore présents dans un texte public (liste vide = propre)."""
    texte = str(texte or "")
    trouvees = [m.group(0) for m in _MOTS_INTERDITS.finditer(texte)]
    trouvees += [m.group(0) for m in _IMEI_RE.finditer(texte) if sum(c.isdigit() for c in m.group(0)) >= 14]
    for motif in _motifs_prives(prives or {}):
        trouvees += [m.group(0) for m in motif.finditer(texte)]
    return trouvees


def nettoyer_texte_public(texte, prives=None):
    """Retire d'un texte d'annonce tout ce qui est privé.

    ``prives`` : dict ``{"textes": [...], "montants_cts": [...]}`` (notes, fournisseur,
    vendeur, IMEI, prix d'achat, coûts de pièces) ou simple liste de textes.
    Une ligne qui contient une fuite est retirée en entier : mieux vaut une
    information en moins qu'une donnée privée publiée.
    """
    lignes = []
    for ligne in str(texte or "").split("\n"):
        if fuites(ligne, prives):
            continue
        lignes.append(_ESPACES.sub(" ", ligne).rstrip())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lignes)).strip()


def _titre_public(titre, prives):
    titre = " ".join(nettoyer_texte_public(titre, prives).split())
    if len(titre) > TITRE_MAX:
        titre = titre[:TITRE_MAX].rsplit(" ", 1)[0].rstrip(" ·-,")
    return titre or "Article"


# ------------------------------------------------------------------ Données


def _entier_positif(valeur):
    return valeur if type(valeur) is int and 0 < valeur <= MONTANT_MAX_CTS else None


def _arrondi_5e(cts):
    return max(PAS_PRIX_CTS, ((int(cts) + PAS_PRIX_CTS // 2) // PAS_PRIX_CTS) * PAS_PRIX_CTS)


_GENRES_RAM = ("ram", "ddr4", "ddr5", "ram_ddr4", "ram_ddr5")


def _genre(fiche):
    for cle in ("genre", "type", "niche"):
        if str(fiche.get(cle) or "").strip().lower() in _GENRES_RAM:
            return "ram"
    return "iphone"


def _prives(fiche):
    textes, montants = [], []
    for cle in ("notes", "imei", "vendeur", "fournisseur"):
        if fiche.get(cle):
            textes.append(str(fiche[cle]))
    for cle in ("titre", "titre_interne"):
        if fiche.get(cle):
            textes.append(("titre", str(fiche[cle])))
    for cle in ("prix_achat_cts", "frais_vinted_cts", "achat_frais_cts", "pieces_cts", "revient_cts"):
        if type(fiche.get(cle)) is int:
            montants.append(fiche[cle])
    for p in fiche.get("pieces") or ():
        if not isinstance(p, dict):
            continue
        for cle in ("fournisseur", "note"):
            if p.get(cle):
                textes.append(str(p[cle]))
        for cle in ("cout_cts", "cout_net_cts", "port_cts", "rembourse_cts"):
            if type(p.get(cle)) is int:
                montants.append(p[cle])
    return {"textes": textes, "montants_cts": montants}


def _points_qc(fiche):
    qc = fiche.get("qc") or {}
    points = qc.get("points") if isinstance(qc, dict) and isinstance(qc.get("points"), dict) else qc
    resultat = {}
    if isinstance(points, dict):
        for cle, p in points.items():
            if isinstance(p, dict):
                resultat[cle] = str(p.get("etat") or "")
            elif p is True:
                resultat[cle] = "valide"
            elif p is False:
                resultat[cle] = "defaut"
            elif isinstance(p, str):
                resultat[cle] = p
    return resultat


def _pieces_annoncees(fiche):
    """(type, état) des pièces posées et en service, sans doublon, hors joints et visserie."""
    vues = []
    for p in fiche.get("pieces") or ():
        if not isinstance(p, dict):
            continue
        t, e = p.get("type"), p.get("etat")
        if t not in TYPES_PIECES or e not in ETATS_PIECES:
            continue
        if str(p.get("etat_sav") or "ok") != "ok" or p.get("en_chemin"):
            continue
        if (t, e) not in vues:
            vues.append((t, e))
    return vues


_MODELE_RE = re.compile(r"iPhone(?: \d{1,2})?(?: (?:Pro Max|Pro|Plus|Mini|mini|SE|SE \(\d{4}\)))?")


def _nom_iphone(fiche):
    modele = " ".join(str(fiche.get("modele") or "").split())
    # Le modèle vient d'une liste fermée ; tout ce qui n'y ressemble pas est ignoré.
    if not _MODELE_RE.fullmatch(modele):
        modele = ""
    stockage = fiche.get("stockage_go")
    stockage = stockage if type(stockage) is int and 0 < stockage <= 2048 else 0
    nom = modele or "iPhone"
    if stockage:
        nom += f" {stockage} Go"
    return nom


def _nom_ram(fiche):
    gen = str(fiche.get("generation") or fiche.get("niche") or fiche.get("genre") or "").lower()
    gen = "DDR5" if "5" in gen else "DDR4" if "4" in gen else "DDR"
    go = fiche.get("capacite_go")
    go = go if type(go) is int and 0 < go <= 1024 else 0
    nom = f"RAM {gen}" + (f" {go} Go" if go else "")
    fmt = str(fiche.get("format") or "").upper()
    if fmt in ("SODIMM", "DIMM"):
        nom += f" {fmt}"
    return nom


def controle_qc(fiche):
    """(pret_a_publier, qc_manquants) : iCloud, tactile et charge doivent être validés."""
    fiche = fiche or {}
    if _genre(fiche) == "ram":
        return True, []
    points = _points_qc(fiche)
    manquants = [libelle for cle, libelle in QC_BLOQUANTS.items() if points.get(cle) != "valide"]
    if fiche.get("piece_en_panne"):
        manquants.append("Pièce en panne au carnet, sans remplaçante")
    return not manquants, manquants


# ------------------------------------------------------------------ Prix


def paliers_prix(prix_marche_cts, cout_total_cts=None, taux_urssaf=0.0, premium=False,
                 seuil_marge_cts=SEUIL_MARGE_CTS):
    """3 paliers (rapide, équilibre, patient), en centimes entiers arrondis à 5 €."""
    marche = _entier_positif(prix_marche_cts)
    cout = cout_total_cts if type(cout_total_cts) is int and 0 <= cout_total_cts <= MONTANT_MAX_CTS else None
    try:
        taux = float(taux_urssaf or 0.0)
    except (TypeError, ValueError):
        taux = 0.0
    if not 0.0 <= taux < 1.0:
        taux = 0.0
    definitions = (
        ("rapide", "Rapide", "Vente en 24–48 h, environ 8 % sous le marché", RAPIDE_PCT),
        ("equilibre", "Conseillé", "Prix du marché", 100),
        ("patient", "Patient",
         "Prix maximum, état impeccable ou batterie neuve" if premium
         else "Prix du marché : pas de majoration sans état impeccable ni batterie neuve",
         PATIENT_PCT if premium else 100),
    )
    paliers = []
    for cle, libelle, conseil, pct in definitions:
        if marche is None:
            paliers.append(dict(cle=cle, libelle=libelle, conseil=conseil, prix_cts=None, cotisations_cts=None,
                                marge_nette_cts=None, roi_pct=None, alerte_marge=False))
            continue
        prix = _arrondi_5e(marche * pct // 100)
        cotisations = int(round(prix * taux))
        marge = None if cout is None else prix - cout - cotisations
        roi = None if (marge is None or not cout) else int(round(marge * 100 / cout))
        paliers.append(dict(
            cle=cle, libelle=libelle, conseil=conseil, prix_cts=prix, cotisations_cts=cotisations,
            marge_nette_cts=marge, roi_pct=roi,
            alerte_marge=marge is not None and marge < int(seuil_marge_cts),
        ))
    return dict(
        prix_marche_cts=marche,
        cout_total_cts=cout,
        seuil_alerte_marge_cts=int(seuil_marge_cts),
        premium_patient=bool(premium),
        paliers=paliers,
        **{p["cle"]: p for p in paliers},
    )


# ------------------------------------------------------------------ Annonces


def _titre_iphone(nom, posees, pret, prives):
    titre = nom
    neuves = [_TITRE_PIECE[t] for t, e in posees if t in _TITRE_PIECE and e != "occasion"]
    for morceau in [*dict.fromkeys(neuves), "testé" if pret else ""]:
        if morceau and len(titre) + 3 + len(morceau) <= TITRE_MAX:
            titre += " · " + morceau
    return _titre_public(titre, prives)


def _details_iphone(fiche, points, posees):
    lignes = []
    sante = fiche.get("sante_batterie_pct")
    batterie_neuve = any(t == "batterie" and e != "occasion" for t, e in posees)
    if batterie_neuve:
        lignes.append("Batterie neuve posée")
    elif type(sante) is int and 1 <= sante <= 100 and points.get("batterie") != "defaut":
        lignes.append(f"Santé de la batterie : {sante} %")
    cosmetique = _COSMETIQUE.get(str(fiche.get("etat_cosmetique") or ""))
    if cosmetique:
        lignes.append(f"État extérieur : {cosmetique}")
    pieces = [f"{TYPES_PIECES[t]} : {ETATS_PIECES[e]}" for t, e in posees]
    valides = [_QC_PUCE[c] for c in _QC_PUCE
               if points.get(c) == "valide" and not (c == "batterie" and (batterie_neuve or sante))]
    if points.get("icloud") == "valide":
        valides.append("Réinitialisé, iCloud et Localiser désactivés")
    if fiche.get("debloque") is True:
        valides.append("Débloqué tout opérateur")
    return lignes, pieces, valides


def _minuscule(texte):
    return texte[0].lower() + texte[1:] if texte else texte


def _annonces_iphone(fiche, pret, prives):
    points = _points_qc(fiche)
    posees = _pieces_annoncees(fiche)
    nom = _nom_iphone(fiche)
    titre = _titre_iphone(nom, posees, pret, prives)
    lignes, pieces, valides = _details_iphone(fiche, points, posees)
    repare = " réparé" if posees else ""

    vinted = [f"{nom}{repare}, vérifié avant l'envoi." if pret else f"{nom}{repare}."]
    if lignes or pieces or valides:
        vinted.append("")
    vinted += lignes
    if pieces:
        vinted.append("Pièces remplacées :")
        vinted += ["- " + p for p in pieces]
    if valides:
        vinted.append("Points vérifiés : " + ", ".join(_minuscule(v) for v in valides) + ".")
    vinted += [
        "",
        "Téléphone nettoyé et contrôlé avec soin. N'hésitez pas à me poser vos questions, je réponds rapidement.",
        "Envoi soigné et protégé sous 24 h, avec la protection acheteur Vinted.",
    ]

    lbc = [f"{nom}{repare}.", "", f"• Modèle : {nom}"]
    lbc += ["• " + l for l in lignes]
    if pieces:
        lbc.append("• Pièces neuves posées :" if all("neuve" in p for p in pieces) else "• Pièces remplacées :")
        lbc += ["   - " + p for p in pieces]
    lbc += ["• " + v for v in valides]
    lbc += [
        "",
        "Remise en main propre possible, ou envoi sécurisé avec le paiement Leboncoin.",
        "Contact uniquement par la messagerie Leboncoin.",
    ]
    return dict(
        vinted=dict(titre=titre, description=nettoyer_texte_public("\n".join(vinted), prives)),
        leboncoin=dict(titre=titre, description=nettoyer_texte_public("\n".join(lbc), prives)),
    )


def _annonces_ram(fiche, prives):
    nom = _nom_ram(fiche)
    testee = fiche.get("testee") is True
    titre = _titre_public(nom + (" · testée" if testee else ""), prives)
    specs = [f"Modèle : {nom}"]
    freq = fiche.get("frequence_mhz")
    if type(freq) is int and 0 < freq <= 20000:
        specs.append(f"Fréquence : {freq} MHz")
    nb = fiche.get("nb_barrettes")
    if type(nb) is int and 0 < nb <= 16:
        specs.append(f"Nombre de barrettes : {nb}")
    if testee:
        specs.append("Testée et fonctionnelle")
    vinted = [f"{nom}, en bon état de fonctionnement." if testee else f"{nom}.", "", *specs, "",
              "Protégée dans un sachet antistatique.",
              "Envoi soigné et protégé sous 24 h, avec la protection acheteur Vinted."]
    lbc = [f"{nom}.", "", *["• " + s for s in specs], "",
           "Remise en main propre possible, ou envoi sécurisé avec le paiement Leboncoin.",
           "Contact uniquement par la messagerie Leboncoin."]
    return dict(
        vinted=dict(titre=titre, description=nettoyer_texte_public("\n".join(vinted), prives)),
        leboncoin=dict(titre=titre, description=nettoyer_texte_public("\n".join(lbc), prives)),
    )


def checklist_photos(genre="iphone"):
    liste = CHECKLIST_RAM if genre == "ram" else CHECKLIST_IPHONE
    return [dict(numero=i, texte=t) for i, t in enumerate(liste, 1)]


def _premium(fiche, genre):
    if fiche.get("etat_cosmetique") in ("excellent", "tres_bon"):
        return True
    if genre == "ram":
        return False
    return any(t == "batterie" and e != "occasion" for t, e in _pieces_annoncees(fiche))


def generer_annonce_complete(fiche_atelier):
    """Annonce complète : textes Vinted et Leboncoin, paliers de prix, checklist, garde-fou QC.

    ``fiche_atelier`` : dict structuré (fiche de l'atelier ou article RAM). Seules les
    données structurées sont reprises ; titre saisi, notes, IMEI, fournisseur et prix
    d'achat ne servent qu'au filtre anti-fuite.
    """
    fiche = dict(fiche_atelier or {})
    genre = _genre(fiche)
    prives = _prives(fiche)
    pret, manquants = controle_qc(fiche)
    textes = _annonces_ram(fiche, prives) if genre == "ram" else _annonces_iphone(fiche, pret, prives)
    marche = fiche.get("prix_marche_cts")
    if _entier_positif(marche) is None:
        marche = fiche.get("vente_cts")
    cout = fiche.get("revient_cts")
    if type(cout) is not int:
        cout = fiche.get("cout_total_cts")
    paliers = paliers_prix(marche, cout, fiche.get("taux_urssaf", 0.0), premium=_premium(fiche, genre))
    resultat = dict(
        ok=True,
        genre=genre,
        **textes,
        paliers_prix=paliers,
        checklist_photos=checklist_photos(genre),
        pret_a_publier=pret,
        qc_manquants=manquants,
        publication_auto=False,
    )
    # Dernière barrière : une fuite restante fait retirer la ligne plutôt que la publier.
    for site in ("vinted", "leboncoin"):
        for champ in ("titre", "description"):
            if fuites(resultat[site][champ], prives):
                resultat[site][champ] = nettoyer_texte_public(resultat[site][champ], prives)
        if len(resultat[site]["titre"]) > TITRE_MAX:
            resultat[site]["titre"] = _titre_public(resultat[site]["titre"], prives)
    return resultat


def texte_a_copier(annonce, site):
    bloc = (annonce or {}).get(site) or {}
    return (str(bloc.get("titre") or "") + "\n\n" + str(bloc.get("description") or "")).strip()
