"""Accès aux données déjà présentes, sans requête vers les annonces."""

import hashlib
import json
import re
import time

import analyse
import brouillons
import expert_mobile

TABLES = {
    "iPhone": "annonces",
    "RAM": "ram",
    "PC": "pc",
    "SSD": "ssd",
    "Vêtement": "vet",
}


def init(db):
    db.execute(
        """CREATE TABLE IF NOT EXISTS crm_journal (id INTEGER PRIMARY KEY,proprietaire INTEGER,ref TEXT,le REAL,action TEXT,detail TEXT)"""
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS crm_liens (proprietaire INTEGER,source TEXT,ref TEXT,PRIMARY KEY(proprietaire,source))"""
    )


def evenements(db, proprio, ref=None, limite=300):
    """Journal du CRM, complété par les achats et les ventes faits depuis Discord sans fiche."""
    seul = " AND ref=?" if ref else ""
    lignes = [
        dict(x)
        for x in db.execute(
            "SELECT ref,le,action,detail FROM crm_journal WHERE proprietaire=?"
            + seul
            + " ORDER BY id DESC LIMIT ?",
            (proprio, *([ref] if ref else []), limite),
        )
    ]
    sql = (
        "SELECT s.*,f.id AS fiche,f.cree FROM suivi s LEFT JOIN crm_fiche f ON f.suivi_id=s.id"
        " WHERE s.user_id=?"
    )
    args = [proprio]
    if ref:
        sql += " AND (f.id=? OR 's'||s.id=?)"
        args += [ref, ref]
    for r in db.execute(sql + " ORDER BY s.id DESC LIMIT ?", (*args, limite)):
        cle = r["fiche"] or "s" + str(r["id"])
        # Une fiche créée avec son achat le note déjà elle-même.
        if r["achete_le"] and (not r["cree"] or r["achete_le"] < r["cree"] - 5):
            lignes.append(
                {
                    "ref": cle,
                    "le": r["achete_le"],
                    "action": r["modele"],
                    "detail": f"Achat Discord : {expert_mobile.euros(r['prix_achat'] or 0)}",
                }
            )
        if r["vendu_le"] and not r["fiche"]:
            lignes.append(
                {
                    "ref": cle,
                    "le": r["vendu_le"],
                    "action": r["modele"],
                    "detail": f"Vente : {expert_mobile.euros(r['prix_vente'] or 0)}",
                }
            )
    return sorted(lignes, key=lambda x: x["le"] or 0, reverse=True)[:limite]


def historique(base, proprio, ref):
    with base.cnx() as db:
        return evenements(db, proprio, ref)


def noter(db, proprio, ref, action, detail):
    db.execute(
        "INSERT INTO crm_journal(proprietaire,ref,le,action,detail) VALUES(?,?,?,?,?)",
        (proprio, ref, time.time(), action, detail),
    )


def lier(db, proprio, ref, source):
    if not source:
        return
    if not re.fullmatch(r"(article|brouillon)\d{1,22}", source):
        raise ValueError("Source invalide")
    db.execute("INSERT OR IGNORE INTO crm_liens VALUES(?,?,?)", (proprio, source, ref))
    if (
        db.execute(
            "SELECT ref FROM crm_liens WHERE proprietaire=? AND source=?",
            (proprio, source),
        ).fetchone()[0]
        != ref
    ):
        raise ValueError("Déjà relié à une autre fiche. Actualise le CRM.")


def trouver(base, proprio, source):
    """Référence de la fiche déjà reliée à cette source, comme dans donnees()["liens"]."""
    with base.cnx() as db:
        r = db.execute(
            "SELECT ref FROM crm_liens WHERE proprietaire=? AND source=?", (proprio, source)
        ).fetchone()
        if not r and source.startswith("article"):
            r = db.execute(
                "SELECT 's'||id FROM suivi WHERE user_id=? AND annonce_id=? AND lot_id IS NULL",
                (proprio, source.removeprefix("article")),
            ).fetchone()
    return r and r[0]


def donnees(base, proprio):
    with base.cnx() as db:
        tables = {
            r[0]
            for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        activite = evenements(db, proprio)
        liens = dict(
            db.execute(
                "SELECT source,ref FROM crm_liens WHERE proprietaire=?", (proprio,)
            ).fetchall()
        )
        for aid, sid in db.execute(
            "SELECT annonce_id,id FROM suivi WHERE user_id=? AND annonce_id IS NOT NULL AND lot_id IS NULL",
            (proprio,),
        ):
            liens.setdefault("article" + str(aid), "s" + str(sid))
        nego = []
        if "nego" in tables:
            for r in db.execute(
                "SELECT * FROM nego WHERE statut!='ignore' ORDER BY vu_le DESC"
            ):
                x = dict(r)
                nego.append(
                    {
                        "id": str(r["id"]),
                        "modele": r["titre"],
                        "achat": r["prix"],
                        "offre": x.get("derniere") or r["offre"],
                        "plafond": x.get("maximum"),
                        "statut": x.get("etape")
                        if r["statut"] == "ouverte"
                        else r["statut"],
                        "le": r["vu_le"],
                        "type": "Classique",
                        "relance": x.get("relance_le"),
                    }
                )
        if "nego_x2" in tables:
            for r in db.execute(
                "SELECT n.*,r.titre,r.prix FROM nego_x2 n LEFT JOIN ram r ON r.id=n.id ORDER BY controle DESC"
            ):
                nego.append(
                    {
                        "id": str(r["id"]),
                        "modele": r["titre"] or "Kit RAM",
                        "achat": r["prix"],
                        "offre": r["derniere"],
                        "plafond": r["plafond"],
                        "statut": r["statut"],
                        "le": r["controle"] or r["debut"],
                        "type": "x2",
                        "message": r["message"],
                    }
                )
        ordres = []
        if "autocop_ordres" in tables:
            ordres = [
                {
                    "id": str(r["article"]),
                    "le": r["horodatage"],
                    "montant": r["montant"] / 100,
                    "auto": bool(r["automatique"]),
                }
                for r in db.execute(
                    "SELECT * FROM autocop_ordres ORDER BY horodatage DESC"
                )
            ]
        categories = [k for k, t in TABLES.items() if t in tables]
    return {
        "journal": activite,
        "liens": liens,
        "negos": nego,
        "ordres": ordres,
        "categories": categories,
        "brouillons": liste_brouillons(),
    }


def archives(base, params):
    limite = 50
    debut = min(max(0, int(params.get("debut", 0))), 10**9)
    q = params.get("q", "")[:100]
    categorie = params.get("categorie", "")
    statut = params.get("statut", "")
    with base.cnx() as db:
        requetes = []
        for cle, table in TABLES.items():
            if categorie and categorie != cle:
                continue
            colonnes = {r[1] for r in db.execute(f"pragma table_info({table})")}
            if not {"titre", "id", "prix", "statut", "vu_le"} <= colonnes:
                continue
            champs = ",".join(
                k if k in colonnes else "NULL AS " + k
                for k in (
                    "marge",
                    "total",
                    "etat",
                    "details",
                    "vendeur",
                    "modele",
                    "stockage",
                    "potentiel",
                )
            )
            requetes.append(
                f"SELECT '{cle}' AS categorie,CAST(id AS TEXT) AS id,titre,prix,statut,vu_le,{champs} FROM {table}"
            )
        if not requetes:
            return {"lignes": [], "total": 0}
        sql = (
            " FROM ("
            + " UNION ALL ".join(requetes)
            + ") WHERE titre LIKE ? AND (?='' OR statut=?)"
        )
        args = ("%" + q + "%", statut, statut)
        total = db.execute("SELECT COUNT(*)" + sql, args).fetchone()[0]
        lignes = [
            dict(r)
            for r in db.execute(
                "SELECT *" + sql + " ORDER BY vu_le DESC,id DESC LIMIT ? OFFSET ?",
                (*args, limite, debut),
            )
        ]
    releves = expert_mobile.ecran_releve(expert_mobile.ecrans())
    reg, cotes = expert_mobile.reglages(base), {}
    for a in lignes:
        if a["categorie"] == "iPhone":
            diagnostic_archive(base, a, releves)
            rentabilite_archive(base, a, reg, cotes)
    return {"lignes": lignes, "total": total}


def diagnostic_archive(base, a, releves):
    """Prépare la fiche d'une annonce archivée : coût des pièces et doutes."""
    seuil = base.get("seuil_batterie")
    direct = analyse.diagnostiquer(a.get("titre") or "", seuil)
    texte = " ".join(str(a.get(k) or "") for k in ("titre","details","etat"))
    diag = analyse.diagnostiquer(texte, seuil)
    a["batterie"] = direct.batterie_pourcent
    a["resume_seul"] = bool({k for k,_ in diag.reparations} - {k for k,_ in direct.reparations})
    m = base.cfg.modele(a.get("modele"))
    couts = {}
    for k, _ in diag.reparations:
        if k == "ecran":
            couts[k] = expert_mobile.cout_ecran(base, a["modele"], releves) if a.get("modele") else None
        else:
            couts[k] = base.cout_reparation(m,k) if m else base.cout_piece(k)
    a["pieces"] = sum(x for x in couts.values() if x)
    a["ecran_inclus"] = couts.get("ecran") or 0
    a["incertain"] = bool(
        a["resume_seul"]
        or not couts
        or not all(couts.values())
        or diag.notes
        or diag.bloque
        or diag.arnaques
        or diag.risques
    )
    a["diagnostic"] = ", ".join(str(v) for _, v in diag.reparations)
    if a["resume_seul"]:
        a["diagnostic"] += " (ancien résumé à confirmer)"


def rentabilite_archive(base, a, reg, cotes):
    """Le budget pièces est une limite, jamais une promesse de gain."""
    nom, go, prix = a.get("modele"), a.get("stockage"), a.get("prix")
    if not nom or not go or not prix or prix < 0:
        a["incertain"] = True
        return
    if (nom, go) not in cotes:
        cotes[nom, go] = expert_mobile.cote(base, nom, go)[0]
    cible = cotes[nom, go]
    if not cible:
        a["incertain"] = True
        return
    m = base.cfg.modele(nom)
    objectif = reg["objectif"]
    if objectif is None:
        objectif = (m and m.marge_min) or base.get("marge_min")
    total = a.get("total") or 0
    protection = round(total - prix, 2) if total > prix else (
        expert_mobile.protection(expert_mobile.montant(prix)) / 100 if reg["protection"] else 0
    )
    c = expert_mobile.calcul(dict(achat=prix, protection=protection, pieces=a["pieces"],
        cible=cible, frais=reg["divers"], port=reg["port"], reserve=reg["reserve"],
        taux=reg["taux"], objectif=objectif))
    a.update(budget_pieces=c["budget_pieces"], objectif=objectif, cote_actuelle=cible,
             marge_actuelle=None if a["incertain"] else c["marge"],
             marge_basse=None if a["incertain"] else c["marge_basse"])


def liste_brouillons():
    resultat = []
    for dossier in brouillons.DOSSIER.glob("[0-9]*"):
        try:
            if dossier.is_symlink() or dossier.is_junction():
                continue
            d = brouillons.lire(dossier.name)
            resultat.append(
                {
                    "id": dossier.name,
                    "titre": d.get("titre", ""),
                    "statut": d["statut"],
                    "prix": d.get("prix", ""),
                    "taille": d.get("taille", ""),
                    "date": str(d["creation"]),
                    "photos": len(d["photos"]),
                    "couverture": (dossier / "couverture.png").is_file(),
                }
            )
        except (KeyError, TypeError, AttributeError, ValueError, OSError):
            continue
    return sorted(resultat, key=lambda f: f["date"], reverse=True)


def chemin(ref, nom):
    racine = brouillons.chemin(ref)
    if racine.is_symlink() or racine.is_junction():
        raise ValueError("Dossier non autorisé")
    if nom.isdigit():
        nom = brouillons.lire(ref)["photos"][int(nom)]
        if not re.fullmatch(r"photos/\d{2}\.(jpeg|png|webp)", nom):
            raise ValueError("Photo non reconnue")
    elif nom not in ("annonce.txt", "couverture.png", "brouillon.json"):
        raise ValueError("Fichier non reconnu")
    p = racine / nom
    if not p.resolve().is_relative_to(racine.resolve()) or p.is_symlink():
        raise ValueError("Chemin non autorisé")
    return p


def revision(texte):
    """Calculée sur le texte lu : la date du fichier peut déjà être celle d'une autre version."""
    return hashlib.sha256(texte.encode()).hexdigest()


def modifier_brouillon(ref, d):
    with brouillons.VERROU:
        _modifier_brouillon(ref, d)


def _modifier_brouillon(ref, d):
    p = chemin(ref, "brouillon.json")
    texte = p.read_text(encoding="utf-8")
    f = json.loads(texte)
    if d.get("revision") != revision(texte):
        raise ValueError("Brouillon modifié entre-temps. Rouvre-le.")
    for k in (
        "titre",
        "description",
        "categorie",
        "taille",
        "etat",
        "details",
        "a_confirmer",
    ):
        f[k] = str(d.get(k, "")).strip()[:3000]
    if len(f["titre"]) > 80:
        raise ValueError("Titre limité à 80 caractères")
    if not f["titre"] or not f["description"]:
        raise ValueError("Titre et description requis")
    f["prix"] = (
        brouillons.options(d["prix"], f["taille"], False)["prix"]
        if d.get("prix")
        else ""
    )
    f["boost"] = bool(d.get("boost"))
    f["statut"] = "à relire"
    txt = p.parent / "annonce.txt"
    if txt.exists():
        (p.parent / f"avant-{time.time_ns()}.txt").write_bytes(txt.read_bytes())
    brouillons.enregistrer(p.parent, f)
