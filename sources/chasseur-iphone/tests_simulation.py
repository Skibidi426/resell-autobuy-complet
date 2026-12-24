"""Parcours Discord simulé et vrai Edge hors ligne, sans compte."""
import asyncio
import contextlib
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import autobuy
import simulation
import vinted
from tests_autobuy import FausseBase, ram


class Simulation(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.assertTrue(autobuy.SIMULATION)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = Path(tmp.name) / "test.db"
        self.base = FausseBase()
        self.base.cnx = lambda: contextlib.closing(sqlite3.connect(db))
        with self.base.cnx() as c:
            c.executescript("""CREATE TABLE pc(id INTEGER PRIMARY KEY, titre, prix, statut);
                INSERT INTO pc VALUES(123, '<img src=x>', 10, 'alerte'),
                (1234, 'autre', 12, 'alerte'), (5, 'ancienne', 3, 'expire');""")
        self.s = simulation.Simulateur()
        self.addAsyncCleanup(self.s.fermer)
        self.bot = SimpleNamespace(simulateur=self.s, base=self.base, proprietaire_id=7)

    async def test_bouton_et_doublons(self):
        interaction = SimpleNamespace(client=self.bot, user=SimpleNamespace(id=7),
                                      response=AsyncMock(), followup=AsyncMock())
        with patch.object(autobuy, "_publier") as envoi:
            bouton = autobuy.BoutonAutobuy(123)
            await asyncio.gather(bouton.callback(interaction), bouton.callback(interaction))
            reponses = [a.args[0] for a in interaction.followup.send.await_args_list]
            self.assertEqual(sum(r.startswith("✅") for r in reponses), 1, reponses)
            self.assertEqual(sum("déjà" in r for r in reponses), 1)
            self.assertTrue(all(a.kwargs["ephemeral"] for a in interaction.followup.send.await_args_list))
            self.assertEqual(self.s.page.url, "about:blank")
            self.assertEqual(await self.s.page.locator("img").count(), 0)
            self.assertEqual(await self.s.page.locator("output").text_content(), "123")
            self.assertIn("✅", await self.s.lancer(self.base, 1234))
            self.assertEqual(await self.s.page.locator("output").text_content(), "1234")
            self.assertIn("✅", await self.s.lancer(self.base, 0))
            envoi.assert_not_called()

    async def test_ordre_interdit(self):
        for i in (-1, 2**64, "123", True, 5, 678):
            self.assertNotIn("✅", await self.s.lancer(self.base, i))
        self.assertIsNone(self.s.page)
        with self.assertRaises(RuntimeError):
            autobuy.ouvrir(self.base, 123)
        with patch.object(autobuy.toutes_discord, "juger"), patch.object(autobuy, "_publier") as envoi:
            self.assertIsNone(autobuy.lancer_auto(self.bot, ram()))
            autobuy.placer(self.base, 123)
            envoi.assert_not_called()
            self.assertIsNone(self.base.interne("autobuy_jour"))

    def test_cout_nul(self):
        ev = ram(total=0, port=0)
        self.assertTrue(autobuy.pourquoi_pas(self.base, ev))
        self.assertNotIn("FONCE", autobuy.verdict(self.base, ev))
        self.assertIn("inconnu", autobuy.note(ev))

    def test_offres_et_images_en_liste(self):
        page = '<script type="application/ld+json">{"@type":"Product","offers":[{"price":"20","availability":"InStock"}],"image":[{"url":"photo"}]}</script>'
        f = vinted.lire_fiche(page)
        self.assertEqual((f.prix, f.disponible, f.image), (20, True, "photo"))
