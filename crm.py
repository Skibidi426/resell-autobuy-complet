"""CRM local Resell : inventaire, flux d'annonces, alertes et santé.

SQLite à côté de ram.sqlite. Aucun secret, aucun appel réseau.
"""
from __future__ import annotations

import csv
import io
import os
import json
import logging
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path

from fichiers import preparer_schema

STATUTS = (
    "achete",
    "en_transit",
    "recu",
    "en_reparation",
    "en_vente",
    "vendu",
    "annule",
)
NICHES_OK = {"ddr5", "iphone", "ddr4"}


def _maintenant():
    return time.time()


SCHEMA = {
    "inventaire": """CREATE TABLE IF NOT EXISTS inventaire(
        id INTEGER PRIMARY KEY,
        niche TEXT, titre TEXT, url TEXT, vendeur TEXT,
        prix_achat_cts INTEGER, frais_vinted_cts INTEGER,
        cout_reparation_cts INTEGER, prix_revente_estime_cts INTEGER,
        prix_revente_reel_cts INTEGER, statut TEXT, notes TEXT,
        created_at REAL, updated_at REAL, vendu_at REAL,
        etape TEXT, etape_at REAL, cout_estime_cts INTEGER, version INTEGER,
        imei TEXT DEFAULT '', plateforme_vente TEXT DEFAULT '',
        statut_expedition TEXT, expedie_le TEXT, livre_le TEXT, encaisse_le TEXT,
        numero_suivi TEXT)""",
    # Carnet de l'atelier : pièces réellement achetées, par téléphone (atelier_crm).
    "pieces_posees": """CREATE TABLE IF NOT EXISTS pieces_posees(
        id INTEGER PRIMARY KEY,
        deal_id INTEGER NOT NULL, type TEXT NOT NULL, etat TEXT NOT NULL,
        fournisseur TEXT, cout_cts INTEGER NOT NULL, note TEXT, date TEXT,
        created_at REAL, recue_le TEXT, garantie_jours INTEGER,
        etat_sav TEXT, panne_le TEXT, panne_motif TEXT, rembourse_cts INTEGER,
        port_cts INTEGER, commande TEXT, recue_at REAL)""",
    # Contrôle qualité avant vente : pas de ligne = point non contrôlé (atelier_crm).
    # Aucun texte libre ici : l'annonce lit cette table.
    "qc_points": """CREATE TABLE IF NOT EXISTS qc_points(
        deal_id INTEGER NOT NULL, point TEXT NOT NULL, ok INTEGER NOT NULL,
        valeur INTEGER, controle_at REAL NOT NULL,
        PRIMARY KEY(deal_id, point)) WITHOUT ROWID""",
    # Tarifs de pièces relevés chez les fournisseurs (fournisseurs_pieces).
    "tarifs_pieces": """CREATE TABLE IF NOT EXISTS tarifs_pieces(
        id INTEGER PRIMARY KEY,
        modele TEXT NOT NULL, type TEXT NOT NULL, qualite TEXT NOT NULL,
        fournisseur TEXT NOT NULL, prix_cts INTEGER NOT NULL,
        delai_jours INTEGER NOT NULL, created_at REAL, updated_at REAL,
        version INTEGER NOT NULL DEFAULT 0)""",
    # Port, franco et garantie par fournisseur. ``cle`` : nom sans casse, accents compris
    # (NOCASE de SQLite ne connaît que l'ASCII).
    "fournisseurs": """CREATE TABLE IF NOT EXISTS fournisseurs(
        id INTEGER PRIMARY KEY,
        cle TEXT NOT NULL UNIQUE, nom TEXT NOT NULL,
        frais_port_cts INTEGER NOT NULL, franco_cts INTEGER NOT NULL DEFAULT 0,
        garantie_jours INTEGER, created_at REAL, updated_at REAL,
        version INTEGER NOT NULL DEFAULT 0)""",
    # Réglages de trésorerie (tresorerie_resell) : une seule ligne, id = 1.
    "tresorerie_reglages": """CREATE TABLE IF NOT EXISTS tresorerie_reglages(
        id INTEGER PRIMARY KEY CHECK (id = 1),
        capital_initial_cts INTEGER NOT NULL,
        objectif_cts INTEGER NOT NULL,
        reserve_securite_cts INTEGER NOT NULL,
        version INTEGER NOT NULL,
        empreinte TEXT NOT NULL,
        updated_at REAL)""",
    "flux_annonces": """CREATE TABLE IF NOT EXISTS flux_annonces(
        id INTEGER PRIMARY KEY,
        niche TEXT, titre TEXT, prix_cts INTEGER, go INTEGER,
        euro_par_go REAL, score TEXT, vendeur TEXT, decision TEXT,
        raison TEXT, detection_ms REAL, checkout_ms REAL, total_ms REAL,
        url TEXT, ts REAL)""",
    "alertes_crm": """CREATE TABLE IF NOT EXISTS alertes_crm(
        id INTEGER PRIMARY KEY,
        type TEXT, texte TEXT, composant TEXT, ts REAL)""",
    "sante": """CREATE TABLE IF NOT EXISTS sante(
        composant TEXT PRIMARY KEY,
        statut TEXT, detail TEXT, heartbeat REAL,
        erreurs INTEGER, extra TEXT)""",
    "telemetrie": """CREATE TABLE IF NOT EXISTS telemetrie(
        id INTEGER PRIMARY KEY,
        url TEXT, detection_ms REAL, checkout_ms REAL, total_ms REAL,
        niche TEXT, statut TEXT, raison TEXT, ts REAL)""",
}
INDEX = {
    "idx_pieces_posees_deal_id": """CREATE INDEX IF NOT EXISTS idx_pieces_posees_deal_id
        ON pieces_posees(deal_id)""",
    "idx_tarifs_pieces_unique": """CREATE UNIQUE INDEX IF NOT EXISTS idx_tarifs_pieces_unique
        ON tarifs_pieces(modele, type, qualite, fournisseur COLLATE NOCASE)""",
    # SQLite réutilise les id : le contrôle part avec son deal, même effacé par une
    # ancienne version du CRM, sinon le suivant hériterait de son « iCloud désactivé ».
    "qc_points_suppression": """CREATE TRIGGER IF NOT EXISTS qc_points_suppression
        AFTER DELETE ON inventaire
        BEGIN DELETE FROM qc_points WHERE deal_id=OLD.id; END""",
}
# Colonnes ajoutées après coup : une base plus ancienne les reçoit vides, sans réécriture.
COLONNES = dict(
    inventaire=dict(
        vendu_at="REAL", etape="TEXT", etape_at="REAL",
        cout_estime_cts="INTEGER", version="INTEGER",
        # Suivi IMEI (15 chiffres, cle de Luhn) et plateforme ou l'appareil a ete vendu.
        imei="TEXT DEFAULT ''", plateforme_vente="TEXT DEFAULT ''",
        # Suivi d'expédition des ventes (suivi_ventes) : NULL = vente historique, comptée encaissée.
        statut_expedition="TEXT", expedie_le="TEXT", livre_le="TEXT", encaisse_le="TEXT",
        numero_suivi="TEXT",
    ),
    # etat_sav NULL = « ok ». Aucun texte libre dans ces colonnes : le motif vient d'une liste.
    pieces_posees=dict(
        recue_le="TEXT", garantie_jours="INTEGER", etat_sav="TEXT",
        panne_le="TEXT", panne_motif="TEXT", rembourse_cts="INTEGER",
        # Part de port déjà comprise dans cout_cts, NULL = inconnue. ``commande`` : empreinte
        # de la commande passée depuis le panier, NULL = pièce saisie à la main.
        port_cts="INTEGER", commande="TEXT",
        # Instant d'une réception notée le jour même, NULL sinon : ``recue_le`` n'a pas d'heure.
        recue_at="REAL",
    ),
)


