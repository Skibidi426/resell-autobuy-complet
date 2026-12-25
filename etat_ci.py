"""État des tests GitHub de ``master``, pour prévenir dans le tableau.

``gh`` est déjà connecté sur le PC : aucun jeton n'est lu ni gardé ici. L'appel
part dans un fil à part, donc la route répond toujours tout de suite. Sans
``gh`` ou sans réseau, l'état reste « inconnu » et rien d'autre ne change.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

ICI = Path(__file__).resolve().parent
DUREE_CACHE_S = 600
DELAI_S = 20
_COMMANDE = ("run", "list", "--branch", "master", "--workflow", "tests.yml", "--event", "push",
             "--limit", "10", "--json", "status,conclusion,url,createdAt")
_ROUGES = {"failure", "timed_out", "startup_failure"}

_verrou = threading.Lock()
_cache = dict(etat="inconnu", en_cours=False, url="", date="", verifie_a=None)
_essai = None  # heure du dernier appel lancé, réussi ou non


def _interroger():
    gh = shutil.which("gh")
    if not gh:
        raise OSError("gh absent")
    r = subprocess.run(
        [gh, *_COMMANDE], cwd=ICI, capture_output=True, timeout=DELAI_S, check=True,
        stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        env=dict(os.environ, GH_PROMPT_DISABLED="1", GH_NO_UPDATE_NOTIFIER="1"),
    )
    executions = json.loads(r.stdout)
    if not isinstance(executions, list):
        raise ValueError("réponse inattendue de gh")  # sinon elle effacerait un état rouge
    return executions


def resumer(executions):
    """Dernier résultat connu ; une exécution annulée ne dit rien, on la saute."""
    en_cours = bool(executions) and executions[0].get("status") != "completed"
    for x in executions:
        conclusion = x.get("conclusion")
        if conclusion == "success" or conclusion in _ROUGES:
            url = str(x.get("url") or "")
            return dict(
                etat="vert" if conclusion == "success" else "rouge",
                en_cours=en_cours,
                url=url if url.startswith("https://github.com/") else "",
                date=str(x.get("createdAt") or ""),
            )
    return dict(etat="inconnu", en_cours=en_cours, url="", date="")


def _actualiser():
    try:
        neuf = dict(resumer(_interroger()), verifie_a=time.time())
    except Exception:
        return  # le dernier état connu reste affiché, avec son heure
    with _verrou:
        _cache.update(neuf)


def payload_ci():
    """Dernier état connu, sans attendre. Relance la lecture au plus toutes les 10 min."""
    global _essai
    with _verrou:
        maintenant = time.monotonic()
        perime = _essai is None or maintenant - _essai > DUREE_CACHE_S
        lancer = perime and not os.environ.get("AUTOBUY_SANS_CI")
        if lancer:
            _essai = maintenant
        etat = dict(_cache, ok=True)
    if lancer:
        threading.Thread(target=_actualiser, name="etat-ci", daemon=True).start()
    return etat
