"""Atelier de réparation : étapes, pièces, contrôle qualité, coût réel et annonce de revente.

Les statuts de ``crm.STATUTS`` ne changent pas : les étapes « Pièce commandée » et
« Testé » sont notées à part (``inventaire.etape``) et le statut l'emporte toujours.
Montants en centimes entiers. Aucun appel réseau, aucun achat, aucune publication.
"""
from __future__ import annotations

import hashlib
import json
import time
from datetime import date, datetime
from pathlib import Path

import argus_vinted
import couts_reparation
import crm
import filtre_iphone
import reparation_crm
from fiscalite_resell import resoudre_taux_urssaf

ETAPES = (
    ("achete", "Acheté"),
    ("piece_commandee", "Pièce commandée"),
    ("en_reparation", "En réparation"),
    ("teste", "Testé"),
    ("en_vente", "En vente"),
    ("vendu", "Vendu"),
)
LIBELLES_ETAPES = dict(ETAPES)
ETAPES_ATELIER = ("achete", "piece_commandee", "en_reparation", "teste")
_AVANT_REPARATION = ("achete", "en_transit", "recu")

TYPES_PIECES = {
    "ecran": "Écran",
    "batterie": "Batterie",
    "vitre_arriere": "Vitre arrière",
    "chassis": "Châssis",
    "connecteur_charge": "Connecteur de charge",
    "camera": "Caméra",
    "autre": "Autre (joints, adhésif, visserie)",
}
ETATS_PIECES = {
    "neuve_compatible": "neuve compatible",
    "neuve_origine": "neuve d'origine",
    "occasion": "d'occasion",
}

# Contrôle qualité avant vente, dans l'ordre d'affichage et de l'annonce.
POINTS_QC = {
    "true_tone": "True Tone",
    "biometrie": "Face ID / Touch ID",
    "tactile": "Tactile et affichage",
    "batterie": "Batterie et santé",
    "cameras": "Caméras avant et arrière",
    "audio": "Micros et haut-parleurs",
    "reseau": "Wi-Fi, 4G et Bluetooth",
    "charge": "Charge et connecteur",
    "boutons": "Boutons physiques",
    "icloud": "Réinitialisé, iCloud désactivé",
}
# Sans eux, « En vente » demande une confirmation explicite ; iCloud en demande une de plus.
POINTS_CRITIQUES = ("icloud", "tactile", "charge")
# Poser une pièce oblige à revérifier ce qu'elle touche. Jamais iCloud : aucune pièce n'y change rien.
POINTS_A_REVOIR = {
    "ecran": ("true_tone", "biometrie", "tactile", "cameras", "audio"),
    "batterie": ("batterie",),
    "vitre_arriere": ("cameras", "charge"),
    "chassis": tuple(p for p in POINTS_QC if p != "icloud"),
    "connecteur_charge": ("audio", "charge"),
    "camera": ("cameras",),
    "autre": (),
}

MONTANT_MAX_CTS = 1_000_000  # 10 000 € : au-delà, c'est une erreur de saisie
BLOCAGE_S = 7 * 86400
VENDUS_AFFICHES = 10
ARGUS_MIN = 5
TITRE_MAX = 80

_TITRE_PIECE = {"ecran": "écran neuf", "batterie": "batterie neuve"}
# Seuls textes que le contrôle qualité peut ajouter à l'annonce : des constantes.
_QC_BON = {
    "true_tone": "True Tone OK",
    "biometrie": "Face ID / Touch ID OK",
    "tactile": "écran et tactile OK",
    "batterie": "batterie OK",
    "cameras": "caméras avant et arrière OK",
    "audio": "micros et haut-parleurs OK",
    "reseau": "Wi-Fi, réseau mobile et Bluetooth OK",
    "charge": "charge OK",
    "boutons": "boutons OK",
    "icloud": "réinitialisé et iCloud désactivé",
}
_QC_DEFAUT = {
    "true_tone": "True Tone absent",
    "biometrie": "Face ID / Touch ID hors service",
    "tactile": "défaut d'écran ou de tactile",
    "batterie": "batterie à remplacer",
    "cameras": "défaut sur une caméra",
    "audio": "défaut de micro ou de haut-parleur",
    "reseau": "défaut Wi-Fi, réseau mobile ou Bluetooth",
    "charge": "défaut de charge ou de connecteur",
    "boutons": "un bouton répond mal",
    "icloud": "iCloud encore actif",
}
_QC_A_CONFIRMER = {"icloud": "iCloud désactivé", "tactile": "écran et tactile", "charge": "charge et connecteur"}
# Points équivalents du contrôle 14 points (diagnostic_iphone).
_QC_DIAGNOSTIC = {
    "true_tone": ("true_tone",),
    "biometrie": ("face_id",),
    "tactile": ("ecran_tactile",),
    "batterie": ("batterie_ok",),
    "cameras": ("cameras",),
    "audio": ("micros_hp",),
    "reseau": ("reseau_sim", "wifi_bt"),
    "charge": ("charge_port",),
    "boutons": ("boutons",),
    "icloud": ("icloud_off",),
}
_COSMETIQUE = {
    "excellent": "comme neuf, sans marque visible",
    "tres_bon": "très bon, micro-traces d'usage",
    "bon": "bon, traces légères possibles",
    "correct": "correct, traces d'usage visibles",
    "use": "usé, traces d'usage marquées",
}


