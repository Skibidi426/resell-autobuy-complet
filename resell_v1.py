"""Entrée Windows isolée : CRM, import dossier, bot privé sans moteur d'achat."""
import asyncio
import json
import logging
import multiprocessing as mp
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request

BASE = Path(__file__).resolve().parent
ROOT = BASE / "simulation"
STOP = ROOT / "STOP"
STATE = ROOT / "services-v1.json"

def environnement():
    os.environ.update(RESELL_SIMULATION_V1="1", AUTOBUY_SANS_CI="1",
                      AUTOBUY_REGLAGES=str(ROOT / "reglages.json"),
                      AUTOBUY_IA_REGLAGES=str(ROOT / "ia_reglages.json"))


def etat(url):
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                url + "/etat/0", timeout=2) as r:
            data = json.load(r)
        return data if data.get("dry") and data.get("alive") else {}
    except (OSError, ValueError):
        return {}


def lire():
    try:
        return json.loads(STATE.read_text("utf8"))
    except (OSError, ValueError):
        return {}


def publier(discord, **details):
    data = dict(pid=os.getpid(), date=time.time(), discord=discord, **details)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), "utf8")
    tmp.replace(STATE)
    import crm
    crm.noter_sante(ROOT, "discord", statut={"connecté": "ok", "local": "pause"}.get(discord, "ko"),
                    detail=discord)


def commandes(client, owner, guild, cfg, prive):
    import importlib
    import salon_reglages as sr
    import salon_autocop as sa
    import studio_revente
    import style_discord

    def canal(nom):
        matches = [c for c in guild.text_channels if c.name == nom and prive(c, owner)]
        return matches[0] if len(matches) == 1 else None

    # Attacher les gestionnaires existants sans republier les commandes,
    # modifier les messages de production ni créer de salon.
    reg = sr.SalonReglages(ROOT, owner, cfg, canal("reglages"), prive)
    cop = sa.SalonAutocop(ROOT, owner, cfg, canal(sa.NOM_SALON), prive)
    sr.enregistrer_commandes(client, lambda: reg, guild)
    sa.enregistrer_commandes(client, lambda: cop, guild)
    style_discord.enregistrer_commandes(client, owner, guild)
    studio_revente.enregistrer_commandes(client, owner, lambda: ROOT, guild)
    for module in ("rapport_nuit", "commandes_multicompte_nego", "commandes_fiscalite_colis",
                   "commandes_pieces_tendances", "commandes_litiges_backup",
                   "commandes_objectifs_etiquettes", "commandes_capital_diagnostic",
                   "commandes_planning_horaire"):
        importlib.import_module(module).enregistrer_commandes(
            client, owner, lambda: ROOT, lambda: cfg, guild)
    return canal("autop")


def nouveaux(curseur):
    from searcher import database
    with database(ROOT) as db:
        return db.execute("""SELECT id,data FROM events e WHERE id>?
            AND NOT EXISTS (SELECT 1 FROM events n WHERE n.url=e.url AND n.id>e.id)
            ORDER BY id LIMIT 50""", (curseur,)).fetchall()


async def notifier(canal, owner, cfg, annonce):
    import discord
    from salons_pilote import prive
    from plateformes import est_url_leboncoin, est_url_vinted
    from style_discord import embed_achat_manuel, embed_autobuy_alerte
    if (not cfg["notifications"] or annonce.get("motif") or annonce.get("disponible") is not True
            or not canal or not prive(canal, owner)):
        return False
    url = annonce.get("url", "")
    action = "Simulation Resell V1 · aucun achat ni paiement"
    if est_url_leboncoin(url):
        carte = embed_achat_manuel(annonce, action, extra=[])
    elif est_url_vinted(url):
        carte = embed_autobuy_alerte(annonce, cfg, action, extra=[], latence="")
    else:
        return False
    await canal.send(content=action, embed=carte, allowed_mentions=discord.AllowedMentions.none())
    return True


async def bot(cfg, tableau, curseur):
    import discord
    from acces_discord import connexion
    from salons_pilote import prive
    async with discord.Client(intents=discord.Intents(guilds=True)) as client:
        await asyncio.wait_for(connexion(client), 25)
        app = await client.application_info()
        owner = app.team.owner_id if app.team else app.owner.id
        if cfg.get("proprietaire_id") not in (None, 0, owner):
            raise RuntimeError("propriétaire")
        gateway = asyncio.create_task(client.connect(reconnect=True))
        try:
            await asyncio.wait_for(client.wait_until_ready(), 35)
            guild, = [g for g in client.guilds if g.owner_id == owner]
            canal = commandes(client, owner, guild, cfg, prive)
            distantes = {cmd.name for cmd in await client.tree.fetch_commands(guild=guild)}
            locales = {cmd.name for cmd in client.tree.get_commands(guild=guild)}
            stats = dict(commandes=len(distantes & locales), inscrites=len(distantes),
                         alertes=bool(canal), envois=0, erreurs=0)
            prochain = 0
            while tableau.is_alive() and not STOP.exists():
                if gateway.done():
                    gateway.result()
                    raise ConnectionError()
                if client.is_ready():
                    for ident, brut in await asyncio.to_thread(nouveaux, curseur):
                        if STOP.exists():
                            break
                        try:
                            if await notifier(canal, owner, cfg, json.loads(brut)):
                                stats["envois"] += 1
                        except (discord.HTTPException, OSError, TypeError, KeyError, ValueError):
                            stats["erreurs"] += 1
                        curseur = ident
                if time.monotonic() >= prochain:
                    publier("connecté" if client.is_ready() else "reconnexion", **stats)
                    prochain = time.monotonic() + 5
                await asyncio.sleep(1)
        finally:
            await client.close()
            await asyncio.gather(gateway, return_exceptions=True)


