"""Stock du propriétaire. Les pistes ne comptent jamais comme un achat."""

import base64
import hashlib
import io
import json
import time
import uuid
from datetime import date

from PIL import ImageOps

import brouillons
import crm_conseil
import crm_corbeille
import crm_depenses
import crm_flux
from expert_mobile import calcul, cotisation, euros, frais_vente, montant, reglages

STATUTS = [
    "Piste",
    "Commandé",
    "À réparer",
    "En réparation",
    "À vendre",
    "En ligne",
    "Vendu",
    "Écarté",
]
SOMMES = [
    "achat",
    "port",
    "protection",
    "pieces",
    "frais",
    "reserve",
    "cible",
    "objectif",
    "vente",
]
TEXTES = ["modele", "stockage", "panne", "contact", "lieu", "note", "source", "relance"]


TEXTES.extend(
    [
        "origine",
        "brouillon",
        "plateforme",
        "reference",
        "vendeur",
        "acheteur",
        "negociation",
        "livraison",
        "suivi_colis",
        "sav",
        "travaux",
        "publication",
        "etat_vente",
        "controle",
        "numero_interne",
        "date_envoi",
        "controles",
        "batterie",
        "couleur",
        "sim",
        "pieces_origine",
        "pieces_inconnues",
        "commande_piece",
    ]
)
SOMMES.extend(
    [
        "taux",
        "recu_vendeur",
        "ecran_inclus",
        "offre_emise",
        "offre_recue",
        "prix_affiche",
        "boost",
        "remboursement",
    ]
)


# Ce que le journal raconte, avec les mots de l'écran.
SUIVIS = {
    "statut": "Étape",
    "achat": "Prix d’achat",
    "pieces": "Pièces",
    "cible": "Revente estimée",
    "offre_emise": "Offre envoyée",
    "offre_recue": "Offre reçue",
    "negociation": "Négociation",
    "prix_affiche": "Prix affiché",
    "publication": "Annonce",
    "livraison": "Livraison",
    "sav": "SAV",
    "travaux": "Travaux",
    "commande_piece": "Pièce",
    "relance": "Relance",
    "vente": "Vendu",
    "boost": "Boost",
    "recu_vendeur": "Remboursé par le vendeur",
    "remboursement": "Remboursé à l’acheteur",
    "controle": "Tests",
    "controles": "Contrôles",
    "batterie": "Batterie",
}


def changement(cle, avant, apres):
    """« Prix d’achat : 80 € → 75 € ». Un champ vidé et un premier remplissage se lisent aussi."""
    if cle == "controles":
        return "Contrôles mis à jour"

    def lisible(v):
        if not v:
            return ""
        if cle in SOMMES:
            return euros(v)
        if cle == "relance":
            return "/".join(reversed(str(v).split("-")))
        return f"{v} %" if cle == "batterie" else str(v)

    avant, apres = lisible(avant), lisible(apres)
    return f"{SUIVIS[cle]} : " + (
        f"{avant} → {apres or 'effacé'}" if avant else apres
    )


def preparer(base):
    with base.cnx() as db:
        crm_flux.init(db)
        db.execute(
            "CREATE TABLE IF NOT EXISTS crm_photo (id INTEGER PRIMARY KEY, ref TEXT, proprietaire INTEGER, mime TEXT, contenu BLOB)"
        )
        db.execute("""CREATE TABLE IF NOT EXISTS crm_fiche (
           id TEXT PRIMARY KEY, proprietaire INTEGER NOT NULL, suivi_id INTEGER UNIQUE,
           version INTEGER NOT NULL, contenu TEXT NOT NULL, cree REAL NOT NULL)""")

        db.execute("""CREATE TRIGGER IF NOT EXISTS crm_purge AFTER DELETE ON suivi BEGIN
        DELETE FROM crm_photo WHERE proprietaire=OLD.user_id AND (ref='s'||OLD.id OR ref IN (SELECT id FROM crm_fiche WHERE suivi_id=OLD.id));
DELETE FROM crm_journal WHERE proprietaire=OLD.user_id AND (ref='s'||OLD.id OR ref IN (SELECT id FROM crm_fiche WHERE suivi_id=OLD.id));
DELETE FROM crm_liens WHERE proprietaire=OLD.user_id AND (ref='s'||OLD.id OR ref IN (SELECT id FROM crm_fiche WHERE suivi_id=OLD.id));
        DELETE FROM crm_fiche WHERE suivi_id=OLD.id AND proprietaire=OLD.user_id;
        END""")
        crm_corbeille.preparer(db)
        crm_depenses.preparer(db)


