import asyncio
import logging
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock

from playwright.async_api import async_playwright

from achat import url_checkout_directe, Achat, latest, permitted
import discord
from discord_achat import fresh, notify, watch, private_channel
from assistant_ram import enqueue
from searcher import run
from fictif import ARTICLE, paiement
from searcher import config, ingest

D = dict(
    titre="RAM DDR5 16 Go SO-DIMM",
    description="Fonctionne parfaitement",
    url="https://www.vinted.fr/items/42",
    disponible=True,
    prix="40",
)


class Clic(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = dict(
            config(),
            dry_run=True,
            proprietaire_id=11,
            mp_id=22,
            autorisation_plateforme=False,
        )
        ingest(self.root, D, self.cfg)
        self.x = fresh(self.root, 0)[0]
        self.engine = Achat(self.root, self.cfg)
        self.channel = Obj(
            id=22,
            type=discord.ChannelType.private,
            recipient=Obj(id=11),
            send=AsyncMock(return_value=Obj(id=77)),
        )
        self.i = Obj(
            user=Obj(id=11),
            channel_id=22,
            guild_id=None,
            client=Obj(user=Obj(id=88)),
            message=Obj(id=77, author=Obj(id=88), edit=AsyncMock()),
            response=Obj(defer=AsyncMock(), send_message=AsyncMock()),
            followup=Obj(send=AsyncMock()),
        )

    async def button(self):
        await notify(self.channel, self.engine, self.x)
        kwargs = self.channel.send.call_args.kwargs
        self.assertEqual(kwargs["content"], "<@11>")
        self.assertFalse(kwargs["allowed_mentions"].everyone)
        self.assertEqual(len(kwargs["view"].children), 1)
        return kwargs["view"].children[0]

    async def test_mp(self):
        user = Obj(id=11, bot=False, create_dm=AsyncMock(return_value=self.channel))
        client = Obj(
            user="Bot test",
            application_info=AsyncMock(return_value=Obj(team=None, owner=user)),
            fetch_user=AsyncMock(return_value=user),
        )
        cfg = {"proprietaire_id": 0}
        with self.assertRaises(SystemExit):
            await private_channel(client, cfg, lambda _: "autre")
        user.create_dm.assert_not_called()
        self.assertIs(
            await private_channel(client, cfg, lambda _: str(user)), self.channel
        )
        self.assertEqual(cfg, dict(proprietaire_id=11, mp_id=22))
        self.channel.type = discord.ChannelType.text
        with self.assertRaises(SystemExit):
            await private_channel(client, cfg, lambda _: str(user))
        self.channel.send.assert_not_called()

    async def test_pipeline(self):
        baseline = set(logging.getLogger().handlers)
        client = Obj(
            wait_until_ready=AsyncMock(),
        )
        start = time.time()
        worker = asyncio.create_task(asyncio.to_thread(run, self.root, self.cfg))
        watcher = asyncio.create_task(watch(client, self.engine, start, self.channel))
        try:
            for price in ["65", "41", "41"]:
                enqueue(self.root, dict(D, prix=price))
            async with asyncio.timeout(4):
                while self.channel.send.await_count < 2:
                    await asyncio.sleep(0.005)
            print(f"Fichier → ping fictif {(time.time() - start) * 1000:.1f} ms")
            await asyncio.sleep(0.31)
            self.assertEqual(self.channel.send.await_count, 2)
            self.assertNotIn("view", self.channel.send.await_args_list[0].kwargs)
            self.assertIn("view", self.channel.send.await_args_list[1].kwargs)
        finally:
            (self.root / "STOP").touch()
            await asyncio.gather(worker, watcher)
            for h in set(logging.getLogger().handlers) - baseline:
                logging.getLogger().removeHandler(h)
                h.close()

    async def test_roles(self):
        self.engine.execute = AsyncMock(return_value="OK")
        b = await self.button()
        for obj, key in [
            (self.i.user, "id"),
            (self.i, "channel_id"),
            (self.i, "guild_id"),
            (self.i.message, "id"),
            (self.i.message.author, "id"),
        ]:
            old = getattr(obj, key)
            setattr(obj, key, 666)
            await b.callback(self.i)
            setattr(obj, key, old)
        self.engine.execute.assert_not_called()
        await asyncio.gather(b.callback(self.i), b.callback(self.i))
        self.engine.execute.assert_awaited_once()

    async def test_ack(self):
        self.engine.execute = AsyncMock()
        self.i.response.defer.side_effect = TimeoutError()
        await (await self.button()).callback(self.i)
        self.engine.execute.assert_not_called()

    async def test_arret(self):
        self.assertFalse(permitted(dict(self.cfg, dry_run=False)))
        self.assertIn("Simulation", await self.engine.execute(self.x))
        self.assertFalse(self.engine.valid(dict(self.x, ts=time.time() - 91)))
        (self.root / "STOP").touch()
        self.assertFalse(self.engine.valid(self.x))

    async def test_changement(self):
        ingest(self.root, dict(D, prix=41), self.cfg)
        self.assertFalse(latest(self.root, self.x))
        self.assertIn("modifiée", await self.engine.execute(self.x))

    async def test_edge(self):
        self.cfg.update(dry_run=False, autorisation_plateforme=True)
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(channel="msedge", headless=True)
            ctx = await browser.new_context(service_workers="block")
            page = await ctx.new_page()
            self.engine.page = page
            html = ARTICLE
            cart = paiement()
            paths = []

            async def local(route):
                url = route.request.url
                paths.append(url)
                if url == D["url"]:
                    await route.fulfill(
                        content_type="text/html; charset=utf-8", body=html
                    )
                elif url == "https://www.vinted.fr/checkout?purchase_id=999":
                    await route.fulfill(
                        content_type="text/html; charset=utf-8", body=cart
                    )
                elif url == "https://www.vinted.fr/":
                    # Retour à l'accueil après un refus. Même origine : un clic
                    # Payer resterait visible dans sessionStorage.
                    await route.fulfill(content_type="text/html", body="<p>Accueil</p>")
                else:
                    await route.abort()

            await ctx.route("**/*", local)
            b = await self.button()
            self.assertFalse(paths)
            html = ARTICLE.replace("40,00", "41,00")
            await b.callback(self.i)
            self.assertIn("diffère", self.i.followup.send.call_args.args[0])
            # Le checkout direct est tenté d'abord (URL directe), puis repli sur la fiche.
            self.assertEqual(paths[0], url_checkout_directe(D["url"]))
            self.assertEqual([u for u in paths if "/items/" in u], [D["url"]])
            html = ARTICLE
            for cart in (paiement("50,01", "7,51"), paiement(ident=41)):
                await page.goto("about:blank")
                self.engine = Achat(self.root, self.cfg, page)
                await (await self.button()).callback(self.i)
                self.assertEqual(page.url, "https://www.vinted.fr/")
                self.assertIsNone(await page.evaluate("sessionStorage.payer"))
                self.assertTrue(latest(self.root, self.x))
            cart = paiement("50,00", "7,50")
            await page.goto("about:blank")
            self.engine = Achat(self.root, self.cfg, page)
            b = await self.button()
            t = time.perf_counter()
            await asyncio.gather(b.callback(self.i), b.callback(self.i))
            print(
                "Clic fictif → paiement simulé %.1f ms"
                % ((time.perf_counter() - t) * 1000)
            )
            # La réponse d'abord : elle dit pourquoi le bot a renoncé.
            self.assertIn("50.00", self.i.followup.send.call_args.args[0])
            self.assertEqual(await page.evaluate("sessionStorage.payer"), "oui")
            self.assertFalse(latest(self.root, self.x))
            await browser.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
