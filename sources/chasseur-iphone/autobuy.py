"""AUTOBUY et AUTOCOP sont gérés par autocop.py. Ancien circuit ntfy conservé, désactivé."""
from __future__ import annotations

import asyncio
import http.client
import json
import logging
import secrets
import threading
import time
import urllib.error
import urllib.request
from datetime import date

import discord
from discord import app_commands

import autocop
import toutes_discord
import tri
import vinted
from moteur import Base, euros

log = logging.getLogger("chasseur")
SIMULATION = True  # Désactive définitivement le transport historique ntfy. Les achats Chrome sont séparés.
SERVEUR = "https://ntfy.sh"
ATTENTE, ATTENTE_FIN = 5.0, 25.0  # secondes pour que le PC réponde, puis pour qu'il dise ce qui s'est passé
REPONSES = {  # ce que l'extension raconte -> ce que tu lis sur Discord
    "paiement": "✅ La page de paiement est ouverte sur ton PC. Vérifie le prix et les photos, puis c'est toi qui paies.",
    "clic": "✅ J'ai cliqué sur « Acheter » sur ton PC, regarde l'onglet : la page de paiement met du temps à venir.",
    "vendue": "💨 Trop tard : plus de bouton « Acheter », l'article est vendu ou réservé.",
    "connexion": "🔑 Vinted demande de te connecter sur ton PC. Connecte-toi, puis reclique AUTOBUY.",
    "bloque": "⚠️ L'annonce est ouverte sur ton PC, mais le bouton ne répond pas : clique toi-même sur « Acheter ».",
    "deja": "👀 Elle est déjà ouverte sur ton PC, je l'ai remise devant.",
    "prix": "💸 Le vendeur a monté le prix : je n'ai pas cliqué. L'annonce est ouverte sur ton PC, à toi de voir.",
    "echec": "❌ L'annonce ne s'est pas chargée sur ton PC (onglet fermé ou connexion trop lente). Reclique pour réessayer.",
    "ntfy": "⚠️ Le service qui relie le bot à ton PC est saturé, attends une minute. L'annonce s'est peut-être ouverte : regarde ton PC.",
    "ouvert": "⏳ Ton PC ouvre l'annonce, mais il est lent. Regarde l'onglet.",
}
PRUDENCE = 0.9  # un « ×3 assuré » se calcule sur une revente un peu décevante, pas sur la meilleure


# -- liaison avec le navigateur du PC

def sujet(base: Base) -> str:
    """Le nom secret qui relie le bot à l'extension (créé une seule fois). C'est comme un mot de passe : ne pas le partager."""
    s = base.interne("autobuy_sujet")
    if not s:
        s = "autobuy-" + secrets.token_hex(16)
        base.interne("autobuy_sujet", s)
    return s


def _ntfy(chemin: str, corps: bytes | None = None, **entetes) -> str:
    req = urllib.request.Request(f"{SERVEUR}/{chemin}", data=corps, method="POST" if corps is not None else "GET",
                                 headers={"User-Agent": "ChasseurAutobuy/1.0", **entetes})
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.read().decode("utf-8", "replace")


_ligne: http.client.HTTPSConnection | None = None
_ligne_libre = threading.Lock()


def _publier(sujet_: str, corps: bytes):
    """Envoie un message par une connexion gardée ouverte : 0,09 s au lieu de 0,29 s (mesuré le 23/12). Refaite si le serveur l'a fermée."""
    if SIMULATION:
        raise RuntimeError("Publication AUTOBUY interdite en simulation")
    global _ligne
    # Cache: no = si le PC est éteint, le message est perdu : pas d'annonce périmée qui s'ouvre trois heures après.
    entetes = {"User-Agent": "ChasseurAutobuy/1.0", "Cache": "no", "Firebase": "no"}
    with _ligne_libre:
        for essai in (1, 2):
            neuve = _ligne is None
            try:
                if neuve:
                    _ligne = http.client.HTTPSConnection(SERVEUR.removeprefix("https://"), timeout=10)
                _ligne.request("POST", f"/{sujet_}", corps, entetes)
                r = _ligne.getresponse()
                r.read()
                if r.status >= 400:
                    raise urllib.error.HTTPError(f"{SERVEUR}/…", r.status, r.reason, None, None)
                return
            except (http.client.HTTPException, OSError) as e:
                if _ligne:
                    _ligne.close()
                _ligne = None
                if isinstance(e, urllib.error.HTTPError) or neuve or essai == 2:
                    raise e if isinstance(e, OSError) else OSError(str(e)) from e


