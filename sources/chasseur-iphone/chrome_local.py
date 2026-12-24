"""Une fenêtre Chrome réduite par usage, sans débogage réseau ni profil personnel."""

import asyncio
from contextlib import suppress
from urllib.parse import quote

from playwright.async_api import async_playwright


class Chrome:
    def __init__(self, canal="chrome"):
        if canal not in ("chrome","msedge"):
            raise ValueError("Navigateur inconnu")
        self.canal=canal
        self.pilote = self.navigateur = self.page = self.contexte = self.cdp = None
        self.verrou = asyncio.Lock()

    async def ouvrir(self, accueil):
        async with self.verrou:
            if (
                self.page
                and not self.page.is_closed()
                and self.navigateur.is_connected()
            ):
                return self.page
            await self.fermer()
            try:
                self.pilote = await async_playwright().start()
                self.navigateur = await self.pilote.chromium.launch(
                    channel=self.canal,
                    headless=False,
                    timeout=25000,
                    args=["--no-startup-window", "--start-minimized", "--no-first-run"],
                )
                d = self.cdp = await self.navigateur.new_browser_cdp_session()
                ancien = set(
                    (await d.send("Target.getBrowserContexts"))["browserContextIds"]
                )
                c = self.contexte = await self.navigateur.new_context(
                    no_viewport=True,
                    accept_downloads=False,
                    service_workers="block",
                    locale="fr-FR",
                )
                (ident,) = (
                    set(
                        (await d.send("Target.getBrowserContexts"))["browserContextIds"]
                    )
                    - ancien
                )
                async with c.expect_page(timeout=8000) as evenement:
                    rep = await d.send(
                        "Target.createTarget",
                        dict(
                            url="data:text/html;charset=utf-8," + quote(accueil),
                            browserContextId=ident,
                            background=True,
                            newWindow=True,
                            windowState="minimized",
                        ),
                    )
                self.cible = rep["targetId"]
                self.page = await evenement.value
                await self.page.wait_for_load_state("domcontentloaded")
                await self.reduire()
                return self.page
            except BaseException:
                await self.fermer()
                raise

    async def etat(self):
        return await self.cdp.send(
            "Browser.getWindowForTarget", {"targetId": self.cible}
        )

    async def reduire(self):
        w = await self.etat()
        if w["bounds"]["windowState"] != "minimized":
            await self.cdp.send(
                "Browser.setWindowBounds",
                {"windowId": w["windowId"], "bounds": {"windowState": "minimized"}},
            )

    async def fermer(self):
        for obj, nom in ((self.navigateur, "close"), (self.pilote, "stop")):
            if obj:
                with suppress(Exception):
                    await asyncio.wait_for(getattr(obj, nom)(), 8)
        self.pilote = self.navigateur = self.page = self.contexte = self.cdp = None
