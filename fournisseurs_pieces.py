"""Carnet des fournisseurs : tarifs, port, franco, garantie, fiabilité réelle et panier.

Les tarifs sont saisis à la main ; en choisir un pré-remplit la pièce posée dans l'atelier.
La pièce copie ces valeurs : changer un tarif ne change jamais un coût déjà enregistré.
Le panier répartit les pièces à commander entre fournisseurs, port compris, et prépare un texte
à copier. Une fois la commande passée par toi, ``commander`` la note dans les carnets, et
``recevoir_colis`` note son arrivée. ``couts_reels`` donne le vrai coût des pièces au calcul
du prix d'achat. ``importer`` lit une liste de prix collée, avec aperçu avant écriture.
Montants en centimes entiers. Aucun appel réseau : rien n'est acheté d'ici.
"""
from __future__ import annotations

import csv
import hashlib
import itertools
import json
import math
import re
import sqlite3
import time
import unicodedata
from contextlib import closing
from datetime import date
from pathlib import Path

import atelier_crm
import couts_reparation
import crm
import reparation_crm
import stock_pieces
from diagnostic_reparation import _normaliser
from recap_reparation import delais_attendus, euros_cts

# type du tarif: (libellé, type de pièce du carnet d'atelier)
TYPES = {
    "ecran_oled": ("Écran OLED", "ecran"),
    "ecran_incell": ("Écran Incell", "ecran"),
    "batterie": ("Batterie", "batterie"),
    "vitre_arriere": ("Vitre arrière", "vitre_arriere"),
    "chassis": ("Châssis", "chassis"),
    "connecteur_charge": ("Connecteur de charge", "connecteur_charge"),
    "camera": ("Caméra", "camera"),
}
# pièce à commander (stock_pieces) : seul type de tarif proposé d'office. Un Incell ne
# remplace jamais un OLED sans un choix explicite.
TARIF_D_OFFICE = {
    "ecran_oled": "ecran_oled",
    "ecran_lcd": "ecran_incell",
    "batterie": "batterie",
    "vitre_arriere": "vitre_arriere",
    "connecteur_charge": "connecteur_charge",
    "camera": "camera",
}
QUALITES = {cle: atelier_crm.ETATS_PIECES[cle] for cle in ("neuve_compatible", "neuve_origine")}
MODELES = tuple(couts_reparation.COUTS_PIECES)
DELAI_MAX_J = 365
TARIF_ANCIEN_J = 60  # au-delà, un tarif reste utilisé mais demande à être rafraîchi
MODES = {"prix": "Moins cher, port compris", "delai": "Plus rapide"}
# Au-delà, l'affectation est une bonne approximation et le dit (``exact`` faux).
COMBINAISONS_MAX = 20_000
CHOIX_MAX = 200
# Grille contre réel : écart à partir duquel la grille trompe, et nombre de pièces reçues à
# partir duquel les pannes d'un fournisseur disent quelque chose de sa fiabilité.
SEUIL_ECART_PCT = 5
FIABILITE_MIN = 5
VERDICTS = {"plus_cher": "Plus cher que la grille", "moins_cher": "Moins cher que la grille",
            "proche": "Proche de la grille", "inconnu": "Aucune pièce en service"}


