"""Coûts pièces détachées iPhone 11–15 et calcul de marge de réparation.

Grille unique des prix de pièces : ``filtre_iphone``, ``niches`` et l'onglet
Réparation du CRM la lisent ici (aucune grille dupliquée ailleurs).

Montants en euros. Écrans LCD pour les modèles d'entrée de gamme, OLED pour
les Pro / Pro Max / Plus et les générations 12 à 15. Les prix sont des
estimations prudentes de pièces après-vente, hors main-d'œuvre.
"""
from __future__ import annotations

TVA_INCLUSE = True
FRAIS_VINTED_PCT = 5.0
FRAIS_VINTED_FIXE = 0.70
FRAIS_PORT = 4.99

# Pièces : écran, batterie, vitre arrière, connecteur de charge, caméra.
COUTS_PIECES = {
    "iPhone 11": dict(ecran=45.0, ecran_type="lcd", batterie=25.0, vitre_arriere=30.0, connecteur_charge=28.0, camera=38.0),
    "iPhone 11 Pro": dict(ecran=78.0, ecran_type="oled", batterie=30.0, vitre_arriere=38.0, connecteur_charge=32.0, camera=55.0),
    "iPhone 11 Pro Max": dict(ecran=92.0, ecran_type="oled", batterie=32.0, vitre_arriere=42.0, connecteur_charge=34.0, camera=62.0),
    "iPhone 12": dict(ecran=64.0, ecran_type="oled", batterie=28.0, vitre_arriere=34.0, connecteur_charge=30.0, camera=48.0),
    "iPhone 12 mini": dict(ecran=58.0, ecran_type="oled", batterie=26.0, vitre_arriere=32.0, connecteur_charge=30.0, camera=45.0),
    "iPhone 12 Pro": dict(ecran=88.0, ecran_type="oled", batterie=32.0, vitre_arriere=40.0, connecteur_charge=34.0, camera=62.0),
    "iPhone 12 Pro Max": dict(ecran=105.0, ecran_type="oled", batterie=34.0, vitre_arriere=44.0, connecteur_charge=36.0, camera=70.0),
    "iPhone 13": dict(ecran=72.0, ecran_type="oled", batterie=30.0, vitre_arriere=36.0, connecteur_charge=32.0, camera=52.0),
    "iPhone 13 mini": dict(ecran=66.0, ecran_type="oled", batterie=28.0, vitre_arriere=34.0, connecteur_charge=32.0, camera=48.0),
    "iPhone 13 Pro": dict(ecran=110.0, ecran_type="oled", batterie=36.0, vitre_arriere=44.0, connecteur_charge=36.0, camera=72.0),
    "iPhone 13 Pro Max": dict(ecran=128.0, ecran_type="oled", batterie=38.0, vitre_arriere=48.0, connecteur_charge=38.0, camera=80.0),
    "iPhone 14": dict(ecran=86.0, ecran_type="oled", batterie=32.0, vitre_arriere=40.0, connecteur_charge=34.0, camera=58.0),
    "iPhone 14 Plus": dict(ecran=98.0, ecran_type="oled", batterie=34.0, vitre_arriere=44.0, connecteur_charge=36.0, camera=64.0),
    "iPhone 14 Pro": dict(ecran=138.0, ecran_type="oled", batterie=40.0, vitre_arriere=52.0, connecteur_charge=40.0, camera=85.0),
    "iPhone 14 Pro Max": dict(ecran=158.0, ecran_type="oled", batterie=42.0, vitre_arriere=56.0, connecteur_charge=42.0, camera=95.0),
    "iPhone 15": dict(ecran=105.0, ecran_type="oled", batterie=36.0, vitre_arriere=46.0, connecteur_charge=38.0, camera=68.0),
    "iPhone 15 Plus": dict(ecran=118.0, ecran_type="oled", batterie=38.0, vitre_arriere=50.0, connecteur_charge=40.0, camera=74.0),
    "iPhone 15 Pro": dict(ecran=168.0, ecran_type="oled", batterie=44.0, vitre_arriere=60.0, connecteur_charge=44.0, camera=95.0),
    "iPhone 15 Pro Max": dict(ecran=195.0, ecran_type="oled", batterie=46.0, vitre_arriere=64.0, connecteur_charge=46.0, camera=108.0),
}

