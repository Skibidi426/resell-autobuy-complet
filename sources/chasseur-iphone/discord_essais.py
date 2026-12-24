"""Mode Discord explicite. Aucun scanner, aucune boucle Vinted, aucun clic d'achat."""

import asyncio
import logging
import sys
import time
from pathlib import Path

import discord
from discord import app_commands
from playwright.async_api import Error as ChromeError

import autocop
import vinted
from autobuy import BoutonAutobuy
from bot import verrou_unique
from chrome_local import Chrome
from discord_brouillons_seuls import Atelier
from moteur import Base, charger_config

log = logging.getLogger("essais")


class Essai:
    def __init__(self, canal="chrome"):
        self.chrome = Chrome(canal)
        self.verrou = asyncio.Lock()

    async def montrer(self):
        async with self.verrou:
            if vinted.session_bloquee.is_set():
                return "Session bloquée, arrêt."
            ancien = self.chrome.page
            nouveau = ancien is None or ancien.is_closed()
            page = await self.chrome.ouvrir("Connexion AUTOCOP · essais")
            fenetre = await self.chrome.etat()
            await self.chrome.cdp.send(
                "Browser.setWindowBounds",
                {"windowId": fenetre["windowId"], "bounds": {"windowState": "normal"}},
            )
            await page.bring_to_front()
            if nouveau:
                await page.goto(
                    "https://www.vinted.fr/",
                    wait_until="domcontentloaded",
                    timeout=30000,
                )
            return autocop.ETATS_SESSION[await autocop.session(page)]

    async def lancer(self, bot, numero, payer):
        if self.verrou.locked():
            return "Test en cours."
        async with self.verrou:
            page = self.chrome.page
            etat = await autocop.session(page)
            if etat != "connecte":
                return autocop.ETATS_SESSION[etat]
            if not 0 < numero < 10**16:
                return "Annonce invalide."
            t = time.perf_counter()
            try:
                await self.chrome.reduire()
                await page.goto(
                    vinted.url_annonce(numero), wait_until="commit", timeout=13000
                )
                etat = await page.wait_for_function(
                    autocop.OBSERVER, arg=str(numero), polling=30, timeout=14000
                )
                if await etat.json_value() != "pret":
                    return "Annonce indisponible. Aucun clic."
                ms = round(1000 * (time.perf_counter() - t))
                fiche = await page.evaluate(autocop.FICHE, str(numero))
                if not fiche or not fiche["connecte"]:
                    return "Fiche ou connexion non vérifiable. Aucun clic."
                mode = "AUTOCOP" if payer else "AUTOBUY"
                return f"Test {mode} · Acheter prêt en {ms} ms depuis la navigation. Aucun clic, réservation ou paiement."
            except (ChromeError,OSError,TimeoutError):
                return "Fiche inaccessible ou bouton non prêt. Aucun clic."


class ClientTest(Atelier):
    def __init__(self, base):
        super().__init__(base)
        self.achat = Essai("msedge" if "--edge" in sys.argv else "chrome")
        self.affiche = False

    async def setup_hook(self):
        await super().setup_hook()
        self.add_dynamic_items(BoutonAutobuy, autocop.BoutonAutocop)
        groupe = app_commands.Group(name="autocop", description="Essais isolés")

        @groupe.command(name="etat")
        async def etat(interaction: discord.Interaction):
            await self.action(interaction, False)

        @groupe.command(name="connexion")
        async def connexion(interaction: discord.Interaction):
            await self.action(interaction, True)

        self.tree.add_command(groupe)

    async def action(self, interaction, ouvrir):
        if interaction.user.id != self.proprietaire_id:
            return await interaction.response.send_message(
                "Réservé au propriétaire.", ephemeral=True
            )
        await interaction.response.defer(ephemeral=True, thinking=True)
        info = (
            await self.achat.montrer()
            if ouvrir
            else autocop.ETATS_SESSION[await autocop.session(self.achat.chrome.page)]
        )
        await interaction.followup.send(
            "Test uniquement · recherche et achats désactivés. " + info, ephemeral=True
        )

    async def on_ready(self):
        await super().on_ready()
        if self.installe and not self.affiche:
            self.affiche = True
            try:
                log.info("Chrome %s", await self.achat.montrer())
            except (ChromeError,OSError,TimeoutError) as exc:
                log.error("Chrome %s", type(exc).__name__)

    async def close(self):
        await self.achat.chrome.fermer()
        await super().close()


if __name__ == "__main__":
    logging.basicConfig(
        filename=Path(__file__).with_suffix(".log"),
        encoding="utf-8",
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    verrou = verrou_unique()
    cfg = charger_config()
    ClientTest(Base(cfg)).run(cfg.token, log_handler=None)
