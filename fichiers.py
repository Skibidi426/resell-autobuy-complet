"""Lecture et écriture de petits fichiers JSON partagés entre processus.

Sous Windows, remplacer un fichier pendant qu'un autre processus le lit échoue
(« Accès refusé ») et le lire pendant son remplacement aussi. Le Searcher relit
les réglages dix fois par seconde : on réessaie donc brièvement.
"""
import json
import time
from pathlib import Path

ESSAIS = 60


def _insister(action):
    for essai in range(ESSAIS):
        try:
            return action()
        except PermissionError:
            if essai == ESSAIS - 1:
                raise
            time.sleep(0.002 + 0.0005 * essai)


def lire_json(chemin):
    """Contenu du fichier. FileNotFoundError s'il manque, ValueError s'il est abîmé."""
    chemin = Path(chemin)
    return json.loads(_insister(lambda: chemin.read_text(encoding="utf-8")))


def ecrire_json(chemin, donnees, indent=None):
    """Remplace le fichier d'un seul coup : jamais de contenu à moitié écrit."""
    chemin = Path(chemin)
    tmp = chemin.with_name(chemin.name + ".tmp")
    tmp.write_text(json.dumps(donnees, ensure_ascii=False, indent=indent), encoding="utf-8")
    _insister(lambda: tmp.replace(chemin))
