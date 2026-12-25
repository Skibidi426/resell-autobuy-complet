"""Garde-fou CI : une PR Claude ne touche aucun fichier réservé à Grok Bot.

Périmètre réservé (voir HANDOFF.md) : tout chemin contenant « autobuy »,
« autocop » ou « multicompte », plus `achat.py`. Le garde-fou lui-même est
protégé : une PR Claude ne peut pas le modifier ni le supprimer.

Seules les branches `feat/claude-*` et `fix/claude-*` sont contrôlées ; les
PR de Grok Bot passent sans contrôle.

Usage : python garde_perimetre.py --branche <head_ref> --fichiers <pr_files.json>
où pr_files.json est la sortie de l'API GitHub « list pull request files »
(une liste, ou plusieurs listes concaténées par `gh api --paginate`).
"""
from __future__ import annotations

import argparse
import json
import re
import sys

BRANCHE_CLAUDE = re.compile(r"^(feat|fix)/claude-", re.IGNORECASE)
MOTS_RESERVES = ("autobuy", "autocop", "multicompte")
FICHIERS_RESERVES = frozenset({"achat.py"})
GARDE_FOU = frozenset(
    {
        ".github/workflows/garde-perimetre.yml",
        ".github/scripts/garde_perimetre.py",
    }
)


def est_branche_claude(branche):
    return bool(BRANCHE_CLAUDE.match(str(branche or "").strip()))


def motif_reserve(chemin):
    """Raison pour laquelle le chemin est réservé, sinon ''."""
    bas = str(chemin or "").replace("\\", "/").lower()
    for mot in MOTS_RESERVES:
        if mot in bas:
            return f"contient « {mot} »"
    if bas in FICHIERS_RESERVES:
        return "fichier du moteur d'achat"
    return ""


def violations(fichiers):
    """Liste (chemin, raison) des fichiers réservés touchés par la PR."""
    trouves = []
    for entree in fichiers or []:
        if not isinstance(entree, dict):
            continue
        statut = str(entree.get("status") or "")
        chemins = [entree.get("filename"), entree.get("previous_filename")]
        for chemin in [c for c in chemins if c]:
            raison = motif_reserve(chemin)
            if not raison and chemin in GARDE_FOU and statut != "added":
                raison = "garde-fou CI"
            if raison:
                trouves.append((chemin, raison))
    return list(dict.fromkeys(trouves))


def charger_fichiers(texte):
    """Accepte une liste JSON ou plusieurs listes concaténées (pagination)."""
    decodeur = json.JSONDecoder()
    texte = texte.strip()
    fichiers, pos = [], 0
    while pos < len(texte):
        bloc, fin = decodeur.raw_decode(texte, pos)
        fichiers.extend(bloc if isinstance(bloc, list) else [bloc])
        pos = fin
        while pos < len(texte) and texte[pos].isspace():
            pos += 1
    return fichiers


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--branche", required=True)
    parser.add_argument("--fichiers", required=True)
    args = parser.parse_args(argv)
    if not est_branche_claude(args.branche):
        print(f"Branche « {args.branche} » hors Claude : aucun contrôle de périmètre.")
        return 0
    with open(args.fichiers, encoding="utf-8") as fh:
        fichiers = charger_fichiers(fh.read())
    trouves = violations(fichiers)
    if not trouves:
        print(f"Périmètre respecté : {len(fichiers)} fichier(s), aucun fichier réservé.")
        return 0
    for chemin, raison in trouves:
        print(f"::error file={chemin}::Fichier réservé à Grok Bot ({raison}).")
    print(
        f"{len(trouves)} fichier(s) réservé(s) touché(s) par une PR Claude. "
        "Retirer ces changements ou les confier à Grok Bot (voir HANDOFF.md)."
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
