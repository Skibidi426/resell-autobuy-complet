"""Service Discord des réglages et des alertes locales, sans moteur de paiement."""
import asyncio
import json
import logging
import sqlite3
import aiohttp
import discord
from acces_discord import connexion
import reglages
from searcher import (
    ROOT,
    arreter_producteur,
    assurer_producteur,
    config,
    database,
    scan,
)
from salons_pilote import installer, prive
from salon_reglages import alerter_discord
from vinted_searcher import definir_alerte


def nouveaux(root, cfg, curseur):
    reglages.relire(cfg)  # garde les derniers réglages valides
    live = cfg
    assurer_producteur(root, live)
    if (root / "PAUSE").exists():
        return []
    if (root / "entree").is_dir():
        scan(root, live)
    if not (root / "ram.sqlite").is_file():
        return []
    with database(root) as db:
        return db.execute(
            """SELECT id, data FROM events e WHERE id > ?
               AND NOT EXISTS (SELECT 1 FROM events n WHERE n.url=e.url AND n.id>e.id)
               ORDER BY id LIMIT 100""", (curseur,)
        ).fetchall()


def dernier(root):
    if not (root / "ram.sqlite").is_file():
        return 0
    with database(root) as db:
        return db.execute("SELECT coalesce(max(id),0) FROM events").fetchone()[0]


async def diffuser(root, cfg, panels, curseur):
    for ident, data in await asyncio.to_thread(nouveaux, root, cfg, curseur):
        try:
            annonce = json.loads(data)
            if isinstance(annonce, dict):
                await panels.signaler(annonce)
        except (ValueError, TypeError):
            logging.warning("Annonce locale illisible, numéro %s", ident)
        except aiohttp.ClientError as exc:  # coupure réseau : le service continue
            logging.warning("Alerte article non remise (%s)", type(exc).__name__)
        curseur = ident
    return curseur


async def main():
    cfg = config()
    root = ROOT / ("simulation" if cfg["dry_run"] else "local")
    root.mkdir(exist_ok=True)
    from session_discord import reserver
    verrou = reserver(root)
    (root/"STOP_PANNEAUX").unlink(missing_ok=True)
    # Laissé par chaque arrêt du moteur ou du tableau. Ce service ne paie rien :
    # le relancer à la main vaut reprise, sinon il tournerait sans rien signaler.
    (root/"STOP").unlink(missing_ok=True)
    try:
        curseur = dernier(root)
    except sqlite3.Error:
        raise SystemExit(
            "Base des annonces occupée ou abîmée. Ferme les autres fenêtres du bot, puis relance."
        ) from None
    async with discord.Client(intents=discord.Intents(guilds=True)) as c:
        await connexion(c)
        app = await c.application_info()
        owner = app.team.owner_id if app.team else app.owner.id
        if cfg.get("proprietaire_id") not in (0, None, owner):
            raise SystemExit("Propriétaire différent.")
        task = asyncio.create_task(c.connect())
        try:
            await asyncio.wait_for(c.wait_until_ready(), 30)
            panels = await installer(c, root, owner, cfg)
            if not panels or not panels.valide() or not panels.articles:
                raise SystemExit("Salons manquants ou permissions insuffisantes.")
            try:
                from salon_autocop import planifier_sync_commandes

                guilds = [g for g in c.guilds if g.owner_id == owner]
                tree = getattr(c, "tree", None)
                if tree is not None and len(guilds) == 1:
                    panels.tache_sync = planifier_sync_commandes(tree, guilds[0])
            except Exception:
                logging.warning("Synchro des commandes slash indisponible.")
            for ch, msg in [(panels.cop, panels.messages[panels.cop.id]),
                            (panels.articles.ch, panels.articles.msg)]:
                saved = await ch.fetch_message(msg.id)
                print(ch.name, prive(ch, owner), saved.jump_url, len(saved.components), flush=True)
            boucle = asyncio.get_running_loop()
            definir_alerte(lambda texte: asyncio.run_coroutine_threadsafe(
                alerter_discord(texte, owner, cop=panels.cop, root=root), boucle), root=root)
            print("Panneaux actifs", flush=True)
            while not task.done() and not (root/"STOP_PANNEAUX").exists():
                if c.is_ready() and not (root/"STOP").exists():
                    try:
                        curseur = await diffuser(root, cfg, panels, curseur)
                    except (OSError, sqlite3.Error) as exc:
                        logging.warning("Import suspendu (%s)", type(exc).__name__)
                    try:
                        from vinted_searcher import lire_alertes_ipc

                        for alerte in await asyncio.to_thread(lire_alertes_ipc, root):
                            await alerter_discord(
                                alerte.get("texte") or "URGENT · Vinted",
                                owner,
                                cop=panels.cop,
                                root=root,
                            )
                    except Exception:
                        logging.warning("File d'alertes Vinted illisible")
                    try:
                        import crm

                        await asyncio.to_thread(
                            crm.noter_sante, root, "discord", statut="ok", detail="panneaux"
                        )
                    except Exception:
                        pass
                await asyncio.sleep(1)
        finally:
            definir_alerte(None)
            tache_sync = getattr(panels, "tache_sync", None) if "panels" in locals() else None
            if tache_sync is not None:
                tache_sync.cancel()
            await c.close()
            await asyncio.gather(task, return_exceptions=True)
            await asyncio.to_thread(arreter_producteur, root, cfg)
            verrou.close()


if __name__ == "__main__":
    asyncio.run(main())
