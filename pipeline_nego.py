"""Pipeline CRM « Mes Négos » : suivi local des négociations préparées.

Lecture, statuts, relances J+1, verdict instantané de contre-offre et conversion
1 clic vers le stock CRM. Tout reste local : aucun message n'est envoyé sur
Vinted ou Leboncoin, aucun achat. Montants en centimes entiers. Écritures
SQLite sous BEGIN IMMEDIATE avec contrôle de version + empreinte.
"""
from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from assistant_nego import (
    PRIX_MAX_CTS,
    SUIVI_FICHIER,
    ErreurNego,
    _centimes_stricts,
    _decimal_en_centimes,
    _empreinte,
    calculer_plan_nego,
    euros_message,
    message_contient_fuite,
)

STATUTS_SUIVI = ("a_envoyer", "envoyee", "contre_offre", "acceptee", "refusee", "expiree")
LIBELLES_SUIVI = {
    "a_envoyer": "À envoyer",
    "envoyee": "Envoyée",
    "contre_offre": "Contre-offre reçue",
    "acceptee": "Acceptée",
    "refusee": "Refusée",
    "expiree": "Expirée",
}
STATUTS_ACTIFS = ("a_envoyer", "envoyee", "contre_offre")
STATUTS_RELANCABLES = ("envoyee", "contre_offre")
STATUTS_TERMINES = ("acceptee", "refusee", "expiree")
DELAI_RELANCE_S = 24 * 3600
# Contre-offre « légèrement au-dessus » : au plus 15 % au-dessus du plafond rentable.
ECART_CONTRE_PROPOSITION_PCT = 15

VERDICTS = {
    "accepter": "Accepter",
    "contre_proposer": "Contre-proposer",
    "abandonner": "Abandonner",
}


class ConflitNego(ErreurNego):
    """Version ou empreinte périmée : répondu 409."""

    code_http = 409


class IntrouvableNego(ErreurNego):
    code_http = 404


def _colonnes(db):
    return {r[1] for r in db.execute("PRAGMA table_info(nego_suivi)")}


def _assurer_schema(db):
    db.execute(
        """CREATE TABLE IF NOT EXISTS nego_suivi(
            id INTEGER PRIMARY KEY AUTOINCREMENT, cle TEXT UNIQUE, creation REAL,
            contenu TEXT, version INTEGER)"""
    )
    colonnes = _colonnes(db)
    if "maj" not in colonnes:
        db.execute("ALTER TABLE nego_suivi ADD COLUMN maj REAL")


def _statut_initial(fiche):
    statut = fiche.get("statut_suivi")
    return statut if statut in STATUTS_SUIVI else "a_envoyer"


def message_relance(fiche) -> str:
    """Relance polie prête à copier, sans aucune donnée interne."""
    objet = "votre annonce"
    texte = (
        f"Bonjour, je me permets de revenir vers vous au sujet de {objet}. "
        "Est-elle toujours disponible ? Ma proposition tient toujours si cela vous convient. "
        "Merci et bonne journée !"
    )
    if fiche.get("statut_suivi") == "contre_offre" or fiche.get("contre_offre_vendeur_centimes"):
        texte = (
            "Bonjour, merci pour votre retour sur votre annonce. "
            "Avez-vous pu réfléchir à ma dernière proposition ? "
            "Je reste disponible pour conclure rapidement. Merci et bonne journée !"
        )
    if message_contient_fuite(texte):
        texte = "Bonjour, je reviens vers vous au sujet de votre annonce. Est-elle toujours disponible ? Merci et bonne journée !"
    return texte


