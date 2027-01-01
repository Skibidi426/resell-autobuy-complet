"""Entrée Windows isolée : CRM, import dossier, bot privé sans moteur d'achat."""
import asyncio
import json
import logging
import math
import multiprocessing as mp
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
import tomllib
import urllib.request
from journal_arret import noter_arret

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
    from vinted_searcher import lire_alertes_ipc

    return len(lire_alertes_ipc(root if root is not None else ROOT))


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
            or annonce.get("import_sans_alerte") or not canal or not prive(canal, owner)):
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
            prochain_ipc = 0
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
                if client.is_ready() and time.monotonic() >= prochain_ipc:
                    prochain_ipc = time.monotonic() + 5
                    try:
                        from vinted_searcher import transmettre_alertes_ipc

                        async def _envoyer_ipc(texte):
                            if not canal or not prive(canal, owner):
                                return False
                            await canal.send(f"<@{owner}> {texte}"[:1900], allowed_mentions=discord.AllowedMentions(users=[discord.Object(id=owner)], roles=False, everyone=False))
                            return True

                        await transmettre_alertes_ipc(ROOT, _envoyer_ipc)
                    except Exception:
                        stats["erreurs"] += 1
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
            noter_arret(ROOT, "service V1 terminé")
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
            noter_arret(ROOT, "service V1, passage en mode réel")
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


_CLES_OBLIGATOIRES = (
    "dry_run", "notifications", "plafond_euros", "plafond_livre_euros",
    "budget_jour", "intervalle_ms", "port", "formats", "capacites",
    "source_annonces", "intervalle_recherche_s", "backoff_base_s",
    "niches_actives", "leboncoin_actif", "max_autocops_par_jour", "taux_urssaf",
)
_CLES_BOOLEENNES = (
    "dry_run", "notifications", "autorisation_plateforme", "autocop",
    "alerte_bancaire", "cadence_adaptative", "scan_adaptatif",
    "leboncoin_actif", "ia_active", "vision_antipiege",
)
_CLES_ENTIERES = (
    "port", "proprietaire_id", "proprietaire_discord_id",
    "max_autocops_par_jour", "max_checkouts_par_heure",
    "max_checkouts_par_jour", "max_tentatives_autocop_jour",
    "avis_vendeur_min",
)
_CLES_NOMBREUSES = (
    "intervalle_ms", "intervalle_recherche_s", "backoff_base_s",
    "taux_urssaf", "note_vendeur_min", "cooldown_checkout_s",
)
_CLES_TEXTES = ("format_ram", "recherche_vinted", "ia_fournisseur")
_CLES_LISTES = ("formats", "capacites", "requetes_vinted", "niches_actives",
                "mots_exclus", "vendeurs_bloques", "requetes_pepites", "point_relais")
_CLES_CANAL = (
    "canal_discord", "discord_canal", "canal", "salon_alertes",
    "canal_discord_id", "discord_canal_id", "salon_alertes_id",
    "discord_webhook", "webhook_discord",
)
_BORNES = {
    "port": (1024, 65535),
    "intervalle_ms": (100, 5000),
    "intervalle_recherche_s": (5, 600),
    "backoff_base_s": (5, 900),
    "max_autocops_par_jour": (0, 10),
    "max_checkouts_par_heure": (0, 10),
    "max_checkouts_par_jour": (0, 10),
    "max_tentatives_autocop_jour": (0, 30),
    "cooldown_checkout_s": (0, 3600),
    "avis_vendeur_min": (0, 100000),
    "note_vendeur_min": (0, 5),
    "taux_urssaf": (0, 100),
}
_MONTANTS = ("plafond_euros", "plafond_livre_euros", "budget_jour", "seuil_autocop_euros")
_RE_SECRET_CFG = re.compile(r"(?i)token|secret|mot.?de.?passe|passw|webhook|jeton|cookie|api.?key|oauth|bearer")
_RE_VALEUR_SECRETE = re.compile(
    r"(?i)https://(?:ptb\.|canary\.)?discord(?:app)?\.com/api/webhooks/|"
    r"https://qyapi\.weixin|sk-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{10,}|"
    r"xox[baprs]-[A-Za-z0-9-]{10,}|Bearer\s+\S{8,}"
)