def _erreur(message, code):
    """ValueError que ``serveur_crm`` répond avec ce code HTTP (400 par défaut)."""
    exc = ValueError(message)
    exc.code_http = code
    return exc


# ------------------------------------------------------------------ Saisies


def _entier(valeur, nom, mini, maxi):
    # type() et non isinstance() : True est un int en Python.
    if type(valeur) is not int or not mini <= valeur <= maxi:
        raise ValueError(f"{nom} invalide")
    return valeur


def montant_cts(valeur, nom, mini=0):
    """Centimes entiers stricts : ni booléen, ni décimal, ni texte."""
    return _entier(valeur, f"{nom} (centimes entiers, 10 000 € au plus)", mini, MONTANT_MAX_CTS)


def _ident(valeur, nom="Identifiant"):
    return _entier(valeur, nom, 1, 2**63 - 1)


def _choix(valeur, choix, nom):
    if not isinstance(valeur, str) or valeur not in choix:
        raise ValueError(f"{nom} inconnu")
    return valeur


def _texte(valeur, nom, maxi):
    if valeur is None:
        return ""
    if not isinstance(valeur, str):
        raise ValueError(f"{nom} invalide")
    propre = " ".join(valeur.split())
    if len(propre) > maxi:
        raise ValueError(f"{nom} : {maxi} caractères au plus")
    return propre


