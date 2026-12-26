"""Entrée Windows isolée : CRM, import dossier, bot privé sans moteur d'achat."""
import asyncio
import json
import logging
import multiprocessing as mp
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request

BASE = Path(__file__).resolve().parent
ROOT = BASE / "simulation"
STOP = ROOT / "STOP"
STATE = ROOT / "services-v1.json"
PROJET = BASE.parent / "Resell-Autobuy"
HISTORIQUE = PROJET / "local"
REEL = ROOT / "reel-actif"

def environnement():
    os.environ.update(RESELL_SIMULATION_V1="1", AUTOBUY_SANS_CI="1",
                      RESELL_COLLECTE_V1="1" if (ROOT / "collecte-autorisee").exists() and "--local" not in sys.argv else "0",
                      AUTOBUY_REGLAGES=str(ROOT / "reglages.json"),
                      AUTOBUY_IA_REGLAGES=str(ROOT / "ia_reglages.json"))


def etat(url, reel=False):
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                url + "/etat/1", timeout=5) as r:
            data = json.load(r)
        return data if data.get("dry") is (not reel) and data.get("alive") else {}
    except (OSError, ValueError):
        return {}


def lire():
    try:
        return json.loads(STATE.read_text("utf8"))
    except (OSError, ValueError):
        return {}


def port_en_ecoute(port, hote="127.0.0.1"):
    """Vrai si un service local écoute sur ce port. Lecture seule, sans requête externe."""
    try:
        with socket.create_connection((hote, int(port)), timeout=0.5):
            return True
    except (OSError, ValueError, TypeError):
        return False


def file_discord_en_attente(root=None):
    """Nombre d'alertes valides en attente dans la file lue par Discord."""
    chemin = Path(root if root is not None else ROOT) / "alertes_vinted.jsonl"
    try:
        lignes = chemin.read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0
    total, vus = 0, set()
    for brut in lignes:
        if not brut.strip():
            continue
        try:
            item = json.loads(brut)
        except ValueError:
            continue
        if not isinstance(item, dict):
            continue
        ident = str(item.get("id") or "").strip()
        if not ident or ident in vus:
            continue
        vus.add(ident)
        total += 1
    return total


def executable_resell(base=None):
    """Chemin relatif de Resell.exe s'il existe dans dist\\ ou à la racine."""
    base = Path(base if base is not None else BASE)
    for rel in (Path("dist") / "Resell.exe", Path("Resell.exe")):
        if (base / rel).is_file():
            return str(rel)
    return None


def lignes_diagnostic(cfg, root=None, base=None, ecoute=None):
    """Cinq lignes lisibles, une par point, en lecture seule et sans secret."""
    root = Path(root if root is not None else ROOT)
    base = Path(base if base is not None else BASE)
    port = int(cfg.get("port", 47832))
    if ecoute is None:
        ecoute = port_en_ecoute(port)
    simulation = os.environ.get("RESELL_SIMULATION_V1") == "1"
    dry_run = bool(cfg.get("dry_run"))
    lignes = [
        f"CRM : port {port} {'en écoute' if ecoute else 'non en écoute'}",
        f"Mode simulation : {'oui' if simulation else 'non'} · dry_run : {'oui' if dry_run else 'non'}",
    ]
    try:
        from leboncoin_searcher import etat_crm

        etat_lbc = etat_crm(root, cfg)
    except Exception:
        etat_lbc = {}
    statut_lbc = str(etat_lbc.get("statut") or "indisponible")
    ts = etat_lbc.get("derniere_validation_ts")
    if isinstance(ts, (int, float)) and ts > 0:
        validation = "dernière validation : " + time.strftime("%d/%m/%Y %H:%M", time.localtime(ts))
    else:
        validation = "dernière validation : aucune"
    lignes.append(f"Collecte Leboncoin : {statut_lbc} · {validation}")
    lignes.append(f"File Discord : {file_discord_en_attente(root)} élément(s) en attente")
    exe = executable_resell(base)
    lignes.append(f"Exécutable Resell : {'présent (' + exe + ')' if exe else 'absent'}")
    return lignes


