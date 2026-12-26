"""Atelier de réparation : étapes, carnet de pièces, coût réel et annonce de revente.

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

MONTANT_MAX_CTS = 1_000_000  # 10 000 € : au-delà, c'est une erreur de saisie
BLOCAGE_S = 7 * 86400
VENDUS_AFFICHES = 10
ARGUS_MIN = 5
TITRE_MAX = 80

_TITRE_PIECE = {"ecran": "écran neuf", "batterie": "batterie neuve"}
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


def empreinte(item, pieces):
    """SHA-256 du deal et de son carnet : change à la moindre modification."""
    contenu = json.dumps([dict(item), [dict(p) for p in pieces]], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(contenu.encode("utf-8")).hexdigest()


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


def fiche(item, pieces, taux, maintenant):
    """Vue d'un téléphone : étape, carnet, coûts réel et estimé, marge nette, blocage."""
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
        empreinte=empreinte(item, pieces),
    )


def _carnet(db, ident):
    return db.execute("SELECT * FROM pieces_posees WHERE deal_id=? ORDER BY id", (ident,)).fetchall()


def payload_atelier(root, cfg=None, maintenant=None):
    """GET /api/reparations/atelier : téléphones achetés, les bloqués d'abord."""
    maintenant = time.time() if maintenant is None else float(maintenant)
    taux = resoudre_taux_urssaf(root=root, cfg=cfg)
    with crm.database(root) as db:
        # Une seule lecture cohérente : l'empreinte couvre le deal et ses pièces.
        db.execute("BEGIN")
        deals = db.execute("SELECT * FROM inventaire WHERE statut<>'annule' ORDER BY id DESC").fetchall()
        carnets = {}
        for piece in db.execute("SELECT * FROM pieces_posees ORDER BY id"):
            carnets.setdefault(piece["deal_id"], []).append(piece)
    fiches = [
        fiche(d, carnets.get(d["id"], ()), taux, maintenant)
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
    if version != int(item["version"] or 0) or attendue != empreinte(item, pieces):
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
        vue = fiche(item, _carnet(db, item["id"]), taux, maintenant)
    return dict(ok=True, telephone=vue)


def changer_etape(root, data, cfg=None, maintenant=None):
    """POST …/atelier/etape. « Vendu » exige le prix réel, strictement positif."""

    def action(db, item, pieces, maintenant):
        etape = _choix(data.get("etape"), LIBELLES_ETAPES, "Étape")
        prix = montant_cts(data.get("prix_vente_cts"), "Prix de vente", 1) if etape == "vendu" else None
        # Un deal passé à « Vendu » depuis le kanban peut encore attendre son prix.
        sans_prix = etape == "vendu" and not item["prix_revente_reel_cts"]
        if etape == etape_de(item) and not sans_prix:
            raise ValueError("Le téléphone est déjà à cette étape")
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

    N'y entrent que le modèle, le carnet et le dernier contrôle. Ni les notes, ni le titre
    saisi, ni un prix d'achat n'y sont recopiés ; ce qui manque va dans ``a_confirmer``.
    """
    texte_ident = str(ident or "")
    if not (texte_ident.isascii() and texte_ident.isdigit()):
        raise ValueError("Identifiant invalide")
    ident = _ident(int(texte_ident[:20]))
    with crm.database(root) as db:
        db.execute("BEGIN")
        item = db.execute("SELECT * FROM inventaire WHERE id=?", (ident,)).fetchone()
        pieces = [dict(p) for p in _carnet(db, ident)]
    if item is None:
        raise _erreur("Téléphone introuvable", 404)
    item = dict(item)
    if not reparation_crm.est_telephone(item):
        raise ValueError("Ce deal n'est pas un téléphone")
    if etape_de(item) not in ("teste", "en_vente"):
        raise ValueError("Annonce disponible à partir de l'étape « Testé »")

    taux = resoudre_taux_urssaf(root=root, cfg=cfg)
    vue = fiche(item, pieces, taux, time.time())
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
        a_confirmer.append("contrôle à refaire (le dernier date d'avant la réparation)")
    controle_ok = controle is None or controle["statut"] == "pret_revente"
    if not controle_ok:
        a_confirmer.append("dernier contrôle « à reprendre » : refais-le avant de publier")
    batterie_posee = max((p["created_at"] for p in pieces if p["type"] == "batterie"), default=0)
    if diag and diag.get("batterie_pct") and _horodatage(diag["controle_at"]) >= batterie_posee:
        details.append(f"Santé de la batterie : {int(diag['batterie_pct'])} %")
    elif diag and batterie_posee:
        a_confirmer.append("santé de la batterie (changée depuis le dernier contrôle)")
    else:
        a_confirmer.append("santé de la batterie (aucun contrôle enregistré)")
    if controle:
        details.append(f"État extérieur : {_COSMETIQUE.get(controle['etat_cosmetique'], 'à préciser')}")
        if controle["points"].get("icloud_off"):
            details.append("iCloud et Localiser désactivés")
    else:
        a_confirmer += ["état extérieur", "iCloud désactivé"]

    # Joints et visserie comptent dans le coût, pas dans l'argumentaire.
    posees = list(dict.fromkeys((p["type"], p["etat"]) for p in pieces if p["type"] != "autre"))
    if posees:
        details.append("Pièces remplacées :")
        details += [f"- {TYPES_PIECES[t]} : pièce {ETATS_PIECES[e]}" for t, e in posees]
    else:
        a_confirmer.append("pièces remplacées (carnet vide)")
    if controle:
        from diagnostic_iphone import DEFAUTS_ANNONCE, LIBELLES_POINTS, POINTS_BLOQUANTS

        rates = [
            DEFAUTS_ANNONCE.get(cle) or f"{LIBELLES_POINTS[cle]} : non conforme"
            for cle, bon in controle["points"].items()
            if not bon and (cle in DEFAUTS_ANNONCE or cle in POINTS_BLOQUANTS)
        ]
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
    alerte = ""
    if marge is not None and marge < 0:
        alerte = "À ce prix, tu vends à perte : le coût de revient et les cotisations ne sont pas couverts."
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
        alerte=alerte,
        a_confirmer=a_confirmer,
        publication_auto=False,
    )


# ------------------------------------------------------------------ Routes

_POST = {
    "/api/reparations/atelier/etape": changer_etape,
    "/api/reparations/atelier/piece": ajouter_piece,
    "/api/reparations/atelier/piece/supprimer": retirer_piece,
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
