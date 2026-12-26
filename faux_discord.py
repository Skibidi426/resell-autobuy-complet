"""Faux serveur Discord local (API HTTP + passerelle) pour les tests hors ligne.

Le vrai client discord.py s'y connecte : connexion, salons, panneaux, commandes
slash, boutons, modales et messages privés passent par le même code qu'en vrai.
Le serveur refuse comme Discord ce qui dépasse ses limites (texte, boutons,
modales, réponse en double). Écoute sur 127.0.0.1 uniquement, aucun vrai jeton.
"""
import asyncio
import json
from contextlib import asynccontextmanager
from unittest.mock import patch

import discord
import yarl
from aiohttp import WSMsgType, web

from acces_discord import BOT_ID

JETON = "faux.jeton.local"
PROPRIO = 111111111111111111
INTRUS = 222222222222222222
SERVEUR = 333333333333333333
MP = 444444444444444444
SALON_BOTS = 555555555555555555
VOIR = 1 << 10


def utilisateur(ident, nom, bot=False):
    return dict(id=str(ident), username=nom, global_name=None, discriminator="0",
                avatar=None, bot=bot)


class Refus(Exception):
    """Erreur 400 ou 404 comme Discord en renvoie."""

    def __init__(self, texte, statut=400, code=50035):
        super().__init__(texte)
        self.statut, self.code = statut, code


def verifier_composants(rangees):
    vus = set()
    if len(rangees or []) > 5:
        raise Refus("plus de 5 rangées de composants")
    for rangee in rangees or []:
        if not 1 <= len(rangee["components"]) <= 5:
            raise Refus("une rangée contient 1 à 5 boutons")
        for c in rangee["components"]:
            if c["custom_id"] in vus or not 1 <= len(c["custom_id"]) <= 100:
                raise Refus("custom_id absent, trop long ou en double")
            vus.add(c["custom_id"])
            if len(c.get("label") or "") > 80:
                raise Refus("libellé de bouton trop long")


def verifier_message(d):
    if len(d.get("content") or "") > 2000:
        raise Refus("content : 2000 caractères maximum")
    for e in d.get("embeds") or []:
        if len(e.get("title") or "") > 256 or len(e.get("description") or "") > 4096:
            raise Refus("embed trop long")
    verifier_composants(d.get("components"))


def verifier_modale(d):
    if not 1 <= len(d["title"]) <= 45:
        raise Refus("titre de modale : 45 caractères maximum")
    for rangee in d["components"]:
        for c in rangee.get("components") or [rangee["component"]]:
            if len(c.get("label") or "") > 45 or len(c.get("placeholder") or "") > 100:
                raise Refus("libellé de champ trop long")
            maximum = c.get("max_length") or 4000
            if not 1 <= maximum <= 4000 or len(c.get("value") or "") > maximum:
                raise Refus("valeur par défaut plus longue que max_length")