def appliquer_taux(base, proprio, taux):
    """Met à jour les cotisations des fiches non vendues. Les ventes déjà enregistrées ne bougent pas."""
    n = 0
    with base.cnx() as db:
        db.execute("BEGIN IMMEDIATE")
        for r in db.execute(
            "SELECT f.* FROM crm_fiche f LEFT JOIN suivi s ON s.id=f.suivi_id"
            " WHERE f.proprietaire=? AND s.prix_vente IS NULL",
            (proprio,),
        ).fetchall():
            f = json.loads(r["contenu"])
            if f.get("taux", 0) == taux:
                continue
            f["taux"] = taux
            db.execute(
                "UPDATE crm_fiche SET version=version+1,contenu=? WHERE id=?",
                (json.dumps(f, ensure_ascii=False), r["id"]),
            )
            crm_flux.noter(db, proprio, r["id"], f["modele"], f"Cotisations : {taux:g} %".replace(".", ","))
            n += 1
    return n


def empreinte(r):
    return hashlib.sha256(repr(tuple(r)).encode()).hexdigest()


def liste(base, proprio):
    reg = reglages(base)
    taux = reg["taux"]
    with base.cnx() as db:
        lignes = {
            r["suivi_id"]: r
            for r in db.execute(
                "SELECT * FROM crm_fiche WHERE proprietaire=? AND suivi_id IS NOT NULL",
                (proprio,),
            )
        }
        resultat = [
            dict(
                json.loads(r["contenu"]),
                id=r["id"],
                version=r["version"],
                date=r["cree"],
            )
            for r in db.execute(
                "SELECT * FROM crm_fiche WHERE proprietaire=? AND suivi_id IS NULL",
                (proprio,),
            )
        ]
        lots = {
            r[0]
            for r in db.execute(
                "SELECT DISTINCT lot_id FROM suivi WHERE user_id=? AND lot_id IS NOT NULL",
                (proprio,),
            )
        }
        for r in db.execute("SELECT * FROM suivi WHERE user_id=?", (proprio,)):
            extra = lignes.get(r["id"])
            f = json.loads(extra["contenu"]) if extra else {}
            vendu = r["prix_vente"] is not None
            f["empreinte"] = empreinte(r)
            if not extra and not vendu:
                f["taux"] = taux
            par_crm = f.get("statut") == "Vendu"
            if par_crm and not vendu:
                f["statut"] = "À vendre"
            achat = round(r["prix_achat"] or 0, 2)
            if (
                extra
                and abs(
                    achat
                    - round(
                        f["achat"]
                        + f["port"]
                        + f["protection"]
                        - f.get("recu_vendeur", 0),
                        2,
                    )
                )
                < 0.005
            ):
                achat = f["achat"]
            else:
                f.update(port=0, protection=0, recu_vendeur=0)
            f.update(
                id=extra["id"] if extra else "s" + str(r["id"]),
                version=extra["version"] if extra else 0,
                date=r["achete_le"],
                dateVente=r["vendu_le"],
                modele=r["modele"],
                stockage=str(r["stockage"] or ""),
                achat=achat,
                pieces=round(r["pieces"] or 0, 2),
                note=r["note"] or "",
                vente=r["prix_vente"],
                statut="Vendu" if vendu else f.get("statut", "À vendre"),
                quantite=r["quantite"] or 1,
                annonce=r["annonce_id"],
                lot=bool(r["lot_id"] or r["id"] in lots or (r["quantite"] or 1) > 1),
            )
            if vendu and (
                not par_crm
                or abs((r["frais_vente"] or 0) - f.get("total_frais", -1)) > 0.005
            ):
                # Vendu depuis Discord : les cotisations sont dans les frais, au taux noté ce jour-là.
                f["taux"] = r["taux"] or 0
                social = cotisation(montant(r["prix_vente"]), montant(f["taux"])) / 100
                f["frais"] = max(0, round((r["frais_vente"] or 0) - social, 2))
            resultat.append(f)
        photos = {}
        for ident, cle in db.execute(
            "SELECT id,ref FROM crm_photo WHERE proprietaire=? ORDER BY id", (proprio,)
        ):
            photos.setdefault(cle, []).append(ident)
    for f in resultat:
        f["images"] = photos.get(f["id"], [])
        f["calcul"] = calcul(f, reg["protection"])
        f["chiffrable"] = crm_conseil.chiffrable(f)
        f["ecran_a_commander"] = crm_conseil.a_commander(f) == "Écran"
        action = crm_conseil.a_faire(f)
        f["afaire"] = action and {"rang": action[0], "texte": action[1]}
        if f["statut"] == "Vendu":
            f["calcul"]["realise"] = round(f["vente"] - f["calcul"]["cout"], 2)
    return sorted(resultat, key=lambda f: f["date"] or 0, reverse=True)