@contextmanager
def database(root, timeout=5):
    root = Path(root)
    root.mkdir(exist_ok=True, parents=True)
    with closing(sqlite3.connect(root / "crm.sqlite", timeout=max(timeout, 15))) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=15000")
        preparer_schema(db, {**SCHEMA, **INDEX}, COLONNES)
        yield db


def _row(r):
    return dict(r) if r is not None else None


def cout_total_cts(item):
    return (
        int(item.get("prix_achat_cts") or 0)
        + int(item.get("frais_vinted_cts") or 0)
        + int(item.get("cout_reparation_cts") or 0)
    )


def cout_net_cts(piece):
    """Coût d'une pièce du carnet, remboursement du fournisseur déduit.

    ``get`` : une base pas encore migrée n'a pas la colonne ``rembourse_cts``.
    """
    piece = dict(piece)
    return int(piece["cout_cts"] or 0) - int(piece.get("rembourse_cts") or 0)


def cout_hors_port_cts(piece):
    """Prix de la pièce sans sa part de port : ce qu'un fournisseur rembourse d'habitude."""
    piece = dict(piece)
    return int(piece["cout_cts"] or 0) - int(piece.get("port_cts") or 0)


def marge_realisee_cts(item):
    if item.get("statut") != "vendu" or item.get("prix_revente_reel_cts") in (None, ""):
        return 0
    return int(item["prix_revente_reel_cts"]) - cout_total_cts(item)


def marge_latente_cts(item):
    if item.get("statut") in ("vendu", "annule"):
        return 0
    estime = item.get("prix_revente_estime_cts")
    if estime in (None, ""):
        return 0
    return int(estime) - cout_total_cts(item)


def _entier(valeur, defaut=0):
    """Centimes entiers (ou ``defaut`` si None/""). Refuse booléens, décimaux et non-nombres."""
    if valeur is None or valeur == "":
        return defaut
    if type(valeur) is int:
        n = valeur
    elif isinstance(valeur, float):
        if not valeur.is_integer():
            raise _erreur_deal("Montant invalide", 400)
        n = int(valeur)
    elif isinstance(valeur, str):
        texte = valeur.strip()
        if "_" in texte or len(texte) > 20 or not (texte.isascii() and texte.lstrip("+-").isdigit()):
            raise _erreur_deal("Montant invalide", 400)
        try:
            n = int(texte)
        except ValueError:
            raise _erreur_deal("Montant invalide", 400)
    else:
        raise _erreur_deal("Montant invalide", 400)
    if not -(2**63) <= n < 2**63:
        raise _erreur_deal("Montant invalide", 400)
    return n


def _ident_inventaire(ident):
    """Identifiant positif strict : True ne doit jamais viser le deal #1."""
    if type(ident) is int:
        n = ident
    elif (
        isinstance(ident, str)
        and len(ident.strip()) <= 19
        and ident.strip().isascii()
        and ident.strip().isdigit()
    ):
        n = int(ident.strip())
    else:
        raise _erreur_deal("Identifiant invalide", 400)
    if not 0 < n < 2**63:
        raise _erreur_deal("Identifiant invalide", 400)
    return n


def _texte(valeur, maxi=250):
    return str(valeur or "").strip()[:maxi]


