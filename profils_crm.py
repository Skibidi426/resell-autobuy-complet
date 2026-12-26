"""Profils locaux, sans identifiants de connexion ni bascule automatique."""
from contextlib import closing
from datetime import datetime
import re
import sqlite3
import time
from zoneinfo import ZoneInfo


def dossier(root, nom):
    if not isinstance(nom, str) or not re.fullmatch("[a-z][a-z0-9_-]{0,31}", nom):
        raise ValueError("Nom de profil invalide")
    base = root / "profils"
    cible = base / ("compte-" + nom)
    if base.resolve() != root.resolve() / "profils" or cible.resolve() != base.resolve() / cible.name:
        raise ValueError("Dossier de profil redirigé")
    return cible


def etat(root, nom, quota, *, reserver=False, signal=None):
    """Le quota vient de la configuration locale, jamais de la requête HTTP."""
    if type(quota) is not int or quota < 0 or signal not in (None, "ok", "pause", "ko"):
        raise ValueError("Paramètres de profil incorrects")
    chemin = dossier(root, nom)
    chemin.mkdir(parents=True, exist_ok=True)
    jour = datetime.now(ZoneInfo("Europe/Paris")).date().isoformat()
    with closing(sqlite3.connect(chemin / "activite.sqlite")) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS activite (
            id INTEGER PRIMARY KEY, jour TEXT, nombre INTEGER, statut TEXT, instant REAL,
            version INTEGER, empreinte TEXT)""")
        db.execute("INSERT OR IGNORE INTO activite VALUES(1,?,0,'pause',0,0,'')", (jour,))
        date, nombre, statut, instant, version, empreinte = db.execute(
            "SELECT jour,nombre,statut,instant,version,empreinte FROM activite WHERE id=1").fetchone()
        if date != jour:
            nombre = 0
        if signal:
            statut, instant = signal, time.time()
        sante = "ko" if statut == "ok" and time.time() - instant > 300 else statut
        if reserver:
            if sante != "ok" or nombre >= quota:
                raise ValueError("Profil indisponible ou quota atteint")
            nombre += 1
        if reserver or signal or date != jour:
            import uuid
            modif = db.execute("""UPDATE activite SET jour=?,nombre=?,statut=?,instant=?,
                version=version+1,empreinte=? WHERE id=1 AND version=? AND empreinte=?""",
                (jour, nombre, statut, instant, uuid.uuid4().hex, version, empreinte))
            if not modif.rowcount:
                raise ValueError("Profil modifié")
        return dict(nom=nom, quota=quota, utilise=nombre, sante=sante)


def bilan(root, cfg):
    profils = cfg.get("quotas_profils", {})
    return [etat(root, nom, quota) for nom, quota in profils.items()]