def sante_lecture_seule(root):
    """Lire les signaux sans initialiser ni migrer la base CRM."""
    import sqlite3
    from contextlib import closing

    fichier = Path(root) / "crm.sqlite"
    if not fichier.is_file():
        return {}
    try:
        with closing(sqlite3.connect(fichier.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            rows = db.execute("SELECT composant, statut, heartbeat FROM sante").fetchall()
    except sqlite3.Error:
        return {}
    resultat = {}
    for nom, statut, ts in rows:
        age = round(time.time() - ts, 1) if isinstance(ts, (int, float)) else None
        if statut not in ("ok", "ko", "pause", "bloque", "stale", "off"):
            statut = "inconnu"
        if statut == "ok" and (age is None or age > 180):
            statut = "stale"
        resultat[nom] = {"statut": statut, "age_s": age}
    return resultat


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
    action = "Resell V1 · alerte uniquement · aucun paiement"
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
        crm.noter_sante(ROOT, "edge_recherche", statut="pause",
                        detail="Démarrage" if cfg["source_annonces"] == "vinted" else "Import dossier uniquement")
        crm.noter_sante(ROOT, "edge_achat", statut="bloque", detail="Paiement désactivé · simulation")
        curseur = dernier(ROOT)
        ready = mp.Event()
        tableau = mp.Process(target=serve, args=(ROOT, cfg, False, ready))
        lbc = None
        tableau.start()
        try:
            if not ready.wait(18) or not etat(url):
                raise RuntimeError("CRM")
            if cfg.get("leboncoin_actif") and not local:
                from leboncoin_searcher import main as chercher
                lbc = mp.Process(target=chercher, args=(["--loop", "--root", str(ROOT)],))
                lbc.start()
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
            if lbc is not None:
                lbc.join(12)
            tableau.join(12)
            STATE.unlink(missing_ok=True)


def lancer_reel():
    """Conserver les alertes jusqu'à confirmation locale du propriétaire et d'Edge."""
    import msvcrt
    import sqlite3
    from contextlib import closing
    if not sys.stdin.isatty() or REEL.exists():
        raise SystemExit("Console Windows requise ou mode réel déjà lancé.")
    os.environ.pop("RESELL_SIMULATION_V1", None)
    os.environ.update(RESELL_REEL_V1="1", AUTOBUY_SANS_CI="1",
                      AUTOBUY_REGLAGES=str(BASE / "local" / "reglages.json"))
    from searcher import config, plafond_livre_centimes
    import reglages
    import discord_achat
    import pilote
    from achat import REGLES_V1, permitted
    from fichiers import lire_json
    cfg = config()
    if not permitted(cfg) or not cfg.get("autocop"):
        raise SystemExit("Mode réel ou AutoCop désactivé dans les réglages.")
    with closing(sqlite3.connect((HISTORIQUE / "ram.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise SystemExit("Historique des dépenses illisible.")
    pilote_actuel = pilote.charger(HISTORIQUE)
    programmes = lire_json(HISTORIQUE / "regles_autocop.json")
    actives = {r["id"] for r in programmes["regles"] if r.get("actif") and r.get("mode") == "autocop"}
    if (not pilote_actuel.get("arme") or not pilote_actuel.get("confirme")
            or programmes.get("pause_urgence") or actives != set(REGLES_V1)):
        raise SystemExit("Pilote en pause ou règles différentes des trois règles DDR5 confirmées.")
    if not reglages.FICHIER.exists():
        reglages.FICHIER.parent.mkdir(exist_ok=True)
        saisie = reglages.lire_overlay(ROOT / "reglages.json")
        plafond = min(50, plafond_livre_centimes(cfg) / 100, float(saisie.get("plafond_livre_euros", 50)))
        reglages.enregistrer(dict(plafond_euros=plafond, plafond_livre_euros=plafond,
                                  niches_actives=saisie.get("niches_actives", cfg["niches_actives"]),
                                  max_autocops_par_jour=min(2, cfg["max_autocops_par_jour"],
                                                            saisie.get("max_autocops_par_jour", 2))), cfg=cfg)
    print("AUTOCOP REEL Vinted DDR5 : achats sans clic, 3 règles, 50 EUR livré maximum,")
    print("50 EUR cumulés et 2 achats maximum par jour. Les plafonds inférieurs restent valables.")
    print("Confirme ton compte Discord puis connecte-toi dans Edge. Ctrl+C pour annuler.", flush=True)

    def transfert():
        if not permitted(config()) or not config().get("autocop"):
            raise RuntimeError("Réglages modifiés")
        if STATE.exists():
            STOP.touch()
            for _ in range(120):
                if not STATE.exists():
                    break
                time.sleep(.25)
            else:
                raise RuntimeError("Arrêt incomplet")
        REEL.touch(exist_ok=False)

    logging.disable(logging.CRITICAL)
    with (PROJET / "discord.lock").open("r+b") as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            asyncio.run(discord_achat.main(dossier_reel=HISTORIQUE, avant_tableau=transfert))
        finally:
            REEL.unlink(missing_ok=True)
    return 0


def main():
    action = sys.argv[1]
    if action == "start" and "--reel" in sys.argv:
        return lancer_reel()
    environnement()
    from searcher import config
    import reglages
    lecture_seule = action in ("status", "diagnostic")
    if not lecture_seule:
        ROOT.mkdir(exist_ok=True)
        if not reglages.FICHIER.exists():
            reglages.enregistrer({"niches_actives": ["ddr4", "ddr5", "iphone"],
                                  "dry_run": True, "source_annonces": "dossier"}, cfg=config())
    cfg = config()
    if not cfg["dry_run"] or cfg["autocop"]:
        raise RuntimeError("simulation requise")
    url = f"http://127.0.0.1:{cfg['port']}"
    if REEL.exists():
        if action in ("stop", "restart"):
            (HISTORIQUE / "STOP").touch()
            for _ in range(100):
                if not REEL.exists():
                    break
                time.sleep(.25)
            else:
                print("Arrêt réel non confirmé. Vérifier la console.")
                return 1
            print("Arrêt réel confirmé. Relance réelle uniquement avec --reel.")
            if action == "stop":
                return 0
        else:
            api = etat(url, reel=True)
            if not api:
                print("Mode réel en transition ou absent. Vérifier la console.")
                return 1
            print("CRM RÉEL", url, "· Discord :", sante_lecture_seule(HISTORIQUE).get("discord", {}).get("statut"))
            return 0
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
    if action in ("status", "diagnostic"):
        for ligne in lignes_diagnostic(cfg, ROOT, BASE):
            print(ligne)
    if lecture_seule and api and not info:
        print("CRM V1 actif en simulation · état Discord indisponible dans ce dossier.")
        return 2
    if not api or not info:
        print("CRM V1 arrêté ou port occupé par une autre instance.")
        return 1
    if info.get("discord") not in ("connecté", "local", "connexion", "reconnexion", "erreur"):
        info["discord"] = "indisponible"
    if info["discord"] == "connecté" and time.time() - info.get("date", 0) > 25:
        info["discord"] = "signal expiré"
    print("CRM et worker actifs · paiements en simulation ·", url)
    def compteur(source, cle):
        valeur = source.get(cle, 0)
        return valeur if type(valeur) is int else "?"

    print("Discord :", info["discord"], "· commandes :", compteur(info, "commandes"), "/",
          compteur(info, "inscrites"), "· canal privé :", info.get("alertes") is True)
    if action == "diagnostic":
        import sqlite3
        for nom, item in sante_lecture_seule(ROOT).items():
            if nom in ("edge_recherche", "leboncoin", "searcher"):
                print(nom, item.get("statut"), "· dernier signal (s) :", item.get("age_s"))
        from contextlib import closing
        print("Niches actives :", len(cfg.get("niches_actives", [])), "· erreurs import :", compteur(api, "errors"),
              "· notifications :", compteur(info, "envois"), "· erreurs :", compteur(info, "erreurs"))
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
