"""Choisit les fichiers de test d'un lot, équilibrés par durée, puis lance pytest."""
import os
import subprocess
import sys
from pathlib import Path

# Durées en secondes, relevées sur la CI Windows et, pour les fichiers lents, en local.
# Un fichier absent vaut sa taille : les petits fichiers restent groupés.
DUREES = {
    "test_brouillon_edge.py": 240,
    "tests/test_fiabilite_revente_stock.py": 120,
    "tests/test_ecrans_edge.py": 90,
    "test_vinted_edge.py": 60,
    "test_non_regression_windows.py": 30,
    "tests/test_demarrage_reel_windows.py": 30,
    "tests/test_checkout_direct.py": 20,
    "tests/test_acces_distant.py": 15,
}

SKIP = {"sources", ".git", ".venv", "venv", "__pycache__"}


def fichiers():
    return sorted(
        p for p in Path(".").rglob("test_*.py")
        if not any(part in SKIP for part in p.parts)
    )


def poids(fichier):
    nom = fichier.as_posix()
    if nom in DUREES:
        return DUREES[nom]
    return max(1, fichier.stat().st_size // 2000)


def lots(total):
    charges = [0] * total
    groupes = [[] for _ in range(total)]
    for fichier in sorted(fichiers(), key=poids, reverse=True):
        i = min(range(total), key=charges.__getitem__)
        groupes[i].append(fichier.as_posix())
        charges[i] += poids(fichier)
    return groupes, charges


def main():
    shard = int(os.environ["SHARD"])
    total = int(os.environ["LOTS"])
    groupes, charges = lots(total)
    choisis = groupes[shard - 1]
    print(f"lot {shard}/{total}: {len(choisis)} fichiers, poids {charges[shard - 1]}")
    if not choisis:
        sys.exit("lot vide")
    cmd = [sys.executable, "-m", "pytest", "-q", *choisis]
    filtre = os.environ.get("FILTRE")
    if filtre:
        cmd.extend(["-k", filtre])
    raise SystemExit(subprocess.call(cmd))


if __name__ == "__main__":
    main()
