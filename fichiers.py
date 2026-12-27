"""Fichiers partagés entre processus : petits JSON et schéma des bases SQLite.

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
    """Contenu du fichier. FileNotFoundError s'il manque, ValueError s'il est abîmé.

    Pendant un `replace` Windows, le fichier cible peut disparaître un instant
    alors que le `.tmp` est encore là : on réessaie au lieu de croire qu'il
    n'y a plus d'overlay (ce qui relâcherait les filtres)."""
    chemin = Path(chemin)
    tmp = chemin.with_name(chemin.name + ".tmp")

    def _lire():
        try:
            return chemin.read_text(encoding="utf-8")
        except FileNotFoundError:
            if tmp.is_file():
                raise PermissionError("remplacement en cours")
            raise

    return json.loads(_insister(_lire))


def ecrire_json(chemin, donnees, indent=None):
    """Remplace le fichier d'un seul coup : jamais de contenu à moitié écrit."""
    chemin = Path(chemin)
    tmp = chemin.with_name(chemin.name + ".tmp")
    tmp.write_text(json.dumps(donnees, ensure_ascii=False, indent=indent), encoding="utf-8")
    _insister(lambda: tmp.replace(chemin))


def preparer_schema(db, objets, colonnes=None):
    """Crée ce qui manque en UNE transaction, et n'écrit rien si tout est là.

    Hors transaction, SQLite valide sur le disque après chaque CREATE : sur un PC
    lent, la première ouverture dépassait les 5 s d'attente du tableau.
    `objets` : {nom: ordre CREATE … IF NOT EXISTS}, `colonnes` : {table: {colonne: type}}.
    """

    def manquants():
        presents = {r[0] for r in db.execute("SELECT name FROM sqlite_master")}
        ordres = [sql for nom, sql in objets.items() if nom not in presents]
        for table, voulues in (colonnes or {}).items():
            if table in presents:
                ont = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
                ordres += [f"ALTER TABLE {table} ADD COLUMN {c} {t}" for c, t in voulues.items() if c not in ont]
        return ordres

    if not manquants():
        return
    for essai in range(6):
        try:
            db.execute("BEGIN IMMEDIATE")
            break
        except Exception as exc:
            if "locked" not in str(exc).lower() or essai == 5:
                raise
            time.sleep(0.4 * (essai + 1))
    # Relu sous verrou : une autre ouverture a pu tout créer entre-temps.
    for ordre in manquants():
        db.execute(ordre)
    db.commit()