def _ligne_publique(ident, creation, maj, contenu, version, maintenant):
    try:
        fiche = json.loads(contenu)
    except ValueError:
        return None
    if not isinstance(fiche, dict):
        return None
    statut = _statut_initial(fiche)
    depuis = fiche.get("statut_depuis")
    if not isinstance(depuis, (int, float)) or isinstance(depuis, bool):
        depuis = maj if isinstance(maj, (int, float)) else creation
    depuis = float(depuis or creation or 0)
    relance = (
        statut in STATUTS_RELANCABLES
        and not fiche.get("archivee")
        and (maintenant - depuis) > DELAI_RELANCE_S
    )
    if fiche.get("archivee"):
        priorite = 3
    elif relance:
        priorite = 0
    elif statut in STATUTS_ACTIFS:
        priorite = 1
    else:
        priorite = 2
    sortie = dict(fiche)
    sortie.update(
        id=int(ident),
        creation=creation,
        version=int(version or 0),
        empreinte=_empreinte(contenu),
        statut_suivi=statut,
        statut_suivi_libelle=LIBELLES_SUIVI[statut],
        statut_depuis=depuis,
        archivee=bool(fiche.get("archivee")),
        relance_conseillee=bool(relance),
        message_relance=message_relance(dict(fiche, statut_suivi=statut)) if statut in STATUTS_ACTIFS else "",
        priorite=priorite,
        heures_depuis_statut=round(max(0.0, maintenant - depuis) / 3600, 1),
        stock_id=fiche.get("stock_id"),
        converti=bool(fiche.get("stock_id")),
    )
    return sortie


def _lire_lignes(db, maintenant):
    lignes = []
    for ident, creation, maj, contenu, version in db.execute(
        "SELECT id, creation, maj, contenu, version FROM nego_suivi ORDER BY id"
    ):
        x = _ligne_publique(ident, creation, maj, contenu, version, maintenant)
        if x is not None:
            lignes.append(x)
    return lignes


def _compteurs(lignes):
    visibles = [x for x in lignes if not x["archivee"]]
    return dict(
        actives=sum(1 for x in visibles if x["statut_suivi"] in STATUTS_ACTIFS),
        a_relancer=sum(1 for x in visibles if x["relance_conseillee"]),
        acceptees=sum(1 for x in visibles if x["statut_suivi"] == "acceptee"),
        terminees=sum(1 for x in visibles if x["statut_suivi"] in STATUTS_TERMINES),
        total=len(visibles),
    )


def lister_suivi(root, *, inclure_archivees=False, maintenant=None) -> dict:
    """Liste des négos triées : à relancer, puis actives, puis terminées."""
    root = Path(root)
    maintenant = time.time() if maintenant is None else float(maintenant)
    chemin = root / SUIVI_FICHIER
    if not chemin.is_file():
        return dict(ok=True, negos=[], compteurs=_compteurs([]), statuts=list(STATUTS_SUIVI),
                    libelles=dict(LIBELLES_SUIVI), envoi_automatique=False)
    with closing(sqlite3.connect(chemin, timeout=3)) as db, db:
        _assurer_schema(db)
        lignes = _lire_lignes(db, maintenant)
    compteurs = _compteurs(lignes)
    if not inclure_archivees:
        lignes = [x for x in lignes if not x["archivee"]]
    lignes.sort(key=lambda x: (x["priorite"], -float(x["statut_depuis"] or 0), -x["id"]))
    for x in lignes:
        if x.get("contre_offre_vendeur_centimes"):
            try:
                x["verdict_contre_offre"] = evaluer_contre_offre(
                    _plan_fiche(x, root), int(x["contre_offre_vendeur_centimes"])
                )
            except Exception:
                x["verdict_contre_offre"] = None
    return dict(ok=True, negos=lignes, compteurs=compteurs, statuts=list(STATUTS_SUIVI),
                libelles=dict(LIBELLES_SUIVI), envoi_automatique=False)


def _ident(valeur) -> int:
    try:
        ident = int(str(valeur))
    except (TypeError, ValueError):
        raise IntrouvableNego("Négociation introuvable")
    if ident <= 0:
        raise IntrouvableNego("Négociation introuvable")
    return ident


def _charger_verrou(db, ident):
    ligne = db.execute(
        "SELECT id, creation, maj, contenu, version FROM nego_suivi WHERE id=?", (ident,)
    ).fetchone()
    if not ligne:
        raise IntrouvableNego("Négociation introuvable")
    return ligne