class FauxDiscord:
    def __init__(self):
        self.moi = utilisateur(BOT_ID, "Autobuy test", True)
        self.proprio = utilisateur(PROPRIO, "proprio_test")
        self.intrus = utilisateur(INTRUS, "intrus_test")
        self.salons = {SALON_BOTS: self._salon(SALON_BOTS, "general", [])}
        self.messages = {}
        self.commandes = []  # publiées sur ce serveur
        self.globales = [dict(name="stats")]  # bot iPhone, même application Discord
        self.reponses = {}
        self.composants_prets = {}
        self.refus = []
        self.pannes = 0
        self._suivant = 900000000000000000
        self._ws = None
        self._seq = 0
        self.connecte = asyncio.Event()

    def ident(self):
        self._suivant += 1
        return self._suivant

    def _salon(self, ident, nom, droits):
        return dict(id=str(ident), type=0, guild_id=str(SERVEUR), name=nom, position=1,
                    permission_overwrites=droits, nsfw=False, parent_id=None, topic=None,
                    rate_limit_per_user=0, last_message_id=None)

    def salon(self, nom):
        return next(int(i) for i, s in self.salons.items() if s["name"] == nom)

    def dans(self, salon):
        ident = MP if salon == "mp" else self.salon(salon)
        return [m for m in self.messages.values() if int(m["channel_id"]) == ident]

    # Passerelle
    async def _envoyer(self, evenement, donnees):
        self._seq += 1
        await self._ws.send_str(json.dumps(dict(op=0, t=evenement, s=self._seq, d=donnees)))

    async def passerelle(self, requete):
        ws = web.WebSocketResponse()
        await ws.prepare(requete)
        await ws.send_str(json.dumps(dict(op=10, d=dict(heartbeat_interval=40000))))
        async for brut in ws:
            if brut.type is not WSMsgType.TEXT:
                break
            m = json.loads(brut.data)
            if m["op"] == 1:
                await ws.send_str(json.dumps(dict(op=11)))
            elif m["op"] == 2:
                self._ws = ws
                await self._envoyer("READY", dict(
                    v=10, user=self.moi, guilds=[dict(id=str(SERVEUR), unavailable=True)],
                    session_id="local", resume_gateway_url=str(self.url_ws),
                    application=dict(id=str(BOT_ID), flags=0)))
                await self._envoyer("GUILD_CREATE", self._serveur())
                self.connecte.set()
        return ws

    def _serveur(self):
        role = dict(id=str(SERVEUR), name="@everyone", permissions=str(VOIR | 1 << 11),
                    position=0, color=0, colors=dict(primary_color=0, secondary_color=None, tertiary_color=None),
                    hoist=False, managed=False, mentionable=False, flags=0)
        admin = dict(role, id=str(SERVEUR + 1), name="bot", permissions=str(1 << 3), position=1)
        return dict(
            id=str(SERVEUR), name="Serveur test", owner_id=str(PROPRIO), icon=None, splash=None,
            discovery_splash=None, banner=None, description=None, region="", afk_channel_id=None,
            afk_timeout=300, verification_level=0, default_message_notifications=0,
            explicit_content_filter=0, roles=[role, admin], emojis=[], stickers=[], features=[],
            mfa_level=0, system_channel_id=None, system_channel_flags=0, rules_channel_id=None,
            public_updates_channel_id=None, vanity_url_code=None, premium_tier=0,
            premium_progress_bar_enabled=False, preferred_locale="fr", nsfw_level=0,
            joined_at="2026-01-01T00:00:00+00:00", large=False, unavailable=False, member_count=2,
            members=[self._membre(self.moi, [str(SERVEUR + 1)]), self._membre(self.proprio)],
            channels=list(self.salons.values()), threads=[], presences=[], voice_states=[],
            stage_instances=[], guild_scheduled_events=[], soundboard_sounds=[])

    def _membre(self, u, roles=()):
        return dict(user=u, roles=list(roles), joined_at="2026-01-01T00:00:00+00:00", deaf=False,
                    mute=False, flags=0, nick=None, avatar=None, pending=False, permissions="8")

    # API HTTP
    async def api(self, requete):
        d = {}
        if requete.can_read_body:
            if requete.content_type == "application/json":
                d = await requete.json()
            else:
                d = json.loads((await requete.post())["payload_json"])
        chemin = requete.match_info["chemin"].strip("/").split("/")
        try:
            if self.pannes:
                self.pannes -= 1
                raise Refus("panne simulée", 403, 50013)
            return self._reponse(await self._router(requete.method, chemin, d, requete.query))
        except Refus as exc:
            self.refus.append(f"{requete.method} /{'/'.join(chemin)} : {exc}")
            return self._reponse(dict(code=exc.code, message=str(exc)), exc.statut)

    @staticmethod
    def _reponse(corps, statut=200):
        # discord.py n'accepte que « application/json », sans charset.
        return web.Response(body=json.dumps(corps).encode(), status=statut,
                            headers={"Content-Type": "application/json"})

    async def _router(self, methode, c, d, q):
        if c == ["users", "@me"]:
            return self.moi
        if c == ["oauth2", "applications", "@me"]:
            return dict(id=str(BOT_ID), name="Autobuy", icon=None, description="", bot_public=False,
                        bot_require_code_grant=False, owner=self.proprio, verify_key="", flags=0)
        if c == ["users", "@me", "channels"]:
            return dict(id=str(MP), type=1, last_message_id=None, recipients=[self.proprio])
        if c[0] == "users":
            return next(u for u in (self.proprio, self.intrus) if u["id"] == c[1])
        if c[0] == "applications" and c[-1] == "commands" and methode == "PUT":
            for n in d:
                if not 1 <= len(n.get("description") or "x") <= 100:
                    raise Refus("description de commande invalide")
            publiees = [dict(n, id=str(self.ident()), application_id=str(BOT_ID),
                             version="1", default_member_permissions=None) for n in d]
            # Une publication remplace toute la liste, comme sur Discord.
            if c[2] == "guilds":
                self.commandes = [dict(n, guild_id=c[3]) for n in publiees]
                return self.commandes
            self.globales = publiees
            return self.globales
        if c[0] == "guilds" and c[2] == "channels" and methode == "POST":
            ident = self.ident()
            droits = [dict(o, id=str(o["id"]), allow=str(o["allow"]), deny=str(o["deny"]))
                      for o in d.get("permission_overwrites", [])]
            self.salons[ident] = self._salon(ident, d["name"], droits)
            await self._envoyer("CHANNEL_CREATE", self.salons[ident])
            return self.salons[ident]
        if c[0] == "channels" and c[2] == "messages":
            return self._messages(methode, int(c[1]), c[3:], d)
        if c[0] == "interactions" and c[3] == "callback":
            return self._accuse(int(c[1]), d)
        if c[0] == "webhooks":
            return self._suite(methode, c, d)
        raise Refus(f"route inconnue {methode} {'/'.join(c)}", 404, 0)

    def _messages(self, methode, salon, reste, d):
        if methode == "POST":
            verifier_message(d)
            if not d.get("content") and not d.get("embeds"):
                raise Refus("message vide", 400, 50006)
            m = dict(id=str(self.ident()), channel_id=str(salon), author=self.moi,
                     content=d.get("content") or "", timestamp="2026-01-01T00:00:00+00:00",
                     edited_timestamp=None, tts=False, mention_everyone=False, mentions=[],
                     mention_roles=[], attachments=[], embeds=d.get("embeds") or [], pinned=False,
                     type=0, components=d.get("components") or [])
            self.messages[int(m["id"])] = m
            return m
        if not reste:
            return sorted((m for m in self.messages.values() if int(m["channel_id"]) == salon),
                          key=lambda m: -int(m["id"]))
        m = self.messages.get(int(reste[0]))
        if m is None:
            raise Refus("message inconnu", 404, 10008)
        if methode == "PATCH":
            verifier_message(d)
            m.update({k: v for k, v in d.items() if k in ("content", "embeds", "components")},
                     content=d.get("content", m["content"]) or "")
        return m

    def _accuse(self, ident, d):
        r = self.reponses[ident]
        if r["type"] is not None:
            raise Refus("interaction déjà acquittée", 400, 40060)
        donnees = d.get("data") or {}
        if d["type"] == 9:
            verifier_modale(donnees)
        elif d["type"] in (4, 7):
            verifier_message(donnees)
            if d["type"] == 7:
                self.messages[r["message"]].update(
                    content=donnees.get("content") or "", components=donnees.get("components") or [])
        r.update(type=d["type"], modale=donnees if d["type"] == 9 else None)
        if donnees.get("content"):
            r["textes"].append(donnees["content"])
        r["fait"].set()
        return dict(interaction=dict(id=str(ident), type=2))

    def _suite(self, methode, c, d):
        r = self.reponses[int(c[2])]
        verifier_message(d)
        if r["type"] is None:
            raise Refus("webhook inconnu", 404, 10015)
        if methode == "PATCH" and r["type"] == 6:
            self.messages[r["message"]].update(
                content=d.get("content") or "", components=d.get("components") or [])
        r["textes"].append(d.get("content") or "")
        r["fait"].set()
        return dict(id=str(self.ident()), channel_id=str(SALON_BOTS), author=self.moi,
                    content=d.get("content") or "", timestamp="2026-01-01T00:00:00+00:00",
                    edited_timestamp=None, tts=False, mention_everyone=False, mentions=[],
                    mention_roles=[], attachments=[], embeds=[], pinned=False, type=0,
                    webhook_id=str(BOT_ID))

    # Gestes de l'utilisateur
    async def _interaction(self, genre, donnees, salon, qui, message=None, attendre=5):
        ident = self.ident()
        prive = salon == "mp"
        num = MP if prive else self.salon(salon)
        self.reponses[ident] = r = dict(type=None, textes=[], modale=None, fait=asyncio.Event(),
                                        message=int(message["id"]) if message else None)
        u = self.proprio if qui == PROPRIO else self.intrus
        p = dict(id=str(ident), application_id=str(BOT_ID), type=genre, token=str(ident), version=1,
                 data=donnees, channel_id=str(num), locale="fr", entitlements=[],
                 authorizing_integration_owners={}, context=1 if prive else 0, app_permissions="8",
                 attachment_size_limit=10485760,
                 channel=dict(id=str(num), type=1, recipients=[u]) if prive else self.salons[num])
        if prive:
            p["user"] = u
        else:
            p.update(guild_id=str(SERVEUR), member=self._membre(u), guild_locale="fr")
        if message:
            p["message"] = message
        await self._envoyer("INTERACTION_CREATE", p)
        async def reponse():
            while not (r["textes"] or r["modale"] or r["type"] == 7):
                r["fait"].clear()  # Un defer peut précéder la réponse.
                await r["fait"].wait()

        await asyncio.wait_for(reponse(), attendre)
        r["texte"] = "\n".join(r["textes"])
        return r

    async def commande(self, nom, sous=None, salon="general", qui=PROPRIO, **options):
        fiche = next(c for c in self.commandes if c["name"] == nom)
        opts = [dict(name=k, type=5 if isinstance(v, bool) else 3, value=v) for k, v in options.items()]
        if sous:
            opts = [dict(name=sous, type=1, options=opts)]
        return await self._interaction(
            2, dict(id=fiche["id"], name=nom, type=1, options=opts, guild_id=fiche["guild_id"]), salon, qui)

    def bouton(self, salon, libelle):
        for m in reversed(self.dans(salon)):
            for rangee in m["components"]:
                for b in rangee["components"]:
                    if b.get("label") == libelle:
                        return m, b
        raise AssertionError(f"Bouton « {libelle} » absent de {salon}")

    async def cliquer(self, salon, libelle, qui=PROPRIO):
        m, b = self.bouton(salon, libelle)
        await self._attendre_composant(int(m["id"]), b["custom_id"])
        return await self._interaction(3, dict(custom_id=b["custom_id"], component_type=2), salon, qui, m)

    async def remplir(self, salon, modale, *valeurs, qui=PROPRIO):
        await self._attendre_composant(None, modale["custom_id"])
        rangees = []
        champs = iter(valeurs)
        for r in modale["components"]:
            c = (r.get("components") or [r.get("component")])[0]
            rangees.append(dict(type=1, components=[
                dict(type=4, custom_id=c["custom_id"], value=next(champs))]))
        return await self._interaction(
            5, dict(custom_id=modale["custom_id"], components=rangees), salon, qui)


    async def _attendre_composant(self, message_id, ident):
        pret = self.composants_prets.setdefault((message_id, ident), asyncio.Event())
        await asyncio.wait_for(pret.wait(), 5)


