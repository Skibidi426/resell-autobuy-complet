"""Supervision autonome des imports ChatGPT × Leboncoin."""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import logging
from logging.handlers import RotatingFileHandler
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
REPRISE_ALERTE_S = 30
ARRET = "veille.stop"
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


async def alerter(*, retablie=False):
    import discord
    from acces_discord import connexion

    async with discord.Client(intents=discord.Intents.none()) as client:
        await connexion(client)
        owner = await client.fetch_user(OWNER_ID)
        if retablie:
            message = "Veille ChatGPT × Leboncoin interrompue puis rétablie."
        else:
            message = "Veille ChatGPT × Leboncoin interrompue. Redémarrage automatique en cours."
        await owner.send(message)


def notifier(*, retablie=False) -> bool:
    try:
        asyncio.run(asyncio.wait_for(alerter(retablie=retablie), timeout=12))
    except (Exception, SystemExit) as exc:
        LOG.warning("Envoi de l’alerte impossible (%s)", type(exc).__name__)
        return False
    return True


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
            configurer_journal(root / "veille_watchdog_worker.log")
            parent = mp.parent_process()

            def quitter_si_orphelin():
                parent.join()
                os._exit(1)

            threading.Thread(target=quitter_si_orphelin, daemon=True).start()
            asyncio.run(importer(root, cfg, pulse, local))
    except (Exception, SystemExit) as exc:
        LOG.error("Processus d’import arrêté (%s)", type(exc).__name__)
        raise SystemExit(1) from None


def worker_scraper_lbc(root, cfg, pulse, lock_dir):
    """Processus fils supervisé du scraper Leboncoin iPhone 13/14 (si activé)."""
    try:
        with pulse, instance(lock_dir / ".lbc-scraper-worker.lock") as acquired:
            if not acquired:
                raise RuntimeError("Scraper Leboncoin déjà en cours")
            configurer_journal(root / "lbc_scraper_worker.log")
            parent = mp.parent_process()

            def quitter_si_orphelin():
                parent.join()
                os._exit(1)

            threading.Thread(target=quitter_si_orphelin, daemon=True).start()
            import scraper_leboncoin

            scraper_leboncoin.boucle(Path(root), cfg, pulse=pulse)
    except (Exception, SystemExit) as exc:
        LOG.error("Processus scraper Leboncoin arrêté (%s)", type(exc).__name__)
        raise SystemExit(1) from None


def superviser_scraper_lbc(root, cfg, arret_event):
    """Supervise le scraper Leboncoin en parallèle : relance automatique s'il meurt ou se fige."""
    import scraper_leboncoin

    root = Path(root)
    arret_global = root / ARRET
    arret_lbc = root / scraper_leboncoin.FICHIER_STOP
    delay = PERIOD
    timeout_s = max(TIMEOUT, int(scraper_leboncoin.HEARTBEAT_TIMEOUT_S))

    while not arret_event.is_set() and not arret_global.exists() and not arret_lbc.exists():
        rx, tx = mp.Pipe(duplex=False)
        with rx, tx:
            child = mp.Process(target=worker_scraper_lbc, args=(root, cfg, tx, root), daemon=True)
            child.start()
            tx.close()
            last = time.monotonic()
            try:
                while (
                    not arret_event.is_set()
                    and not arret_global.exists()
                    and not arret_lbc.exists()
                    and child.is_alive()
                    and time.monotonic() - last < timeout_s
                ):
                    try:
                        if not rx.poll(1):
                            continue
                        rx.recv()
                    except (EOFError, OSError):
                        break
                    last = time.monotonic()
                    delay = PERIOD
            finally:
                if child.is_alive():
                    child.terminate()
                    child.join(5)
                if child.is_alive():
                    child.kill()
                child.join()
                child.close()

        if arret_event.is_set() or arret_global.exists() or arret_lbc.exists():
            break
        etat = scraper_leboncoin.lire_etat(root)
        etat["redemarrages"] = int(etat.get("redemarrages") or 0) + 1
        etat["en_cours"] = False
        scraper_leboncoin.ecrire_etat(root, etat)
        LOG.warning("Scraper Leboncoin interrompu. Relance dans %s s.", delay)
        limite = time.monotonic() + delay
        while not arret_event.is_set() and not arret_global.exists() and not arret_lbc.exists():
            reste = limite - time.monotonic()
            if reste <= 0:
                break
            time.sleep(min(1.0, reste))
        delay = min(delay * 2, 300)

def publier_statut(root, data):
    try:
        enregistrer(root, data)
    except OSError as exc:
        LOG.warning("Statut de la veille non enregistré (%s)", type(exc).__name__)


