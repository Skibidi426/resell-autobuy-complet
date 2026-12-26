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


if __name__ == "__main__":
    alertes = diagnostic(Path(__file__).resolve().parent / "local")
    print("\n".join(alertes) or "Services actifs et mode automatique réel déclaré.")
    print("Pilote, règles, session Vinted et paiement non vérifiés par cet outil.")
    raise SystemExit(int(bool(alertes)))