def valider_deal(data, partiel=False):
    if not isinstance(data, dict):
        raise _erreur_deal("Deal invalide", 400)
    out = {}
    if not partiel or "niche" in data:
        # Défaut seulement si la clé est absente : "" ou None ne réinitialisent pas la niche.
        brut = data.get("niche", "ddr5")
        niche = brut.strip().lower() if isinstance(brut, str) else ""
        if niche not in NICHES_OK:
            raise _erreur_deal("Niche inconnue", 400)
        out["niche"] = niche
    if not partiel or "titre" in data:
        titre = _texte(data.get("titre"), 250)
        if not titre:
            raise _erreur_deal("Titre requis", 400)
        out["titre"] = titre
    if "url" in data or not partiel:
        out["url"] = _texte(data.get("url"), 200)
    if "vendeur" in data or not partiel:
        out["vendeur"] = _texte(data.get("vendeur"), 80)
    for cle in (
        "prix_achat_cts",
        "frais_vinted_cts",
        "cout_reparation_cts",
        "prix_revente_estime_cts",
        "prix_revente_reel_cts",
    ):
        if cle in data or not partiel:
            n = _entier(data.get(cle), 0 if cle != "prix_revente_reel_cts" else None)
            if n is not None and n < 0:
                raise _erreur_deal("Montant négatif", 400)
            out[cle] = n
    if not partiel or "statut" in data:
        # Défaut seulement si la clé est absente : "" ou None ne remet pas un vendu à « achete ».
        brut = data.get("statut", "achete")
        statut = brut.strip() if isinstance(brut, str) else ""
        if statut not in STATUTS:
            raise _erreur_deal("Statut inconnu", 400)
        out["statut"] = statut
    if "notes" in data or not partiel:
        out["notes"] = _texte(data.get("notes"), 2000)
    return out


MESSAGE_IMEI = "IMEI invalide : 15 chiffres requis et clé de contrôle Luhn valide"
PLATEFORMES_VENTE = ("", "vinted", "leboncoin", "backmarket", "main_propre", "autre")
LIBELLES_PLATEFORME_VENTE = {
    "vinted": "Vinted",
    "leboncoin": "Leboncoin",
    "backmarket": "Back Market",
    "main_propre": "Main propre",
    "autre": "Autre",
}


def _erreur_deal(message, code):
    exc = ValueError(message)
    exc.code_http = code
    return exc


def luhn_valide(chiffres):
    total = 0
    for i, ch in enumerate(reversed(chiffres)):
        n = ord(ch) - 48
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def normaliser_imei(valeur):
    """IMEI nettoyé des espaces et tirets ; '' si vide. ValueError 400 sinon."""
    if valeur is None:
        return ""
    if isinstance(valeur, bool) or not isinstance(valeur, (str, int)):
        raise _erreur_deal(MESSAGE_IMEI, 400)
    texte = str(valeur)
    for sep in (" ", "	", " ", " ", "-", "‐", "‑", "–"):
        texte = texte.replace(sep, "")
    if texte == "":
        return ""
    if len(texte) != 15 or not (texte.isascii() and texte.isdigit()) or not luhn_valide(texte):
        raise _erreur_deal(MESSAGE_IMEI, 400)
    return texte


def normaliser_plateforme_vente(valeur):
    if valeur is None:
        return ""
    if not isinstance(valeur, str):
        raise _erreur_deal("Plateforme de vente inconnue", 400)
    texte = valeur.strip().lower().replace(" ", "_")
    if texte not in PLATEFORMES_VENTE:
        raise _erreur_deal(
            "Plateforme de vente inconnue : choisis Vinted, Leboncoin, Back Market, main propre ou autre", 400
        )
    return texte


def libelle_plateforme_vente(valeur):
    return LIBELLES_PLATEFORME_VENTE.get(str(valeur or "").strip().lower(), "")


def valider_identite(data):
    """Champs IMEI / plateforme de vente présents dans data, déjà validés."""
    out = {}
    if "imei" in data:
        out["imei"] = normaliser_imei(data.get("imei"))
    if "plateforme_vente" in data:
        out["plateforme_vente"] = normaliser_plateforme_vente(data.get("plateforme_vente"))
    return out


def _imei_de(ligne):
    try:
        return ligne["imei"] or ""
    except (IndexError, KeyError):
        return ""


def verifier_imei_unique(db, imei, ident=None):
    """409 si un autre appareil actif (ni vendu, ni annulé) porte déjà cet IMEI. Sous BEGIN IMMEDIATE."""
    if not imei:
        return
    for ligne in db.execute(
        "SELECT id, imei, statut FROM inventaire WHERE COALESCE(imei, '') <> '' AND statut NOT IN ('vendu', 'annule')"
    ):
        if ident is not None and int(ligne["id"]) == int(ident):
            continue
        if (ligne["imei"] or "") == imei:
            raise _erreur_deal("IMEI déjà enregistré sur l'appareil actif #%s du stock" % ligne["id"], 409)