def _verifier_version(data, contenu, version):
    if not isinstance(data, dict):
        raise ErreurNego("Corps JSON attendu")
    if "version" not in data or "empreinte" not in data:
        raise ErreurNego("version et empreinte requises")
    v = data["version"]
    if isinstance(v, bool) or not isinstance(v, int):
        raise ErreurNego("version doit être un entier")
    emp = data["empreinte"]
    if not isinstance(emp, str):
        raise ErreurNego("empreinte invalide")
    if v != int(version or 0) or emp != _empreinte(contenu):
        raise ConflitNego("Négociation modifiée entre-temps : recharge la liste")


def _montant_contre_offre(data):
    if data.get("contre_offre_vendeur_centimes") not in (None, ""):
        return _centimes_stricts(data["contre_offre_vendeur_centimes"], "contre_offre_vendeur_centimes", mini=1)
    if data.get("contre_offre_vendeur_euros") not in (None, ""):
        cts = _decimal_en_centimes(data["contre_offre_vendeur_euros"], "contre-offre vendeur")
        if not 0 < cts <= PRIX_MAX_CTS:
            raise ErreurNego("contre-offre vendeur hors limites")
        return cts
    return None


_CHAMPS_PATCH = {
    "version", "empreinte", "statut", "statut_suivi",
    "contre_offre_vendeur_centimes", "contre_offre_vendeur_euros",
    "archiver", "supprimer",
}


def _plan_fiche(fiche, root):
    kwargs = dict(
        prix_annonce_centimes=int(fiche.get("prix_annonce_centimes") or 0),
        plateforme=fiche.get("plateforme") or "vinted",
        niche=fiche.get("type_annonce") if fiche.get("type_annonce") in ("ddr4", "ddr5", "iphone") else None,
        root=root,
    )
    return calculer_plan_nego(str(fiche.get("titre") or ""), str(fiche.get("description") or ""), **kwargs)


def _reponse_ligne(db, ident, maintenant, root):
    lignes = [x for x in _lire_lignes(db, maintenant) if x["id"] == ident]
    toutes = _lire_lignes(db, maintenant)
    nego = lignes[0] if lignes else None
    if nego is not None and nego.get("contre_offre_vendeur_centimes"):
        try:
            nego["verdict_contre_offre"] = evaluer_contre_offre(
                _plan_fiche(nego, root), int(nego["contre_offre_vendeur_centimes"])
            )
        except ErreurNego:
            nego["verdict_contre_offre"] = None
    return dict(ok=True, nego=nego, compteurs=_compteurs(toutes), envoi_automatique=False)


def modifier_suivi(root, ident, data, maintenant=None) -> dict:
    """Change le statut, enregistre une contre-offre, archive ou supprime."""
    root = Path(root)
    ident = _ident(ident)
    maintenant = time.time() if maintenant is None else float(maintenant)
    if not isinstance(data, dict):
        raise ErreurNego("Corps JSON attendu")
    inconnus = sorted(str(k) for k in set(data) - _CHAMPS_PATCH)
    if inconnus:
        raise ErreurNego("Champ inconnu : " + ", ".join(x[:30] for x in inconnus[:3]))
    chemin = root / SUIVI_FICHIER
    if not chemin.is_file():
        raise IntrouvableNego("Négociation introuvable")
    with closing(sqlite3.connect(chemin, timeout=5)) as db:
        db.isolation_level = None
        _assurer_schema(db)
        db.execute("BEGIN IMMEDIATE")
        try:
            _, _, _, contenu, version = _charger_verrou(db, ident)
            _verifier_version(data, contenu, version)
            fiche = json.loads(contenu)
            if data.get("supprimer") is True:
                db.execute("DELETE FROM nego_suivi WHERE id=?", (ident,))
                db.execute("COMMIT")
                return dict(ok=True, supprime=True, id=ident, envoi_automatique=False)
            change = False
            statut = data.get("statut", data.get("statut_suivi"))
            contre = _montant_contre_offre(data)
            if statut is not None:
                if not isinstance(statut, str) or statut not in STATUTS_SUIVI:
                    raise ErreurNego("statut inconnu")
            if contre is not None:
                fiche["contre_offre_vendeur_centimes"] = int(contre)
                if statut is None and _statut_initial(fiche) in ("a_envoyer", "envoyee", "contre_offre"):
                    statut = "contre_offre"
                change = True
            if statut is not None and statut != _statut_initial(fiche):
                fiche["statut_suivi"] = statut
                fiche["statut_depuis"] = maintenant
                change = True
            elif statut is not None:
                fiche["statut_suivi"] = statut
            if "archiver" in data:
                if not isinstance(data["archiver"], bool):
                    raise ErreurNego("archiver doit être vrai ou faux")
                fiche["archivee"] = data["archiver"]
                change = True
            if not change and statut is None:
                raise ErreurNego("Aucune modification demandée")
            nouveau = json.dumps(fiche, ensure_ascii=False, sort_keys=True)
            db.execute(
                "UPDATE nego_suivi SET contenu=?, version=?, maj=? WHERE id=?",
                (nouveau, int(version or 0) + 1, maintenant, ident),
            )
            reponse = _reponse_ligne(db, ident, maintenant, root)
            db.execute("COMMIT")
            return reponse
        except Exception:
            db.execute("ROLLBACK")
            raise