def _jour(valeur, maintenant):
    if valeur in (None, ""):
        return date.fromtimestamp(maintenant).isoformat()
    try:
        jour = datetime.strptime(valeur, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        raise ValueError("Date invalide (AAAA-MM-JJ)") from None
    return jour.isoformat()


# ------------------------------------------------------------------ Étapes et calculs


def etape_de(item):
    """Étape d'atelier d'un deal, '' s'il est annulé. Le statut l'emporte toujours."""
    statut, etape = item["statut"], item["etape"]
    if statut in _AVANT_REPARATION:
        return "piece_commandee" if etape == "piece_commandee" else "achete"
    if statut == "en_reparation":
        return "teste" if etape == "teste" else "en_reparation"
    return statut if statut in ("en_vente", "vendu") else ""


def empreinte(item, pieces, qc=()):
    """SHA-256 du deal, de son carnet et de son contrôle : change à la moindre modification."""
    blocs = [dict(item), [dict(p) for p in pieces]]
    if qc:
        blocs.append([dict(ligne) for ligne in qc])
    contenu = json.dumps(blocs, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(contenu.encode("utf-8")).hexdigest()


def vue_qc(lignes, pieces):
    """Contrôle qualité d'un téléphone : état de chaque point, score et critiques manquants.

    Un point contrôlé avant l'ajout au carnet d'une pièce qui le touche est « a_revoir ».
    Rien n'est réécrit : retirer la pièce rend au point son état.
    """
    lignes = {ligne["point"]: ligne for ligne in lignes}
    points = {}
    for cle in POINTS_QC:
        ligne = lignes.get(cle)
        if ligne is None:
            points[cle] = dict(etat="", valeur=None, controle_at=None)
            continue
        depasse = any(
            cle in POINTS_A_REVOIR.get(p["type"], ()) and p["created_at"] > ligne["controle_at"] for p in pieces
        )
        points[cle] = dict(
            etat="a_revoir" if depasse else "valide" if ligne["ok"] else "defaut",
            valeur=ligne["valeur"],
            controle_at=ligne["controle_at"],
        )
    return dict(
        points=points,
        score=sum(p["etat"] == "valide" for p in points.values()),
        critiques_manquants=[c for c in POINTS_CRITIQUES if points[c]["etat"] != "valide"],
    )


def cotisations_cts(vente, taux):
    """Même arrondi que ``fiscalite_resell``."""
    return int(round(vente * float(taux)))


def seuil_cts(cout, taux):
    """Prix de vente le plus bas qui paie ce coût et ses cotisations ; None si impossible."""
    if float(taux) >= 1:
        return None
    prix = int(cout / (1 - float(taux)))
    while prix - cotisations_cts(prix, taux) < cout:
        prix += 1
    return prix


def _modele(item):
    return reparation_crm.detecter_modele_item(item) or ""


def _pieces_estimees(item, pieces, modele):
    """(centimes, source) des pièces prévues : saisie du deal, sinon grille, sinon inconnue."""
    saisie = item["cout_estime_cts"] if pieces else item["cout_reparation_cts"]
    if saisie:
        return int(saisie), "saisie"
    texte = f"{item['titre'] or ''} {item['notes'] or ''}"
    pannes = filtre_iphone.defauts_reparables(texte, filtre_iphone.detecter_batterie(texte))
    if modele and pannes:
        return int(round(couts_reparation.cout_pieces(modele, pannes) * 100)), "grille"
    return None, ""


def _vente(item, etape, modele):
    """(centimes, source) du prix de vente : réel si vendu, sinon estimé puis cote prudente."""
    if etape == "vendu":
        reel = item["prix_revente_reel_cts"]
        return (int(reel), "reelle") if reel else (None, "manquante")
    if item["prix_revente_estime_cts"]:
        return int(item["prix_revente_estime_cts"]), "estimee"
    if modele:
        cote = filtre_iphone.prix_revente(modele, filtre_iphone.detecter_stockage(item["titre"] or ""))
        if cote:
            return int(round(cote * 100)), "cote"
    return None, ""


def fiche(item, pieces, taux, maintenant, qc=()):
    """Vue d'un téléphone : étape, carnet, contrôle, coûts réel et estimé, marge nette, blocage."""
    item, pieces = dict(item), [dict(p) for p in pieces]
    etape, modele = etape_de(item), _modele(item)
    base = int(item["prix_achat_cts"] or 0) + int(item["frais_vinted_cts"] or 0)
    prevues, source = _pieces_estimees(item, pieces, modele)
    estime = None if prevues is None else base + prevues
    # Sans carnet, une vente terminée garde le coût de la compta ; avant la vente,
    # l'estimation évite d'afficher une marge qui oublie la réparation.
    if pieces or etape == "vendu" or estime is None:
        revient = crm.cout_total_cts(item)
    else:
        revient = estime
    vente, source_vente = _vente(item, etape, modele)
    cotisations = None if vente is None else cotisations_cts(vente, taux)
    depuis = item["etape_at"] or item["created_at"] or maintenant
    ecoule = max(0.0, maintenant - float(depuis))
    return dict(
        id=item["id"],
        titre=item["titre"] or modele or "iPhone",
        modele=modele,
        statut=item["statut"],
        etape=etape,
        depuis=depuis,
        jours=int(ecoule // 86400),
        bloque=etape in ETAPES_ATELIER and ecoule > BLOCAGE_S,
        pieces=pieces,
        qc=vue_qc(qc, pieces),
        achat_frais_cts=base,
        pieces_cts=sum(p["cout_cts"] for p in pieces),
        revient_cts=revient,
        revient_reel=bool(pieces) or etape == "vendu",
        revient_estime_cts=estime,
        source_estimation=source,
        ecart_cts=revient - estime if pieces and estime is not None else None,
        vente_cts=vente,
        source_vente=source_vente,
        cotisations_cts=cotisations,
        marge_nette_cts=None if vente is None else vente - revient - cotisations,
        seuil_cts=seuil_cts(revient, taux),
        version=int(item["version"] or 0),
        empreinte=empreinte(item, pieces, qc),
    )


def _carnet(db, ident):
    return db.execute("SELECT * FROM pieces_posees WHERE deal_id=? ORDER BY id", (ident,)).fetchall()


def _controle(db, ident):
    return db.execute("SELECT * FROM qc_points WHERE deal_id=? ORDER BY point", (ident,)).fetchall()


def payload_atelier(root, cfg=None, maintenant=None):
    """GET /api/reparations/atelier : téléphones achetés, les bloqués d'abord."""
    maintenant = time.time() if maintenant is None else float(maintenant)
    taux = resoudre_taux_urssaf(root=root, cfg=cfg)
    with crm.database(root) as db:
        # Une seule lecture cohérente : l'empreinte couvre le deal, ses pièces et son contrôle.
        db.execute("BEGIN")
        deals = db.execute("SELECT * FROM inventaire WHERE statut<>'annule' ORDER BY id DESC").fetchall()
        carnets = {}
        for piece in db.execute("SELECT * FROM pieces_posees ORDER BY id"):
            carnets.setdefault(piece["deal_id"], []).append(piece)
        controles = {}
        for point in db.execute("SELECT * FROM qc_points ORDER BY deal_id,point"):
            controles.setdefault(point["deal_id"], []).append(point)
    fiches = [
        fiche(d, carnets.get(d["id"], ()), taux, maintenant, controles.get(d["id"], ()))
        for d in deals
        if etape_de(d) and reparation_crm.est_telephone(dict(d))
    ]
    ordre = {cle: i for i, (cle, _) in enumerate(ETAPES)}
    encours = sorted(
        (f for f in fiches if f["etape"] != "vendu"),
        key=lambda f: (not f["bloque"], ordre[f["etape"]], f["depuis"]),
    )
    vendus = sorted((f for f in fiches if f["etape"] == "vendu"), key=lambda f: -f["depuis"])
    return dict(
        ok=True,
        etapes=[dict(cle=c, libelle=l) for c, l in ETAPES],
        types=[dict(cle=c, libelle=l) for c, l in TYPES_PIECES.items()],
        etats=[dict(cle=c, libelle=l) for c, l in ETATS_PIECES.items()],
        points_qc=[dict(cle=c, libelle=l, critique=c in POINTS_CRITIQUES) for c, l in POINTS_QC.items()],
        taux_urssaf=float(taux),
        nb_atelier=sum(f["etape"] in ETAPES_ATELIER for f in fiches),
        nb_bloques=sum(f["bloque"] for f in fiches),
        # Argent vraiment sorti : achats, frais et pièces du carnet, sans les estimations.
        immobilise_cts=sum(f["achat_frais_cts"] + f["pieces_cts"] for f in encours),
        telephones=encours + vendus[:VENDUS_AFFICHES],
    )


# ------------------------------------------------------------------ Écritures


def _relire(db, data):
    """Deal et carnet relus sous verrou ; 404 s'il manque, 409 s'il a changé."""
    ident = _ident(data.get("id"))
    version, attendue = data.get("version"), data.get("empreinte")
    if type(version) is not int or not isinstance(attendue, str):
        raise ValueError("Version et empreinte requises")
    item = db.execute("SELECT * FROM inventaire WHERE id=?", (ident,)).fetchone()
    if item is None:
        raise _erreur("Téléphone introuvable", 404)
    pieces = _carnet(db, ident)
    if version != int(item["version"] or 0) or attendue != empreinte(item, pieces, _controle(db, ident)):
        raise _erreur("Fiche modifiée entre-temps : elle vient d'être rechargée, recommence", 409)
    if not etape_de(item):
        raise ValueError("Deal annulé")
    if not reparation_crm.est_telephone(dict(item)):
        raise ValueError("Ce deal n'est pas un téléphone")
    return item, pieces


def _ecrire(root, cfg, data, action, maintenant):
    if not isinstance(data, dict):
        raise ValueError("Corps JSON attendu")
    maintenant = time.time() if maintenant is None else float(maintenant)
    taux = resoudre_taux_urssaf(root=root, cfg=cfg)
    with crm.database(root) as db:
        db.execute("BEGIN IMMEDIATE")
        item, pieces = _relire(db, data)
        propre = action(db, item, pieces, maintenant)
        item = crm.ecrire_deal(db, item, propre, maintenant)
        vue = fiche(item, _carnet(db, item["id"]), taux, maintenant, _controle(db, item["id"]))
    return dict(ok=True, telephone=vue)


def _exiger_controle(data, manquants):
    """« En vente » avec un point critique manquant : jamais sans l'avoir dit exactement.

    ``confirmation_qc`` liste les points critiques acceptés tels quels : partielle ou
    périmée, elle est refusée. Sans iCloud, ``confirmation_icloud`` doit aussi être vrai.
    """
    confirmes, icloud = data.get("confirmation_qc"), data.get("confirmation_icloud")
    if confirmes is not None and not (
        isinstance(confirmes, list) and all(isinstance(c, str) and c in POINTS_CRITIQUES for c in confirmes)
    ):
        raise ValueError("Confirmation du contrôle qualité invalide")
    if icloud is not None and type(icloud) is not bool:
        raise ValueError("Confirmation iCloud invalide")
    if not manquants:
        return
    if sorted(confirmes or ()) != sorted(manquants):
        noms = ", ".join(POINTS_QC[c] for c in manquants)
        raise _erreur(f"Points critiques à valider ou à confirmer : {noms}", 409)
    if "icloud" in manquants and icloud is not True:
        raise _erreur("iCloud non vérifié : cette mise en vente demande sa propre confirmation", 409)


def changer_etape(root, data, cfg=None, maintenant=None):
    """POST …/atelier/etape. « Vendu » exige le prix réel, « En vente » le contrôle critique."""

    def action(db, item, pieces, maintenant):
        etape = _choix(data.get("etape"), LIBELLES_ETAPES, "Étape")
        prix = montant_cts(data.get("prix_vente_cts"), "Prix de vente", 1) if etape == "vendu" else None
        # Un deal passé à « Vendu » depuis le kanban peut encore attendre son prix.
        sans_prix = etape == "vendu" and not item["prix_revente_reel_cts"]
        if etape == etape_de(item) and not sans_prix:
            raise ValueError("Le téléphone est déjà à cette étape")
        if etape == "en_vente":
            _exiger_controle(data, vue_qc(_controle(db, item["id"]), pieces)["critiques_manquants"])
        statut = etape
        if etape in ("achete", "piece_commandee"):
            # « En transit » et « Reçu » restent tels quels : l'étape ne les efface pas.
            statut = item["statut"] if item["statut"] in _AVANT_REPARATION else "recu"
        elif etape == "teste":
            statut = "en_reparation"
        propre = dict(
            statut=statut,
            etape=etape if etape in ("piece_commandee", "teste") else None,
            etape_at=maintenant,
        )
        if prix is not None:
            propre["prix_revente_reel_cts"] = prix
        return propre

    return _ecrire(root, cfg, data, action, maintenant)


def ajouter_piece(root, data, cfg=None, maintenant=None):
    """POST …/atelier/piece. Le coût de réparation du deal devient la somme du carnet."""

    def action(db, item, pieces, maintenant):
        cout = montant_cts(data.get("cout_cts"), "Coût de la pièce")
        db.execute(
            """INSERT INTO pieces_posees(deal_id,type,etat,fournisseur,cout_cts,note,date,created_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            (
                item["id"],
                _choix(data.get("type"), TYPES_PIECES, "Type de pièce"),
                _choix(data.get("etat"), ETATS_PIECES, "État de la pièce"),
                _texte(data.get("fournisseur"), "Fournisseur", 80),
                cout,
                _texte(data.get("note"), "Note", 240),
                _jour(data.get("date"), maintenant),
                maintenant,
            ),
        )
        propre = dict(cout_reparation_cts=sum(p["cout_cts"] for p in pieces) + cout)
        if not pieces:
            propre["cout_estime_cts"] = int(item["cout_reparation_cts"] or 0)
        return propre

    return _ecrire(root, cfg, data, action, maintenant)


def retirer_piece(root, data, cfg=None, maintenant=None):
    """POST …/atelier/piece/supprimer.

    Carnet redevenu vide : le deal retrouve l'estimation qu'il avait avant la première pièce.
    """

    def action(db, item, pieces, maintenant):
        piece_id = _ident(data.get("piece_id"), "Pièce")
        restantes = [p for p in pieces if p["id"] != piece_id]
        if len(restantes) == len(pieces):
            raise _erreur("Pièce introuvable", 404)
        db.execute("DELETE FROM pieces_posees WHERE id=? AND deal_id=?", (piece_id, item["id"]))
        if restantes:
            return dict(cout_reparation_cts=sum(p["cout_cts"] for p in restantes))
        return dict(cout_reparation_cts=int(item["cout_estime_cts"] or 0), cout_estime_cts=None)

    return _ecrire(root, cfg, data, action, maintenant)


def recevoir_piece(root, data, cfg=None, maintenant=None):
    """POST …/atelier/piece/recue. Date de réception, ou son annulation (``recue`` faux)."""

    def action(db, item, pieces, maintenant):
        piece_id, recue = _ident(data.get("piece_id"), "Pièce"), data.get("recue")
        if type(recue) is not bool:
            raise ValueError("Réception invalide")
        piece = next((p for p in pieces if p["id"] == piece_id), None)
        if piece is None:
            raise _erreur("Pièce introuvable", 404)
        jour = None
        if recue:
            jour = _jour(data.get("date"), maintenant)
            if jour < (piece["date"] or ""):
                raise ValueError("Réception avant la commande : corrige la date")
            if jour > date.fromtimestamp(maintenant).isoformat():
                raise ValueError("Réception dans le futur : corrige la date")
        db.execute("UPDATE pieces_posees SET recue_le=? WHERE id=? AND deal_id=?", (jour, piece_id, item["id"]))
        return {}

    return _ecrire(root, cfg, data, action, maintenant)


def noter_qc(root, data, cfg=None, maintenant=None):
    """POST …/atelier/qc. ``points`` : vrai = validé, faux = défaut, null = non contrôlé.

    Plusieurs points par envoi : le tableau regroupe les clics rapides.
    """

    def action(db, item, pieces, maintenant):
        points, pct = data.get("points"), data.get("batterie_pct")
        if not isinstance(points, dict) or not points:
            raise ValueError("Points de contrôle requis")
        for cle, etat in points.items():
            _choix(cle, POINTS_QC, "Point de contrôle")
            if etat is not None and type(etat) is not bool:
                raise ValueError("État du point de contrôle invalide")
        if pct is not None:
            _entier(pct, "Santé de la batterie (0 à 100 %)", 0, 100)
            if points.get("batterie") is None:
                raise ValueError("La santé de la batterie va avec le point Batterie")
        for cle, etat in points.items():
            if etat is None:
                db.execute("DELETE FROM qc_points WHERE deal_id=? AND point=?", (item["id"], cle))
                continue
            db.execute(
                "INSERT OR REPLACE INTO qc_points(deal_id,point,ok,valeur,controle_at) VALUES(?,?,?,?,?)",
                (item["id"], cle, int(etat), pct if cle == "batterie" else None, maintenant),
            )
        return {}

    return _ecrire(root, cfg, data, action, maintenant)


def pieces_deja_prevues(root):
    """{id du deal: types au carnet}, ou None à la place des types si le téléphone est testé."""
    if root is None or not (Path(root) / "crm.sqlite").is_file():
        return {}
    prevues = {}
    with crm.database(root) as db:
        for ligne in db.execute("SELECT deal_id,type FROM pieces_posees"):
            prevues.setdefault(ligne["deal_id"], set()).add(ligne["type"])
        for item in db.execute("SELECT id,statut,etape FROM inventaire WHERE etape='teste'"):
            if etape_de(item) == "teste":
                prevues[item["id"]] = None
    return prevues


# ------------------------------------------------------------------ Annonce


def _horodatage(valeur):
    try:
        return datetime.fromisoformat(str(valeur)).timestamp()
    except (ValueError, OverflowError, OSError):
        return 0.0


def _diagnostic(root, item, modele):
    """Dernier contrôle de CE téléphone, jamais celui d'un ancien deal au même numéro."""
    from diagnostic_iphone import lister_diagnostics

    siens = reparation_crm._diagnostics_pour_item(item, lister_diagnostics(root)["diagnostics"], modele)
    for diag in siens:
        if _horodatage(diag.get("controle_at")) >= float(item["created_at"] or 0):
            return diag
    return None


def prix_conseille(root, modele, stockage):
    """(centimes, source) : médiane locale bornée par les deux cotes, sinon cote prudente.

    Le chercheur ne voit que les annonces sous son plafond : la médiane seule serait
    trop basse sur les modèles chers, d'où la cote prudente en plancher.
    """
    cotes = filtre_iphone.cotes_revente(modele, stockage)
    prudente, marche = cotes["cote_prudente_cts"], cotes["cote_marche_cts"]
    if not prudente:
        return None, "modèle non reconnu"
    for cote in argus_vinted.resume(root)["modeles"]:
        if (cote["modele"], cote["capacite_go"]) == (modele, stockage) and cote["echantillon"] >= ARGUS_MIN:
            prix = max(prudente, min(cote["mediane_cts"], marche or cote["mediane_cts"]))
            return prix, f"argus local, {cote['echantillon']} annonces vues"
    return prudente, "cote prudente, pas assez d'annonces vues"


def annonce(root, ident, cfg=None):
    """GET …/atelier/annonce : textes Vinted et Leboncoin, sans IA.

    N'y entrent que le modèle, le carnet et les derniers contrôles. Ni les notes, ni le titre
    saisi, ni un fournisseur, ni un prix d'achat n'y sont recopiés ; ce qui manque va dans
    ``a_confirmer``. Contrôle qualité et diagnostic 14 points : le plus récent l'emporte,
    point par point.
    """
    from diagnostic_iphone import DEFAUTS_ANNONCE, LIBELLES_POINTS, POINTS_BLOQUANTS

    texte_ident = str(ident or "")
    if not (texte_ident.isascii() and texte_ident.isdigit()):
        raise ValueError("Identifiant invalide")
    ident = _ident(int(texte_ident[:20]))
    with crm.database(root) as db:
        db.execute("BEGIN")
        item = db.execute("SELECT * FROM inventaire WHERE id=?", (ident,)).fetchone()
        pieces = [dict(p) for p in _carnet(db, ident)]
        qc = _controle(db, ident)
    if item is None:
        raise _erreur("Téléphone introuvable", 404)
    item = dict(item)
    if not reparation_crm.est_telephone(item):
        raise ValueError("Ce deal n'est pas un téléphone")
    if etape_de(item) not in ("teste", "en_vente"):
        raise ValueError("Annonce disponible à partir de l'étape « Testé »")

    taux = resoudre_taux_urssaf(root=root, cfg=cfg)
    vue = fiche(item, pieces, taux, time.time(), qc)
    modele = vue["modele"]
    stockage = filtre_iphone.detecter_stockage(item["titre"] or "")
    diag = _diagnostic(root, item, modele)
    a_confirmer, details = [], []
    if not modele:
        a_confirmer.append("modèle exact")
    if not stockage:
        a_confirmer.append("capacité")
    nom = (modele or "iPhone") + (f" {stockage} Go" if stockage else "")

    # Un contrôle fait à la réception ne dit rien du téléphone réparé : seule la batterie
    # d'origine garde sa mesure.
    controle = diag
    if diag and pieces and _horodatage(diag["controle_at"]) < max(p["created_at"] for p in pieces):
        controle = None
        if vue["qc"]["critiques_manquants"]:
            a_confirmer.append("contrôle à refaire (le dernier date d'avant la réparation)")
    diag_at = _horodatage(controle["controle_at"]) if controle else 0.0
    # Points du contrôle qualité qui font foi : à jour, et pas plus vieux que le diagnostic.
    points = {
        cle: p
        for cle, p in vue["qc"]["points"].items()
        if p["etat"] in ("valide", "defaut") and p["controle_at"] >= diag_at
    }
    couverts = {d for cle in points for d in _QC_DIAGNOSTIC[cle]}
    # Le reste du diagnostic, sans ce que le contrôle qualité a revu depuis.
    reste = {cle: bon for cle, bon in (controle["points"] if controle else {}).items() if cle not in couverts}

    def verifie(cle):
        if cle in points:
            return points[cle]["etat"] == "valide"
        return bool(controle) and all(reste.get(d) for d in _QC_DIAGNOSTIC[cle])

    bloquants = [d for d in POINTS_BLOQUANTS if reste.get(d) is False]
    bloquants += [c for c, p in points.items() if p["etat"] == "defaut" and POINTS_BLOQUANTS & set(_QC_DIAGNOSTIC[c])]
    controle_ok = not bloquants
    if not controle_ok:
        a_confirmer.append("dernier contrôle « à reprendre » : refais-le avant de publier")
    batterie_posee = max((p["created_at"] for p in pieces if p["type"] == "batterie"), default=0)
    diag_batterie_at = _horodatage(diag["controle_at"]) if diag else 0.0
    mesure = vue["qc"]["points"]["batterie"]
    sante = None
    if (
        mesure["valeur"] is not None
        and mesure["etat"] != "a_revoir"
        and (mesure["controle_at"] >= diag_batterie_at or diag_batterie_at < batterie_posee)
    ):
        sante = int(mesure["valeur"])
    elif diag and diag.get("batterie_pct") and diag_batterie_at >= batterie_posee:
        sante = int(diag["batterie_pct"])
    elif diag and batterie_posee:
        a_confirmer.append("santé de la batterie (changée depuis le dernier contrôle)")
    else:
        a_confirmer.append("santé de la batterie (aucun contrôle enregistré)")
    batterie_ko = points["batterie"]["etat"] == "defaut" if "batterie" in points else reste.get("batterie_ok") is False
    if sante is not None:
        # Le défaut se lit avec le pourcentage, pas plusieurs lignes plus bas.
        details.append(f"Santé de la batterie : {sante} %" + (", " + _QC_DEFAUT["batterie"] if batterie_ko else ""))
    if controle:
        details.append(f"État extérieur : {_COSMETIQUE.get(controle['etat_cosmetique'], 'à préciser')}")
        if reste.get("icloud_off"):
            details.append("iCloud et Localiser désactivés")
    else:
        a_confirmer.append("état extérieur")
    bons = [
        _QC_BON[cle]
        for cle, p in points.items()
        # La santé en % est déjà écrite plus haut.
        if p["etat"] == "valide" and not (cle == "batterie" and p["valeur"] is not None)
    ]
    if bons:
        details.append("Contrôlé avant vente : " + ", ".join(bons) + ".")
    a_confirmer += [_QC_A_CONFIRMER[cle] for cle in POINTS_CRITIQUES if not verifie(cle)]

    # Joints et visserie comptent dans le coût, pas dans l'argumentaire.
    posees = list(dict.fromkeys((p["type"], p["etat"]) for p in pieces if p["type"] != "autre"))
    if posees:
        details.append("Pièces remplacées :")
        details += [f"- {TYPES_PIECES[t]} : pièce {ETATS_PIECES[e]}" for t, e in posees]
    else:
        a_confirmer.append("pièces remplacées (carnet vide)")
    rates = [_QC_DEFAUT[cle] for cle, p in points.items() if p["etat"] == "defaut"]
    rates += [
        DEFAUTS_ANNONCE.get(cle) or f"{LIBELLES_POINTS[cle]} : non conforme"
        for cle, bon in reste.items()
        if not bon and (cle in DEFAUTS_ANNONCE or cle in POINTS_BLOQUANTS)
    ]
    if sante is not None:
        rates = [r for r in rates if r != _QC_DEFAUT["batterie"]]
    if rates:
        details.append("À savoir : " + ", ".join(rates))

    titre = nom
    neuves = [_TITRE_PIECE[t] for t, e in posees if t in _TITRE_PIECE and e != "occasion"]
    for morceau in [*dict.fromkeys(neuves), "testé" if controle_ok else ""]:
        if morceau and len(titre) + 3 + len(morceau) <= TITRE_MAX:
            titre += " · " + morceau
    faits = " et ".join(m for m in ("réparé" if posees else "", "testé" if controle_ok else "") if m)
    corps = "\n".join([f"{nom} {faits}".strip() + ".", "", *details]).rstrip()

    prix, source = prix_conseille(root, modele, stockage)
    if prix is None:
        prix, source = vue["vente_cts"], "estimation du deal" if vue["vente_cts"] else source
    marge = None if prix is None else prix - vue["revient_cts"] - cotisations_cts(prix, taux)
    alertes = []
    if reste.get("icloud_off") is False or points.get("icloud", {}).get("etat") == "defaut":
        alertes.append("iCloud encore actif : ne publie pas, l'acheteur ne pourrait pas utiliser le téléphone.")
    if marge is not None and marge < 0:
        alertes.append("À ce prix, tu vends à perte : le coût de revient et les cotisations ne sont pas couverts.")
    return dict(
        ok=True,
        id=ident,
        vinted=dict(
            titre=titre,
            description=corps + "\n\nEnvoi soigné. Écrivez-moi sur Vinted pour toute question.",
        ),
        leboncoin=dict(
            titre=titre,
            description=corps + "\n\nRemise en main propre ou envoi à convenir. "
            "Contact par la messagerie Leboncoin.",
        ),
        prix_conseille_cts=prix,
        source_prix=source,
        marge_nette_cts=marge,
        seuil_cts=vue["seuil_cts"],
        alerte=" ".join(alertes),
        a_confirmer=a_confirmer,
        publication_auto=False,
    )


# ------------------------------------------------------------------ Routes

_POST = {
    "/api/reparations/atelier/etape": changer_etape,
    "/api/reparations/atelier/piece": ajouter_piece,
    "/api/reparations/atelier/piece/supprimer": retirer_piece,
    "/api/reparations/atelier/piece/recue": recevoir_piece,
    "/api/reparations/atelier/qc": noter_qc,
}


def route_get(chemin, root, cfg=None, query=None):
    """Payload d'un GET de l'atelier, None si la route n'existe pas."""
    if chemin == "/api/reparations/atelier":
        return payload_atelier(root, cfg)
    if chemin == "/api/reparations/atelier/annonce":
        return annonce(root, (query or {}).get("id"), cfg)
    return None


def route_post(chemin, data, root, cfg=None):
    """Payload d'un POST de l'atelier, None si la route n'existe pas."""
    action = _POST.get(chemin)
    return action(root, data, cfg) if action else None