def sauver(base, proprio, data, identifiant=None):
    f = {
        k: str(data.get(k) or "").strip()[
            : {"note": 2000, "controles": 400}.get(k, 200)
        ]
        for k in TEXTES
    }
    statut = f["statut"] = data.get("statut", "Piste")
    if not f["modele"] or statut not in STATUTS:
        raise ValueError("Modèle ou étape invalide")
    if f["stockage"] and not (
        f["stockage"].isascii()
        and f["stockage"].isdigit()
        and 0 < int(f["stockage"]) <= 65536
    ):
        raise ValueError("Stockage en Go attendu")
    crm_conseil.lire_controles(f["controles"], strict=True)
    if f["batterie"] and not (
        f["batterie"].isdecimal() and 1 <= int(f["batterie"]) <= 100
    ):
        raise ValueError("Batterie entre 1 et 100 %")
    if f["relance"]:
        date.fromisoformat(f["relance"])
    if statut == "Vendu" and data.get("vente") in ("", None):
        raise ValueError("Prix de vente requis")
    f.update({k: montant(data.get(k) or 0) / 100 for k in SOMMES})
    if f["pieces"] and f["pieces_inconnues"] != "partiel":
        f["pieces_inconnues"] = ""
    if f.get("recu_vendeur", 0) > round(f["achat"] + f["port"] + f["protection"], 2):
        raise ValueError("Remboursement supérieur au coût d’achat")
    if statut == "Vendu":
        f["publication"] = "Vendue"
    f["total_frais"] = round(
        f["frais"] + f["boost"] + f["remboursement"] + calcul(f)["cotisation"], 2
    )
    images = []
    for enc in data.get("ajouts", []):
        raw = base64.b64decode(enc, validate=True)
        if len(raw) > 12 * 1024**2:
            raise ValueError("Photo trop grande")
        try:
            with brouillons.ouvrir(io.BytesIO(raw)) as im:
                clean = ImageOps.exif_transpose(im).convert("RGB")
                clean.info.clear()
                sortie = io.BytesIO()
                clean.save(sortie, "JPEG", quality=92)
                mime, raw = "image/jpeg", sortie.getvalue()
        except (OSError, SyntaxError) as exc:
            raise ValueError("Photo invalide") from exc
        images.append((mime, raw))
    ref = data.get("id")
    if ref and not isinstance(ref, str):
        raise ValueError("Fiche inconnue")
    demande = None
    if data.get("nonce") and not ref:
        identifiant = "web" + uuid.UUID(data["nonce"]).hex
        # La même demande envoyée deux fois ne crée qu'une fiche. Corrigée entre-temps, elle serait perdue.
        demande = f["demande"] = hashlib.sha256(
            json.dumps(data, sort_keys=True, default=str).encode()
        ).hexdigest()
    cle = ref or identifiant or uuid.uuid4().hex
    maintenant = time.time()
    with base.cnx() as db:
        db.execute("BEGIN IMMEDIATE")
        ligne = db.execute(
            "SELECT * FROM crm_fiche WHERE id=? AND proprietaire=?", (cle, proprio)
        ).fetchone()
        if ligne and not ref:
            if demande and json.loads(ligne["contenu"]).get("demande") != demande:
                raise ValueError(
                    "Cette fiche est déjà enregistrée, avec d’autres valeurs. Actualise la page, puis ouvre-la pour la corriger."
                )
            if identifiant:
                return cle
            raise ValueError("Fiche déjà créée")
        if (ligne["version"] if ligne else 0) != data.get("version", 0):
            raise ValueError("Fiche modifiée ailleurs. Actualise la page.")
        sid = ligne["suivi_id"] if ligne else None
        if ref and not ligne:
            if not ref.startswith("s") or not ref[1:].isdigit():
                raise ValueError("Référence invalide")
            sid = int(ref[1:])
        # Un achat déjà saisi depuis Discord reçoit cette fiche, au lieu d'être compté deux fois.
        cible = str(data.get("rattacher") or "")
        if cible and not sid and statut not in ("Piste", "Écarté"):
            if not cible.startswith("s") or not cible[1:].isdigit():
                raise ValueError("Achat à rattacher inconnu")
            sid = int(cible[1:])
            if db.execute("SELECT 1 FROM crm_fiche WHERE suivi_id=?", (sid,)).fetchone():
                raise ValueError("Cet achat a déjà une fiche. Actualise le CRM.")
        if sid:
            achat = db.execute(
                "SELECT * FROM suivi WHERE user_id=? AND id=?", (proprio, sid)
            ).fetchone()
            if (
                not achat
                or statut in ("Piste", "Écarté")
                or achat["quantite"] != 1
                or achat["lot_id"]
                or db.execute("SELECT 1 FROM suivi WHERE lot_id=?", (sid,)).fetchone()
            ):
                raise ValueError(
                    "Ce lot se gère depuis le suivi existant. Un achat ne peut pas redevenir une piste."
                )
            if data.get("empreinte") != empreinte(achat):
                raise ValueError("Stock modifié depuis Discord. Actualise le CRM.")
            if achat["prix_vente"] is not None and statut != "Vendu":
                if not (data.get("retour") is True and statut == "À vendre" and ligne):
                    raise ValueError("Vente déjà comptabilisée")
                f.update(
                    vente=0,
                    remboursement=0,
                    sav="Résolu",
                    livraison="Retourné",
                    publication="Retirée",
                    acheteur="",
                )
                crm_flux.noter(
                    db,
                    proprio,
                    cle,
                    f["modele"],
                    f"Retour physique et remboursement total de {euros(achat['prix_vente'])}. Vente annulée.",
                )

        aid = f["origine"].removeprefix("article")
        if aid and (not aid.isdigit() or int(aid) > 9223372036854775807):
            raise ValueError("Annonce incorrecte")
        if sid and cible:
            if aid and achat["annonce_id"] and int(aid) != achat["annonce_id"]:
                raise ValueError("Cet achat vient d’une autre annonce : enregistre un autre exemplaire.")
            deja = (achat["note"] or "").strip()
            if deja and deja not in f["note"]:
                f["note"] = "\n".join(filter(None, [f["note"], deja]))[:2000]
        if (
            aid
            and db.execute(
                "SELECT 1 FROM suivi WHERE annonce_id=? AND user_id=? AND id!=? AND lot_id IS NULL",
                (aid, proprio, sid or -1),
            ).fetchone()
        ):
            raise ValueError("Annonce déjà en stock")
        if statut not in ("Piste", "Écarté"):
            if not sid:
                sid = db.execute(
                    "INSERT INTO suivi(user_id,achete_le,quantite,annonce_id) VALUES(?,?,1,?)",
                    (proprio, maintenant, aid or None),
                ).lastrowid
            vendu = statut == "Vendu"
            db.execute(
                """UPDATE suivi SET modele=?,stockage=?,prix_achat=?,pieces=?,note=?,prix_vente=?,frais_vente=?,taux=?,
                        vendu_le=CASE WHEN ? THEN coalesce(vendu_le,?) ELSE NULL END,
                        annonce_id=coalesce(annonce_id,?) WHERE id=? AND user_id=?""",
                (
                    f["modele"],
                    int(f["stockage"]) if f["stockage"] else None,
                    round(
                        f["achat"]
                        + f["port"]
                        + f["protection"]
                        - f.get("recu_vendeur", 0),
                        2,
                    ),
                    f["pieces"],
                    f["note"],
                    f["vente"] if vendu else None,
                    f["total_frais"] if vendu else 0,
                    f["taux"] if vendu else None,
                    vendu,
                    maintenant,
                    aid or None,
                    sid,
                    proprio,
                ),
            )
        if images:
            n = db.execute(
                "SELECT count(*) FROM crm_photo WHERE ref=? AND proprietaire=?",
                (cle, proprio),
            ).fetchone()[0]
            if n + len(images) > 8:
                raise ValueError("Maximum huit photos par fiche")
            db.executemany(
                "INSERT INTO crm_photo(ref,proprietaire,mime,contenu) VALUES(?,?,?,?)",
                [(cle, proprio, mime, raw) for mime, raw in images],
            )
        crm_flux.lier(db, proprio, cle, f["origine"])
        db.execute(
            "DELETE FROM crm_liens WHERE proprietaire=? AND ref=? AND source LIKE 'brouillon%'",
            (proprio, cle),
        )
        crm_flux.lier(db, proprio, cle, f["brouillon"])
        ancien = json.loads(ligne["contenu"]) if ligne else {}
        # Date d'entrée dans l'étape : sert aux rappels du tableau de bord.
        f["depuis"] = (
            ancien.get("depuis") or ligne["cree"]
            if ligne and ancien.get("statut") == statut
            else maintenant
        )
        differences = [
            changement(k, ancien.get(k), f[k])
            for k in SUIVIS
            if f[k] != ancien.get(k) and (f[k] or ancien.get(k))
        ]
        crm_flux.noter(
            db,
            proprio,
            cle,
            f["modele"],
            " · ".join(differences) or "Fiche mise à jour",
        )
        contenu = json.dumps(f, ensure_ascii=False)
        if ligne:
            db.execute(
                "UPDATE crm_fiche SET version=version+1,contenu=?,suivi_id=? WHERE id=? AND proprietaire=?",
                (contenu, sid, cle, proprio),
            )
        else:
            db.execute(
                "INSERT INTO crm_fiche VALUES(?,?,?,1,?,?)",
                (cle, proprio, sid, contenu, maintenant),
            )
    return cle