def prix_connu(base: Base, annonce_id: int) -> float:
    """Le prix vu par le bot : si le vendeur l'a monté entre-temps, l'extension ne clique pas. 0 si inconnu."""
    try:
        with base.cnx() as db:
            for table in ("annonces", "ram", "ssd", "pc", "vet"):
                if r := db.execute(f"SELECT prix FROM {table} WHERE id=?", (annonce_id,)).fetchone():
                    return float(r[0] or 0)
    except Exception:
        log.debug("Prix connu", exc_info=True)
    return 0.0


def placer(base: Base, annonce_id: int):
    """Une bonne offre sort : l'onglet caché du PC se met dessus, SANS cliquer. L'ordre qui suit n'a plus rien à charger.

    Le champ s'appelle « prep » et pas « id » : une ancienne extension l'ignore au lieu de croire à un ordre (remarque de ChatGPT)."""
    if SIMULATION:
        return
    if not base.get("autobuy_prepare") or time.time() - float(base.interne("autobuy_pc_vu") or 0) > 7 * 86400:
        return  # aucun PC n'a répondu depuis une semaine : inutile d'envoyer
    try:
        _publier(sujet(base), json.dumps({"prep": int(annonce_id)}).encode())
    except (OSError, ValueError) as e:
        log.debug("Préparation : %s", e)


def ouvrir(base: Base, annonce_id: int, note: str = "") -> str:
    """Demande au PC d'ouvrir l'annonce (0 = simple test). Renvoie une clé de REPONSES, ou "" si le PC ne répond pas."""
    if SIMULATION:
        raise RuntimeError("Utiliser le simulateur local")
    depart, code, recu = int(time.time()), secrets.token_hex(4), False
    ordre = {"id": int(annonce_id), "note": note[:200], "code": code}
    if prix := prix_connu(base, annonce_id) if annonce_id else 0:
        ordre["prix"] = prix
    _publier(sujet(base), json.dumps(ordre, ensure_ascii=False).encode("utf-8"))
    debut = time.monotonic()
    while time.monotonic() - debut < (ATTENTE_FIN if recu else ATTENTE):
        time.sleep(0.5 if time.monotonic() - debut < 4 else 2)  # vite au début, puis doucement : ntfy limite le nombre de demandes
        try:
            lignes = _ntfy(f"{sujet(base)}-ok/json?poll=1&since={depart - 5}").splitlines()
        except urllib.error.HTTPError as e:
            if e.code != 429:
                raise
            return "ouvert" if recu else "ntfy"
        for ligne in lignes:
            mots = str(json.loads(ligne).get("message") or "").split()
            if not mots or mots[0] != code:
                continue
            if not recu:
                base.interne("autobuy_pc_vu", time.time())
            recu = True
            if len(mots) > 1 and mots[1] in REPONSES:
                return mots[1]
        if recu and not annonce_id:
            return "ouvert"
    return "ouvert" if recu else ""


# -- la règle « ×3 »

def cout_et_revente(ev) -> tuple[float, float]:
    """(tout ce que ça coûte, réparations et port compris ; prix de revente estimé, cotisations retirées), pour les quatre sortes d'annonces."""
    port = getattr(ev, "port", None)
    if port is None:
        port = ev.frais_port
    revente = getattr(ev, "valeur", None)
    if revente is None:
        revente = ev.revente
    return ev.total + port + sum(p for _, p in getattr(ev, "reparations", [])), revente - getattr(ev, "social", 0)