def evaluer_contre_offre(plan: dict, prix_vendeur_centimes: int) -> dict:
    """Verdict instantané quand le vendeur répond avec un prix X."""
    prix = _centimes_stricts(prix_vendeur_centimes, "contre_offre_vendeur_centimes", mini=1)
    if not isinstance(plan, dict) or not plan.get("faisable"):
        message = (
            "Bonjour, merci pour votre réponse. Je vais finalement passer mon tour. Bonne journée !"
        )
        return dict(
            verdict="abandonner", verdict_libelle=VERDICTS["abandonner"],
            contre_offre_vendeur_centimes=prix, prix_max_rentable_centimes=None,
            contre_proposition_centimes=None, marge_nette_au_prix_vendeur_centimes=None,
            message=message, envoi_automatique=False,
        )
    plafond = int(plan["prix_max_rentable_centimes"])
    budget = int(plan.get("budget_max_centimes") or 0)
    pieces = int(plan.get("cout_pieces_centimes") or 0)
    plateforme = plan.get("plateforme") or "vinted"
    from diagnostic_reparation import estimer_frais_cts

    frais = estimer_frais_cts(prix, plateforme)
    # Marge nette = revente − prix − frais − pièces − URSSAF. La revente et
    # l'URSSAF ne sont pas exposées : on les retrouve depuis la marge au plafond.
    frais_plafond = int(plan.get("frais_plafond_centimes") or 0)
    marge_plafond = int(plan.get("marge_plafond_centimes") or 0)
    base_nette = marge_plafond + plafond + frais_plafond + pieces  # = revente − URSSAF
    marge = base_nette - prix - frais - pieces
    cout_total = prix + frais + pieces
    proposition = None
    if prix <= plafond:
        verdict = "accepter"
        montant = euros_message(prix)
        message = (
            f"Bonjour, merci pour votre retour. C'est d'accord pour {montant} €. "
            "Je peux conclure rapidement. Bonne journée !"
        )
    elif (
        (prix - plafond) * 100 <= plafond * ECART_CONTRE_PROPOSITION_PCT
        and cout_total <= budget
    ):
        verdict = "contre_proposer"
        proposition = plafond
        message = (
            f"Bonjour, merci pour votre proposition. De mon côté, je peux monter jusqu'à "
            f"{euros_message(proposition)} €, paiement rapide. Est-ce que cela vous irait ? Merci !"
        )
    else:
        verdict = "abandonner"
        message = (
            "Bonjour, merci pour votre réponse. Ce prix ne me convient malheureusement pas, "
            "je vais passer mon tour. Bonne journée !"
        )
    if message_contient_fuite(message):
        message = "Bonjour, merci pour votre réponse. Bonne journée !"
    return dict(
        verdict=verdict,
        verdict_libelle=VERDICTS[verdict],
        contre_offre_vendeur_centimes=prix,
        prix_max_rentable_centimes=plafond,
        contre_proposition_centimes=proposition,
        marge_nette_au_prix_vendeur_centimes=int(marge),
        cout_total_au_prix_vendeur_centimes=int(cout_total),
        message=message,
        envoi_automatique=False,
    )