@asynccontextmanager
async def faux_discord():
    """Démarre le serveur et y redirige discord.py le temps du bloc."""
    faux = FauxDiscord()
    enregistrer = discord.state.ConnectionState.store_view

    def store_view(etat, view, message_id=None):
        # Le serveur reçoit le message avant que le client ait installé les callbacks.
        enregistrer(etat, view, message_id)
        composants = [view] if isinstance(view, discord.ui.Modal) else view.children
        for composant in composants:
            ident = getattr(composant, "custom_id", None)
            if ident:
                faux.composants_prets.setdefault((message_id, ident), asyncio.Event()).set()

    app = web.Application()
    app.router.add_get("/passerelle/", faux.passerelle)
    app.router.add_route("*", "/api/{chemin:.*}", faux.api)
    lanceur = web.AppRunner(app)
    await lanceur.setup()
    site = web.TCPSite(lanceur, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    faux.url_ws = yarl.URL(f"ws://127.0.0.1:{port}/passerelle/")
    try:
        with (
            patch.object(discord.http.Route, "BASE", f"http://127.0.0.1:{port}/api"),
            patch.object(discord.state.ConnectionState, "store_view", store_view),
            patch.object(discord.gateway.DiscordWebSocket, "DEFAULT_GATEWAY", faux.url_ws),
        ):
            yield faux
    finally:
        await lanceur.cleanup()
