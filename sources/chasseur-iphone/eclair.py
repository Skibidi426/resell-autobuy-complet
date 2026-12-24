"""
Alerte éclair : quand un titre annonce une excellente affaire, on envoie d'abord JUSTE le prix, le titre et le lien, le plus
vite possible. L'annonce est lue juste après, et le même message est complété (prix, marge, photo, boutons) ou retiré.
"""
from __future__ import annotations

import asyncio
import logging
import time

import aiohttp
import discord

import autobuy
import autocop
import envoi
import toutes_discord
import vinted
from moteur import euros

log = logging.getLogger("chasseur")
GRIS = 0x95A5A6


def texte_eclair(titre: str, url: str, prix: float) -> str:
    return f"⚡ **{euros(prix)}** · **{discord.utils.escape_markdown(' '.join(titre.split())[:200])}**\n<{url}>"


def bouton_achat(id_: int) -> discord.ui.View:
    """⚡ AUTOBUY ouvre la page de paiement sur le PC : le premier qui l'ouvre réserve l'article. C'est toujours toi qui paies."""
    vue = discord.ui.View(timeout=None)
    vue.add_item(autobuy.BoutonAutobuy(id_))
    vue.add_item(autocop.BoutonAutocop(id_))
    return vue


class Eclairs:
    def __init__(self, bot):
        self.bot = bot
        self.taches: dict[int, asyncio.Task] = {}
        self._en_cours: set[int] = set()  # messages en train d'être remplacés : pas un second éclair pendant ce temps
        self._au_salon: dict[int, discord.Message | None] = {}
        self._prevenus: dict[int, set[int]] = {}  # annonce -> abonnés qui ont reçu l'éclair en MP
        self._mp: dict[int, discord.abc.Messageable] = {}  # évite de redemander l'utilisateur à Discord à chaque alerte

    def rappels(self, cle_salon: str):
        """Les deux fonctions à donner à un scanner, appelables depuis son thread : sur_eclair(ev) et sur_fausse(id, raison)."""
        boucle = asyncio.get_running_loop()
        return (lambda ev: boucle.call_soon_threadsafe(self.lancer, ev.annonce_id, ev.titre, ev.url, ev.prix, cle_salon, ev.marge),
                lambda id_, raison: envoi.lancer(boucle, self.annuler(id_, raison), "Alerte éclair"))

    def lancer(self, id_: int, titre: str, url: str, prix: float, cle_salon: str, marge: float | None = None):
        if id_ not in self.taches and id_ not in self._en_cours:
            if autobuy.SIMULATION and getattr(self.bot, "lecture", None):
                try:
                    self.bot.lecture.precharger(self.bot, id_, url)
                except Exception:
                    log.exception("Préchargement éclair")
            if not autobuy.SIMULATION and cle_salon == "ram_salon":  # la RAM part en quelques minutes : l'onglet du PC se place dessus tout de suite
                asyncio.create_task(asyncio.to_thread(autobuy.placer, self.bot.base, id_))
            seuil = marge if cle_salon in ("salon", "pc_salon") else None  # la RAM et les SSD ont leur propre seuil de MP
            self.taches[id_] = asyncio.create_task(self._envoyer(id_, texte_eclair(titre, url, prix), self.bot.base.get(cle_salon), seuil))

    async def _mp_de(self, user_id: int):
        if user_id not in self._mp:
            self._mp[user_id] = self.bot.get_user(user_id) or await self.bot.fetch_user(user_id)
        return self._mp[user_id]

    async def _salon(self, salon_id: int):
        return self.bot.get_channel(salon_id) or await self.bot.fetch_channel(salon_id)

    async def _un(self, cible, texte: str, id_: int):
        try:
            return await (await cible).send(texte, view=bouton_achat(id_))
        except (discord.HTTPException, aiohttp.ClientError, OSError, asyncio.TimeoutError) as e:
            log.warning("Alerte éclair : envoi impossible (%s)", e)
            return None  # l'alerte complète partira normalement

    async def _envoyer(self, id_: int, texte: str, salon_id: int, marge: float | None = None) -> list[discord.Message]:
        debut = time.monotonic()
        abonnes = [a["user_id"] for a in self.bot.base.abonnes() if marge is None or marge >= a["seuil"]]
        cibles = [self._mp_de(u) for u in abonnes] + ([self._salon(salon_id)] if salon_id else [])
        recus = await asyncio.gather(*(self._un(c, texte, id_) for c in cibles))
        self._prevenus[id_] = {u for u, m in zip(abonnes, recus) if m}
        messages = [m for m in recus if m]
        if salon_id:
            self._au_salon[id_] = recus[-1]  # None : le salon n'a rien reçu, l'alerte complète devra y partir
        log.info("Alerte éclair %s envoyée en %.1f s", id_, time.monotonic() - debut)
        return messages

    async def _modifier(self, id_: int, **contenu) -> bool:
        """Vrai si l'alerte est bien à jour dans le salon (ou en MP quand il n'y a pas de salon)."""
        if not (tache := self.taches.pop(id_, None)):
            return False
        self._en_cours.add(id_)
        try:
            try:
                messages = await tache
            except Exception:  # l'éclair a planté : surtout ne pas perdre l'alerte complète avec
                log.exception("Alerte éclair %s", id_)
                messages = []

            async def changer(m):
                await m.edit(**contenu)
                return True

            faits = await asyncio.gather(*(envoi.persister(lambda m=m: changer(m), "Mise à jour de l'alerte éclair") for m in messages))
            if id_ not in self._au_salon:  # pas de salon réglé : un MP suffit
                return any(faits)
            salon = self._au_salon.pop(id_)
            return any(ok for m, ok in zip(messages, faits) if m is salon)
        finally:
            self._en_cours.discard(id_)

    def a_eu_un_mp(self, id_: int, user_id: int) -> bool:
        return user_id in self._prevenus.get(id_, ())

    async def completer(self, id_: int, embed: discord.Embed, view) -> bool:
        """Remplace « titre + lien » par l'alerte complète. False s'il n'y avait pas d'alerte éclair."""
        toutes_discord.garder(id_, embed)
        return await self._modifier(id_, content=None, embed=embed, view=view)

    async def annuler(self, id_: int, raison: str):
        if not raison:
            await self._modifier(id_, content=f"⚠️ Je n'ai pas pu lire cette annonce, vérifie bien avant d'acheter :\n<{vinted.url_annonce(id_)}>")
            self._prevenus.pop(id_, None)  # si elle est lue au tour suivant, l'alerte complète doit partir aussi en MP
            return
        log.info("Alerte éclair %s retirée : %s", id_, raison)
        await self._modifier(id_, content=None, view=None, embed=discord.Embed(title=f"⛔ Retirée · {raison}"[:256], url=vinted.url_annonce(id_), color=GRIS))