def verdict_depuis_payload(data, root=None, cfg=None):
    """POST /api/nego/calculer avec une contre-offre vendeur : plan + verdict."""
    from assistant_nego import payload_calculer

    corps = dict(data)
    brut_cts = corps.pop("contre_offre_vendeur_centimes", None)
    brut_eur = corps.pop("contre_offre_vendeur_euros", None)
    plan = payload_calculer(corps, root=root, cfg=cfg)
    if brut_cts not in (None, ""):
        prix = _centimes_stricts(brut_cts, "contre_offre_vendeur_centimes", mini=1)
    elif brut_eur not in (None, ""):
        prix = _decimal_en_centimes(brut_eur, "contre-offre vendeur")
        if not 0 < prix <= PRIX_MAX_CTS:
            raise ErreurNego("contre-offre vendeur hors limites")
    else:
        return plan
    plan["verdict_contre_offre"] = evaluer_contre_offre(plan, prix)
    return plan


def convertir_en_stock(root, ident, data, maintenant=None) -> dict:
    """Crée l'entrée de stock au prix négocié, une seule fois par négociation."""
    import crm

    root = Path(root)
    ident = _ident(ident)
    maintenant = time.time() if maintenant is None else float(maintenant)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ErreurNego("Corps JSON attendu")
    inconnus = sorted(str(k) for k in set(data) - {"version", "empreinte", "prix_convenu_centimes", "prix_convenu_euros"})
    if inconnus:
        raise ErreurNego("Champ inconnu : " + ", ".join(x[:30] for x in inconnus[:3]))
    chemin = root / SUIVI_FICHIER
    if not chemin.is_file():
        raise IntrouvableNego("Négociation introuvable")
    with closing(sqlite3.connect(chemin, timeout=5)) as db:
        db.isolation_level = None
        _assurer_schema(db)
        db.execute("BEGIN IMMEDIATE")
        try:
            _, _, _, contenu, version = _charger_verrou(db, ident)
            fiche = json.loads(contenu)
            existant = fiche.get("stock_id")
            if existant:
                presents = {int(d["id"]) for d in crm.lister_inventaire(root)}
                if int(existant) in presents:
                    db.execute("COMMIT")
                    return dict(ok=True, deja_converti=True, stock_id=int(existant), id=ident,
                                envoi_automatique=False)
            if _statut_initial(fiche) != "acceptee":
                raise ErreurNego("Seule une négociation acceptée peut être ajoutée au stock")
            if "version" in data or "empreinte" in data:
                _verifier_version(data, contenu, version)
            prix = None
            if data.get("prix_convenu_centimes") not in (None, ""):
                prix = _centimes_stricts(data["prix_convenu_centimes"], "prix_convenu_centimes", mini=1)
            elif data.get("prix_convenu_euros") not in (None, ""):
                prix = _decimal_en_centimes(data["prix_convenu_euros"], "prix convenu")
            elif fiche.get("contre_offre_vendeur_centimes"):
                contre = int(fiche["contre_offre_vendeur_centimes"])
                plafond = fiche.get("contre_offre_max_centimes")
                prix = min(contre, int(plafond)) if plafond else contre
            else:
                prix = int(fiche.get("offre_ouverture_centimes") or fiche.get("prix_annonce_centimes") or 0)
            if not prix or prix <= 0:
                raise ErreurNego("Prix négocié introuvable")
            url = str(fiche.get("url") or "")
            if url:
                for d in crm.lister_inventaire(root):
                    if str(d.get("url") or "") == url:
                        fiche["stock_id"] = int(d["id"])
                        nouveau = json.dumps(fiche, ensure_ascii=False, sort_keys=True)
                        db.execute(
                            "UPDATE nego_suivi SET contenu=?, version=?, maj=? WHERE id=?",
                            (nouveau, int(version or 0) + 1, maintenant, ident),
                        )
                        db.execute("COMMIT")
                        return dict(ok=True, deja_converti=True, stock_id=int(d["id"]), id=ident,
                                    envoi_automatique=False)
            type_annonce = fiche.get("type_annonce")
            niche = type_annonce if type_annonce in ("ddr4", "ddr5", "iphone") else "iphone"
            pieces = 0
            try:
                plan = _plan_fiche(fiche, root)
                pieces = int(plan.get("cout_pieces_centimes") or 0)
            except Exception:
                pieces = 0
            deal = crm.ajouter_inventaire(root, dict(
                niche=niche,
                titre=str(fiche.get("titre") or "Annonce négociée")[:250],
                url=url,
                prix_achat_cts=int(prix),
                cout_reparation_cts=pieces if niche == "iphone" else 0,
                statut="achete",
                notes=f"Ajouté depuis la négociation n°{ident} (prix négocié).",
            ))
            fiche["stock_id"] = int(deal["id"])
            fiche["prix_convenu_centimes"] = int(prix)
            nouveau = json.dumps(fiche, ensure_ascii=False, sort_keys=True)
            db.execute(
                "UPDATE nego_suivi SET contenu=?, version=?, maj=? WHERE id=?",
                (nouveau, int(version or 0) + 1, maintenant, ident),
            )
            db.execute("COMMIT")
            return dict(ok=True, deja_converti=False, stock_id=int(deal["id"]), id=ident,
                        prix_achat_centimes=int(prix), deal=deal, envoi_automatique=False)
        except Exception:
            try:
                db.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise


