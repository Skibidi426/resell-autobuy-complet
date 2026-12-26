# -*- coding: utf-8 -*-
"""Suivi des ventes expédiées : colis à expédier, en transit, livrés, encaissés.

Vinted / Leboncoin gardent l'argent de l'acheteur jusqu'à la livraison puis le
virement : une vente suivie (statut_expedition a_expedier, en_transit ou livre)
est du cash en transit, pas encore du cash libre. Une vente historique sans
statut_expedition (NULL, vide) ou marquée encaisse reste comptée comme encaissée.

Colonnes additives sur inventaire (crm.COLONNES). Montants en centimes entiers.
Aucun achat, aucun message envoyé, aucun appel réseau.
"""
from __future__ import annotations

import sqlite3
import time
from datetime import datetime
from pathlib import Path

import crm

STATUTS_EXPEDITION = ("a_expedier", "en_transit", "livre", "encaisse")
EN_TRANSIT = ("a_expedier", "en_transit", "livre")
LIBELLES = {
    "a_expedier": "À expédier",
    "en_transit": "En transit",
    "livre": "Livré",
    "encaisse": "Encaissé",
}
JOURS_AVANT_EXPEDITION_URGENTE = 2
JOURS_AVANT_ENCAISSEMENT_ATTENDU = 3
JOURS_VENTE_RECENTE = 30
NUMERO_SUIVI_MAX = 64

COLONNES_SUIVI = {
    "statut_expedition": "TEXT",
    "expedie_le": "TEXT",
    "livre_le": "TEXT",
    "encaisse_le": "TEXT",
    "numero_suivi": "TEXT",
}


def _erreur(message, code):
    exc = ValueError(message)
    exc.code_http = code
    return exc


def colonnes(conn):
    try:
        return {r[1] for r in conn.execute("PRAGMA table_info(inventaire)")}
    except sqlite3.Error:
        return set()


def assurer_colonnes(conn):
    """Ajoute les colonnes de suivi si elles manquent (additif, jamais de réécriture)."""
    presentes = colonnes(conn)
    if not presentes:
        return False
    for nom, typ in COLONNES_SUIVI.items():
        if nom not in presentes:
            try:
                conn.execute(f"ALTER TABLE inventaire ADD COLUMN {nom} {typ}")
            except sqlite3.OperationalError as exc:
                if "duplicate column" not in str(exc).lower():
                    raise
    return True


def statut_effectif(item):
    """Statut de suivi d'une vente ; NULL, vide ou inconnu = encaissé (ventes historiques)."""
    brut = str(item.get("statut_expedition") or "").strip().lower()
    return brut if brut in EN_TRANSIT else "encaisse"


def _lignes(conn):
    ancien = conn.row_factory
    try:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute("SELECT * FROM inventaire ORDER BY id")]
    finally:
        conn.row_factory = ancien


def _une(conn, ident):
    ancien = conn.row_factory
    try:
        conn.row_factory = sqlite3.Row
        ligne = conn.execute("SELECT * FROM inventaire WHERE id=?", (ident,)).fetchone()
        return dict(ligne) if ligne is not None else None
    finally:
        conn.row_factory = ancien


def _instant(valeur):
    """Horodatage (secondes) depuis un REAL ou un texte ISO ; None si illisible."""
    if valeur in (None, "") or isinstance(valeur, bool):
        return None
    if isinstance(valeur, (int, float)):
        return float(valeur)
    texte = str(valeur).strip()
    try:
        return float(texte)
    except ValueError:
        pass
    try:
        return datetime.fromisoformat(texte).timestamp()
    except (ValueError, OSError, OverflowError):
        return None


def _iso(instant):
    return datetime.fromtimestamp(float(instant)).isoformat(timespec="seconds")


def _jours(depuis, maintenant):
    if depuis is None:
        return None
    return round(max(0.0, (maintenant - depuis) / 86400.0), 1)


def _montant(item):
    try:
        return int(item.get("prix_revente_reel_cts") or 0)
    except (TypeError, ValueError):
        return 0