def _lire_config_toml(chemin):
    """Lit config.toml en lecture seule. Ne crée jamais le fichier."""
    chemin = Path(chemin)
    if not chemin.is_file():
        return None, "fichier config.toml absent"
    try:
        brut = chemin.read_text(encoding="utf-8-sig")
    except OSError as exc:
        return None, f"config.toml illisible ({type(exc).__name__})"
    try:
        data = tomllib.loads(brut)
    except (tomllib.TOMLDecodeError, ValueError):
        return None, "config.toml invalide (syntaxe TOML)"
    if not isinstance(data, dict):
        return None, "config.toml invalide (objet TOML attendu)"
    return data, None


def _montant_valide(valeur, zero_permis=False):
    if isinstance(valeur, bool) or not isinstance(valeur, (str, int, float)):
        return False, "type faux (montant texte attendu)"
    texte = str(valeur).strip().replace(",", ".")
    if not re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,2})?", texte):
        return False, "montant invalide (ex. \"50.00\")"
    montant = float(texte)
    minimum_ok = montant >= 0 if zero_permis else montant > 0
    if not minimum_ok or montant > 400:
        return False, "valeur hors bornes (0 exclu, 400 € maximum)" if not zero_permis else "valeur hors bornes (0 à 400 €)"
    return True, texte


def _nom_affiche(cle):
    return cle if re.fullmatch(r"[A-Za-z0-9_.-]{1,60}", str(cle)) else "clé inconnue"