def ajouter_inventaire(root, data):
    propre = valider_deal(data)
    if isinstance(data, dict):
        propre.update(valider_identite(data))
    maintenant = _maintenant()
    with database(root) as db:
        db.execute("BEGIN IMMEDIATE")
        verifier_imei_unique(db, propre.get("imei") or "")
        cur = db.execute(
            """INSERT INTO inventaire(
                niche,titre,url,vendeur,prix_achat_cts,frais_vinted_cts,
                cout_reparation_cts,prix_revente_estime_cts,prix_revente_reel_cts,
                statut,notes,created_at,updated_at,vendu_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                propre["niche"],
                propre["titre"],
                propre.get("url") or "",
                propre.get("vendeur") or "",
                propre.get("prix_achat_cts") or 0,
                propre.get("frais_vinted_cts") or 0,
                propre.get("cout_reparation_cts") or 0,
                propre.get("prix_revente_estime_cts") or 0,
                propre.get("prix_revente_reel_cts"),
                propre.get("statut") or "achete",
                propre.get("notes") or "",
                maintenant,
                maintenant,
                maintenant if propre.get("statut") == "vendu" else None,
            ),
        )
        ident = cur.lastrowid
        if propre.get("imei") or propre.get("plateforme_vente"):
            db.execute(
                "UPDATE inventaire SET imei=?, plateforme_vente=? WHERE id=?",
                (propre.get("imei") or "", propre.get("plateforme_vente") or "", ident),
            )
        # SQLite réutilise l'id d'un deal supprimé : une ancienne version du CRM a pu
        # y laisser des pièces, le nouveau deal n'en hérite jamais.
        db.execute("DELETE FROM pieces_posees WHERE deal_id=?", (ident,))
        row = db.execute("SELECT * FROM inventaire WHERE id=?", (ident,)).fetchone()
    return enrichir_deal(_row(row))


def ecrire_deal(db, actuel, propre, maintenant):
    """Seule écriture d'un deal existant : dates, étape d'atelier et version suivent.

    À appeler sous ``BEGIN IMMEDIATE``, avec la ligne ``actuel`` relue sous ce verrou.
    Un changement de statut efface l'étape d'atelier, sauf si ``propre`` en donne une :
    le statut l'emporte donc toujours, d'où que vienne le changement.
    """
    champs = dict(propre)
    statut = champs.get("statut", actuel["statut"])
    if statut != actuel["statut"]:
        champs.setdefault("etape", None)
        champs["etape_at"] = maintenant
    # Date de la vente, à part : corriger une note plus tard ne doit pas
    # déplacer la vente dans un autre mois de déclaration.
    champs["vendu_at"] = None
    if statut == "vendu":
        deja = actuel["statut"] == "vendu"
        champs["vendu_at"] = (actuel["vendu_at"] or actuel["updated_at"]) if deja else maintenant
    champs["updated_at"] = maintenant
    champs["version"] = int(actuel["version"] or 0) + 1
    ident = int(actuel["id"])
    db.execute(
        f"UPDATE inventaire SET {', '.join(f'{cle}=?' for cle in champs)} WHERE id=?",
        [*champs.values(), ident],
    )
    return db.execute("SELECT * FROM inventaire WHERE id=?", (ident,)).fetchone()


_CLES_CALCULEES_DEAL = frozenset(
    {"cout_total_cts", "marge_realisee_cts", "marge_latente_cts", "plateforme_vente_libelle"}
)


def empreinte_deal(item):
    '''Empreinte d'un deal seul (hors carnet) : contrôle de concurrence des éditions du stock.

    Ignore les champs calculés ajoutés par ``enrichir_deal`` : l'empreinte d'une fiche
    renvoyée par l'API est identique à celle de la ligne SQLite relue sous verrou.
    '''
    import hashlib
    import json as _json

    brut = {cle: val for cle, val in dict(item).items() if cle not in _CLES_CALCULEES_DEAL}
    return hashlib.sha256(_json.dumps(brut, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def audit_reparations(root):
    """Lecture seule. Sans carnet, le coût manuel ou estimé reste légitime."""
    fichier = Path(root) / "crm.sqlite"
    vide = {"nombre": 0, "ecarts": []}
    if not fichier.is_file():
        return vide
    with closing(sqlite3.connect(fichier.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        colonnes = {r[1] for r in db.execute("PRAGMA table_info(pieces_posees)")}
        if not colonnes or not db.execute("PRAGMA table_info(inventaire)").fetchone():
            return vide
        remboursement = "COALESCE(rembourse_cts,0)" if "rembourse_cts" in colonnes else "0"
        lignes = db.execute(f"""
            SELECT i.*, p.net AS somme_pieces_cts FROM inventaire i
            JOIN (SELECT deal_id, SUM(cout_cts - {remboursement}) AS net
                  FROM pieces_posees GROUP BY deal_id) p ON p.deal_id=i.id
            WHERE COALESCE(i.cout_reparation_cts,0) != p.net ORDER BY i.id
        """)
        ecarts = []
        for ligne in lignes:
            item = dict(ligne)
            net = item.pop("somme_pieces_cts")
            cout = item["cout_reparation_cts"] or 0
            ecarts.append(dict(id=item["id"], titre=item["titre"], cout_cts=cout,
                               pieces_cts=net, ecart_cts=net-cout, empreinte=empreinte_deal(item)))
        return {"nombre": len(ecarts), "ecarts": ecarts}


def auditer_demarrage(root):
    try:
        nombre = audit_reparations(root)["nombre"]
    except sqlite3.Error:
        logging.warning("Audit des réparations indisponible au démarrage", exc_info=True)
        return
    if nombre:
        logging.warning("Réparations : %d écart(s) de coût à vérifier dans le cockpit", nombre)


def corriger_reparation(root, data):
    """Recalcul explicite sous verrou. Le client ne fixe jamais le coût."""
    if not isinstance(data, dict) or data.get("confirmer") is not True:
        raise _erreur_deal("Confirmation explicite requise", 400)
    ident = _ident_inventaire(data.get("id"))
    if type(data.get("pieces_cts")) is not int or not isinstance(data.get("empreinte"), str):
        raise _erreur_deal("Audit préalable requis", 400)
    with database(root) as db:
        db.execute("BEGIN IMMEDIATE")
        item = db.execute("SELECT * FROM inventaire WHERE id=?", (ident,)).fetchone()
        if item is None:
            raise _erreur_deal("Article introuvable", 404)
        pieces = db.execute("SELECT cout_cts, rembourse_cts FROM pieces_posees WHERE deal_id=?",
                            (ident,)).fetchall()
        if not pieces:
            raise _erreur_deal("Aucune pièce posée, coût manuel conservé", 409)
        if any(type(p["cout_cts"]) is not int or type(p["rembourse_cts"] or 0) is not int
               or not 0 <= (p["rembourse_cts"] or 0) <= p["cout_cts"] for p in pieces):
            raise _erreur_deal("Montants des pièces invalides, contrôlez le carnet", 409)
        net = sum(cout_net_cts(p) for p in pieces)
        avant = item["cout_reparation_cts"] or 0
        if avant == net:
            return dict(id=ident, corrige=False, cout_cts=net)
        if net != data["pieces_cts"] or empreinte_deal(item) != data["empreinte"]:
            raise _erreur_deal("Fiche ou pièces modifiées, relancez le contrôle", 409)
        maintenant = _maintenant()
        maj = ecrire_deal(db, item, {"cout_reparation_cts": net}, maintenant)
        db.execute("""CREATE TABLE IF NOT EXISTS journal_corrections_reparations(
            id INTEGER PRIMARY KEY, deal_id INTEGER NOT NULL, avant_cts INTEGER NOT NULL,
            apres_cts INTEGER NOT NULL, version INTEGER NOT NULL, ts REAL NOT NULL)""")
        db.execute("""INSERT INTO journal_corrections_reparations
            (deal_id, avant_cts, apres_cts, version, ts) VALUES(?,?,?,?,?)""",
            (ident, avant, net, maj["version"], maintenant))
        return dict(id=ident, corrige=True, cout_cts=net)


def modifier_inventaire(root, ident, data):
    ident = _ident_inventaire(ident)
    propre = valider_deal(data, partiel=True)
    if isinstance(data, dict):
        propre.update(valider_identite(data))
    if not propre:
        raise _erreur_deal("Aucun champ", 400)
    with database(root) as db:
        db.execute("BEGIN IMMEDIATE")
        actuel = db.execute("SELECT * FROM inventaire WHERE id=?", (ident,)).fetchone()
        if not actuel:
            raise _erreur_deal("Deal introuvable", 404)
        # Contrôle optimiste facultatif : chaque jeton fourni (version ou empreinte) doit correspondre.
        if isinstance(data, dict):
            brut_version = data.get("version")
            if brut_version not in (None, ""):
                if isinstance(brut_version, bool) or (
                    isinstance(brut_version, float) and not brut_version.is_integer()
                ):
                    raise _erreur_deal("Version invalide", 400)
                try:
                    version = int(brut_version)
                except (TypeError, ValueError, OverflowError):
                    raise _erreur_deal("Version invalide", 400)
                if version != int(actuel["version"] or 0):
                    raise _erreur_deal("Fiche modifiée entre-temps : recharge-la puis recommence", 409)
            attendue = data.get("empreinte")
            if attendue not in (None, ""):
                if not isinstance(attendue, str) or attendue != empreinte_deal(actuel):
                    raise _erreur_deal("Fiche modifiée entre-temps : recharge-la puis recommence", 409)
        if "imei" in propre:
            statut_final = propre.get("statut", actuel["statut"])
            if statut_final not in ("vendu", "annule"):
                verifier_imei_unique(db, propre["imei"], ident)
        elif propre.get("statut") not in (None, "vendu", "annule") and actuel["statut"] in ("vendu", "annule"):
            # Réactivation : l'IMEI redevient actif, il ne doit pas doubler un autre appareil actif.
            verifier_imei_unique(db, _imei_de(actuel), ident)
        cout = propre.get("cout_reparation_cts")
        if (
            "cout_reparation_cts" in propre
            and cout != actuel["cout_reparation_cts"]
            and db.execute("SELECT 1 FROM pieces_posees WHERE deal_id=?", (ident,)).fetchone()
        ):
            raise _erreur_deal("Coût de réparation calculé par le carnet de pièces : modifie les pièces", 400)
        row = ecrire_deal(db, actuel, propre, _maintenant())
    return enrichir_deal(_row(row))


def supprimer_inventaire(root, ident):
    ident = _ident_inventaire(ident)
    with database(root) as db:
        db.execute("BEGIN IMMEDIATE")
        cur = db.execute("DELETE FROM inventaire WHERE id=?", (ident,))
        if cur.rowcount != 1:
            raise _erreur_deal("Deal introuvable", 404)
        # Même transaction : SQLite peut redonner cet id au prochain deal.
        db.execute("DELETE FROM pieces_posees WHERE deal_id=?", (ident,))
    return {"deleted": True, "id": ident}


def enrichir_deal(item):
    if not item:
        return item
    item = dict(item)
    item["imei"] = item.get("imei") or ""
    item["plateforme_vente"] = item.get("plateforme_vente") or ""
    item["plateforme_vente_libelle"] = libelle_plateforme_vente(item["plateforme_vente"])
    item["cout_total_cts"] = cout_total_cts(item)
    item["marge_realisee_cts"] = marge_realisee_cts(item)
    item["marge_latente_cts"] = marge_latente_cts(item)
    return item


def lister_inventaire(root, niche=None, statut=None, q=None):
    sql = "SELECT * FROM inventaire WHERE 1=1"
    args = []
    if niche:
        sql += " AND niche=?"
        args.append(str(niche))
    if statut:
        sql += " AND statut=?"
        args.append(str(statut))
    if q:
        sql += " AND (titre LIKE ? OR vendeur LIKE ? OR notes LIKE ? OR COALESCE(imei, '') LIKE ?)"
        like = "%" + str(q) + "%"
        args.extend([like, like, like, like])
        compact = "".join(c for c in str(q) if c not in " -	")
        if compact and compact != str(q) and compact.isdigit():
            sql = sql[:-1] + " OR COALESCE(imei, '') LIKE ?)"
            args.append("%" + compact + "%")
    sql += " ORDER BY id DESC"
    with database(root) as db:
        rows = db.execute(sql, args).fetchall()
    return [enrichir_deal(_row(r)) for r in rows]


def noter_flux(root, item, decision=None, raison=None, detection_ms=None, checkout_ms=None, total_ms=None):
    if not isinstance(item, dict):
        return None
    motif = item.get("motif") or ""
    rent = item.get("rentabilite") if isinstance(item.get("rentabilite"), dict) else None
    if rent is None:
        try:
            from moteur_rentabilite import est_iphone, statut_annonce

            if est_iphone(item):
                rent = statut_annonce(item, root)
        except Exception:
            rent = None
    if decision is None:
        if motif:
            decision = "rejete"
        elif isinstance(rent, dict) and rent.get("alerte"):
            decision = "alerte"
            if raison is None:
                raison = "; ".join(rent.get("motifs") or [])
        elif isinstance(rent, dict) and rent.get("statut") == "rejet":
            decision = "rejete"
            if raison is None:
                raison = "; ".join(rent.get("motifs") or []) or "Rejet rentabilite"
        elif isinstance(rent, dict) and rent.get("statut") == "revue":
            decision = "revue"
            if raison is None:
                raison = "Revue manuelle : " + "; ".join(rent.get("motifs") or [])
        elif item.get("auto_eligible"):
            decision = "alerte"
        elif item.get("decision_regle") in ("autocop", "autobuy", "surveillance"):
            decision = item.get("decision_regle")
        else:
            decision = "deal"
    if raison is None and item.get("regle_nom"):
        raison = (
            f"{item.get('regle_nom')} · score {item.get('score_confiance', '—')} · "
            f"marge {item.get('marge_nette', '—')}"
        )
    if raison is None and item.get("blocage_autocop") and item.get("motif_vendeur"):
        raison = item.get("motif_vendeur")
    raison = raison if raison is not None else motif
    with database(root) as db:
        db.execute(
            """INSERT INTO flux_annonces(
                niche,titre,prix_cts,go,euro_par_go,score,vendeur,decision,raison,
                detection_ms,checkout_ms,total_ms,url,ts)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                item.get("niche") or "ddr5",
                item.get("titre") or "",
                item.get("prix") if isinstance(item.get("prix"), int) else 0,
                item.get("go") or 0,
                item.get("prix_par_go"),
                item.get("score_affaire") or "",
                item.get("vendeur") or "",
                decision,
                raison or "",
                detection_ms,
                checkout_ms,
                total_ms,
                item.get("url") or "",
                _maintenant(),
            ),
        )
    return True


