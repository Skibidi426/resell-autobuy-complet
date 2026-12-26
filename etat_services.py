"""Diagnostic local du lanceur Discord. Exécuter python etat_services.py depuis le projet."""

import json
from http.client import HTTPConnection, HTTPException
from pathlib import Path


def lire(route):
    connexion = HTTPConnection("127.0.0.1", 47832, timeout=15)
    try:
        connexion.request("GET", route)
        reponse = connexion.getresponse()
        if reponse.status != 200:
            return {}
        objet = json.loads(reponse.read())
        return objet if isinstance(objet, dict) else {}
    except (OSError, HTTPException, ValueError):
        return {}
    finally:
        connexion.close()


def diagnostic(racine, consulter=lire):
    """Ne restitue ni annonces, ni identifiants, ni détails des erreurs."""
    alertes = [nom for nom in ("STOP", "PAUSE") if (racine / nom).exists()]
    etat = consulter("/etat/0")
    if not etat:
        return alertes + ["CRM inaccessible ou réponse invalide. Vérifier la console du lanceur."]
    if etat.get("parent_actif") is not True:
        alertes.append("Parent Discord absent ou non confirmé.")
    if etat.get("alive") is not True:
        alertes.append("Chercheur arrêté ou non confirmé.")
    sante = consulter("/api/systeme/sante")
    if sante.get("ok") is not True:
        return alertes + ["Santé des services indisponible."]
    if etat.get("dry") is not False or sante.get("dry_run") is not False:
        alertes.append("Mode réel non confirmé.")
    if sante.get("autocop") is not True:
        alertes.append("Achats automatiques désactivés ou non confirmés.")
    composants = sante.get("composants")
    for nom in ("discord", "searcher", "edge_recherche", "edge_achat"):
        fiche = composants.get(nom) if isinstance(composants, dict) else None
        if not isinstance(fiche, dict) or fiche.get("statut") != "ok":
            alertes.append(f"{nom} indisponible ou non confirmé.")
            continue
        age = fiche.get("age_s")
        if type(age) not in (int, float) or not 0 <= age <= 180:
            alertes.append(f"{nom} sans signal récent.")
    return alertes


def dernier_catalogue(sante):
    composants = sante.get("composants")
    fiche = composants.get("edge_recherche") if isinstance(composants, dict) else None
    if isinstance(fiche, dict) and fiche.get("statut") == "ok":
        extra = fiche.get("extra")
        champs = ("catalogue", "connus", "depots")
        if isinstance(extra, dict) and all(type(extra.get(c)) is int and extra[c] >= 0 for c in champs):
            return (f"Dernière passe, annonces extraites {extra['catalogue']}, "
                    f"déjà connues sans baisse {extra['connus']}, dépôts {extra['depots']}.")
    return "Volumes de la dernière passe indisponibles."


def activite(racine, maintenant):
    """Compte les imports et réservations des quinze dernières minutes en lecture seule."""
    import sqlite3
    from contextlib import closing

    from securite_vinted import charger_quota

    bilan = []
    alertes = []
    try:
        uri = (racine / "ram.sqlite").resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=2)) as db:
            fiches, decisions, reservations = db.execute(
                """SELECT COUNT(*),
                          COUNT(CASE WHEN json_extract(data, '$.decision_regle') = 'autocop'
                                     THEN 1 END),
                          (SELECT COUNT(*) FROM orders WHERE auto=1 AND ts BETWEEN ?1 AND ?2)
                   FROM events WHERE ts BETWEEN ?1 AND ?2""",
                (maintenant - 900, maintenant),
            ).fetchone()
        bilan.append(
            f"Sur 15 min, {fiches} fiches nouvelles ou modifiées, "
            f"{decisions} décisions automatiques à l’import, "
            f"{reservations} réservations automatiques. Paiement non confirmé."
        )
    except sqlite3.Error:
        alertes.append("Activité SQLite non vérifiable.")
    try:
        quota = charger_quota(racine, maintenant=maintenant)
        if quota["corrompu"]:
            alertes.append("Quota illisible.")
        else:
            bilan.append(f"{len(quota['tentatives'])} tentative(s) automatique(s) enregistrée(s) aujourd’hui.")
            if quota["pause_jusqu"] > maintenant:
                alertes.append("Pause temporaire du quota en cours.")
    except (OSError, ValueError, TypeError, OverflowError):
        alertes.append("Quota non vérifiable.")
    return bilan, alertes


if __name__ == "__main__":
    import time

    racine = Path(__file__).resolve().parent / "local"
    sante = lire("/api/systeme/sante")
    alertes = diagnostic(racine, lambda route: sante if route == "/api/systeme/sante" else lire(route))
    print(dernier_catalogue(sante))
    bilan, anomalies = activite(racine, time.time())
    print("\n".join(alertes) or "Services actifs et mode automatique réel déclaré.")
    for ligne in bilan + anomalies:
        print(ligne)
    print("Pilote, règles, session Vinted et paiement non vérifiés par cet outil.")
    raise SystemExit(int(bool(alertes or anomalies)))