def _fiche(item, maintenant):
    statut = statut_effectif(item)
    vendu_ts = _instant(item.get("vendu_at"))
    if vendu_ts is None:
        vendu_ts = _instant(item.get("updated_at"))
    alertes = []
    jours_livre = None
    if statut == "a_expedier" and vendu_ts is not None and maintenant - vendu_ts > JOURS_AVANT_EXPEDITION_URGENTE * 86400:
        jours = _jours(vendu_ts, maintenant)
        alertes.append(dict(
            type="a_expedier_urgent",
            niveau="rouge",
            item_id=item["id"],
            titre=item.get("titre") or "",
            jours=jours,
            texte=f"Colis à expédier depuis {int(jours)} j : risque d'annulation Vinted/Leboncoin.",
        ))
    if statut == "livre":
        reference = _instant(item.get("livre_le"))
        if reference is None:
            reference = _instant(item.get("updated_at"))
        jours_livre = _jours(reference, maintenant)
        if reference is not None and maintenant - reference > JOURS_AVANT_ENCAISSEMENT_ATTENDU * 86400:
            alertes.append(dict(
                type="encaissement_en_attente",
                niveau="orange",
                item_id=item["id"],
                titre=item.get("titre") or "",
                jours=jours_livre,
                texte=(
                    f"Livré depuis {int(jours_livre)} j sans encaissement : "
                    "pense à transférer le solde Vinted/Leboncoin vers ton compte."
                ),
            ))
    try:
        empreinte = crm.empreinte_deal(item)
    except Exception:
        empreinte = ""
    return dict(
        id=item["id"],
        titre=item.get("titre") or "",
        niche=item.get("niche") or "",
        plateforme_vente=str(item.get("plateforme_vente") or "").strip().lower(),
        montant_cts=_montant(item),
        statut_expedition=statut,
        statut_libelle=LIBELLES[statut],
        numero_suivi=str(item.get("numero_suivi") or ""),
        vendu_at=vendu_ts,
        expedie_le=item.get("expedie_le") or "",
        livre_le=item.get("livre_le") or "",
        encaisse_le=item.get("encaisse_le") or "",
        jours_depuis_vente=_jours(vendu_ts, maintenant),
        jours_depuis_livraison=jours_livre,
        version=int(item.get("version") or 0),
        empreinte=empreinte,
        alertes=alertes,
    )


def lister_ventes_suivi(conn, maintenant=None):
    """Ventes pas encore encaissées (a_expedier, en_transit, livre), totaux et alertes.

    ventes_a_suivre : ventes des 30 derniers jours encore sans suivi explicite, pour
    démarrer leur suivi d'un clic. Elles restent comptées comme encaissées.
    """
    maintenant = time.time() if maintenant is None else float(maintenant)
    vide = dict(
        ok=True, lecture_seule=True, ventes=[], ventes_a_suivre=[], alertes=[],
        montant_en_transit_cts=0, nb_a_expedier=0, nb_en_transit=0, nb_livres=0,
        nb_alertes=0, genere_at=maintenant,
    )
    if not colonnes(conn):
        return vide
    ventes, a_suivre, alertes = [], [], []
    total = 0
    compte = dict(a_expedier=0, en_transit=0, livre=0)
    for item in _lignes(conn):
        if item.get("statut") != "vendu":
            continue
        brut = str(item.get("statut_expedition") or "").strip().lower()
        statut = statut_effectif(item)
        if statut in EN_TRANSIT:
            fiche = _fiche(item, maintenant)
            ventes.append(fiche)
            alertes.extend(fiche["alertes"])
            compte[statut] += 1
            total += fiche["montant_cts"]
        elif brut == "" and item.get("prix_revente_reel_cts") not in (None, ""):
            vendu_ts = _instant(item.get("vendu_at"))
            if vendu_ts is None:
                vendu_ts = _instant(item.get("updated_at"))
            if vendu_ts is not None and maintenant - vendu_ts <= JOURS_VENTE_RECENTE * 86400:
                fiche = _fiche(item, maintenant)
                fiche["suivi_demarre"] = False
                a_suivre.append(fiche)
    ordre = {"a_expedier": 0, "en_transit": 1, "livre": 2}
    ventes.sort(key=lambda v: (ordre[v["statut_expedition"]], -(v["vendu_at"] or 0), v["id"]))
    a_suivre.sort(key=lambda v: (-(v["vendu_at"] or 0), v["id"]))
    return dict(
        ok=True,
        lecture_seule=True,
        ventes=ventes,
        ventes_a_suivre=a_suivre,
        alertes=alertes,
        montant_en_transit_cts=total,
        nb_a_expedier=compte["a_expedier"],
        nb_en_transit=compte["en_transit"],
        nb_livres=compte["livre"],
        nb_alertes=len(alertes),
        genere_at=maintenant,
    )


def _numero(valeur):
    if valeur is None:
        return None
    if not isinstance(valeur, str):
        raise _erreur("Numéro de suivi invalide", 400)
    texte = valeur.strip()
    if len(texte) > NUMERO_SUIVI_MAX:
        raise _erreur(f"Numéro de suivi trop long ({NUMERO_SUIVI_MAX} caractères max)", 400)
    if any(ord(c) < 32 for c in texte):
        raise _erreur("Numéro de suivi invalide", 400)
    return texte


def _controle_version(actuel, version, empreinte):
    if version not in (None, ""):
        if isinstance(version, bool):
            raise _erreur("Version invalide", 400)
        try:
            version = int(version)
        except (TypeError, ValueError):
            raise _erreur("Version invalide", 400)
        if version != int(actuel.get("version") or 0):
            raise _erreur("Vente modifiée entre-temps : recharge la liste puis recommence", 409)
    if empreinte not in (None, ""):
        if not isinstance(empreinte, str) or empreinte != crm.empreinte_deal(actuel):
            raise _erreur("Vente modifiée entre-temps : recharge la liste puis recommence", 409)