def lister_flux(root, niche=None, decision=None, q=None, limite=200):
    sql = "SELECT * FROM flux_annonces WHERE 1=1"
    args = []
    if niche:
        sql += " AND niche=?"
        args.append(str(niche))
    if decision:
        sql += " AND decision=?"
        args.append(str(decision))
    if q:
        sql += " AND (titre LIKE ? OR vendeur LIKE ? OR raison LIKE ?)"
        like = f"%{q}%"
        args.extend([like, like, like])
    sql += " ORDER BY id DESC LIMIT ?"
    args.append(int(limite))
    with database(root) as db:
        rows = db.execute(sql, args).fetchall()
    return [_row(r) for r in rows]


def noter_alerte(root, texte, type_="info", composant="systeme"):
    with database(root) as db:
        db.execute(
            "INSERT INTO alertes_crm(type,texte,composant,ts) VALUES(?,?,?,?)",
            (str(type_), str(texte)[:500], str(composant), _maintenant()),
        )
    return True


def lister_alertes(root, limite=100):
    with database(root) as db:
        rows = db.execute(
            "SELECT * FROM alertes_crm ORDER BY id DESC LIMIT ?", (int(limite),)
        ).fetchall()
    return [_row(r) for r in rows]


# Le bot note sa santé à chaque tour de boucle (jusqu'à 20 fois par seconde). Chaque
# écriture attend le disque : sur un PC chargé, la boucle Discord restait bloquée.
SANTE_INTERVALLE_S = 5.0
SANTE_ATTENTE_S = 1.0
_SANTE_NOTEE = {}