def attendre_reprise(arret, delai):
    limite = time.monotonic() + delai
    while not arret.exists():
        reste = limite - time.monotonic()
        if reste <= 0:
            return
        time.sleep(min(1, reste))


def superviser(root, cfg, local=False):
    with instance(root / ".veille-watchdog.lock") as acquired:
        if not acquired:
            LOG.info("Une veille surveille déjà ce dossier de données.")
            return 1
        data = {**lire(root), "active": False}
        delay = PERIOD
        incident = bool(data.get("incident"))
        alerte_envoyee = bool(data.get("alerte_envoyee", incident))
        prochaine_alerte_reprise = 0.0
        arret = root / ARRET
        arret_scraper = threading.Event()
        thread_scraper = None
        if isinstance(cfg, dict) and cfg.get("lbc_scraper_actif") is True:
            thread_scraper = threading.Thread(
                target=superviser_scraper_lbc,
                args=(root, cfg, arret_scraper),
                daemon=True,
            )
            thread_scraper.start()
        while not arret.exists():
            publier_statut(root, data)
            rx, tx = mp.Pipe(duplex=False)
            with rx, tx:
                child = mp.Process(target=worker, args=(root, cfg, tx, local, root), daemon=True)
                child.start()
                tx.close()
                last = time.monotonic()
                healthy_since = None
                try:
                    while not arret.exists() and child.is_alive() and time.monotonic() - last < TIMEOUT:
                        try:
                            if not rx.poll(1):
                                continue
                            stamp = rx.recv()
                        except (EOFError, OSError):
                            break
                        last = time.monotonic()
                        if healthy_since is None:
                            healthy_since = last
                        if incident and not local and not alerte_envoyee and last >= prochaine_alerte_reprise:
                            alerte_envoyee = notifier(retablie=True)
                            prochaine_alerte_reprise = last + REPRISE_ALERTE_S
                        if last - healthy_since >= TIMEOUT:
                            healthy_since = last
                            delay = PERIOD
                            if local or alerte_envoyee:
                                incident, alerte_envoyee = False, False
                        data.update(
                            active=True, heartbeat=stamp, alerte_envoyee=alerte_envoyee,
                            incident=incident,
                            dernier_heartbeat=datetime.fromtimestamp(stamp, timezone.utc).isoformat(),
                        )
                        publier_statut(root, data)
                finally:
                    if child.is_alive():
                        child.terminate()
                        child.join(5)
                    if child.is_alive():
                        child.kill()
                    child.join()
                    child.close()

            if arret.exists():
                break

            incident = True
            data.update(active=False, incident=True,
                        redemarrages=data.get("redemarrages", 0) + 1)
            publier_statut(root, data)
            LOG.warning("Import interrompu. Relance dans %s s.", delay)
            if not local and not alerte_envoyee:
                alerte_envoyee = notifier()
                data["alerte_envoyee"] = alerte_envoyee
                publier_statut(root, data)
            attendre_reprise(arret, delay)
            delay = min(delay * 2, 300)

        arret_scraper.set()
        if thread_scraper is not None:
            thread_scraper.join(timeout=8)
        data["active"] = False
        publier_statut(root, data)
        LOG.info("Arrêt demandé par %s.", ARRET)
        return 0


def configurer_journal(path):
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[RotatingFileHandler(path, maxBytes=1_048_576, backupCount=3,
                                      encoding="utf-8", delay=True)],
    )


def lancer(root, *, simulation, local=False):
    """Démarre la veille hors du groupe de processus du lanceur CRM."""
    script = Path(__file__).resolve()
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    args = [sys.executable, "-X", "utf8", str(script), "--root", str(Path(root).resolve())]
    args.append("--simulation" if simulation else "--reel")
    if local:
        args.append("--local")
    subprocess.Popen(
        args, cwd=script.parent, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, creationflags=flags, start_new_session=os.name != "nt",
    )


def main():
    from argparse import ArgumentParser

    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--local", action="store_true")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--simulation", action="store_true")
    mode.add_argument("--reel", action="store_true")
    args = parser.parse_args()
    if args.simulation:
        from resell_v1 import environnement

        os.environ.pop("RESELL_REEL_V1", None)
        environnement()
    else:
        os.environ.pop("RESELL_SIMULATION_V1", None)
    args.root.mkdir(parents=True, exist_ok=True)
    configurer_journal(args.root / "veille_watchdog.log")

    from searcher import config

    return superviser(args.root, config(), local=args.local)


if __name__ == "__main__":
    mp.freeze_support()
    raise SystemExit(main())