def maj_expedition(conn, item_id, statut, numero_suivi=None, version=None, empreinte=None, maintenant=None):
    """Change le statut d'expédition d'une vente, sous BEGIN IMMEDIATE.

    version + empreinte : contrôle optimiste, 409 si la fiche a changé.
    Renseigne expedie_le / livre_le / encaisse_le à la première arrivée à l'étape.
    """
    maintenant = time.time() if maintenant is None else float(maintenant)
    try:
        ident = int(str(item_id).strip())
    except (TypeError, ValueError):
        raise _erreur("Identifiant de vente invalide", 400)
    statut = str(statut or "").strip().lower()
    if statut not in STATUTS_EXPEDITION:
        raise _erreur("Statut d'expédition inconnu (a_expedier, en_transit, livre, encaisse)", 400)
    numero = _numero(numero_suivi)
    if conn.in_transaction:
        conn.commit()
    assurer_colonnes(conn)
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        actuel = _une(conn, ident)
        if actuel is None:
            raise _erreur("Vente introuvable", 404)
        if actuel.get("statut") != "vendu":
            raise _erreur("Seule une vente (article vendu) peut être suivie", 400)
        _controle_version(actuel, version, empreinte)
        quand = _iso(maintenant)
        rang = STATUTS_EXPEDITION.index(statut)
        champs = {"statut_expedition": statut}
        if numero is not None:
            champs["numero_suivi"] = numero
        champs["expedie_le"] = (actuel.get("expedie_le") or quand) if rang >= 1 else None
        champs["livre_le"] = (actuel.get("livre_le") or quand) if rang >= 2 else None
        champs["encaisse_le"] = (actuel.get("encaisse_le") or quand) if statut == "encaisse" else None
        champs["version"] = int(actuel.get("version") or 0) + 1
        conn.execute(
            "UPDATE inventaire SET " + ", ".join(c + "=?" for c in champs) + " WHERE id=?",
            [*champs.values(), ident],
        )
        apres = _une(conn, ident)
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except sqlite3.Error:
            pass
        raise
    return dict(ok=True, vente=_fiche(apres, maintenant))


def lire_suivi(root, maintenant=None):
    """GET /api/ventes/suivi. crm.database applique la migration additive si besoin."""
    if not (Path(root) / "crm.sqlite").is_file():
        conn = sqlite3.connect(":memory:")
        try:
            return lister_ventes_suivi(conn, maintenant)
        finally:
            conn.close()
    with crm.database(root) as db:
        if assurer_colonnes(db) and db.in_transaction:
            db.commit()
        return lister_ventes_suivi(db, maintenant)


def modifier_expedition(root, item_id, data, maintenant=None):
    """PATCH /api/ventes/<id>/expedition."""
    if not isinstance(data, dict):
        raise _erreur("Corps JSON attendu", 400)
    if "statut" not in data and "statut_expedition" not in data:
        raise _erreur("Statut d'expédition requis", 400)
    statut = data.get("statut", data.get("statut_expedition"))
    with crm.database(root) as db:
        return maj_expedition(
            db,
            item_id,
            statut,
            numero_suivi=data.get("numero_suivi"),
            version=data.get("version"),
            empreinte=data.get("empreinte"),
            maintenant=maintenant,
        )


def alertes_suivi(root, maintenant=None):
    """Alertes colis à expédier > 2 j et encaissement en attente > 3 j. [] si base absente."""
    if not (Path(root) / "crm.sqlite").is_file():
        return []
    try:
        return list(lire_suivi(root, maintenant).get("alertes") or [])
    except Exception:
        return []


def lignes_alertes_discord(alertes):
    """Lignes courtes pour le point du matin."""
    urgents = [a for a in alertes if a.get("type") == "a_expedier_urgent"]
    attentes = [a for a in alertes if a.get("type") == "encaissement_en_attente"]

    def noms(liste):
        vus = [
            str(a.get("titre") or "#" + str(a.get("item_id")))[:25] + f" ({int(a.get('jours') or 0)} j)"
            for a in liste[:3]
        ]
        texte = ", ".join(vus)
        if len(liste) > 3:
            texte += f" et {len(liste) - 3} autre(s)"
        return texte

    lignes = []
    if urgents:
        lignes.append(f"📮 {len(urgents)} colis à expédier depuis plus de 2 jours : {noms(urgents)}")
    if attentes:
        lignes.append(
            f"🏦 {len(attentes)} encaissement(s) en attente depuis plus de 3 jours après livraison : {noms(attentes)}"
        )
    return lignes

