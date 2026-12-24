"""Empêche deux processus Discord de répondre au même bouton sur Windows."""
import msvcrt
from searcher import ROOT

def reserver(root):
    file = (ROOT / "discord.lock").open("a+b")
    try:
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        file.close()
        raise SystemExit("Un service Discord est déjà actif. Arrête les panneaux avant de changer de mode.")
    return file
