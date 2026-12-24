"""Corbeille du CRM : une fiche ou un achat supprimé, ici ou sur Discord, se récupère pendant 30 jours.

Des déclencheurs SQL font la copie : aucune suppression ne peut l'oublier, d'où qu'elle vienne."""

import json
import time

import crm_flux

JOURS = 30
SUIVI = (
    "id",
    "user_id",
    "annonce_id",
    "modele",
    "stockage",
    "prix_achat",
    "pieces",
    "achete_le",
    "prix_vente",
    "frais_vente",
    "vendu_le",
    "note",
    "quantite",
    "lot_id",
    "taux",
)


def _exact(colonne):
    """json_object arrondit à 15 chiffres : une restauration doit rendre exactement la même valeur."""
    return f"iif(typeof({colonne})='real', json(printf('%!.17g',{colonne})), {colonne})"


def _copie(proprio, nom, fiche, suivi, refs):
    """Une ligne de corbeille avec tout ce que la suppression emporte, puis les photos mises de côté."""
    return f"""
    INSERT INTO crm_corbeille(proprietaire,le,nom,fiche,suivi,liens,journal) VALUES(
      {proprio}, unixepoch('subsec'), {nom}, {fiche}, {suivi},
      (SELECT json_group_array(source) FROM crm_liens WHERE proprietaire={proprio} AND ref IN ({refs})),
      (SELECT json_group_array(json_array({_exact("le")},action,detail)) FROM
        (SELECT * FROM crm_journal WHERE proprietaire={proprio} AND ref IN ({refs}) ORDER BY id)));
    UPDATE crm_photo SET ref='corbeille:'||(SELECT max(id) FROM crm_corbeille)
      WHERE proprietaire={proprio} AND ref IN ({refs});"""


def _declencheur(db, nom, sql):
    """Une base d'une version précédente garde l'ancien déclencheur : il est remplacé, d'un bloc."""
    sql = f"CREATE TRIGGER {nom} {sql}"
    r = db.execute("SELECT sql FROM sqlite_master WHERE type='trigger' AND name=?", (nom,)).fetchone()
    if r and r[0] == sql:
        return
    db.execute("SAVEPOINT remplacer")
    db.execute(f"DROP TRIGGER IF EXISTS {nom}")
    db.execute(sql)
    db.execute("RELEASE remplacer")