def servir(cfg, url, local):
    from assistant_ram import serve
    from service_panneaux import dernier
    from session_discord import reserver
    import crm
    logging.disable(logging.CRITICAL)
    with reserver(ROOT):
        crm.lister_inventaire(ROOT)
        crm.noter_sante(ROOT, "edge_recherche", statut="pause", detail="Import dossier uniquement")
        crm.noter_sante(ROOT, "edge_achat", statut="bloque", detail="Paiement désactivé · simulation")
        curseur = dernier(ROOT)
        ready = mp.Event()
        tableau = mp.Process(target=serve, args=(ROOT, cfg, False, ready))
        tableau.start()
        try:
            if not ready.wait(18) or not etat(url):
                raise RuntimeError("CRM")
            publier("local" if local else "connexion")
            if not local:
                try:
                    asyncio.run(bot(cfg, tableau, curseur))
                except (Exception, SystemExit) as exc:
                    publier("indisponible : " + type(exc).__name__)
            while tableau.is_alive() and not STOP.exists():
                tableau.join(1)
        finally:
            STOP.touch()
            tableau.join(12)
            STATE.unlink(missing_ok=True)


def main():
    environnement()
    from searcher import config
    import reglages
    action = sys.argv[1]
    ROOT.mkdir(exist_ok=True)
    if not reglages.FICHIER.exists():
        reglages.enregistrer({"niches_actives": ["ddr4", "ddr5", "iphone"],
                              "dry_run": True, "source_annonces": "dossier"}, cfg=config())
    cfg = config()
    if not cfg["dry_run"] or cfg["source_annonces"] != "dossier" or cfg["autocop"]:
        raise RuntimeError("simulation requise")
    url = f"http://127.0.0.1:{cfg['port']}"
    if action == "service":
        servir(cfg, url, "--local" in sys.argv)
        return 0
    if action in ("stop", "restart"):
        if not STATE.exists() and etat(url):
            print("Instance externe détectée : arrêt refusé.")
            return 1
        STOP.touch()
        for _ in range(60):
            if not STATE.exists() and not etat(url):
                break
            time.sleep(.25)
        else:
            print("Arrêt incomplet : vérifier le port et les processus. Aucun arrêt forcé.")
            return 1
        print("Services arrêtés.")
        if action == "stop":
            return 0
    if action in ("start", "restart") and not etat(url):
        process = subprocess.Popen([sys.executable, "-X", "utf8", __file__, "service", *sys.argv[2:]],
            cwd=BASE, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
        for _ in range(160):
            if process.poll() is not None:
                print("Démarrage interrompu : vérifier dépendances, verrou Discord et port.")
                return 1
            if lire().get("discord") not in (None, "connexion") and etat(url):
                break
            time.sleep(.5)
    info, api = lire(), etat(url)
    if not api or not info:
        print("CRM V1 arrêté ou port occupé par une autre instance.")
        return 1
    if info["discord"] == "connecté" and time.time() - info["date"] > 25:
        info["discord"] = "signal expiré"
    print("CRM et worker actifs · SIMULATION ·", url)
    print("Discord :", info["discord"], "· commandes :", info.get("commandes", 0), "/",
          info.get("inscrites", 0), "· canal privé :", info.get("alertes", False))
    if action == "diagnostic":
        import sqlite3
        from contextlib import closing
        print("Niches :", cfg["niches_actives"], "· erreurs import :", api["errors"],
              "· notifications :", info.get("envois", 0), "· erreurs :", info.get("erreurs", 0))
        for db in ROOT.glob("*.sqlite"):
            with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
                print(db.name, "OK" if conn.execute("PRAGMA quick_check").fetchone()[0] == "ok" else "ERREUR")
    if action in ("start", "restart") and "--sans-fenetre" not in sys.argv:
        os.startfile(url)
    return 0 if info["discord"] in ("connecté", "local") else 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print("Échec Resell :", type(exc).__name__)
        sys.exit(1)