def noter_sante(root, composant, statut="ok", detail="", erreurs=0, extra=None):
    """Enregistre l'état d'un composant. Renvoie False si la base est indisponible.

    Un état identique n'est réécrit que toutes les 5 s ; un changement l'est aussitôt.
    La santé est accessoire : une base occupée ne lève pas d'erreur et n'attend qu'une seconde.
    """
    valeurs = (str(statut), str(detail)[:240], int(erreurs or 0), json.dumps(extra or {}, ensure_ascii=False))
    cle = (str(Path(root).resolve()), str(composant))
    vu = _SANTE_NOTEE.get(cle)
    if vu and vu[0] == valeurs and time.monotonic() - vu[1] < SANTE_INTERVALLE_S:
        return vu[2]
    try:
        _ecrire_sante(root, composant, *valeurs)
        ecrit = True
    except sqlite3.OperationalError as exc:
        logging.getLogger("crm").warning("Santé de %s non enregistrée : %s", composant, exc)
        ecrit = False
    _SANTE_NOTEE[cle] = (valeurs, time.monotonic(), ecrit)
    return ecrit


def _ecrire_sante(root, composant, statut, detail, erreurs, extra):
    with database(root, timeout=SANTE_ATTENTE_S) as db:
        # Verrou pris d'emblée : passer de lecture à écriture en cours de route peut
        # échouer tout de suite en « database is locked », sans attendre.
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """INSERT INTO sante(composant,statut,detail,heartbeat,erreurs,extra)
               VALUES(?,?,?,?,?,?)
               ON CONFLICT(composant) DO UPDATE SET
                 statut=excluded.statut, detail=excluded.detail,
                 heartbeat=excluded.heartbeat, erreurs=excluded.erreurs,
                 extra=excluded.extra""",
            (
                str(composant),
                statut,
                detail,
                _maintenant(),
                erreurs,
                extra,
            ),
        )