# Défauts sans pièce dédiée : forfait main-d'œuvre / sous-traitance.
COUTS_AUTRES = {
    "face_id_hs": 75.0,
    "micro_hp_hs": 30.0,
    "cosmetique": 12.0,
    "pour_pieces": 45.0,
    "ecran_non_officiel": 0.0,  # recalculé comme remise sur l'écran
}

_DEFAUT_PIECE = {
    "ecran_casse": "ecran",
    "batterie_faible": "batterie",
    "dos_casse": "vitre_arriere",
    "connecteur_charge": "connecteur_charge",
    "camera_hs": "camera",
}


def normaliser_modele(modele):
    texte = " ".join(str(modele or "").split()).lower()
    for nom in COUTS_PIECES:
        if nom.lower() == texte:
            return nom
    raise ValueError(
        f"Modèle iPhone inconnu : {modele!r}. Modèles gérés : "
        + ", ".join(sorted(COUTS_PIECES))
    )


def modele_ou_defaut(modele, defaut="iPhone 13"):
    """Nom normalisé du modèle, ou ``defaut`` s'il est absent ou inconnu."""
    try:
        return normaliser_modele(modele)
    except ValueError:
        return defaut


def prix_piece(modele, defaut):
    """Prix (€) de la pièce d'un défaut ; 0 si le défaut est inconnu.

    ``ecran_non_officiel`` vaut 35 % du prix de l'écran du modèle.
    """
    table = COUTS_PIECES[normaliser_modele(modele)]
    defaut = str(defaut or "").strip().lower()
    piece = _DEFAUT_PIECE.get(defaut)
    if piece:
        return float(table[piece])
    if defaut == "ecran_non_officiel":
        return round(float(table["ecran"]) * 0.35, 2)
    return float(COUTS_AUTRES.get(defaut) or 0.0)


def cout_pieces(modele, defauts):
    """Coût pièces en euros, défauts dédupliqués et inconnus ignorés."""
    nom = normaliser_modele(modele)
    total = 0.0
    vus = set()
    for defaut in defauts or []:
        defaut = str(defaut or "").strip().lower()
        if not defaut or defaut in vus:
            continue
        vus.add(defaut)
        total += prix_piece(nom, defaut)
    return round(total, 2)


def _montant(valeur, nom):
    if valeur in (None, ""):
        return 0.0
    try:
        montant = float(valeur)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{nom} invalide") from exc
    if montant < 0:
        raise ValueError(f"{nom} négatif")
    return montant


def calculer_marge_reparation(modele, defauts, prix_achat, prix_revente_estime):
    """Estime la marge nette d'un flip après pièces et frais Vinted/port."""
    nom = normaliser_modele(modele)
    achat = _montant(prix_achat, "Prix d'achat")
    revente = _montant(prix_revente_estime, "Prix de revente")
    pieces = cout_pieces(nom, defauts)
    frais_vinted = round(achat * FRAIS_VINTED_PCT / 100 + FRAIS_VINTED_FIXE, 2)
    frais_port = FRAIS_PORT
    marge = round(revente - achat - pieces - frais_vinted - frais_port, 2)
    investi = achat + pieces + frais_vinted + frais_port
    roi = round(marge / investi * 100, 2) if investi else 0.0
    return dict(
        cout_pieces=pieces,
        frais_vinted=frais_vinted,
        frais_port=frais_port,
        marge_nette=marge,
        roi_pct=roi,
    )


def couts_publics():
    """Vue API : modèles, type d'écran et coûts pièces en euros."""
    modeles = []
    for nom, table in COUTS_PIECES.items():
        modeles.append(
            dict(
                modele=nom,
                ecran_type=table["ecran_type"],
                pieces={k: v for k, v in table.items() if k != "ecran_type"},
            )
        )
    return dict(devise="EUR", frais=dict(vinted_pct=FRAIS_VINTED_PCT, port=FRAIS_PORT), modeles=modeles)
