
"""Checkout direct Vinted : URL directe, repli sur la fiche, arrêt strict avant Payer."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from achat import (
    BOUTON_PAYER_PRET,
    Achat,
    id_annonce_vinted,
    ressource_a_bloquer,
    url_checkout_directe,
)
from searcher import config, database, ingest
from test_vinted_perf import ITEM, FakeBuyPage, FakeContext, FakeResp


class UrlCheckoutDirecte(unittest.TestCase):
    def test_urls_vinted_valides(self):
        cas = {
            "https://www.vinted.fr/items/11296598053": "11296598053",
            "https://www.vinted.fr/items/11296598053-iphone-14-pro-128-go": "11296598053",
            "https://www.vinted.fr/items/11296598053-iphone?referrer=catalog": "11296598053",
            "https://www.vinted.be/items/42-ram": "42",
            "https://www.vinted.es/items/77": "77",
            "https://www.vinted.it/items/88-ddr5/": "88",
        }
        for url, ident in cas.items():
            with self.subTest(url=url):
                self.assertEqual(id_annonce_vinted(url), ident)
        self.assertEqual(
            url_checkout_directe("https://www.vinted.fr/items/11296598053-iphone-14-pro"),
            "https://www.vinted.fr/checkout?purchase_items=11296598053",
        )
        self.assertEqual(
            url_checkout_directe("https://www.vinted.be/items/42-ram"),
            "https://www.vinted.be/checkout?purchase_items=42",
        )

    def test_urls_invalides_donnent_none(self):
        for url in (
            None,
            "",
            "https://www.vinted.fr/catalog?search_text=ddr5",
            "https://www.vinted.fr/items/abc",
            "https://www.vinted.fr/member/123",
            "http://www.vinted.fr/items/123",
            "https://vinted.fr.evil.com/items/123",
            "https://example.com/items/123",
            "pas une url",
        ):
            with self.subTest(url=url):
                self.assertIsNone(url_checkout_directe(url))

    def test_blocage_leger_garde_scripts_xhr_css(self):
        self.assertTrue(ressource_a_bloquer("image", "https://images.vinted.net/a.jpg"))
        self.assertTrue(ressource_a_bloquer("media", "https://www.vinted.fr/v.mp4"))
        self.assertTrue(ressource_a_bloquer("font", "https://www.vinted.fr/f.woff2"))
        self.assertTrue(ressource_a_bloquer("script", "https://www.googletagmanager.com/gtm.js"))
        for t in ("script", "xhr", "fetch", "stylesheet", "document"):
            self.assertFalse(ressource_a_bloquer(t, "https://www.vinted.fr/api/v2/x"))


class PageDirecte(FakeBuyPage):
    """Fausse page Playwright (avec route) : le checkout direct réussit ou non."""

    def __init__(self, direct_ok=True, redirection=None, statut_direct=200, bouton_payer=True, scenario=None):
        super().__init__(scenario)
        self.direct_ok = direct_ok
        self.redirection = redirection
        self.statut_direct = statut_direct
        self.bouton_payer = bouton_payer
        self.routes = []
        self.clics_payer = 0

    async def route(self, motif, handler):
        self.routes.append(motif)

    async def goto(self, url, **kwargs):
        self.gotos.append(url)
        if "purchase_items=" in url:
            if self.redirection:
                self.url = self.redirection
            else:
                self.url = url
            return FakeResp(self.statut_direct)
        self.url = url
        return FakeResp(200)

    async def evaluate(self, script, arg=None):
        s = script if isinstance(script, str) else ""
        if isinstance(arg, dict) and arg.get("payer") is True and "attendu" in arg:
            # Demande de clic Payer du moteur (CONTROLE avec payer=True).
            self.clics_payer += 1
            return arg.get("attendu")
        if s == BOUTON_PAYER_PRET:
            return self.bouton_payer
        if isinstance(arg, dict) and "prix" in arg:
            if "purchase_items=" in self.url and not self.direct_ok:
                return None
            self.controle_calls += 1
            return 4999
        return await super().evaluate(script, arg)


class ParcoursDirect(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = dict(config(), dry_run=False, autorisation_plateforme=True,
                        point_relais=["Relais d'essai — 1 rue du Test"])
        ingest(self.root, ITEM, self.cfg)
        with database(self.root) as db:
            ident, data, ts = db.execute("SELECT id,data,ts FROM events").fetchone()
        self.x = dict(json.loads(data), id=ident, ts=ts)

    def commander(self, page, simulation=False, **cfg):
        moteur = Achat(self.root, dict(self.cfg, **cfg), page)
        moteur.pw_context = FakeContext([page])
        moteur.notifier = AsyncMock()

        async def lancer():
            if simulation:
                return await moteur.simuler_jusqu_au_paiement(self.x)
            return await moteur.execute(self.x)

        return moteur, asyncio.run(lancer())

    def test_direct_reussit_sans_passer_par_la_fiche(self):
        page = PageDirecte(direct_ok=True)
        moteur, r = self.commander(page)
        self.assertIn("Paiement demandé", r)
        self.assertEqual(page.gotos, [url_checkout_directe(self.x["url"])])
        self.assertNotIn(self.x["url"], page.gotos)
        self.assertEqual(page.clics_payer, 1)
        self.assertEqual(moteur.chrono_checkout["mode"], "direct")
        for cle in ("t_nav_ms", "t_checkout_pret_ms", "t_total_ms"):
            self.assertIsInstance(moteur.chrono_checkout[cle], float)
        self.assertEqual(page.routes, ["**/*"])

    def test_repli_si_redirection_hors_checkout(self):
        page = PageDirecte(redirection="https://www.vinted.fr/")
        moteur, r = self.commander(page)
        self.assertIn("Paiement demandé", r)
        self.assertEqual(page.gotos[0], url_checkout_directe(self.x["url"]))
        self.assertIn(self.x["url"], page.gotos)
        self.assertEqual(moteur.chrono_checkout["mode"], "repli")

    def test_repli_si_erreur_404(self):
        page = PageDirecte(statut_direct=404)
        moteur, r = self.commander(page)
        self.assertIn("Paiement demandé", r)
        self.assertIn(self.x["url"], page.gotos)
        self.assertEqual(moteur.chrono_checkout["mode"], "repli")

    def test_repli_si_recapitulatif_absent(self):
        page = PageDirecte(direct_ok=False)
        moteur, r = self.commander(page)
        self.assertIn("Paiement demandé", r)
        self.assertIn(self.x["url"], page.gotos)
        self.assertEqual(moteur.chrono_checkout["mode"], "repli")

    def test_checkout_direct_desactivable(self):
        page = PageDirecte(direct_ok=True)
        moteur, r = self.commander(page, checkout_direct=False)
        self.assertIn("Paiement demandé", r)
        self.assertNotIn(url_checkout_directe(self.x["url"]), page.gotos)
        self.assertEqual(moteur.chrono_checkout["mode"], "repli")

    def test_simulation_benchmark_ne_clique_jamais_payer_direct(self):
        page = PageDirecte(direct_ok=True)
        moteur, r = self.commander(page, simulation=True, dry_run=True)
        self.assertIn("bouton Payer prêt", r)
        self.assertIn("aucun clic Payer", r)
        self.assertEqual(page.clics_payer, 0)
        self.assertFalse(moteur.pending)
        self.assertEqual(moteur.chrono_checkout["mode"], "direct")

    def test_simulation_benchmark_ne_clique_jamais_payer_repli(self):
        page = PageDirecte(redirection="https://www.vinted.fr/")
        moteur, r = self.commander(page, simulation=True, dry_run=False)
        self.assertIn("aucun clic Payer", r)
        self.assertEqual(page.clics_payer, 0)
        self.assertEqual(moteur.chrono_checkout["mode"], "repli")

    def test_dry_run_appel_checkout_direct_ne_paie_pas(self):
        page = PageDirecte(direct_ok=True)
        moteur = Achat(self.root, dict(self.cfg, dry_run=True), page)
        moteur.pw_context = FakeContext([page])
        moteur.notifier = AsyncMock()
        r = asyncio.run(moteur.checkout(self.x))
        self.assertIn("aucun clic Payer", r)
        self.assertEqual(page.clics_payer, 0)

    def test_simulation_bouton_payer_absent(self):
        page = PageDirecte(direct_ok=True, bouton_payer=False)
        moteur, r = self.commander(page, simulation=True)
        self.assertIn("non prêt", r)
        self.assertEqual(page.clics_payer, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)