def verifier_config(chemin=None):
    """Vérifie config.toml sans jamais écrire ni afficher de secret.

    Retourne (lignes, resume, code) avec code 0 = OK, 1 = avertissements
    seulement, 2 = au moins une erreur. Lecture seule stricte.
    """
    chemin = Path(chemin) if chemin is not None else BASE / "config.toml"
    lignes = []
    erreurs = 0
    avertissements = 0
    signales = set()

    def noter(cle, statut, detail):
        nonlocal erreurs, avertissements
        if statut == "ERREUR":
            erreurs += 1
        elif statut == "AVERTISSEMENT":
            avertissements += 1
        signales.add(cle)
        lignes.append(f"[{statut}] {_nom_affiche(cle)} : {detail}")

    data, probleme = _lire_config_toml(chemin)
    if data is None:
        return [f"[ERREUR] config.toml : {probleme}"], "ERREUR", 2

    secrets_presents = []
    for cle, valeur in data.items():
        nom = str(cle)
        if _RE_SECRET_CFG.search(nom) or (
            isinstance(valeur, str) and _RE_VALEUR_SECRETE.search(valeur)
        ):
            # Seul le nom de la clé est montré, jamais la valeur.
            if isinstance(valeur, (str, int, float)) and not isinstance(valeur, bool):
                present = bool(str(valeur).strip())
            else:
                present = bool(valeur)
            secrets_presents.append(nom)
            noter(nom, "OK", "secret " + ("présent" if present else "absent"))

    for cle in _CLES_OBLIGATOIRES:
        if cle not in data and cle != "dry_run":
            noter(cle, "ERREUR", "clé obligatoire manquante")

    for cle, valeur in data.items():
        nom = str(cle)
        if _RE_SECRET_CFG.search(nom):
            continue
        if isinstance(valeur, str) and _RE_VALEUR_SECRETE.search(valeur):
            # Absorbée par masquage : signalée une seule fois ci-dessous.
            continue
        if isinstance(valeur, list) and any(
            isinstance(x, str) and _RE_VALEUR_SECRETE.search(x) for x in valeur
        ):
            noter(nom, "ERREUR", "secret détecté dans la liste (masqué)")
            continue
        if nom in _CLES_BOOLEENNES:
            if type(valeur) is not bool:
                noter(nom, "ERREUR", f"type faux (booléen attendu, reçu {type(valeur).__name__})")
        elif nom in _CLES_ENTIERES:
            if type(valeur) is not int:
                noter(nom, "ERREUR", f"type faux (entier attendu, reçu {type(valeur).__name__})")
            elif nom in _BORNES and not _BORNES[nom][0] <= valeur <= _BORNES[nom][1]:
                noter(nom, "ERREUR", f"valeur hors bornes ({_BORNES[nom][0]} à {_BORNES[nom][1]})")
        elif nom in _CLES_NOMBREUSES:
            if type(valeur) is bool or not isinstance(valeur, (int, float)):
                noter(nom, "ERREUR", f"type faux (nombre attendu, reçu {type(valeur).__name__})")
            elif not math.isfinite(float(valeur)):
                noter(nom, "ERREUR", "valeur non finie")
            elif nom in _BORNES and not _BORNES[nom][0] <= float(valeur) <= _BORNES[nom][1]:
                noter(nom, "ERREUR", f"valeur hors bornes ({_BORNES[nom][0]} à {_BORNES[nom][1]})")
        elif nom in _MONTANTS:
            ok, detail = _montant_valide(valeur, zero_permis=(nom == "seuil_autocop_euros"))
            if not ok:
                noter(nom, "ERREUR", detail)
        elif nom in _CLES_TEXTES:
            if type(valeur) is not str:
                noter(nom, "ERREUR", f"type faux (texte attendu, reçu {type(valeur).__name__})")
            elif nom == "recherche_vinted" and (not valeur.strip() or len(valeur) > 80):
                noter(nom, "ERREUR", "texte vide ou trop long (80 caractères maximum)")
            elif nom == "format_ram" and valeur.strip().lower() not in (
                "any", "dimm", "sodimm", "so-dimm", "so_dimm",
            ):
                noter(nom, "ERREUR", "valeur hors bornes (any, dimm ou sodimm attendu)")
        elif nom in _CLES_LISTES:
            if not isinstance(valeur, list):
                noter(nom, "ERREUR", f"type faux (liste attendue, reçu {type(valeur).__name__})")
            elif nom in ("formats", "capacites"):
                if not [x for x in valeur if type(x) in (str, int) and not isinstance(x, bool)] == valeur:
                    noter(nom, "ERREUR", "type faux dans la liste")
                elif nom == "formats" and not set(valeur) <= {"DIMM", "SO-DIMM"}:
                    noter(nom, "ERREUR", "valeur hors bornes (DIMM ou SO-DIMM attendu)")
                elif nom == "capacites" and not set(valeur) <= {16, 32}:
                    noter(nom, "ERREUR", "valeur hors bornes (16 ou 32 attendu)")
            elif nom == "niches_actives":
                if not valeur:
                    noter(nom, "ERREUR", "au moins une niche est requise")
                elif any(type(x) is not str for x in valeur):
                    noter(nom, "ERREUR", "type faux dans la liste")
                elif any(str(x).strip().lower() not in ("ddr5", "iphone", "ddr4") for x in valeur):
                    noter(nom, "ERREUR", "valeur hors bornes (ddr5, ddr4 ou iphone attendu)")
            elif any(type(x) is not str or not x.strip() for x in valeur):
                noter(nom, "ERREUR", "type faux dans la liste")

    if "formats" in data and "capacites" in data and isinstance(data.get("formats"), list) and isinstance(data.get("capacites"), list):
        if not data["formats"]:
            noter("formats", "AVERTISSEMENT", "aucun format RAM autorisé (aucune annonce ne correspondra)")
        if not data["capacites"]:
            noter("capacites", "AVERTISSEMENT", "aucune capacité RAM autorisée")
    if "source_annonces" in data:
        src = data.get("source_annonces")
        if type(src) is not str:
            noter("source_annonces", "ERREUR", f"type faux (texte attendu, reçu {type(src).__name__})")
        elif src.strip().lower() not in ("dossier", "vinted"):
            noter("source_annonces", "ERREUR", "valeur hors bornes (dossier ou vinted attendu)")
    if "recherche_vinted" in data:
        rv = data.get("recherche_vinted")
        if type(rv) is not str or not rv.strip() or len(rv) > 80:
            noter("recherche_vinted", "ERREUR", "texte non vide de 80 caractères maximum attendu")
    if "format_ram" in data:
        fr = data.get("format_ram")
        if type(fr) is not str:
            noter("format_ram", "ERREUR", f"type faux (texte attendu, reçu {type(fr).__name__})")
        elif fr.strip().lower() not in ("any", "dimm", "sodimm", "so-dimm", "so_dimm"):
            noter("format_ram", "ERREUR", "valeur hors bornes (any, dimm ou sodimm attendu)")

    # Incohérences dangereuses.
    dry = data.get("dry_run")
    if "dry_run" not in data:
        noter("dry_run", "ERREUR", "absent : la simulation est exigée (mettre true)")
    elif type(dry) is bool and dry is False:
        noter("dry_run", "ERREUR", "faux alors que la simulation est attendue (remettre true)")
    elif type(dry) is not bool:
        noter("dry_run", "ERREUR", "type faux (booléen attendu)")
    if data.get("autocop") is True:
        noter("autocop", "ERREUR", "activé alors que les achats réels sont interdits en simulation")
    if data.get("autorisation_plateforme") is True and dry is True:
        noter("autorisation_plateforme", "AVERTISSEMENT", "vrai alors que dry_run est vrai")
    notif = data.get("notifications")
    if notif is True:
        canal = next(
            (data.get(cle) for cle in _CLES_CANAL
             if data.get(cle) not in (None, "", 0, False)),
            None,
        )
        if not canal:
            noter("notifications", "AVERTISSEMENT", "Discord actif sans canal configuré (aucune alerte ne sera envoyée)")
    # Bornes de la collecte : valeurs explicites si présentes dans config.toml.
    for cle_pages, maximum in (("leboncoin_pages_max", 30), ("max_pages_leboncoin", 30)):
        if cle_pages in data:
            valeur = data[cle_pages]
            if type(valeur) is not int:
                noter(cle_pages, "ERREUR", f"type faux (entier attendu, reçu {type(valeur).__name__})")
            elif not 1 <= valeur <= maximum:
                noter(cle_pages, "ERREUR", f"valeur hors bornes (1 à {maximum} pages par heure)")
    for cle_delai, (mini, maxi) in (
        ("leboncoin_intervalle_s", (60, 120)),
        ("leboncoin_delai_s", (60, 120)),
        ("pause_entre_pages_s", (60, 120)),
    ):
        if cle_delai in data:
            valeur = data[cle_delai]
            if type(valeur) is bool or not isinstance(valeur, (int, float)) or not math.isfinite(float(valeur)):
                noter(cle_delai, "ERREUR", f"type faux (nombre attendu, reçu {type(valeur).__name__})")
            elif not mini <= float(valeur) <= maxi:
                noter(cle_delai, "ERREUR", f"valeur hors bornes ({mini} à {maxi} s)")
    if "taux_urssaf" in data and isinstance(data.get("taux_urssaf"), (int, float)) and not isinstance(data.get("taux_urssaf"), bool):
        try:
            from fiscalite_resell import valider_taux_urssaf
            valider_taux_urssaf(data["taux_urssaf"])
        except ValueError:
            if "taux_urssaf" not in signales:
                noter("taux_urssaf", "ERREUR", "taux URSSAF invalide (0 % à 100 %)")

    # Une ligne OK par clé contrôlée et valide.
    connues = (set(_CLES_BOOLEENNES) | set(_CLES_ENTIERES) | set(_CLES_NOMBREUSES)
               | set(_MONTANTS) | set(_CLES_TEXTES) | set(_CLES_LISTES))
    for cle in data:
        nom = str(cle)
        if nom not in signales and nom in connues:
            noter(nom, "OK", "conforme")

    # Résumé : jamais de valeur secrète.
    if secrets_presents:
        lignes.append("Secrets détectés (valeur masquée, présent ou absent seulement) : "
                      + ", ".join(sorted(_nom_affiche(x) for x in secrets_presents)))
    if erreurs:
        resume, code = f"{erreurs} erreur(s), {avertissements} avertissement(s)", 2
    elif avertissements:
        resume, code = f"{avertissements} avertissement(s), 0 erreur", 1
    else:
        resume, code = "aucun problème", 0
    lignes.append(f"Résumé : {resume}")
    return lignes, resume, code


def main():
    action = sys.argv[1]
    if action == "start" and "--reel" in sys.argv:
        return lancer_reel()
    if action == "verifier-config":
        # Lecture seule stricte : aucun dossier, aucun réglage, aucun réseau.
        chemins = [Path(a) for a in sys.argv[2:] if not a.startswith("-")] or [BASE / "config.toml"]
        lignes, resume, code = verifier_config(chemins[0])
        for ligne in lignes:
            print(ligne)
        return code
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
            noter_arret(HISTORIQUE, f"mode réel, commande {action}")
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
        from veille_watchdog import lancer

        local = "--local" in sys.argv
        try:
            lancer(ROOT, simulation=True, local=local)
        except OSError as exc:
            logging.warning("Démarrage de la veille impossible (%s)", type(exc).__name__)
        servir(cfg, url, local)
        return 0
    if action in ("stop", "restart"):
        if not STATE.exists() and etat(url):
            print("Instance externe détectée : arrêt refusé.")
            return 1
        noter_arret(ROOT, f"service V1, commande {action}")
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