def pourquoi_pas(base: Base, ev) -> str:
    """Raison de ne pas ouvrir l'annonce sans clic. Vide si c'est une offre exceptionnelle."""
    cout, revente = cout_et_revente(ev)
    if cout <= 0:
        return "coût invalide"
    if not base.get("autobuy_auto"):
        return "ouverture sans clic coupée"
    if base.calme_jusqua():
        return "mode calme"
    if base.get("autobuy_ram_seule") and getattr(ev, "ram", None) is None:
        return "sans clic, seulement la RAM"
    if ev.exclue:
        return ev.exclue
    if getattr(ev, "douteuse", False) or getattr(getattr(ev, "specs", None), "douteuse", False) or getattr(ev, "categorie", "") == "risque":
        return "pas assez sûre"
    if getattr(ev, "piece", None) is not None:  # taille, état, authenticité : ça se juge sur les photos, jamais sans clic
        return "un vêtement se regarde avant"
    # Sur 14 anciennes alertes à ×3, la moitié étaient une boîte vide, un écran seul, un châssis... : dans le doute, c'est toi qui cliques.
    if getattr(ev, "trop_beau", False):
        return "trop beau : l'état est à vérifier d'abord"
    if not any(m in (getattr(ev, "source", None) or getattr(ev, "source_revente", "") or "") for m in ("appris sur", "ventes vues")):
        return "prix de revente pas encore appris"
    if revente * PRUDENCE < cout * base.get("autobuy_multiple"):
        return f"revente prudente à ×{revente * PRUDENCE / cout:.1f} seulement"
    if cout > base.get("autobuy_total_max"):
        return "au-dessus du budget"
    return ""


def verdict(base: Base, ev) -> str:
    """Ce que le bot en pense, en une ligne. « FONCE » est rare exprès : prix de revente appris, rien de louche, et ×2 même en vendant 10 % moins cher."""
    cout, revente = cout_et_revente(ev)
    if cout <= 0:
        return "🟡 **VÉRIFIE D'ABORD** · coût inconnu"
    fois = revente * PRUDENCE / cout
    plafond = base.get("plafond_achat")
    trop_cher = f"\n💳 {euros(cout)} tout compris : au-dessus de ton plafond de {euros(plafond)}" if plafond and cout > plafond else ""
    if getattr(ev, "douteuse", False) or getattr(getattr(ev, "specs", None), "douteuse", False):
        return "🟡 **VÉRIFIE D'ABORD** : l'annonce ne dit pas tout, demande au vendeur" + trop_cher
    if getattr(ev, "categorie", "") == "risque":
        return "🟡 **VÉRIFIE D'ABORD** : il y a un risque écrit dans l'annonce" + trop_cher
    if getattr(ev, "trop_beau", False):
        return "🟡 **VÉRIFIE D'ABORD** : trop beau pour être sûr, regarde bien les photos" + trop_cher
    if not any(m in (getattr(ev, "source", None) or getattr(ev, "source_revente", "") or "") for m in ("appris sur", "ventes vues")):
        return "🟡 **PAS SÛR** : je ne connais pas encore assez le prix de revente" + trop_cher
    if (flou := tri.trop_flou(ev)):
        return f"🟡 **VÉRIFIE D'ABORD** : {flou}" + trop_cher
    x, gain, prudent = f"×{revente / cout:.1f}".replace(".", ","), revente - cout, revente * PRUDENCE - cout
    if fois >= 2:
        return f"🟢 **FONCE** · {x}, environ +{euros(round(gain))}. Un coup d'œil aux photos, et c'est bon" + trop_cher
    # un téléphone à 250 € ne fait presque jamais ×2, mais 50 € de gain prudent restent une bonne affaire
    detail = f"{x}, environ +{euros(round(gain))} ({'+' if prudent >= 0 else '−'}{euros(abs(round(prudent)))} si tu vends 10 % moins cher)"
    return (f"🟢 **BONNE AFFAIRE** · {detail}. Pas ton ×2" if fois >= 1.4 or (gain >= 50 and prudent >= 0) else f"🟡 **PETITE MARGE** · {detail}") + trop_cher


def note(ev) -> str:
    cout, revente = cout_et_revente(ev)
    if cout <= 0:
        return "Coût inconnu, vérifie le prix."
    return f"{euros(cout)} tout compris → revente{' nette' if getattr(ev, 'social', 0) else ''} ~{euros(revente)} (×{revente / cout:.1f}). Regarde les photos avant de payer."


_deja: set[int] = set()


