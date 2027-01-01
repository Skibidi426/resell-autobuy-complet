"""Supervision autonome des imports ChatGPT × Leboncoin."""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import logging
import multiprocessing as mp
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

OWNER_ID = 891710592568676402
PERIOD = 5
TIMEOUT = 90
LOG = logging.getLogger(__name__)


@contextmanager
def instance(path):
    """Le système libère le verrou même après un arrêt brutal."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, PermissionError):
            yield False
        except OSError as exc:
            if exc.errno not in (11, 13, 36):
                raise
            yield False
        else:
            yield True


def lire(root):
    try:
        data = json.loads((Path(root) / "veille_watchdog.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def statut(root):
    data = lire(root)
    stamp = data.get("heartbeat")
    age = time.time() - stamp if isinstance(stamp, (int, float)) else float("inf")
    return {
        "veille_active": bool(data.get("active")) and 0 <= age < TIMEOUT,
        "dernier_heartbeat": data.get("dernier_heartbeat"),
        "redemarrages": data.get("redemarrages", 0),
    }


def enregistrer(root, data):
    path = root / "veille_watchdog.json"
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data), encoding="utf-8")
    for attempt in range(5):
        try:
            temp.replace(path)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.05)


async def alerter():
    import discord
    from acces_discord import connexion

    async with discord.Client(intents=discord.Intents.none()) as client:
        await connexion(client)
        owner = await client.fetch_user(OWNER_ID)
        await owner.send("Veille ChatGPT × Leboncoin interrompue. Redémarrage automatique en cours.")


def notifier():
    try:
        asyncio.run(asyncio.wait_for(alerter(), timeout=12))
    except (Exception, SystemExit) as exc:
        LOG.warning("Envoi de l’alerte impossible (%s)", type(exc).__name__)


async def importer(root, cfg, pulse, local):
    import passerelle_chatgpt_lbc as passerelle

    async def tourner(client=None, connexion_discord=None):
        while mp.parent_process().is_alive():
            if connexion_discord is not None and connexion_discord.done():
                connexion_discord.result()
                raise RuntimeError("Écoute Discord arrêtée")
            passerelle.importer_dossier_chatgpt(root, cfg, reessayer_io=True)
            if client is None or client.is_ready():
                pulse.send(time.time())
            await asyncio.sleep(PERIOD)

    if local:
        await tourner()
        return

    import discord
    from acces_discord import connexion

    intents = discord.Intents(guilds=True, messages=True, message_content=True)
    async with discord.Client(intents=intents) as client:
        passerelle.installer_ecoute_discord(client, root, {**cfg, "proprietaire_id": OWNER_ID})
        async def ecouter():
            await connexion(client)
            await client.connect()

        gateway = asyncio.create_task(ecouter())
        try:
            await tourner(client, gateway)
        finally:
            gateway.cancel()


def worker(root, cfg, pulse, local, lock_dir):
    try:
        with pulse, instance(lock_dir / ".veille-watchdog-worker.lock") as acquired:
            if not acquired:
                raise RuntimeError("Import déjà en cours")
            parent = mp.parent_process()

            def quitter_si_orphelin():
                parent.join()
                os._exit(1)

            threading.Thread(target=quitter_si_orphelin, daemon=True).start()
            asyncio.run(importer(root, cfg, pulse, local))
    except (Exception, SystemExit) as exc:
        LOG.error("Processus d’import arrêté (%s)", type(exc).__name__)
        raise SystemExit(1) from None


def superviser(root, cfg, local=False, lock_dir=None):
    lock_dir = root.parent if lock_dir is None else lock_dir
    with instance(lock_dir / ".veille-watchdog.lock") as acquired:
        if not acquired:
            return
        root.mkdir(parents=True, exist_ok=True)
        data = {**lire(root), "active": False}
        delay = PERIOD
        incident = bool(data.get("incident"))
        while True:
            enregistrer(root, data)
            rx, tx = mp.Pipe(duplex=False)
            child = mp.Process(target=worker, args=(root, cfg, tx, local, lock_dir), daemon=True)
            child.start()
            tx.close()
            last = time.monotonic()
            healthy_since = None
            try:
                with rx:
                    while child.is_alive() and time.monotonic() - last < TIMEOUT:
                        if not rx.poll(1):
                            continue
                        try:
                            stamp = rx.recv()
                        except EOFError:
                            break
                        last = time.monotonic()
                        if healthy_since is None:
                            healthy_since = last
                        if last - healthy_since >= TIMEOUT:
                            delay, incident = PERIOD, False
                        data.update(
                            active=True, heartbeat=stamp, incident=incident,
                            dernier_heartbeat=datetime.fromtimestamp(stamp, timezone.utc).isoformat(),
                        )
                        enregistrer(root, data)
            finally:
                if child.is_alive():
                    child.terminate()
                    child.join(5)
                if child.is_alive():
                    child.kill()
                child.join()
                child.close()

            data.update(active=False, incident=True,
                        redemarrages=data.get("redemarrages", 0) + 1)
            enregistrer(root, data)
            LOG.warning("Import interrompu. Relance dans %s s.", delay)
            if not incident:
                incident = True
                if not local:
                    notifier()
            time.sleep(delay)
            delay = min(delay * 2, 300)


def main():
    base = Path(__file__).resolve().parent
    if "--launch" in sys.argv:
        with (base / "veille_watchdog.log").open("ab") as log:
            flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
            subprocess.Popen(
                [sys.executable, "-X", "utf8", str(Path(__file__).resolve()),
                 *(arg for arg in sys.argv[1:] if arg in ("--local", "--reel"))],
                cwd=base, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                creationflags=flags, start_new_session=os.name != "nt",
            )
        return

    from resell_v1 import HISTORIQUE, ROOT, environnement

    reel = "--reel" in sys.argv
    if not reel:
        environnement()
    from searcher import config

    cfg = config()
    root = HISTORIQUE if reel else ROOT
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    superviser(root, cfg, local="--local" in sys.argv, lock_dir=base)


if __name__ == "__main__":
    mp.freeze_support()
    main()