def empreinte(ligne):
    """SHA-256 du tarif ou de la fiche : change à la moindre modification."""
    contenu = json.dumps(dict(ligne), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(contenu.encode("utf-8")).hexdigest()


# ------------------------------------------------------------------ Lectures


def fraicheur(tarif, maintenant=None):
    """Date et âge en jours pleins d'un tarif. ``updated_at`` : son dernier enregistrement.

    Sans date, rien ne dit que le prix tient encore : il est compté comme ancien.
    """
    maj = tarif["updated_at"]
    if not maj:
        return dict(maj_le=None, age_jours=None, ancien=True)
    maintenant = time.time() if maintenant is None else float(maintenant)
    age = max(0, int((maintenant - float(maj)) // 86400))
    return dict(maj_le=date.fromtimestamp(float(maj)).isoformat(), age_jours=age, ancien=age > TARIF_ANCIEN_J)


def _delais_reels(db):
    return atelier_crm.delais_reels(db.execute("SELECT fournisseur,date,recue_le FROM pieces_posees"))


def _bilan(pieces):
    """Fiabilité et coût d'un lot de pièces achetées.

    Le coût réel divise tout ce qui a été payé, remboursements déduits, par les seules
    pièces en service : une panne non remboursée renchérit les autres.
    """
    en_service = sum(atelier_crm.etat_sav(p) == "ok" for p in pieces)
    pannes = sum(p["panne_le"] is not None for p in pieces)
    net = sum(crm.cout_net_cts(p) for p in pieces)
    return dict(
        nb_pieces=len(pieces),
        nb_pannes=pannes,
        taux_panne_pct=round(100 * pannes / len(pieces), 1) if pieces else None,
        cout_moyen_reel_cts=(net + en_service // 2) // en_service if en_service else None,
        paye_cts=net,
        perte_cts=sum(crm.cout_net_cts(p) for p in pieces if atelier_crm.etat_sav(p) != "ok"),
    )


def _bilans(db):
    """{clé du fournisseur: (nom, bilan)} ; une pièce encore attendue ne compte pas."""
    lots, noms = {}, {}
    for p in db.execute(
        """SELECT p.*, i.statut, i.etape, i.etape_at FROM pieces_posees p
           JOIN inventaire i ON i.id=p.deal_id ORDER BY p.id"""
    ):
        cle = atelier_crm.cle_fournisseur(p["fournisseur"])
        if not cle:
            continue
        noms.setdefault(cle, p["fournisseur"])
        lots.setdefault(cle, [])
        if not atelier_crm.piece_attendue(p, p):  # la ligne porte aussi l'étape du deal
            lots[cle].append(p)
    bilans = {}
    for cle, pieces in lots.items():
        types = [t for t in atelier_crm.TYPES_PIECES if any(p["type"] == t for p in pieces)]
        # Une moyenne qui mélange écrans et batteries ne se compare pas : détail par pièce.
        detail = [
            dict(type=t, libelle=atelier_crm.TYPES_PIECES[t], **_bilan([p for p in pieces if p["type"] == t]))
            for t in types
        ]
        bilans[cle] = (noms[cle], dict(_bilan(pieces), par_type=detail))
    return bilans


def _fiches(db):
    return {f["cle"]: f for f in db.execute("SELECT * FROM fournisseurs")}


def _vue(tarif, delais, fiches, maintenant=None):
    cle = atelier_crm.cle_fournisseur(tarif["fournisseur"])
    reel, livraisons = delais.get(cle, (None, 0))
    libelle, piece = TYPES.get(tarif["type"], (tarif["type"], "autre"))
    fiche = fiches.get(cle)
    return dict(
        dict(tarif),
        libelle=libelle,
        type_piece=piece,
        cle_fournisseur=cle,
        delai_reel_jours=reel,
        nb_livraisons=livraisons,
        # Saisi « livré », avant que le port du fournisseur soit connu : il serait compté deux fois.
        port_a_verifier=bool(
            fiche and fiche["frais_port_cts"] and (tarif["updated_at"] or 0) < (fiche["created_at"] or 0)
        ),
        empreinte=empreinte(tarif),
        **fraicheur(tarif, maintenant),
    )


def _vue_fournisseur(cle, nom, fiche, delais, bilan):
    reel, livraisons = delais.get(cle, (None, 0))
    vide = dict(_bilan([]), par_type=[])
    return dict(
        cle=cle,
        nom=fiche["nom"] if fiche else nom,
        id=fiche["id"] if fiche else None,
        frais_port_cts=fiche["frais_port_cts"] if fiche else None,
        franco_cts=fiche["franco_cts"] if fiche else None,
        garantie_jours=fiche["garantie_jours"] if fiche else None,
        version=fiche["version"] if fiche else None,
        empreinte=empreinte(fiche) if fiche else None,
        delai_reel_jours=reel,
        nb_livraisons=livraisons,
        **(bilan or vide),
    )


def _lire(db, maintenant=None):
    """(tarifs, fournisseurs) : une seule lecture cohérente."""
    db.execute("BEGIN")
    delais, fiches, bilans = _delais_reels(db), _fiches(db), _bilans(db)
    tarifs = [_vue(t, delais, fiches, maintenant) for t in db.execute("SELECT * FROM tarifs_pieces")]
    noms = {cle: nom for cle, (nom, _) in bilans.items()}
    noms.update((t["cle_fournisseur"], t["fournisseur"]) for t in tarifs)
    noms.update((cle, f["nom"]) for cle, f in fiches.items())
    fournisseurs = [
        _vue_fournisseur(cle, noms[cle], fiches.get(cle), delais, bilans.get(cle, (None, None))[1])
        for cle in sorted(noms)
    ]
    return tarifs, fournisseurs


def payload_fournisseurs(root):
    """GET /api/reparations/fournisseurs : tarifs par modèle, puis pièce, puis prix."""
    with crm.database(root) as db:
        tarifs, fournisseurs = _lire(db)
    modeles, types = list(MODELES), list(TYPES)

    def rang(liste, cle):
        return liste.index(cle) if cle in liste else len(liste)

    tarifs.sort(key=lambda t: (rang(modeles, t["modele"]), rang(types, t["type"]), t["prix_cts"], t["id"]))
    return dict(
        ok=True,
        modeles=modeles,
        types=[dict(cle=c, libelle=l) for c, (l, _) in TYPES.items()],
        qualites=[dict(cle=c, libelle=l) for c, l in QUALITES.items()],
        tarifs=tarifs,
        fournisseurs=fournisseurs,
    )


# ------------------------------------------------------------------ Écritures


def _relire(db, data, table="tarifs_pieces", nom="Tarif"):
    """Ligne relue sous verrou ; 404 si elle manque, 409 si elle a changé."""
    ident = atelier_crm._ident(data.get("id"))
    version, attendue = data.get("version"), data.get("empreinte")
    if type(version) is not int or not isinstance(attendue, str):
        raise ValueError("Version et empreinte requises")
    ligne = db.execute(f"SELECT * FROM {table} WHERE id=?", (ident,)).fetchone()
    if ligne is None:
        raise atelier_crm._erreur(f"{nom} introuvable", 404)
    if version != ligne["version"] or attendue != empreinte(ligne):
        raise atelier_crm._erreur(f"{nom} modifié entre-temps : il vient d'être rechargé, recommence", 409)
    return ligne


def _nom_fournisseur(valeur):
    nom = atelier_crm._texte(valeur, "Fournisseur", 80)
    if not nom:
        raise ValueError("Fournisseur requis")
    return nom


def _valider(data):
    return dict(
        modele=atelier_crm._choix(data.get("modele"), MODELES, "Modèle"),
        type=atelier_crm._choix(data.get("type"), TYPES, "Type de pièce"),
        qualite=atelier_crm._choix(data.get("qualite"), QUALITES, "Qualité"),
        fournisseur=_nom_fournisseur(data.get("fournisseur")),
        prix_cts=atelier_crm.montant_cts(data.get("prix_cts"), "Prix"),
        delai_jours=atelier_crm._entier(data.get("delai_jours"), "Délai (0 à 365 jours)", 0, DELAI_MAX_J),
    )


def _est_modification(data):
    return any(data.get(cle) is not None for cle in ("id", "version", "empreinte"))


def _inserer(db, table, champs):
    return db.execute(
        f"INSERT INTO {table}({','.join(champs)}) VALUES({','.join('?' * len(champs))})", list(champs.values())
    ).lastrowid


def _modifier(db, table, champs, ident):
    db.execute(
        f"UPDATE {table} SET {', '.join(f'{c}=?' for c in champs)} WHERE id=?", [*champs.values(), ident]
    )


def enregistrer(root, data, maintenant=None):
    """POST …/fournisseurs/enregistrer. Avec ``id`` : modification, version et empreinte exigées."""
    maintenant = time.time() if maintenant is None else float(maintenant)
    champs = _valider(data)
    champs["updated_at"] = maintenant
    with crm.database(root) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            if _est_modification(data):
                tarif = _relire(db, data)
                ident, champs["version"] = tarif["id"], tarif["version"] + 1
                _modifier(db, "tarifs_pieces", champs, ident)
            else:
                champs["created_at"] = maintenant
                ident = _inserer(db, "tarifs_pieces", champs)
        except sqlite3.IntegrityError:
            raise atelier_crm._erreur("Ce fournisseur a déjà un tarif pour cette pièce : modifie-le", 409) from None
        tarif = db.execute("SELECT * FROM tarifs_pieces WHERE id=?", (ident,)).fetchone()
        vue = _vue(tarif, _delais_reels(db), _fiches(db), maintenant)
    return dict(ok=True, tarif=vue)


def supprimer(root, data):
    """POST …/fournisseurs/supprimer. Les pièces déjà posées gardent leur coût."""
    with crm.database(root) as db:
        db.execute("BEGIN IMMEDIATE")
        ident = _relire(db, data)["id"]
        db.execute("DELETE FROM tarifs_pieces WHERE id=?", (ident,))
    return dict(ok=True, id=ident)


def enregistrer_fiche(root, data, maintenant=None):
    """POST …/fournisseurs/fiche : port, franco (0 = aucun) et garantie habituelle.

    Dès qu'elle existe, les tarifs de ce fournisseur se lisent hors port.
    """
    maintenant = time.time() if maintenant is None else float(maintenant)
    nom = _nom_fournisseur(data.get("nom"))
    champs = dict(
        cle=atelier_crm.cle_fournisseur(nom),
        nom=nom,
        frais_port_cts=atelier_crm.montant_cts(data.get("frais_port_cts"), "Frais de port"),
        franco_cts=atelier_crm.montant_cts(data.get("franco_cts"), "Franco de port"),
        garantie_jours=atelier_crm.garantie(data.get("garantie_jours")),
        updated_at=maintenant,
    )
    with crm.database(root) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            if _est_modification(data):
                fiche = _relire(db, data, "fournisseurs", "Fournisseur")
                if fiche["cle"] != champs["cle"]:
                    # Tarifs et pièces portent ce nom : le changer ici seul les détacherait.
                    raise ValueError("Le nom d'un fournisseur ne se change pas ici")
                champs["version"] = fiche["version"] + 1
                _modifier(db, "fournisseurs", champs, fiche["id"])
            else:
                champs["created_at"] = maintenant
                _inserer(db, "fournisseurs", champs)
        except sqlite3.IntegrityError:
            raise atelier_crm._erreur("Ce fournisseur a déjà une fiche : modifie-la", 409) from None
        fiche = db.execute("SELECT * FROM fournisseurs WHERE cle=?", (champs["cle"],)).fetchone()
        bilan = _bilans(db).get(champs["cle"], (None, None))[1]
        vue = _vue_fournisseur(champs["cle"], nom, fiche, _delais_reels(db), bilan)
    return dict(ok=True, fournisseur=vue)


# ------------------------------------------------------------------ Import d'une liste collée

IMPORT_LIGNES_MAX = 200
IMPORT_TEXTE_MAX = 40_000
IMPORT_RENVOI_S = 600  # même demande renvoyée dans ce délai : déjà faite, pas une erreur
_ENTETES = {"modele", "modeles", "model"}
# Listes fermées. « écran » seul n'y est pas : un OLED et un Incell n'ont pas le même prix.
_ALIAS_TYPES = {
    "oled": "ecran_oled",
    "incell": "ecran_incell",
    "lcd": "ecran_incell",
    "ecran lcd": "ecran_incell",
    "dos": "vitre_arriere",
    "connecteur": "connecteur_charge",
    "port de charge": "connecteur_charge",
}
_ALIAS_QUALITES = {"compatible": "neuve_compatible", "origine": "neuve_origine", "d origine": "neuve_origine"}
_PRIX = re.compile(r"([0-9]{1,5})(?:[.,]([0-9]{1,2}))? ?(?:€|eur|euros?)?", re.IGNORECASE)
_DELAI = re.compile(r"([0-9]{1,3}) ?(?:j|jours?)?", re.IGNORECASE)


def _mot(texte):
    """Clé de comparaison : sans casse, accents, tirets ni espaces en trop."""
    return _normaliser(texte.replace("_", " ").replace("-", " "))


def _vocabulaire(libelles, alias):
    mots = dict(alias)
    for cle, libelle in libelles.items():
        mots[_mot(cle)] = mots[_mot(libelle)] = cle
    return mots


_MOTS_TYPES = _vocabulaire({cle: libelle for cle, (libelle, _) in TYPES.items()}, _ALIAS_TYPES)
_MOTS_QUALITES = _vocabulaire(QUALITES, _ALIAS_QUALITES)


def _illisible(texte):
    """Caractère de contrôle ou invisible : jamais présent dans une vraie liste de prix."""
    return any(c != "\t" and unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in texte)


def _extrait(texte):
    return texte[:40] or "vide"


def _colonnes_import(ligne):
    """(séparateur, colonnes) : tabulation, puis « ; », puis « , », le premier qui donne quatre colonnes."""
    for separateur in "\t;,":
        try:
            lue = next(csv.reader([ligne], delimiter=separateur, skipinitialspace=True))
        except (csv.Error, StopIteration):
            continue
        colonnes = [" ".join(c.split()) for c in lue]
        while len(colonnes) > 4 and not colonnes[-1]:
            colonnes.pop()
        if len(colonnes) >= 4:
            return separateur, colonnes
    raise ValueError("4 ou 5 colonnes attendues : modèle ; pièce ; qualité ; prix ; délai")


def _modele_importe(nom):
    for essai in (nom, f"iPhone {nom}"):
        try:
            return couts_reparation.normaliser_modele(essai)
        except ValueError:
            pass
    raise ValueError(f"Modèle inconnu : {_extrait(nom)}")


def _lire_ligne(ligne):
    """Tarif d'une ligne collée, ``delai_jours`` None s'il n'y est pas ; ValueError disant pourquoi elle est refusée."""
    if _illisible(ligne):
        raise ValueError("Caractère invisible ou de contrôle dans la ligne")
    separateur, colonnes = _colonnes_import(ligne)
    if separateur == "," and (len(colonnes) > 5 or (len(colonnes) == 5 and colonnes[3].isdigit())):
        # « 54,90 » : 54,90 € ou 54 € et 90 jours ? On ne devine pas un prix.
        raise ValueError("Prix ambigu : sépare les colonnes par « ; », ou écris 54.90")
    if len(colonnes) > 5:
        raise ValueError("Trop de colonnes : 5 au plus")
    modele = _modele_importe(colonnes[0])
    piece = _mot(colonnes[1])
    if piece == "ecran":
        raise ValueError("Précise écran OLED ou écran Incell")
    if piece not in _MOTS_TYPES:
        raise ValueError(f"Pièce inconnue : {_extrait(colonnes[1])}")
    qualite = _mot(colonnes[2])
    if qualite not in _MOTS_QUALITES:
        raise ValueError(f"Qualité inconnue (compatible ou origine) : {_extrait(colonnes[2])}")
    prix = _PRIX.fullmatch(colonnes[3])
    if not prix:
        raise ValueError(f"Prix invalide : {_extrait(colonnes[3])}")
    prix_cts = int(prix[1]) * 100 + int((prix[2] or "").ljust(2, "0"))
    if not 0 < prix_cts <= atelier_crm.MONTANT_MAX_CTS:
        raise ValueError("Prix hors limites : de 0,01 € à 10 000 €")
    delai = None
    if len(colonnes) == 5:
        jours = _DELAI.fullmatch(colonnes[4])
        if not jours or int(jours[1]) > DELAI_MAX_J:
            raise ValueError(f"Délai invalide (0 à {DELAI_MAX_J} jours) : {_extrait(colonnes[4])}")
        delai = int(jours[1])
    return dict(
        modele=modele, type=_MOTS_TYPES[piece], qualite=_MOTS_QUALITES[qualite], prix_cts=prix_cts, delai_jours=delai
    )


def _cle_tarif(ligne):
    return ligne["modele"], ligne["type"], ligne["qualite"]


def lire_liste(texte):
    """(lignes valides, rejets) d'une liste collée. Calcul seul ; les numéros sont ceux du texte collé.

    Au-delà de 200 lignes non vides, tout est refusé : rien n'est coupé en silence.
    """
    if not isinstance(texte, str) or not texte.strip("\ufeff \t\r\n"):
        raise ValueError("Colle au moins une ligne de prix")
    if len(texte) > IMPORT_TEXTE_MAX:
        raise ValueError(f"Liste trop longue : {IMPORT_LIGNES_MAX} lignes au plus")
    # Fins de ligne Windows, Mac ou doublées. Pas splitlines() : il coupe aussi sur des caractères invisibles.
    texte = texte.removeprefix("\ufeff").replace("\r\r\n", "\n").replace("\r\n", "\n").replace("\r", "\n")
    lignes = [(numero, ligne) for numero, ligne in enumerate(texte.split("\n"), 1) if ligne.strip()]
    if len(lignes) > IMPORT_LIGNES_MAX:
        raise ValueError(f"{len(lignes)} lignes : {IMPORT_LIGNES_MAX} au plus par import, coupe la liste en plusieurs fois")
    lues, rejets, debut = [], [], True
    for numero, ligne in lignes:
        if ligne.lstrip().startswith(("#", "//")):
            rejets.append(dict(ligne=numero, statut="ignoree", raison="Commentaire"))
            continue
        premiere, debut = debut, False
        if premiere and _mot(re.split(r"[\t;,]", ligne, maxsplit=1)[0].strip(' "')) in _ENTETES:
            rejets.append(dict(ligne=numero, statut="ignoree", raison="En-tête"))
            continue
        try:
            lues.append(dict(_lire_ligne(ligne), ligne=numero))
        except ValueError as exc:
            rejets.append(dict(ligne=numero, statut="invalide", raison=str(exc)))

    groupes, valides = {}, []
    for lue in lues:
        groupes.setdefault(_cle_tarif(lue), []).append(lue)
    for groupe in groupes.values():
        if len({(l["prix_cts"], l["delai_jours"]) for l in groupe}) == 1:
            valides.append(groupe[0])
            raison = f"Doublon de la ligne {groupe[0]['ligne']}"
            rejets += [dict(ligne=l["ligne"], statut="ignoree", raison=raison) for l in groupe[1:]]
        else:
            numeros = ", ".join(str(l["ligne"]) for l in groupe[:6]) + ("…" if len(groupe) > 6 else "")
            raison = f"Prix ou délais contradictoires pour la même pièce (lignes {numeros})"
            rejets += [dict(ligne=l["ligne"], statut="invalide", raison=raison) for l in groupe]
    return sorted(valides, key=lambda l: l["ligne"]), sorted(rejets, key=lambda r: r["ligne"])


def _plan_import(db, fournisseur, texte, delai_defaut):
    """Ce que l'import ferait à la base lue ici : (nom, lignes, rejets, {n° de ligne: tarif visé})."""
    valides, rejets = lire_liste(texte)
    cle, connus, nom = atelier_crm.cle_fournisseur(fournisseur), {}, fournisseur
    for tarif in db.execute("SELECT * FROM tarifs_pieces ORDER BY id"):
        if atelier_crm.cle_fournisseur(tarif["fournisseur"]) == cle:
            nom = tarif["fournisseur"]  # un fournisseur déjà connu garde l'écriture de son nom
            connus.setdefault(_cle_tarif(tarif), []).append(tarif)
    fiche = _fiches(db).get(cle)
    if fiche:
        nom = fiche["nom"]
    lignes, vises = [], {}
    for lue in valides:
        memes = connus.get(_cle_tarif(lue), [])
        tarif = memes[0] if memes else None
        delai = lue["delai_jours"]
        if delai is None:
            delai = tarif["delai_jours"] if tarif else delai_defaut
        raison = ""
        if len(memes) > 1:
            raison = "Deux tarifs enregistrés pour cette pièce : supprime d'abord le mauvais"
        elif delai is None:
            raison = "Nouveau tarif sans délai : ajoute-le à la ligne ou remplis « Délai si absent »"
        if raison:
            rejets.append(dict(ligne=lue["ligne"], statut="invalide", raison=raison))
            continue
        action = "creation"
        if tarif is not None:
            vises[lue["ligne"]] = tarif
            action = "confirme" if (tarif["prix_cts"], tarif["delai_jours"]) == (lue["prix_cts"], delai) else "maj"
        lignes.append(
            dict(
                lue,
                delai_jours=delai,
                action=action,
                libelle=TYPES[lue["type"]][0],
                qualite_libelle=QUALITES[lue["qualite"]],
                ancien_prix_cts=tarif["prix_cts"] if tarif else None,
                ecart_cts=lue["prix_cts"] - tarif["prix_cts"] if tarif else None,
            )
        )
    return nom, lignes, sorted(rejets, key=lambda r: r["ligne"]), vises


def _deja_importee(lignes, vises, maintenant):
    """La base contient-elle déjà exactement cette liste, écrite d'un coup il y a un instant ?"""
    if not lignes or any(l["action"] != "confirme" for l in lignes):
        return False
    dates = {tarif["updated_at"] or 0 for tarif in vises.values()}
    # abs() : de deux envois simultanés, celui parti en premier peut passer en second sous le verrou.
    return len(dates) == 1 and abs(maintenant - dates.pop()) < IMPORT_RENVOI_S


def _ecrire_import(db, nom, lignes, vises, maintenant):
    """À appeler sous ``BEGIN IMMEDIATE`` : la moindre erreur annule tout l'import."""
    try:
        for ligne in lignes:
            champs = dict(prix_cts=ligne["prix_cts"], delai_jours=ligne["delai_jours"], updated_at=maintenant)
            tarif = vises.get(ligne["ligne"])
            if tarif is not None:
                _modifier(db, "tarifs_pieces", dict(champs, version=tarif["version"] + 1), tarif["id"])
            else:
                piece = {c: ligne[c] for c in ("modele", "type", "qualite")}
                _inserer(db, "tarifs_pieces", dict(piece, fournisseur=nom, created_at=maintenant, **champs))
    except sqlite3.IntegrityError:
        raise atelier_crm._erreur("Tarif en double : refais l'aperçu", 409) from None


def importer(root, data, maintenant=None):
    """POST …/fournisseurs/importer : aperçu (``previsualiser``) puis écriture (``appliquer``) d'une liste collée.

    L'écriture refait le calcul sous verrou et exige l'empreinte de l'aperçu : un tarif changé
    entre-temps donne un 409. Les lignes valides sont écrites toutes ou aucune. Un prix identique
    est confirmé : seule sa date change. La même demande envoyée deux fois n'écrit qu'une fois (``deja``).
    """
    maintenant = time.time() if maintenant is None else float(maintenant)
    modes = [data.get("previsualiser"), data.get("appliquer")]
    if any(m is not None and type(m) is not bool for m in modes) or modes.count(True) != 1:
        raise ValueError("Choisis un seul mode : previsualiser ou appliquer")
    appliquer, attendue = modes[1] is True, data.get("empreinte")
    if appliquer and (not isinstance(attendue, str) or not attendue):
        raise ValueError("Empreinte de l'aperçu requise")
    fournisseur = _nom_fournisseur(data.get("fournisseur"))
    if _illisible(fournisseur):
        raise ValueError("Fournisseur invalide")
    delai = data.get("delai_jours")
    if delai is not None:
        atelier_crm._entier(delai, "Délai (0 à 365 jours)", 0, DELAI_MAX_J)

    deja = False
    with crm.database(root) as db:
        db.execute("BEGIN IMMEDIATE" if appliquer else "BEGIN")
        nom, lignes, rejets, vises = _plan_import(db, fournisseur, data.get("texte"), delai)
        vue = empreinte(dict(fournisseur=nom, lignes=lignes, tarifs=[empreinte(t) for t in vises.values()]))
        if appliquer:
            if not lignes:
                raise ValueError("Aucune ligne valide à enregistrer")
            deja = _deja_importee(lignes, vises, maintenant)
            if attendue != vue and not deja:
                raise atelier_crm._erreur("Tarifs ou liste modifiés depuis l'aperçu : refais l'aperçu", 409)
            if not deja:
                _ecrire_import(db, nom, lignes, vises, maintenant)
    actions, statuts = [l["action"] for l in lignes], [r["statut"] for r in rejets]
    return dict(
        ok=True,
        applique=appliquer,
        deja=deja,
        fournisseur=nom,
        empreinte=vue,
        lignes=lignes,
        rejets=rejets,
        nb_creations=actions.count("creation"),
        nb_maj=actions.count("maj"),
        nb_confirmes=actions.count("confirme"),
        nb_invalides=statuts.count("invalide"),
        nb_ignorees=statuts.count("ignoree"),
    )


# ------------------------------------------------------------------ Panier


def port_cts(sous_total, fournisseur):
    """Port d'un panier non vide : offert au franco (0 = aucun franco), nul tant qu'il n'est pas renseigné.

    Un panier de pièces gratuites paie son port comme un autre.
    """
    port, franco = fournisseur["frais_port_cts"], fournisseur["franco_cts"]
    if not port or (franco and sous_total >= franco):
        return 0
    return port


def repartir_port(port, prix):
    """Part de port de chaque pièce, au prorata de son prix ; la somme vaut exactement ``port``.

    Plus grands restes : chacun reçoit sa part arrondie en dessous, puis les centimes restants
    vont un par un aux plus grands restes, le premier de la liste d'abord à égalité.
    Toutes les pièces à 0 : parts égales.
    """
    poids = list(prix) if sum(prix) else [1] * len(prix)
    total = sum(poids)
    if not total:
        return []
    parts = [port * p // total for p in poids]
    rangs = sorted(range(len(poids)), key=lambda i: (-(port * poids[i] % total), i))
    for i in rangs[: port - sum(parts)]:
        parts[i] += 1
    return parts


def _delai(tarif):
    """Délai observé sur les livraisons passées, sinon délai annoncé."""
    return tarif["delai_jours"] if tarif["delai_reel_jours"] is None else tarif["delai_reel_jours"]


def _cout_affectation(quantites, tarifs, fournisseurs):
    """Clé de tri d'une affectation : total port compris, puis délai, puis nombre de colis."""
    sous_totaux = {}
    for quantite, tarif in zip(quantites, tarifs):
        cle = tarif["cle_fournisseur"]
        sous_totaux[cle] = sous_totaux.get(cle, 0) + quantite * tarif["prix_cts"]
    total = sum(s + port_cts(s, fournisseurs[cle]) for cle, s in sous_totaux.items())
    return total, max(map(_delai, tarifs), default=0), len(sous_totaux), tuple(t["id"] for t in tarifs)


def _affecter(quantites, options, fournisseurs):
    """(un tarif par ligne, exact) : le total port compris le plus bas."""

    def cout(tarifs):
        return _cout_affectation(quantites, tarifs, fournisseurs)

    if math.prod(map(len, options)) <= COMBINAISONS_MAX:
        return list(min(itertools.product(*options), key=cout)), True

    def regrouper(tarifs, cle):
        """Tout ce que ce fournisseur vend, chez lui."""
        return [
            min((o for o in choix if o["cle_fournisseur"] == cle), key=lambda o: (o["prix_cts"], o["id"]), default=t)
            for t, choix in zip(tarifs, options)
        ]

    cles = sorted({o["cle_fournisseur"] for choix in options for o in choix})
    moins_cher = [min(choix, key=lambda o: (o["prix_cts"], o["id"])) for choix in options]
    meilleur = min([moins_cher] + [regrouper(moins_cher, cle) for cle in cles], key=cout)
    while True:
        voisins = [regrouper(meilleur, cle) for cle in cles]
        voisins += [meilleur[:i] + [o] + meilleur[i + 1:] for i, choix in enumerate(options) for o in choix]
        candidat = min(voisins, key=cout)
        if cout(candidat) >= cout(meilleur):
            return meilleur, False
        meilleur = candidat


def _texte_commande(panier):
    """Texte prêt à coller : ni téléphone, ni numéro de deal, ni note."""
    lignes = [f"Commande {panier['nom']}", ""]
    for l in panier["lignes"]:
        prix = f"{l['quantite']} x {euros_cts(l['prix_cts'])} = {euros_cts(l['total_cts'])}"
        lignes.append(f"- {l['libelle']} {l['modele']} ({l['qualite_libelle']}) : {prix}")
    if not panier["port_connu"]:
        port = "inclus dans les prix"
    elif panier["port_cts"] or not panier["frais_port_cts"]:
        port = euros_cts(panier["port_cts"])
    else:
        port = "offert"
    lignes += ["", f"Sous-total : {euros_cts(panier['sous_total_cts'])}", f"Port : {port}",
               f"Total : {euros_cts(panier['total_cts'])}"]
    return "\n".join(lignes)


def _choix_forces(brut):
    """Identifiants de tarifs imposés, « 12,45 »."""
    if brut in (None, ""):
        return set()
    morceaux = str(brut).split(",")
    if len(morceaux) > CHOIX_MAX or not all(m.isascii() and m.isdigit() and len(m) < 19 for m in morceaux):
        raise ValueError("Choix de tarifs invalide")
    return {int(m) for m in morceaux}


def _option(tarif, d_office):
    return dict(
        id=tarif["id"],
        fournisseur=tarif["fournisseur"],
        libelle=tarif["libelle"],
        qualite_libelle=QUALITES.get(tarif["qualite"], tarif["qualite"]),
        prix_cts=tarif["prix_cts"],
        delai_jours=_delai(tarif),
        d_office=d_office,
    )


def _marques(db, idents):
    """{id: version et empreinte} des téléphones, à renvoyer telles quelles avec la commande."""
    marques = {}
    for ident in idents:
        item = db.execute("SELECT * FROM inventaire WHERE id=?", (ident,)).fetchone()
        if item is not None:
            carnet, controle = atelier_crm._carnet(db, ident), atelier_crm._controle(db, ident)
            marques[ident] = dict(
                id=ident, version=int(item["version"] or 0), empreinte=atelier_crm.empreinte(item, carnet, controle)
            )
    return marques


def _empreinte_panier(panier):
    """Tout ce que la commande va écrire : pièces, tarifs, téléphones servis, fiche et port."""
    lignes = [
        {c: l[c] for c in ("tarif_id", "tarif_empreinte", "piece", "quantite", "telephones", "sans_telephone")}
        for l in panier["lignes"]
    ]
    return empreinte(dict({c: panier[c] for c in ("cle", "fiche_empreinte", "port_cts", "total_cts")}, lignes=lignes))


def payload_panier(root, cfg=None, query=None):
    """GET …/fournisseurs/panier?mode=prix|delai&choix=12,45. Calcul seul, rien n'est écrit.

    Chaque panier porte son empreinte et ses téléphones : ``commander`` les redemande.

    ``choix`` impose des tarifs, par exemple un Incell assumé pour un écran OLED. Un tarif
    imposé supprimé entre-temps, ou qui ne sert plus, est ignoré.
    """
    query = query or {}
    mode = atelier_crm._choix(query.get("mode") or "prix", MODES, "Mode")
    forces = _choix_forces(query.get("choix"))
    besoins = reparation_crm.collecter_opportunites(root, cfg=cfg, query=dict(source="stock"))["pieces_a_commander"]
    with crm.database(root) as db:
        tarifs, liste = _lire(db)
        marques = _marques(db, sorted({t for besoin in besoins["lignes"] for t in besoin["telephones"]}))
    fournisseurs = {f["cle"]: f for f in liste}

    lignes, sans_tarif = [], []
    for besoin in besoins["lignes"]:
        if not besoin["a_commander"]:
            continue
        piece, d_office = besoin["piece"], TARIF_D_OFFICE.get(besoin["piece"])
        famille = TYPES[d_office][1] if d_office else None
        possibles = sorted(
            (t for t in tarifs if t["modele"] == besoin["modele"] and t["type_piece"] == famille),
            key=lambda t: (t["type"] != d_office, t["prix_cts"], t["id"]),
        )
        impose = next((t for t in possibles if t["id"] in forces), None)
        retenus = [impose] if impose else [t for t in possibles if t["type"] == d_office]
        ligne = dict(
            modele=besoin["modele"],
            piece=piece,
            libelle=besoin["libelle"],
            quantite=besoin["a_commander"],
            telephones=besoin["telephones"],
            sans_telephone=besoin["sans_telephone"],
            options=[_option(t, t["type"] == d_office) for t in possibles],
        )
        if retenus:
            lignes.append((ligne, retenus, bool(impose)))
        else:
            sans_tarif.append(dict(ligne, estimation_cts=besoin["cout_total_cts"]))

    options = [retenus for _, retenus, _ in lignes]
    if mode == "delai":
        # Le plus rapide pour chaque pièce ; à délai égal, le total port compris départage.
        options = [[t for t in choix if _delai(t) == min(map(_delai, choix))] for choix in options]
    affectes, exact = _affecter([l["quantite"] for l, _, _ in lignes], options, fournisseurs) if lignes else ([], True)

    paniers = {}
    for (ligne, _, impose), tarif in zip(lignes, affectes):
        paniers.setdefault(tarif["cle_fournisseur"], []).append(
            dict(
                ligne,
                libelle=tarif["libelle"],
                tarif_id=tarif["id"],
                tarif_empreinte=tarif["empreinte"],
                impose=impose,
                qualite_libelle=QUALITES.get(tarif["qualite"], tarif["qualite"]),
                prix_cts=tarif["prix_cts"],
                total_cts=tarif["prix_cts"] * ligne["quantite"],
                delai_jours=_delai(tarif),
                port_a_verifier=tarif["port_a_verifier"],
            )
        )
    rendus = []
    for cle in sorted(paniers):
        f, contenu = fournisseurs[cle], paniers[cle]
        sous_total = sum(l["total_cts"] for l in contenu)
        port = port_cts(sous_total, f)
        panier = dict(
            cle=cle,
            nom=f["nom"],
            port_connu=f["frais_port_cts"] is not None,
            frais_port_cts=f["frais_port_cts"] or 0,
            franco_cts=f["franco_cts"] or 0,
            lignes=contenu,
            nb_pieces=sum(l["quantite"] for l in contenu),
            sous_total_cts=sous_total,
            port_cts=port,
            total_cts=sous_total + port,
            # Seulement s'il y a un port à économiser.
            manque_franco_cts=f["franco_cts"] - sous_total if port and f["franco_cts"] else 0,
            delai_jours=max(l["delai_jours"] for l in contenu),
            delai_observe=f["nb_livraisons"] > 0,
            fiche_empreinte=f["empreinte"],
            telephones=[marques[t] for t in sorted({t for l in contenu for t in l["telephones"]}) if t in marques],
            nb_sans_telephone=sum(l["sans_telephone"] for l in contenu),
        )
        rendus.append(dict(panier, texte=_texte_commande(panier), empreinte=_empreinte_panier(panier)))
    return dict(
        ok=True,
        mode=mode,
        modes=[dict(cle=c, libelle=l) for c, l in MODES.items()],
        exact=exact,
        choix=sorted(l["tarif_id"] for p in rendus for l in p["lignes"] if l["impose"]),
        paniers=rendus,
        sans_tarif=sans_tarif,
        pieces_a_commander=besoins,
        nb_pieces=sum(p["nb_pieces"] for p in rendus) + sum(l["quantite"] for l in sans_tarif),
        pieces_cts=sum(p["sous_total_cts"] for p in rendus),
        port_cts=sum(p["port_cts"] for p in rendus),
        total_cts=sum(p["total_cts"] for p in rendus),
        commande_auto=False,
    )


# ------------------------------------------------------------------ Commande passée


def _telephones_vus(data):
    """[{id, version, empreinte}] envoyés par le tableau, triés ; ValueError s'ils sont mal formés."""
    vus = data.get("telephones")
    if not isinstance(vus, list) or not 0 < len(vus) <= CHOIX_MAX:
        raise ValueError("Téléphones de la commande requis")
    marques = {}
    for vu in vus:
        if not isinstance(vu, dict) or type(vu.get("version")) is not int or not isinstance(vu.get("empreinte"), str):
            raise ValueError("Version et empreinte requises pour chaque téléphone")
        ident = atelier_crm._ident(vu.get("id"))
        marques[ident] = dict(id=ident, version=vu["version"], empreinte=vu["empreinte"])
    if len(marques) != len(vus):
        raise ValueError("Téléphone en double")
    return [marques[ident] for ident in sorted(marques)]


def _commande_enregistree(db, commande):
    """Résumé d'une commande d'après les carnets, None si elle n'y est pas."""
    pieces = db.execute("SELECT * FROM pieces_posees WHERE commande=? ORDER BY id", (commande,)).fetchall()
    if not pieces:
        return None
    return dict(
        ok=True,
        commande=commande,
        fournisseur=pieces[0]["fournisseur"],
        nb_pieces=len(pieces),
        pieces_cts=sum(crm.cout_hors_port_cts(p) for p in pieces),
        port_cts=sum(p["port_cts"] or 0 for p in pieces),
        total_cts=sum(p["cout_cts"] for p in pieces),
        telephones=sorted({p["deal_id"] for p in pieces}),
    )


def commander(root, data, cfg=None, maintenant=None):
    """POST …/fournisseurs/panier/commander : note au carnet un panier que tu viens de commander.

    Le tableau dit seulement ce qu'il a vu : empreinte du panier, version et empreinte de chaque
    téléphone. Prix, port et répartition sont recalculés ici. Au moindre écart : 409, rien d'écrit.
    La même demande envoyée deux fois n'écrit qu'une fois (``deja``).
    """
    maintenant = time.time() if maintenant is None else float(maintenant)
    cle, vue = data.get("fournisseur"), data.get("empreinte")
    if not isinstance(cle, str) or not cle or not isinstance(vue, str) or not vue:
        raise ValueError("Fournisseur et empreinte du panier requis")
    marques = _telephones_vus(data)
    commande = empreinte(dict(fournisseur=cle, panier=vue, telephones=marques))
    # Hors verrou : l'analyse du stock peut prendre du temps et le bot écrit dans la même base.
    # Tout ce qui en sera écrit est revérifié sous le verrou.
    paniers = payload_panier(root, cfg, dict(mode=data.get("mode"), choix=data.get("choix")))["paniers"]
    panier = next((p for p in paniers if p["cle"] == cle), None)
    perime = atelier_crm._erreur("Panier modifié entre-temps : il vient d'être rechargé, vérifie-le", 409)

    with crm.database(root) as db:
        db.execute("BEGIN IMMEDIATE")
        deja = _commande_enregistree(db, commande)
        if deja:
            return dict(deja, deja=True)
        if panier is None or panier["empreinte"] != vue:
            raise perime
        if panier["nb_sans_telephone"]:
            raise ValueError("Une pièce ne correspond à aucun téléphone de l'atelier : ajoute-le d'abord")
        if {t for l in panier["lignes"] for t in l["telephones"]} != {m["id"] for m in marques}:
            raise perime
        fiche = db.execute("SELECT * FROM fournisseurs WHERE cle=?", (cle,)).fetchone()
        if (empreinte(fiche) if fiche else None) != panier["fiche_empreinte"]:
            raise perime
        unites = []  # une pièce par téléphone, dans l'ordre des téléphones puis des lignes
        for rang, ligne in enumerate(panier["lignes"]):
            tarif = db.execute("SELECT * FROM tarifs_pieces WHERE id=?", (ligne["tarif_id"],)).fetchone()
            if tarif is None or empreinte(tarif) != ligne["tarif_empreinte"]:
                raise perime
            unites += [(ident, rang, tarif) for ident in ligne["telephones"]]
        unites.sort(key=lambda u: u[:2])
        # Tous les téléphones sont vérifiés avant la première écriture.
        relus = {m["id"]: atelier_crm._relire(db, m) for m in marques}

        parts = repartir_port(panier["port_cts"], [tarif["prix_cts"] for *_, tarif in unites])
        nouvelles = {}
        for (ident, _, tarif), part in zip(unites, parts):
            libelle, type_piece = TYPES[tarif["type"]]
            nouvelles.setdefault(ident, []).append(
                dict(
                    type=type_piece,
                    etat=tarif["qualite"],
                    fournisseur=panier["nom"],
                    cout_cts=tarif["prix_cts"] + part,
                    port_cts=part if panier["port_connu"] else None,
                    note=libelle,  # le carnet ne distingue pas OLED et Incell
                    date=atelier_crm._jour(None, maintenant),
                    garantie_jours=fiche["garantie_jours"] if fiche else None,
                    commande=commande,
                )
            )
        for ident, (item, pieces) in relus.items():
            propre = atelier_crm.inscrire_pieces(db, item, pieces, nouvelles[ident], maintenant)
            if atelier_crm.etape_de(item) == "achete":
                propre.update(etape="piece_commandee", etape_at=maintenant)
            crm.ecrire_deal(db, item, propre, maintenant)
        return dict(_commande_enregistree(db, commande), deja=False)


# ------------------------------------------------------------------ Colis reçu


def _cle_colis(piece):
    """Clé du colis d'une pièce : sa commande, sinon son fournisseur et son jour d'achat ; '' sans l'un ni l'autre."""
    if piece["commande"]:
        return piece["commande"]
    fournisseur = atelier_crm.cle_fournisseur(piece["fournisseur"])
    return "manuel-" + empreinte(dict(fournisseur=fournisseur, date=piece["date"])) if fournisseur else ""


def _colis_attendus(db, maintenant):
    """{clé: (vue du colis, {id du deal: (deal, ses pièces dans ce colis)})}.

    Une commande du panier reste à recevoir tant que ses pièces ne sont pas marquées, même si
    le téléphone a avancé. Une pièce saisie à la main ne l'est que si elle est encore attendue,
    comme dans les alertes. Ni note ni motif de panne n'en sortent.
    """
    deals = {d["id"]: d for d in db.execute("SELECT * FROM inventaire WHERE statut<>'annule' ORDER BY id")}
    carnets = {}
    for p in db.execute("SELECT * FROM pieces_posees ORDER BY id"):
        carnets.setdefault(p["deal_id"], []).append(p)
    delais = delais_attendus(
        [p for pieces in carnets.values() for p in pieces],
        db.execute("SELECT fournisseur,delai_jours FROM tarifs_pieces").fetchall(),
    )
    lots = {}
    for ident, item in deals.items():
        attendues = [
            p for p in carnets.get(ident, ())
            if _cle_colis(p) and (atelier_crm.en_chemin(p) or atelier_crm.piece_attendue(p, item))
        ]
        if attendues and reparation_crm.est_telephone(dict(item)):
            for p in attendues:
                lots.setdefault(_cle_colis(p), {}).setdefault(ident, (item, []))[1].append(p)

    aujourdhui, colis = date.fromtimestamp(maintenant), {}
    for cle, lot in lots.items():
        pieces = [(item, p) for item, siennes in lot.values() for p in siennes]
        premiere = pieces[0][1]
        delai, observe = delais.get(atelier_crm.cle_fournisseur(premiere["fournisseur"]), (None, False))
        try:
            jours = max(0, (aujourdhui - date.fromisoformat(premiere["date"] or "")).days)
        except ValueError:
            jours = None
        en_retard = (
            jours is not None and delai is not None and jours > delai
            and any(atelier_crm.piece_attendue(p, item) for item, p in pieces)
        )
        marques = {
            ident: atelier_crm.empreinte(item, carnets[ident], atelier_crm._controle(db, ident))
            for ident, (item, _) in lot.items()
        }
        vue = dict(
            cle=cle,
            fournisseur=premiere["fournisseur"],
            commande=premiere["commande"],
            commande_le=premiere["date"],
            jours=jours,
            delai_jours=delai,
            delai_observe=observe,
            retard_jours=round(jours - delai, 1) if en_retard else 0,
            nb_pieces=len(pieces),
            telephones=[
                dict(id=ident, titre=item["titre"] or "iPhone", etape=atelier_crm.etape_de(item))
                for ident, (item, _) in lot.items()
            ],
            pieces=[
                dict(id=p["id"], deal_id=p["deal_id"], libelle=atelier_crm.TYPES_PIECES.get(p["type"], "Pièce"))
                for _, p in pieces
            ],
            # Chaque écriture augmente la version d'un téléphone : leur somme ne revient jamais en arrière.
            version=sum(int(item["version"] or 0) for item, _ in lot.values()),
            empreinte=empreinte(dict(pieces=[p["id"] for _, p in pieces], telephones=sorted(marques.items()))),
        )
        colis[cle] = (vue, lot)
    return colis


def payload_colis(root, maintenant=None):
    """GET …/fournisseurs/commandes-en-cours : colis attendus, les plus en retard puis les plus anciens d'abord."""
    maintenant = time.time() if maintenant is None else float(maintenant)
    with crm.database(root) as db:
        db.execute("BEGIN")
        colis = [vue for vue, _ in _colis_attendus(db, maintenant).values()]
    colis.sort(key=lambda c: (-c["retard_jours"], c["commande_le"] or "", c["fournisseur"], c["cle"]))
    return dict(
        ok=True,
        aujourdhui=date.fromtimestamp(maintenant).isoformat(),
        motifs=[dict(cle=c, libelle=atelier_crm.MOTIFS_PANNE[c]) for c in atelier_crm.MOTIFS_RECEPTION],
        colis=colis,
        nb_pieces=sum(c["nb_pieces"] for c in colis),
    )


def _anomalies(brut):
    """{id de pièce: motif} signalés à l'ouverture du colis."""
    if brut is None:
        return {}
    if not isinstance(brut, list) or len(brut) > CHOIX_MAX or not all(isinstance(a, dict) for a in brut):
        raise ValueError("Anomalies invalides")
    motifs = {
        atelier_crm._ident(a.get("piece_id"), "Pièce"):
            atelier_crm._choix(a.get("motif"), atelier_crm.MOTIFS_RECEPTION, "Motif")
        for a in brut
    }
    if len(motifs) != len(brut):
        raise ValueError("Pièce signalée deux fois")
    return motifs


def _colis_deja_recu(db, cle, date_voulue, motifs, maintenant):
    """Résumé si ce colis a déjà été reçu exactement comme demandé ; 404 s'il est inconnu, 409 sinon."""
    pieces = [p for p in db.execute("SELECT * FROM pieces_posees ORDER BY id") if _cle_colis(p) == cle]
    if not pieces:
        raise atelier_crm._erreur("Colis introuvable", 404)
    jour = atelier_crm._jour(date_voulue, maintenant)
    signalees = {
        p["id"]: p["panne_motif"] for p in pieces
        if p["panne_le"] == jour and p["panne_motif"] in atelier_crm.MOTIFS_RECEPTION
    }
    bonnes = [p for p in pieces if p["recue_le"] == jour and p["id"] not in signalees]
    if signalees != motifs or not (bonnes or signalees):
        raise atelier_crm._erreur("Colis déjà traité autrement : la liste vient d'être rechargée", 409)
    return dict(ok=True, deja=True, fournisseur=pieces[0]["fournisseur"], nb_recues=len(bonnes),
                nb_anomalies=len(signalees), avances=[], en_attente=[])


def recevoir_colis(root, data, maintenant=None):
    """POST …/fournisseurs/commandes/recevoir : le colis entier, avec ses pièces cassées ou manquantes.

    Le lot est relu sous verrou : au moindre écart avec ce que l'écran a vu, 409 et rien d'écrit.
    La même demande envoyée deux fois n'écrit qu'une fois (``deja``).
    Une pièce manquante n'a pas de date de réception : elle fausserait le délai du fournisseur.
    """
    maintenant = time.time() if maintenant is None else float(maintenant)
    cle, version, attendue = data.get("cle"), data.get("version"), data.get("empreinte")
    if not isinstance(cle, str) or not cle or type(version) is not int or not isinstance(attendue, str):
        raise ValueError("Colis, version et empreinte requis")
    motifs = _anomalies(data.get("anomalies"))
    with crm.database(root) as db:
        db.execute("BEGIN IMMEDIATE")
        vue, lot = _colis_attendus(db, maintenant).get(cle, (None, None))
        if vue is None:
            return _colis_deja_recu(db, cle, data.get("date"), motifs, maintenant)
        if version != vue["version"] or attendue != vue["empreinte"]:
            raise atelier_crm._erreur("Colis modifié entre-temps : il vient d'être rechargé, vérifie-le", 409)
        if not set(motifs) <= {p["id"] for p in vue["pieces"]}:
            raise ValueError("Une pièce signalée n'est pas dans ce colis")
        jour, instant = atelier_crm.date_reception(data.get("date"), vue["commande_le"], maintenant)

        avances, en_attente = [], []
        for ident, (item, pieces) in lot.items():
            for p in pieces:
                motif, champs = motifs.get(p["id"]), {}
                if motif != atelier_crm.MANQUANTE:
                    champs.update(recue_le=jour, recue_at=instant)
                if motif:
                    champs.update(etat_sav="defectueuse", panne_le=jour, panne_motif=motif)
                _modifier(db, "pieces_posees", champs, p["id"])
            propre, telephone = {}, dict(id=ident, titre=item["titre"] or "iPhone")
            if atelier_crm.etape_de(item) == "piece_commandee":
                carnet = atelier_crm._carnet(db, ident)
                if any(atelier_crm.piece_attendue(p, item) for p in carnet):
                    en_attente.append(dict(telephone, raison="une autre pièce est encore attendue"))
                elif not atelier_crm.pieces_au_complet(item, carnet):
                    en_attente.append(dict(telephone, raison="une pièce est à recommander"))
                elif item["statut"] == "en_transit":
                    en_attente.append(dict(telephone, raison="le téléphone est encore en transit"))
                else:
                    propre = dict(statut="en_reparation", etape=None, etape_at=maintenant)
                    avances.append(telephone)
            crm.ecrire_deal(db, item, propre, maintenant)
        return dict(ok=True, deja=False, fournisseur=vue["fournisseur"], nb_recues=vue["nb_pieces"] - len(motifs),
                    nb_anomalies=len(motifs), avances=avances, en_attente=en_attente)


# ------------------------------------------------------------------ Grille contre coût réel


def _cout_reel(prix, bilan):
    """(coût attendu d'une pièce en service, fiabilité connue).

    Le tarif, majoré de ce que les pannes non remboursées ont coûté pour chaque euro de pièces
    encore en service. Trop peu de pièces reçues : le tarif seul. Aucune en service : None.
    """
    if not bilan or bilan["nb_pieces"] < FIABILITE_MIN:
        return prix, False
    if not bilan["perte_cts"]:
        return prix, True
    en_service = bilan["paye_cts"] - bilan["perte_cts"]
    if en_service <= 0:
        return None, True
    return (2 * prix * bilan["paye_cts"] + en_service) // (2 * en_service), True


def _verdict(ecart, grille):
    if abs(ecart) * 100 < SEUIL_ECART_PCT * grille:
        return "proche"
    return "plus_cher" if ecart > 0 else "moins_cher"


def _piece_d_office(tarif):
    """Pièce du stock que ce tarif sert sans choix explicite, None sinon (un Incell pour un OLED)."""
    if tarif["modele"] not in MODELES:
        return None
    return next(
        (
            p for p, type_ in TARIF_D_OFFICE.items()
            if type_ == tarif["type"]
            and (not p.startswith("ecran_") or p == stock_pieces.type_ecran(tarif["modele"]))
        ),
        None,
    )


def couts_reels(root, maintenant=None):
    """{(modèle, type de pièce): tarif au coût réel le plus bas}, hors port. Vide si rien n'est lisible.

    Mêmes tarifs et même calcul que ``payload_comparatif``, châssis en plus. Lecture seule : la
    base n'est ni créée ni migrée. Un tarif à 0 € n'est pas un prix d'achat : il est ignoré.
    ``ancien`` signale un tarif de plus de 60 jours : il ne change ni le choix ni le montant.
    """
    if root is None:
        return {}
    try:
        chemin = Path(root) / "crm.sqlite"
        if not chemin.is_file():
            return {}
        with closing(sqlite3.connect(chemin.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            tarifs, liste = _lire(db, maintenant)
    except (sqlite3.Error, OSError, LookupError, TypeError, ValueError):
        return {}  # base ancienne, vide, verrouillée ou abîmée : la grille prend le relais
    fournisseurs = {f["cle"]: f for f in liste}
    fiabilite = {(f["cle"], b["type"]): b for f in liste for b in f["par_type"]}
    choix = {}
    for t in tarifs:
        if t["prix_cts"] <= 0 or not (_piece_d_office(t) or (t["type"] == "chassis" and t["modele"] in MODELES)):
            continue
        reel, fiable = _cout_reel(t["prix_cts"], fiabilite.get((t["cle_fournisseur"], t["type_piece"])))
        if reel is not None:
            choix.setdefault((t["modele"], t["type_piece"]), []).append(((reel, t["prix_cts"], t["id"]), fiable, t))
    retenus = {}
    for cle, options in choix.items():
        (reel, prix, _), fiable, t = min(options, key=lambda o: o[0])
        f = fournisseurs[t["cle_fournisseur"]]
        retenus[cle] = dict(
            cout_cts=reel,
            prix_cts=prix,
            fournisseur=f["nom"],  # un seul nom par fournisseur, quelle que soit la casse saisie
            qualite=t["qualite"],
            fiabilite_connue=fiable,
            port_seul_cts=port_cts(prix, f),
            ancien=t["ancien"],
            age_jours=t["age_jours"],
        )
    return retenus


def cout_reel(root, modele, type_piece):
    """Coût réel d'une pièce (``ecran``, ``batterie``…), None sans tarif : la grille s'applique alors."""
    return couts_reels(root).get((modele, type_piece))


def payload_comparatif(root):
    """GET …/fournisseurs/comparatif-grille : prix de la grille fixe contre coût réel, hors port.

    Une ligne par modèle et pièce, avec le fournisseur au coût réel le plus bas. Seul le tarif
    posé d'office est comparé : un Incell n'est pas une bonne affaire face à un OLED.
    """
    with crm.database(root) as db:
        tarifs, liste = _lire(db)
    fournisseurs = {f["cle"]: f for f in liste}
    fiabilite = {(f["cle"], b["type"]): b for f in liste for b in f["par_type"]}
    groupes, ecartes = {}, 0
    for tarif in tarifs:
        piece = _piece_d_office(tarif)
        grille = stock_pieces._prix_unitaire_cts(tarif["modele"], piece) if piece else None
        if not grille:
            ecartes += 1
            continue
        bilan = fiabilite.get((tarif["cle_fournisseur"], tarif["type_piece"]))
        reel, fiable = _cout_reel(tarif["prix_cts"], bilan)
        ecart = None if reel is None else reel - grille
        groupes.setdefault((tarif["modele"], tarif["type"]), []).append(
            dict(
                modele=tarif["modele"],
                type=tarif["type"],
                libelle=tarif["libelle"],
                tarif_id=tarif["id"],
                fournisseur=tarif["fournisseur"],
                qualite_libelle=QUALITES.get(tarif["qualite"], tarif["qualite"]),
                prix_cts=tarif["prix_cts"],
                nb_pieces=bilan["nb_pieces"] if bilan else 0,
                nb_pannes=bilan["nb_pannes"] if bilan else 0,
                fiabilite_connue=fiable,
                grille_cts=grille,
                cout_reel_cts=reel,
                ecart_cts=ecart,
                ecart_pct=None if reel is None else round(100 * ecart / grille, 1),
                verdict="inconnu" if reel is None else _verdict(ecart, grille),
                port_seul_cts=port_cts(tarif["prix_cts"], fournisseurs[tarif["cle_fournisseur"]]),
            )
        )
    lignes = [
        dict(
            min(choix, key=lambda l: (l["cout_reel_cts"] is None, l["cout_reel_cts"] or 0, l["prix_cts"], l["tarif_id"])),
            nb_tarifs=len(choix),
        )
        for choix in groupes.values()
    ]
    ordre, modeles, types = list(VERDICTS), list(MODELES), list(TYPES)
    lignes.sort(
        key=lambda l: (
            ordre.index(l["verdict"]), -abs(l["ecart_cts"] or 0), modeles.index(l["modele"]), types.index(l["type"])
        )
    )
    return dict(
        ok=True,
        seuil_pct=SEUIL_ECART_PCT,
        fiabilite_min=FIABILITE_MIN,
        verdicts=[dict(cle=c, libelle=l) for c, l in VERDICTS.items()],
        lignes=lignes,
        nb_plus_chers=sum(l["verdict"] == "plus_cher" for l in lignes),
        nb_moins_chers=sum(l["verdict"] == "moins_cher" for l in lignes),
        nb_non_comparables=ecartes,
    )


# ------------------------------------------------------------------ Routes

_POST = {
    "/api/reparations/fournisseurs/enregistrer": enregistrer,
    "/api/reparations/fournisseurs/supprimer": supprimer,
    "/api/reparations/fournisseurs/fiche": enregistrer_fiche,
    "/api/reparations/fournisseurs/importer": importer,
    "/api/reparations/fournisseurs/panier/commander": commander,
    "/api/reparations/fournisseurs/commandes/recevoir": recevoir_colis,
}


def route_get(chemin, root, cfg=None, query=None):
    """Payload d'un GET du carnet, None si la route n'existe pas."""
    if chemin == "/api/reparations/fournisseurs":
        return payload_fournisseurs(root)
    if chemin == "/api/reparations/fournisseurs/panier":
        return payload_panier(root, cfg, query)
    if chemin == "/api/reparations/fournisseurs/comparatif-grille":
        return payload_comparatif(root)
    if chemin == "/api/reparations/fournisseurs/commandes-en-cours":
        return payload_colis(root)
    return None


def route_post(chemin, data, root):
    """Payload d'un POST du carnet, None si la route n'existe pas."""
    action = _POST.get(chemin)
    if action and not isinstance(data, dict):
        raise ValueError("Corps JSON attendu")
    return action(root, data) if action else None