def reserver_une_place(base: Base) -> bool:
    """Pas plus de autobuy_max_jour ouvertures sans clic par jour : chacune réserve l'article d'un vrai vendeur."""
    jour, _, n = (base.interne("autobuy_jour") or "").partition(":")
    n = int(n or 0) if jour == date.today().isoformat() else 0
    if n >= base.get("autobuy_max_jour"):
        return False
    base.interne("autobuy_jour", f"{date.today().isoformat()}:{n + 1}")
    return True


def lancer_auto(bot, ev):
    """À appeler dès qu'une alerte est prête, avant les messages Discord. Ne bloque pas et ne plante jamais l'alerte."""
    try:
        if SIMULATION and getattr(bot, "lecture", None):
            bot.lecture.precharger(bot, ev.annonce_id, ev.url)
    except Exception:
        log.exception("Préchargement AUTOBUY")
    try:
        avis = verdict(bot.base, ev)
        if not SIMULATION and avis.startswith("🟢"):
            asyncio.create_task(asyncio.to_thread(placer, bot.base, ev.annonce_id))
        toutes_discord.juger(bot.base, ev.annonce_id, avis, ev.total + (ev.port if getattr(ev, "port", None) is not None else getattr(ev, "frais_port", 0)))
    except Exception:  # l'avis est un plus : il ne doit jamais empêcher l'ouverture
        log.exception("Avis")
    try:
        if SIMULATION or ev.annonce_id in _deja or pourquoi_pas(bot.base, ev):
            return None
        _deja.add(ev.annonce_id)
        if not reserver_une_place(bot.base):
            log.info("Autobuy : maximum du jour atteint, %s pas ouverte", ev.annonce_id)
            return None
        return asyncio.create_task(_auto(bot, ev.annonce_id, note(ev)))
    except Exception:
        log.exception("Autobuy")
        return None


async def _auto(bot, annonce_id: int, texte: str):
    try:
        r = await asyncio.to_thread(ouvrir, bot.base, annonce_id, texte)
        log.info("Autobuy sans clic %s : %s", annonce_id, r or "le PC n'a pas répondu")
    except (urllib.error.URLError, OSError, ValueError) as e:
        log.warning("Autobuy : ntfy ne répond pas (%s)", e)


# -- Discord

def est_proprietaire(interaction: discord.Interaction) -> bool:
    """Seulement toi : ces boutons ouvrent des pages sur TON PC."""
    bot = interaction.client
    return interaction.user.id == bot.proprietaire_id or interaction.user.id in bot.base.cfg.admins


class BoutonAutobuy(discord.ui.DynamicItem[discord.ui.Button], template=r"autobuy:(?P<id>\d+)"):
    """⚡ AUTOBUY : clic « Acheter » dans Chrome (réserve le checkout) et arrêt avant « Payer ». Marche même après un redémarrage du bot."""

    def __init__(self, annonce_id: int):
        super().__init__(discord.ui.Button(label="AUTOBUY", emoji="⚡", style=discord.ButtonStyle.success, row=0,
                                           custom_id=f"autobuy:{annonce_id}"))
        self.annonce_id = annonce_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["id"]))

    async def callback(self, interaction: discord.Interaction):
        if getattr(interaction.client,'achat',None) is not None:
            # ⚡ AUTOBUY réserve seulement : clic « Acheter » puis arrêt avant « Payer ». Le paiement reste sur le bouton rouge AUTOCOP.
            await autocop.demande(interaction, self.annonce_id, False)
            return
        if not est_proprietaire(interaction):
            await interaction.response.send_message("🔒 Ce bouton ouvre le PC du propriétaire du bot.", ephemeral=True)
            return
        if SIMULATION:
            if getattr(interaction.client, "lecture", None) is not None:
                await mesurer(interaction, self.annonce_id)
            else:
                await simuler(interaction, self.annonce_id)
            return
        envoi = asyncio.create_task(asyncio.to_thread(ouvrir, interaction.client.base, self.annonce_id))  # d'abord le PC, Discord après
        await interaction.response.defer(ephemeral=True, thinking=True)
        await interaction.followup.send(await reponse(envoi, self.annonce_id), ephemeral=True)


def delai_discord(interaction_id, message_id, aller_retour):
    """Les deux snowflakes utilisent l'horloge Discord, indépendante de celle du PC."""
    ecart = (message_id >> 22) - (interaction_id >> 22)
    if ecart <= 0 or ecart > aller_retour + 10000:
        return None
    return max(0, ecart - aller_retour), ecart