def resume_negos(root, maintenant=None) -> dict:
    """Résumé lecture seule pour /bilan. Tolérant si la base n'existe pas."""
    try:
        data = lister_suivi(root, maintenant=maintenant)
    except Exception:
        return dict(disponible=False, actives=0, a_relancer=0, meilleure=None)
    c = data["compteurs"]
    meilleure = None
    candidates = [
        x for x in data["negos"]
        if not x["archivee"] and x["statut_suivi"] in STATUTS_ACTIFS
    ]
    if candidates:
        def gain(x):
            plafond = x.get("contre_offre_max_centimes") or 0
            offre = x.get("offre_ouverture_centimes") or 0
            return int(plafond) - int(offre)
        best = max(candidates, key=lambda x: (gain(x), -x["id"]))
        meilleure = dict(
            titre=str(best.get("titre") or "Annonce")[:120],
            plateforme=best.get("plateforme") or "vinted",
            statut_suivi=best["statut_suivi"],
            prix_annonce_centimes=int(best.get("prix_annonce_centimes") or 0),
            offre_ouverture_centimes=int(best.get("offre_ouverture_centimes") or 0),
            relance_conseillee=bool(best["relance_conseillee"]),
        )
    return dict(disponible=True, actives=int(c["actives"]), a_relancer=int(c["a_relancer"]),
                acceptees=int(c["acceptees"]), meilleure=meilleure)


def texte_resume_negos(resume) -> str:
    r = dict(resume or {})
    if not r.get("disponible", True):
        return "Suivi des négos indisponible."
    lignes = [
        f"Actives · **{int(r.get('actives') or 0)}**",
        f"À relancer (> 24 h) · **{int(r.get('a_relancer') or 0)}**",
    ]
    best = r.get("meilleure")
    if best:
        plat = "Leboncoin" if best.get("plateforme") == "leboncoin" else "Vinted"
        titre = str(best.get("titre") or "Annonce").replace("*", "").replace("`", "")[:100]
        lignes.append(
            f"Meilleure en cours · {titre} · {plat} · offre {euros_message(best.get('offre_ouverture_centimes') or 0)} €"
        )
    else:
        lignes.append("Aucune négo en cours.")
    return "\n".join(lignes)[:1024]