def preparer(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS crm_corbeille(id INTEGER PRIMARY KEY AUTOINCREMENT, proprietaire INTEGER NOT NULL,"
        " le REAL NOT NULL, nom TEXT, fiche TEXT, suivi TEXT, liens TEXT NOT NULL, journal TEXT NOT NULL)"
    )
    contenu = (
        "json_object('id',{0}id,'version',{0}version,'cree',"
        + _exact("{0}cree")
        + ",'contenu',{0}contenu)"
    )
    achat = "json_object(" + ",".join(f"'{c}',{_exact('OLD.' + c)}" for c in SUIVI) + ")"
    refs = "SELECT 's'||OLD.id UNION SELECT id FROM crm_fiche WHERE suivi_id=OLD.id"
    fiche = f"(SELECT {contenu.format('')} FROM crm_fiche WHERE suivi_id=OLD.id)"
    # Une part de lot vendue revient au lot quand on la supprime : la restaurer la compterait deux fois.
    # Revenue seule en stock, le lot étant déjà vendu, elle se garde comme un autre achat.
    _declencheur(
        db,
        "crm_garde_achat",
        "BEFORE DELETE ON suivi WHEN OLD.lot_id IS NULL OR OLD.prix_vente IS NULL BEGIN"
        + _copie("OLD.user_id", "OLD.modele", fiche, achat, refs)
        + " END"
    )
    _declencheur(
        db,
        "crm_garde_piste",
        "BEFORE DELETE ON crm_fiche WHEN OLD.suivi_id IS NULL BEGIN"
        + _copie(
            "OLD.proprietaire",
            "json_extract(OLD.contenu,'$.modele')",
            contenu.format("OLD."),
            "NULL",
            "OLD.id",
        )
        + " END"
    )
    limite = time.time() - JOURS * 86400
    db.execute(
        "DELETE FROM crm_photo WHERE ref IN (SELECT 'corbeille:'||id FROM crm_corbeille WHERE le<?)",
        (limite,),
    )
    db.execute("DELETE FROM crm_corbeille WHERE le<?", (limite,))


def liste(db, proprio):
    return [
        {
            "id": r["id"],
            "le": r["le"],
            "nom": r["nom"],
            "achat": s.get("prix_achat"),
            "vente": s.get("prix_vente"),
        }
        for r in db.execute(
            "SELECT * FROM crm_corbeille WHERE proprietaire=? ORDER BY id DESC LIMIT 100",
            (proprio,),
        )
        for s in [json.loads(r["suivi"] or "{}")]
    ]


def restaurer(base, proprio, ident):
    with base.cnx() as db:
        db.execute("BEGIN IMMEDIATE")
        r = db.execute(
            "SELECT * FROM crm_corbeille WHERE id=? AND proprietaire=?",
            (int(ident), proprio),
        ).fetchone()
        if not r:
            raise ValueError("Cette fiche n’est plus dans la corbeille. Actualise le CRM.")
        achat, fiche = (json.loads(r[k]) if r[k] else None for k in ("suivi", "fiche"))
        sid = None
        if achat:
            lot = achat.get("lot_id")
            if lot and not db.execute("SELECT 1 FROM suivi WHERE id=?", (lot,)).fetchone():
                lot = achat["lot_id"] = None
            if (
                achat["annonce_id"]
                and not lot
                and db.execute(
                    "SELECT 1 FROM suivi WHERE annonce_id=? AND user_id=? AND lot_id IS NULL",
                    (achat["annonce_id"], proprio),
                ).fetchone()
            ):
                raise ValueError("Cette annonce est de nouveau dans ton stock : rien n’a été restauré.")
            ancien = achat["id"]
            if db.execute("SELECT 1 FROM suivi WHERE id=?", (ancien,)).fetchone():
                achat["id"] = None  # le numéro a resservi
            sid = db.execute(
                f"INSERT INTO suivi({','.join(SUIVI)}) VALUES({','.join('?' * len(SUIVI))})",
                [achat.get(c) for c in SUIVI],
            ).lastrowid
        cle = fiche["id"] if fiche else f"s{sid}"
        contenu = json.loads(fiche["contenu"]) if fiche else {}
        for source in json.loads(r["liens"]):
            libre = db.execute(
                "INSERT OR IGNORE INTO crm_liens VALUES(?,?,?)", (proprio, source, cle)
            ).rowcount
            if not libre:  # relié entre-temps à une autre fiche, qui le garde
                contenu.update({k: "" for k in ("origine", "brouillon") if contenu.get(k) == source})
        if fiche:
            db.execute(
                "INSERT INTO crm_fiche VALUES(?,?,?,?,?,?)",
                (
                    cle,
                    proprio,
                    sid,
                    fiche["version"] + 1,
                    json.dumps(contenu, ensure_ascii=False),
                    fiche["cree"],
                ),
            )
        db.executemany(
            "INSERT INTO crm_journal(proprietaire,ref,le,action,detail) VALUES(?,?,?,?,?)",
            [(proprio, cle, *x) for x in json.loads(r["journal"])],
        )
        db.execute(
            "UPDATE crm_photo SET ref=? WHERE proprietaire=? AND ref=?",
            (cle, proprio, f"corbeille:{r['id']}"),
        )
        db.execute("DELETE FROM crm_corbeille WHERE id=?", (r["id"],))
        crm_flux.noter(db, proprio, cle, r["nom"], "Restaurée depuis la corbeille")
    return cle
