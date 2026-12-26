
"""Checkout direct Vinted : URL directe, repli sur la fiche, arrêt strict avant Payer."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from achat import (
    BOUTON_ACHETER_EN_COURS,
    BOUTON_ACHETER_HYDRATE,
    BOUTON_PAYER_PRET,
    Achat,
    id_annonce_vinted,
    relais_autorise,
    ressource_a_bloquer,
    url_checkout_directe,
    url_vinted_achat_valide,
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
        options = dict(self.cfg, checkout_direct=True)
        options.update(cfg)
        moteur = Achat(self.root, options, page)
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
        moteur = Achat(self.root, dict(self.cfg, dry_run=True, checkout_direct=True), page)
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




class GardeUrlNonVinted(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = dict(config(), dry_run=False, autorisation_plateforme=True)

    def test_url_vinted_achat_valide(self):
        self.assertTrue(url_vinted_achat_valide("https://www.vinted.fr/items/1234567890"))
        self.assertTrue(url_vinted_achat_valide("https://www.vinted.fr/items/1234567890-ram-ddr5"))
        self.assertTrue(url_vinted_achat_valide("https://vinted.fr/items/1234567890"))
        for bad in (
            "https://www.leboncoin.fr/ad/ordinateurs/1234567890",
            "https://www.vinted.be/items/1234567890",
            "https://www.vinted.fr/catalog?search_text=ddr5",
            "http://www.vinted.fr/items/1234567890",
            "https://vinted.fr.evil.com/items/1234567890",
            "",
            None,
        ):
            with self.subTest(url=bad):
                self.assertFalse(url_vinted_achat_valide(bad))

    def test_execute_refuse_leboncoin_sans_ouvrir_navigateur(self):
        moteur = Achat(self.root, self.cfg, page=None)
        moteur.assurer_page = AsyncMock(side_effect=AssertionError("Edge ne doit jamais être ouvert"))
        x = dict(ITEM, url="https://www.leboncoin.fr/ad/ordinateurs/1234567890", id=1, ts=10**12)
        res = asyncio.run(moteur.execute(x))
        self.assertIn("hors Vinted", res)
        moteur.assurer_page.assert_not_called()

    def test_simulation_refuse_leboncoin_sans_ouvrir_navigateur(self):
        moteur = Achat(self.root, self.cfg, page=None)
        moteur.assurer_page = AsyncMock(side_effect=AssertionError("Edge ne doit jamais être ouvert"))
        x = dict(ITEM, url="https://www.leboncoin.fr/ad/ordinateurs/1234567890", id=1, ts=10**12)
        res = asyncio.run(moteur.simuler_jusqu_au_paiement(x))
        self.assertIn("hors Vinted", res)
        moteur.assurer_page.assert_not_called()


class MatchingPointRelais(unittest.TestCase):
    LISTE = ["Intermarché Le Val d'Hazey — 19 rue Charles de Gaulle"]

    def test_intermarche_val_dhazey_matche_aubevoye(self):
        texte = "Détails de la livraison\nVinted Go\nIntermarché | 19 rue Charles de Gaulle, 27940, Aubevoye"
        self.assertTrue(relais_autorise(texte, self.LISTE))

    def test_autre_rue_vernon_refuse(self):
        texte = "Détails de la livraison\nIntermarché | 42 avenue de Paris, 27200, Vernon"
        self.assertFalse(relais_autorise(texte, self.LISTE))

    def test_autre_enseigne_meme_rue_refuse(self):
        texte = "Détails de la livraison\nCarrefour | 19 rue Charles de Gaulle, 27940, Aubevoye"
        self.assertFalse(relais_autorise(texte, self.LISTE))

    def test_autre_numero_rue_refuse(self):
        texte = "Détails de la livraison\nIntermarché | 119 rue Charles de Gaulle, 27940, Aubevoye"
        self.assertFalse(relais_autorise(texte, self.LISTE))

    def test_separateurs_alternatives(self):
        texte = "Intermarché | 19 rue Charles de Gaulle, 27940, Aubevoye"
        for entree in (
            "Intermarché Le Val d'Hazey - 19 rue Charles de Gaulle",
            "Intermarché Le Val d'Hazey, 19 rue Charles de Gaulle",
            "Intermarché Le Val d'Hazey | 19 rue Charles de Gaulle",
        ):
            with self.subTest(entree=entree):
                self.assertTrue(relais_autorise(texte, [entree]))


class FiabiliteOuvertureCheckout(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = dict(
            config(),
            dry_run=True,
            autorisation_plateforme=True,
            point_relais=["Intermarché Le Val d'Hazey — 19 rue Charles de Gaulle"],
        )
        item_slug = dict(ITEM, url="https://www.vinted.fr/items/42424242-ram-ddr5-16-go")
        ingest(self.root, item_slug, self.cfg)
        with database(self.root) as db:
            ident, data, ts = db.execute("SELECT id,data,ts FROM events").fetchone()
        self.x = dict(json.loads(data), id=ident, ts=ts)

    def test_defaut_passe_directement_par_la_fiche_et_id_numerique(self):
        page = PageDirecte(direct_ok=True)
        seen_ids = []
        orig_eval = page.evaluate

        async def spy_eval(script, arg=None):
            if isinstance(arg, dict) and "id" in arg:
                seen_ids.append(arg["id"])
            return await orig_eval(script, arg)

        page.evaluate = spy_eval
        moteur = Achat(self.root, dict(self.cfg), page)
        moteur.pw_context = FakeContext([page])
        moteur.notifier = AsyncMock()
        r = asyncio.run(moteur.simuler_jusqu_au_paiement(self.x))
        self.assertIn("bouton Payer prêt", r)
        self.assertEqual(page.clics_payer, 0)
        self.assertEqual(page.gotos, [self.x["url"]])
        self.assertNotIn(url_checkout_directe(self.x["url"]), page.gotos)
        self.assertEqual(page.routes, ["**/*"])
        self.assertTrue(seen_ids and all(i == "42424242" for i in seen_ids))

    def test_hydratation_attendue_et_relance_clic_acheter_si_non_declenche(self):
        class PageRelance(PageDirecte):
            def __init__(self):
                super().__init__(direct_ok=False)
                self.wait_scripts = []
                self.verify_calls = 0

            async def wait_for_function(self, script, *args, **kwargs):
                self.wait_scripts.append(script)
                return await super().wait_for_function(script, *args, **kwargs)

            async def wait_for_url(self, *args, **kwargs):
                raise TimeoutError("pas encore ouvert")

            async def evaluate(self, script, arg=None):
                if script == BOUTON_ACHETER_EN_COURS:
                    return self.verify_calls >= 2
                if isinstance(script, str) and "item-buy-button" in script and "b.click" in script:
                    self.verify_calls += 1
                    if self.verify_calls >= 2:
                        self.url = "https://www.vinted.fr/checkout?purchase_id=ok"
                    return True
                return await super().evaluate(script, arg)

        page = PageRelance()
        moteur = Achat(self.root, dict(self.cfg), page)
        moteur.pw_context = FakeContext([page])
        moteur.notifier = AsyncMock()
        r = asyncio.run(moteur.simuler_jusqu_au_paiement(self.x))
        self.assertIn("bouton Payer prêt", r)
        self.assertEqual(page.clics_payer, 0)
        self.assertIn(BOUTON_ACHETER_HYDRATE, page.wait_scripts)
        self.assertEqual(page.verify_calls, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)