async def mesurer(interaction, annonce_id):
    debut = time.perf_counter()
    bot = interaction.client
    travail = asyncio.create_task(bot.lecture.lancer(bot, annonce_id, debut))
    ack = await interaction.response.send_message(
        "🔎 Lecture en arrière-plan sur le PC, sans clic sur Acheter…", ephemeral=True)
    aller_retour = (time.perf_counter() - debut) * 1000
    message_id = getattr(ack, "message_id", None)
    if not message_id:
        try:
            message_id = (await interaction.original_response()).id
        except discord.HTTPException:
            pass
    texte = await travail
    if message_id:
        bornes = delai_discord(interaction.id, message_id, aller_retour)
        if bornes:
            mini, maxi = bornes
            log.info("AUTOBUY Discord id=%d arrivée_min_ms=%.1f arrivée_max_ms=%.1f accusé_ms=%.1f",
                     annonce_id, mini, maxi, aller_retour)
            if texte.startswith("✅"):
                texte += f"\nAjoute environ {mini:.0f} à {maxi:.0f} ms pour Discord → bot. Le trajet appareil → Discord est inconnu."
    await interaction.edit_original_response(content=texte)


async def simuler(interaction, annonce_id):
    bot = interaction.client
    travail = asyncio.create_task(bot.simulateur.lancer(bot.base, annonce_id))
    await interaction.response.defer(ephemeral=True, thinking=True)
    await interaction.followup.send(await travail, ephemeral=True)


async def reponse(envoi: asyncio.Task, annonce_id: int) -> str:
    try:
        r = await envoi
    except (urllib.error.URLError, OSError, ValueError) as e:
        log.warning("Autobuy : ntfy ne répond pas (%s)", e)
        r = ""
    if r:
        return REPONSES[r]
    return ("❌ Ton PC ne répond pas : navigateur fermé, ou extension pas installée.\n"
            f"Ouvre-la d'ici : <{vinted.url_annonce(annonce_id)}>")


def enregistrer_commandes_autobuy(bot):
    base, moi = bot.base, app_commands.check(est_proprietaire)
    groupe = app_commands.Group(name="autobuy", description="Paiement dans Edge via le bouton Discord et tests locaux")

    @groupe.command(name="tester", description="Vérifie que ton PC est bien relié au bot (n'ouvre rien sur Vinted)")
    @moi
    async def tester(interaction: discord.Interaction):
        if SIMULATION:
            await simuler(interaction, 0)
            return
        envoi = asyncio.create_task(asyncio.to_thread(ouvrir, base, 0, "Test : ton PC est bien relié au bot."))
        await interaction.response.defer(ephemeral=True, thinking=True)
        ok = await reponse(envoi, 0) == REPONSES["ouvert"]
        await interaction.followup.send("✅ Ton PC répond, tout est prêt." if ok else
                                        "❌ Ton PC ne répond pas : ouvre le navigateur et vérifie que l'extension affiche « ON ».", ephemeral=True)

    @groupe.command(name="auto", description="Ouvrir sans clic les offres exceptionnelles")
    @app_commands.describe(actif="Oui = s'ouvre tout seul sur le PC", fois="Revente d'au moins combien de fois le coût total (3 par défaut)")
    @moi
    async def auto(interaction: discord.Interaction, actif: bool, fois: app_commands.Range[float, 2, 20] | None = None):
        if SIMULATION and actif:
            await interaction.response.send_message("🔒 Lecture seule. Les ouvertures automatiques sont désactivées.", ephemeral=True)
            return
        base.set("autobuy_auto", actif)
        if fois:
            base.set("autobuy_multiple", fois)
        await interaction.response.send_message(
            f"⚡ Les offres à ×{base.get('autobuy_multiple'):g} ou plus s'ouvrent toutes seules{', en RAM seulement' if base.get('autobuy_ram_seule') else ''}, jusqu'à {base.get('autobuy_total_max'):g} € tout compris, {base.get('autobuy_max_jour')} par jour au maximum. "
            "Coupé tant que le mode calme est actif." if actif else "⏸️ Plus rien ne s'ouvre sans ton clic.", ephemeral=True)

    bot.tree.add_command(groupe)