def vendre_lot(base, proprio, data):
    ident = str(data.get("id", ""))
    if not ident.startswith("s") or not ident[1:].isdigit():
        raise ValueError("Lot non reconnu")
    sid = int(ident[1:])
    n = int(data["n"])
    prix = montant(data["prix"]) / 100
    frais, taux = frais_vente(base, prix, data.get("frais", 0))
    with base.cnx() as db:
        db.execute("BEGIN IMMEDIATE")
        r = db.execute(
            "SELECT * FROM suivi WHERE id=? AND user_id=? AND prix_vente IS NULL",
            (sid, proprio),
        ).fetchone()
        if (
            not r
            or r["quantite"] != data["avant"]
            or data.get("empreinte", empreinte(r)) != empreinte(r)
            or not 1 <= n <= r["quantite"]
            or db.execute("SELECT 1 FROM crm_fiche WHERE suivi_id=?", (sid,)).fetchone()
        ):
            raise ValueError("Quantité incorrecte ou lot modifié. Actualise le stock.")
        crm_flux.noter(
            db,
            proprio,
            ident,
            r["modele"],
            f"Vente de {n} sur {r['quantite']} pour {euros(prix)}, frais {euros(frais)}",
        )
        if n == r["quantite"]:
            db.execute(
                "UPDATE suivi SET prix_vente=?, frais_vente=?, taux=?, vendu_le=? WHERE id=?",
                (prix, frais, taux, time.time(), sid),
            )
        else:
            part = round(r["prix_achat"] * n / r["quantite"], 2)
            pieces = round((r["pieces"] or 0) * n / r["quantite"], 2)
            db.execute(
                """INSERT INTO suivi (user_id,annonce_id,modele,stockage,prix_achat,pieces,achete_le,prix_vente,frais_vente,taux,vendu_le,note,quantite,lot_id)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    proprio,
                    r["annonce_id"],
                    f"{r['modele']} ({n} sur {r['quantite']})",
                    r["stockage"],
                    part,
                    pieces,
                    r["achete_le"],
                    prix,
                    frais,
                    taux,
                    time.time(),
                    r["note"],
                    n,
                    sid,
                ),
            )
            db.execute(
                "UPDATE suivi SET quantite=quantite-?,prix_achat=round(prix_achat-?,2),pieces=round(coalesce(pieces,0)-?,2) WHERE id=?",
                (n, part, pieces, sid),
            )


def frais_discord(db, user_id, sid, prix, frais, sans_fiche):
    r = db.execute(
        "SELECT * FROM crm_fiche WHERE suivi_id=? AND proprietaire=?", (sid, user_id)
    ).fetchone()
    if not r:
        return sans_fiche
    f = json.loads(r["contenu"])
    f.update(statut="Vendu", vente=prix, frais=frais, publication="Vendue")
    f["total_frais"] = round(
        frais + f.get("boost", 0) + f.get("remboursement", 0) + calcul(f)["cotisation"],
        2,
    )
    db.execute(
        "UPDATE crm_fiche SET version=version+1,contenu=? WHERE id=?",
        (json.dumps(f, ensure_ascii=False), r["id"]),
    )
    crm_flux.noter(db, user_id, r["id"], f["modele"], f"Vente Discord : {euros(prix)}")
    return f["total_frais"]


def supprimer(base, proprio, data):
    with base.cnx() as db:
        db.execute("BEGIN IMMEDIATE")
        cle = data["id"]
        r = db.execute(
            "SELECT * FROM crm_fiche WHERE id=? AND proprietaire=?", (cle, proprio)
        ).fetchone()
        if not r or r["version"] != data["version"]:
            raise ValueError("Fiche absente ou modifiée")
        if r["suivi_id"]:
            achat = db.execute(
                "SELECT * FROM suivi WHERE id=? AND user_id=?", (r["suivi_id"], proprio)
            ).fetchone()
            if (
                not achat
                or data.get("empreinte") != empreinte(achat)
                or achat["quantite"] != 1
                or achat["lot_id"]
                or db.execute(
                    "SELECT 1 FROM suivi WHERE lot_id=?", (achat["id"],)
                ).fetchone()
            ):
                raise ValueError("Achat modifié ou lot")
            db.execute(
                "DELETE FROM suivi WHERE id=? AND user_id=?", (achat["id"], proprio)
            )
        else:
            # La fiche d'abord : son déclencheur copie le reste dans la corbeille.
            db.execute(
                "DELETE FROM crm_fiche WHERE id=? AND proprietaire=?", (cle, proprio)
            )
            for table in ("crm_photo", "crm_liens", "crm_journal"):
                db.execute(
                    f"DELETE FROM {table} WHERE proprietaire=? AND ref=?",
                    (proprio, cle),
                )
