"""Carnet des fournisseurs : tarifs de pièces par modèle et délai de livraison réel.

Les tarifs sont saisis à la main ; en choisir un pré-remplit la pièce posée dans l'atelier.
La pièce copie ces valeurs : changer un tarif ne change jamais un coût déjà enregistré.
Montants en centimes entiers. Aucun appel réseau, aucune commande.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from datetime import date

import atelier_crm
import couts_reparation
import crm

# type du tarif: (libellé, type de pièce du carnet d'atelier)
TYPES = {
    "ecran_oled": ("Écran OLED", "ecran"),
    "ecran_incell": ("Écran Incell", "ecran"),
    "batterie": ("Batterie", "batterie"),
    "vitre_arriere": ("Vitre arrière", "vitre_arriere"),
    "chassis": ("Châssis", "chassis"),
    "connecteur_charge": ("Connecteur de charge", "connecteur_charge"),
}
QUALITES = {cle: atelier_crm.ETATS_PIECES[cle] for cle in ("neuve_compatible", "neuve_origine")}
MODELES = tuple(couts_reparation.COUTS_PIECES)
DELAI_MAX_J = 365


def empreinte(tarif):
    """SHA-256 du tarif : change à la moindre modification."""
    contenu = json.dumps(dict(tarif), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(contenu.encode("utf-8")).hexdigest()


def _delais_reels(db):
    """{fournisseur: (jours en moyenne, livraisons)} d'après les pièces reçues du carnet."""
    jours = {}
    for p in db.execute("SELECT fournisseur,date,recue_le FROM pieces_posees WHERE recue_le IS NOT NULL"):
        if p["fournisseur"] and p["date"]:
            delai = (date.fromisoformat(p["recue_le"]) - date.fromisoformat(p["date"])).days
            jours.setdefault(p["fournisseur"].casefold(), []).append(max(0, delai))
    return {nom: (round(sum(j) / len(j), 1), len(j)) for nom, j in jours.items()}


def _vue(tarif, delais):
    reel, livraisons = delais.get(tarif["fournisseur"].casefold(), (None, 0))
    libelle, piece = TYPES.get(tarif["type"], (tarif["type"], "autre"))
    return dict(
        dict(tarif),
        libelle=libelle,
        type_piece=piece,
        delai_reel_jours=reel,
        nb_livraisons=livraisons,
        empreinte=empreinte(tarif),
    )


def payload_fournisseurs(root):
    """GET /api/reparations/fournisseurs : tarifs par modèle, puis pièce, puis prix."""
    with crm.database(root) as db:
        db.execute("BEGIN")
        delais = _delais_reels(db)
        tarifs = [_vue(t, delais) for t in db.execute("SELECT * FROM tarifs_pieces")]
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
    )


def _relire(db, data):
    """Tarif relu sous verrou ; 404 s'il manque, 409 s'il a changé."""
    ident = atelier_crm._ident(data.get("id"))
    version, attendue = data.get("version"), data.get("empreinte")
    if type(version) is not int or not isinstance(attendue, str):
        raise ValueError("Version et empreinte requises")
    tarif = db.execute("SELECT * FROM tarifs_pieces WHERE id=?", (ident,)).fetchone()
    if tarif is None:
        raise atelier_crm._erreur("Tarif introuvable", 404)
    if version != tarif["version"] or attendue != empreinte(tarif):
        raise atelier_crm._erreur("Tarif modifié entre-temps : il vient d'être rechargé, recommence", 409)
    return tarif


def _valider(data):
    fournisseur = atelier_crm._texte(data.get("fournisseur"), "Fournisseur", 80)
    if not fournisseur:
        raise ValueError("Fournisseur requis")
    return dict(
        modele=atelier_crm._choix(data.get("modele"), MODELES, "Modèle"),
        type=atelier_crm._choix(data.get("type"), TYPES, "Type de pièce"),
        qualite=atelier_crm._choix(data.get("qualite"), QUALITES, "Qualité"),
        fournisseur=fournisseur,
        prix_cts=atelier_crm.montant_cts(data.get("prix_cts"), "Prix"),
        delai_jours=atelier_crm._entier(data.get("delai_jours"), "Délai (0 à 365 jours)", 0, DELAI_MAX_J),
    )


def enregistrer(root, data, maintenant=None):
    """POST …/fournisseurs/enregistrer. Avec ``id`` : modification, version et empreinte exigées."""
    maintenant = time.time() if maintenant is None else float(maintenant)
    champs = _valider(data)
    champs["updated_at"] = maintenant
    with crm.database(root) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            if any(data.get(cle) is not None for cle in ("id", "version", "empreinte")):
                tarif = _relire(db, data)
                ident, champs["version"] = tarif["id"], tarif["version"] + 1
                db.execute(
                    f"UPDATE tarifs_pieces SET {', '.join(f'{c}=?' for c in champs)} WHERE id=?",
                    [*champs.values(), ident],
                )
            else:
                champs["created_at"] = maintenant
                ident = db.execute(
                    f"INSERT INTO tarifs_pieces({','.join(champs)}) VALUES({','.join('?' * len(champs))})",
                    list(champs.values()),
                ).lastrowid
        except sqlite3.IntegrityError:
            raise atelier_crm._erreur("Ce fournisseur a déjà un tarif pour cette pièce : modifie-le", 409) from None
        tarif = db.execute("SELECT * FROM tarifs_pieces WHERE id=?", (ident,)).fetchone()
        vue = _vue(tarif, _delais_reels(db))
    return dict(ok=True, tarif=vue)


def supprimer(root, data):
    """POST …/fournisseurs/supprimer. Les pièces déjà posées gardent leur coût."""
    with crm.database(root) as db:
        db.execute("BEGIN IMMEDIATE")
        ident = _relire(db, data)["id"]
        db.execute("DELETE FROM tarifs_pieces WHERE id=?", (ident,))
    return dict(ok=True, id=ident)


_POST = {
    "/api/reparations/fournisseurs/enregistrer": enregistrer,
    "/api/reparations/fournisseurs/supprimer": supprimer,
}


def route_get(chemin, root):
    """Payload du carnet, None si la route n'existe pas."""
    return payload_fournisseurs(root) if chemin == "/api/reparations/fournisseurs" else None


def route_post(chemin, data, root):
    """Payload d'un POST du carnet, None si la route n'existe pas."""
    action = _POST.get(chemin)
    if action and not isinstance(data, dict):
        raise ValueError("Corps JSON attendu")
    return action(root, data) if action else None
