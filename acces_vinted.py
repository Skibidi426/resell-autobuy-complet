"""Un seul accès à Vinted à la fois : recherche, offre ou messagerie, même dans deux programmes différents."""
from __future__ import annotations

import asyncio
import os
import time
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

FICHIER = "acces_vinted.lock"
ATTENTE_S = 180  # une passe de recherche dure moins de 3 minutes


class Occupe(Exception):
    """Un autre accès à Vinted est en cours."""


def _prendre(root):
    """Fichier verrouillé, ou None. Windows libère le verrou si le programme s'arrête."""
    f = open(Path(root) / FICHIER, "a+b")
    try:
        f.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def _rendre(f):
    try:
        if os.name == "nt":
            import msvcrt

            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
    finally:
        f.close()


@contextmanager
def essayer(root):
    """Donne True si l'accès est à nous, False s'il est pris."""
    f = _prendre(root)
    try:
        yield f is not None
    finally:
        if f is not None:
            _rendre(f)


@asynccontextmanager
async def attendre(root, attente_s=ATTENTE_S):
    """Attend son tour sans bloquer Discord, ou lève Occupe."""
    fin = time.monotonic() + attente_s
    while (f := _prendre(root)) is None:
        if time.monotonic() >= fin:
            raise Occupe("Une recherche Vinted est en cours. Réessaie dans quelques minutes.")
        await asyncio.sleep(0.5)
    try:
        yield
    finally:
        _rendre(f)