def lire_sante(root):
    with database(root) as db:
        rows = db.execute("SELECT * FROM sante").fetchall()
    out = {}
    maintenant = _maintenant()
    for r in rows:
        item = _row(r)
        age = maintenant - float(item.get("heartbeat") or 0)
        item["age_s"] = round(age, 1)
        if item["statut"] == "ok" and age > 180:
            item["statut"] = "stale"
        try:
            item["extra"] = json.loads(item.get("extra") or "{}")
        except (TypeError, ValueError):
            item["extra"] = {}
        out[item["composant"]] = item
    return out


COMPOSANTS_SURVEILLES = ("searcher", "edge_recherche", "edge_achat", "discord")
# États connus qui ne sont ni « ok » ni une panne : ils restent affichés tels quels.
_SANTE_ETATS_CONNUS = {"pause", "bloque"}
_SANTE_ECHECS = {"ko", "erreur", "error", "down", "fail", "echec", "échec"}


def _profil_edge_achat():
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "Resell-Autobuy" / "Edge"
    return Path.home() / ".local" / "share" / "Resell-Autobuy" / "Edge"


def _edge_executable_present():
    """Vrai si le binaire Microsoft Edge est installé (aucun lancement)."""
    import shutil

    for env in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base and (Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe").is_file():
            return True
    return bool(shutil.which("microsoft-edge") or shutil.which("msedge"))


def _edge_achat_ouvert(profil):
    """Vrai si le Edge d'achat tient son verrou de profil (navigateur ouvert).

    Lecture seule : on tente d'ouvrir lockfile et on le referme aussitôt.
    """
    verrou = Path(profil) / "lockfile"
    try:
        if not verrou.is_file():
            return False
        fd = os.open(str(verrou), os.O_RDWR | getattr(os, "O_BINARY", 0))
    except PermissionError:
        return True
    except OSError as exc:
        return getattr(exc, "winerror", None) in (32, 33)
    os.close(fd)
    return False


def verifier_edge_achat():
    """Contrôle léger du Edge d'achat, sans rien ouvrir ni acheter.

    Renvoie (statut, détail) : toujours « ok » ou « ko », jamais « inconnu ».
    """
    try:
        profil = _profil_edge_achat()
        if _edge_achat_ouvert(profil):
            return "ok", "navigateur ouvert"
        if not profil.is_dir():
            return "ko", "profil Edge achat absent"
        if not _edge_executable_present():
            return "ko", "Microsoft Edge introuvable"
        return "ok", "profil prêt"
    except Exception:
        return "ko", "non vérifié / arrêté"


def sante_composants(root):
    """Santé des composants surveillés : toujours un état connu, jamais « inconnu ».

    - « ok » récent : conservé ;
    - échec enregistré (ko, erreur…) : « ko » (pause / bloqué restent affichés) ;
    - absent, « inconnu » ou sans signal : contrôle réel pour edge_achat
      (navigateur ouvert ou profil prêt -> « ok », sinon « ko »), « ko » pour les autres.
    """
    try:
        brut = lire_sante(root)
    except Exception:
        brut = {}
    out = {nom: dict(item) for nom, item in brut.items() if isinstance(item, dict)}
    for nom in COMPOSANTS_SURVEILLES:
        item = out.get(nom)
        statut = str((item or {}).get("statut") or "").strip().lower()
        if statut == "ok" or statut in _SANTE_ETATS_CONNUS:
            continue
        if statut in _SANTE_ECHECS:
            item["statut"] = "ko"
            continue
        if nom == "edge_achat":
            nouveau, detail = verifier_edge_achat()
            if statut == "stale" and nouveau == "ok" and detail != "navigateur ouvert":
                # Dernier signal ancien et navigateur fermé : le Edge d'achat est arrêté.
                nouveau, detail = "ko", "arrêté (sans signal)"
        else:
            nouveau = "ko"
            detail = "sans signal" if statut == "stale" else "non vérifié / arrêté"
        if item is None:
            item = dict(composant=nom, heartbeat=None, erreurs=0, extra={})
            out[nom] = item
        item["statut"] = nouveau
        item["detail"] = detail
    # Leboncoin est optionnel : absent tant qu'il n'a donné aucun signal, puis
    # « ko » si ce signal date (programme fermé), y compris après une pause.
    lbc = out.get("leboncoin")
    if lbc and lbc.get("statut") != "ko" and float(lbc.get("age_s") or 0) > 180:
        lbc.update(statut="ko", detail="arrêté (sans signal)")
    for nom, item in out.items():
        if str(item.get("statut") or "").strip().lower() in ("", "inconnu"):
            item["statut"] = "ko"
            item["detail"] = item.get("detail") or "non vérifié / arrêté"
    return out


def noter_telemetrie(root, url, detection_ms, checkout_ms, total_ms, niche="ddr5", statut="", raison=""):
    with database(root) as db:
        db.execute(
            """INSERT INTO telemetrie(
                url,detection_ms,checkout_ms,total_ms,niche,statut,raison,ts)
               VALUES(?,?,?,?,?,?,?,?)""",
            (
                url or "",
                float(detection_ms or 0),
                float(checkout_ms or 0),
                float(total_ms or 0),
                niche or "ddr5",
                statut or "",
                raison or "",
                _maintenant(),
            ),
        )
    return True


def pnl(inventaire):
    investi = 0
    realise = 0
    latent = 0
    vendus = 0
    for item in inventaire:
        if item.get("statut") == "annule":
            continue
        investi += cout_total_cts(item)
        realise += marge_realisee_cts(item)
        latent += marge_latente_cts(item)
        if item.get("statut") == "vendu":
            vendus += 1
    roi = round((realise / investi) * 100, 2) if investi else 0.0
    return dict(
        investi_cts=investi,
        pnl_realise_cts=realise,
        pnl_latent_cts=latent,
        roi_pct=roi,
        vendus=vendus,
        deals=len([x for x in inventaire if x.get("statut") != "annule"]),
    )


def overview(root, cfg=None):
    cfg = cfg or {}
    inventaire = lister_inventaire(root)
    flux = lister_flux(root, limite=5000)
    comptes = pnl(inventaire)
    deals = [x for x in flux if x.get("decision") in ("deal", "go", "alerte", "achete")]
    latences = [x.get("total_ms") for x in flux if x.get("total_ms")]
    try:
        from searcher import database as ram_db

        with ram_db(root) as db:
            row = db.execute("SELECT avg(total_ms) FROM latences").fetchone()
            if row and row[0] is not None:
                latences.append(row[0])
            scans = db.execute("SELECT count(*) FROM events").fetchone()[0]
    except Exception:
        scans = len(flux)
    avg = round(sum(latences) / len(latences), 1) if latences else 0.0
    budget_total = 0
    budget_reste = None
    try:
        import reglages

        budget_total = reglages.budget_jour_centimes(root, cfg)
        budget_reste = reglages.budget_restant_centimes(root, cfg)
    except Exception:
        pass
    utilise = None if budget_reste is None else max(0, budget_total - budget_reste)
    from niches import lister, niches_actives

    sante = sante_composants(root)
    if cfg.get("leboncoin_actif") is True and "leboncoin" not in sante:
        sante["leboncoin"] = dict(
            composant="leboncoin", statut="ko", detail="activé mais jamais lancé",
            heartbeat=None, erreurs=0, extra={},
        )
    return dict(
        scanned=scans or len(flux),
        deals=len(deals),
        bought=len([x for x in inventaire if x.get("statut") != "annule"]),
        budget_jour_cts=budget_total,
        budget_utilise_cts=utilise,
        budget_reste_cts=budget_reste,
        latence_moy_ms=avg,
        investi_cts=comptes["investi_cts"],
        pnl_realise_cts=comptes["pnl_realise_cts"],
        pnl_latent_cts=comptes["pnl_latent_cts"],
        roi_pct=comptes["roi_pct"],
        sante=sante,
        niches=lister(cfg),
        niches_actives=niches_actives(cfg),
        dry_run=bool(cfg.get("dry_run", True)),
        source=cfg.get("source_annonces", "dossier"),
    )


def export_csv(root):
    rows = lister_inventaire(root)
    buf = io.StringIO()
    champs = [
        "id",
        "niche",
        "titre",
        "url",
        "vendeur",
        "prix_achat_cts",
        "frais_vinted_cts",
        "cout_reparation_cts",
        "cout_total_cts",
        "prix_revente_estime_cts",
        "prix_revente_reel_cts",
        "marge_realisee_cts",
        "marge_latente_cts",
        "statut",
        "notes",
        "created_at",
        "updated_at",
    ]
    writer = csv.DictWriter(buf, fieldnames=champs, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return buf.getvalue()


def enregistrer_achat(root, item, total_cts=None):
    """Ajoute un achat moteur dans l'inventaire, sans doublon d'URL."""
    url = (item or {}).get("url") or ""
    if url:
        for existant in lister_inventaire(root):
            if existant.get("url") == url and existant.get("statut") != "annule":
                return existant
    prix = item.get("prix") if isinstance(item.get("prix"), int) else 0
    frais = 0
    if isinstance(total_cts, int) and total_cts >= prix:
        frais = total_cts - prix
    return ajouter_inventaire(
        root,
        dict(
            niche=item.get("niche") or "ddr5",
            titre=item.get("titre") or "Achat",
            url=url,
            vendeur=item.get("vendeur") or "",
            prix_achat_cts=prix,
            frais_vinted_cts=frais,
            cout_reparation_cts=item.get("cout_piece_cts") or 0,
            prix_revente_estime_cts=item.get("revente_estimee_cts") or 0,
            statut="achete",
            notes="Ajout automatique après réservation d'ordre",
        ),
    )
