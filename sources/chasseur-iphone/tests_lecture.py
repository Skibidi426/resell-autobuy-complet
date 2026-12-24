"""Pas de demande Vinted ni Discord pendant ces tests."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import autobuy
import lecture_vinted as lecture


class LectureTests(unittest.IsolatedAsyncioTestCase):
    def test_autorisations(self):
        def accepte(url, typ="document", methode="GET", source=None):
            return lecture.autorise(
                SimpleNamespace(
                    url=url, resource_type=typ, method=methode, redirected_from=source
                ),
                123,
            )

        url = "https://www.vinted.fr/items/123-veste"
        self.assertTrue(accepte(url))
        self.assertFalse(accepte(url, methode="POST"))
        self.assertFalse(accepte(url, source="autre"))
        self.assertFalse(accepte(url.replace("123", "1234")))
        self.assertFalse(accepte(url.replace("items", "checkout")))
        self.assertFalse(accepte(url.replace(".fr", ".fr.example.com")))
        self.assertFalse(accepte(url + "?buy=true"))
        self.assertFalse(accepte(url, "xhr"))
        self.assertTrue(accepte(url + "?_rsc=A12-x", "fetch"))
        self.assertFalse(accepte(url + "?_rsc=A12-x&action=checkout", "fetch"))
        self.assertFalse(accepte(url + "?_rsc=A12-x", "fetch", "POST"))
        self.assertFalse(accepte(url.replace("123", "1234") + "?_rsc=x", "fetch"))
        self.assertFalse(accepte(url + "?_rsc=A12-x", "document"))
        self.assertTrue(
            accepte("https://marketplace-web-assets.vinted.com/app.js", "script")
        )

    def test_derivation_temps(self):
        self.assertEqual(autobuy.delai_discord(100 << 22, 240 << 22, 80), (60, 140))
        self.assertEqual(autobuy.delai_discord(100 << 22, 150 << 22, 80), (0, 50))
        self.assertIsNone(autobuy.delai_discord(100 << 22, 50 << 22, 10))

    async def test_vrai_parcours_sans_ordre(self):
        bot = SimpleNamespace(
            lecture=SimpleNamespace(lancer=AsyncMock(return_value="✅ test")),
            proprietaire_id=1,
        )
        i = SimpleNamespace(
            id=100 << 22,
            client=bot,
            user=SimpleNamespace(id=1),
            response=AsyncMock(),
            edit_original_response=AsyncMock(),
        )
        i.response.send_message.return_value = SimpleNamespace(message_id=240 << 22)
        with (
            patch.object(autobuy, "ouvrir") as ordre,
            patch.object(autobuy, "_publier") as publier,
        ):
            await autobuy.BoutonAutobuy(123).callback(i)
            ordre.assert_not_called()
            publier.assert_not_called()
        self.assertTrue(i.response.send_message.await_args.kwargs["ephemeral"])
        self.assertEqual(bot.lecture.lancer.await_args.args[1], 123)
        self.assertIn("140 ms", i.edit_original_response.await_args.kwargs["content"])

    async def test_pause(self):
        l = lecture.Lecture(None)
        self.assertIn(
            "Pause", await l.lancer(SimpleNamespace(bloque_jusqua=1e11), 123, 0)
        )
        l.occupe = True
        self.assertIn("cours", await l.lancer(None, 123, 0))

    async def test_prechargement_et_reouverture(self):
        import time
        import asyncio
        from unittest.mock import Mock

        l = lecture.Lecture()
        bot = SimpleNamespace(
            bloque_jusqua=0, base=SimpleNamespace(get=lambda nom: True)
        )
        l.fenetre = AsyncMock()
        l.selectionner = AsyncMock()

        async def faux(bot, fiche, url):
            fiche.etat = "pret"
            fiche.page = SimpleNamespace(
                is_closed=Mock(return_value=False),
                evaluate=AsyncMock(return_value="pret"),
                close=AsyncMock(),
            )

        l.charger = AsyncMock(side_effect=faux)
        url = "https://www.vinted.fr/items/123-fiche"
        l.precharger(bot, 123, url)
        f = l.fiches[123]
        l.precharger(bot, 123, url)
        await f.tache
        texte = await l.lancer(bot, 123, time.perf_counter())
        self.assertIn("préchargé", texte)
        l.selectionner.assert_awaited_once_with(f)
        self.assertEqual(l.charger.await_count, 1)
        f.page.is_closed.return_value = True
        self.assertIn("direct", await l.lancer(bot, 123, time.perf_counter()))
        self.assertEqual(l.charger.await_count, 2)
        f = l.fiches[123]
        f.depart -= l.DUREE + 1
        self.assertIn("direct", await l.lancer(bot, 123, time.perf_counter()))
        await asyncio.sleep(0)
        f.page.close.assert_awaited_once()
        self.assertEqual(l.charger.await_count, 3)
        l.fiches[123].page.evaluate.return_value = "indisponible"
        self.assertIn("vendu", await l.lancer(bot, 123, time.perf_counter()))

    async def test_prechargement_suspendu(self):
        l = lecture.Lecture()
        bot = SimpleNamespace(
            bloque_jusqua=1e11, base=SimpleNamespace(get=lambda nom: True)
        )
        l.precharger(bot, 123, "https://www.vinted.fr/items/123")
        self.assertFalse(l.fiches)
        bot.bloque_jusqua = 0
        bot.base.get = lambda nom: False
        l.precharger(bot, 123, "https://www.vinted.fr/items/123")
        self.assertFalse(l.fiches)

    def test_reutilisation_onglet(self):
        from unittest.mock import Mock

        l = lecture.Lecture()
        ancienne = lecture.Fiche(12, 0, Mock(), 123, Mock(), "pret")
        ancienne.page.is_closed.return_value = False
        ancienne.page.url = "https://www.vinted.fr/items/12-pc"
        ancienne.tache.done.return_value = True
        l.fiches[12] = ancienne
        cible = lecture.Fiche(120, 1)
        l.selection = 12
        self.assertFalse(l.reutiliser(cible))
        l.selection = 120
        self.assertTrue(l.reutiliser(cible))
        self.assertIs(l.cibles[ancienne.page], cible)
        self.assertNotIn(12, l.fiches)
        self.assertEqual(cible.onglet, 123)

    async def test_navigation_interne_et_refus(self):
        from playwright.async_api import TimeoutError

        l = lecture.Lecture()
        p = AsyncMock()
        f = lecture.Fiche(42, 0, p, rapide=True)
        p.wait_for_function.return_value.json_value.return_value = "pret"
        url = "https://www.vinted.fr/items/42-test"
        self.assertEqual(await l.naviguer(f, url), "pret")
        p.goto.assert_not_called()
        f.statut = 429
        p.wait_for_function.side_effect = TimeoutError("timeout")
        self.assertEqual(await l.naviguer(f, url), "verification")
        p.goto.assert_not_called()

    async def test_repli_page_complete(self):
        l = lecture.Lecture()
        p = AsyncMock()
        p.evaluate.return_value = False
        p.goto.return_value.status = 200
        p.wait_for_function.return_value.json_value.return_value = "pret"
        f = lecture.Fiche(42, 0, p, rapide=True)
        self.assertEqual(
            await l.naviguer(f, "https://www.vinted.fr/items/42-test"), "pret"
        )
        self.assertFalse(f.rapide)
        p.goto.assert_awaited_once()
