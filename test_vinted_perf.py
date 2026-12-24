"""Multi-requêtes, dédup SQLite, filtres DDR5, score, vendeur, latence, page chaude."""
import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from achat import Achat
from searcher import (
    analyse,
    config,
    extraire_kit,
    ingest,
    prix_par_go,
    score_affaire,
)
from vinted_searcher import (
    alerter_blocage,
    definir_alerte,
    delai_backoff,
    doit_revoir,
    marquer_vu,
    prix_vu,
    prochaine_requete,
    produire_une_fois,
    requetes_catalogue,
    url_recherche,
    _ROTATION,
)


ITEM = dict(
    url="https://www.vinted.fr/items/42424242",
    titre="RAM DDR5 16 Go SO-DIMM",
    description="Fonctionne parfaitement",
    disponible=True,
    prix="40.00",
)

FICHE_OK = dict(
    titre=ITEM["titre"],
    description=ITEM["description"],
    prix="40",
    affiche="40",
    protege="42.50",
    etat="Bon état",
    connecte=True,
)


def cfg(**over):
    base = dict(config(), dry_run=True, format_ram="any")
    base.update(over)
    return base


class FakeResp:
    def __init__(self, status=200):
        self.status = status


class FakeCatalogPage:
    def __init__(self, items):
        self.items = items
        self.url = "https://www.vinted.fr/"
        self.gotos = []

    def goto(self, url, **kwargs):
        self.url = url
        self.gotos.append(url)
        return FakeResp(200)

    def evaluate(self, script, arg=None):
        s = script if isinstance(script, str) else ""
        if "Ta session a été bloquée" in s or "captcha-delivery" in s:
            return "ok"
        if 'a[href*="/items/"]' in s:
            return list(self.items)
        return None

    def content(self):
        return "<html><body>catalogue</body></html>"


class FakeHandle:
    def __init__(self, value):
        self._value = value

    async def json_value(self):
        return self._value


class FakeBuyPage:
    def __init__(self, scenario=None):
        self.scenario = scenario or {}
        self.url = "https://www.vinted.fr/"
        self.closed = False
        self.gotos = []
        self.controle_calls = 0
        self.pay_calls = 0

    def is_closed(self):
        return self.closed

    async def goto(self, url, **kwargs):
        self.url = url
        self.gotos.append(url)
        return FakeResp(200)

    async def wait_for_function(self, *args, **kwargs):
        return FakeHandle(FICHE_OK)

    async def wait_for_url(self, *args, **kwargs):
        self.url = "https://www.vinted.fr/checkout?purchase_id=1"

    async def evaluate(self, script, arg=None):
        s = script if isinstance(script, str) else ""
        if "sessionStorage.setItem" in s:
            return None
        if "item-buy-button" in s and "b.click" in s:
            return True
        if "k.length<8" in s:
            return self.scenario.get("relais", True)
        if "mangopay" in s or "card|credit|cvv" in s:
            return False
        if "application bancaire" in s:
            return False
        if "captcha-delivery" in s and "header--login-button" not in s:
            return False
        if "header--login-button" in s and "const read" not in s:
            return "connecte"
        if "location.pathname" in s and "/checkout" in s:
            return "/checkout" in self.url
        if isinstance(arg, dict) and "prix" in arg:
            self.controle_calls += 1
            if arg.get("payer"):
                self.pay_calls += 1
                return 4999
            return 4999
        return None


class FakeContext:
    def __init__(self, pages=None):
        self.pages = list(pages or [])
        self.created = 0

    async def new_page(self):
        self.created += 1
        page = FakeBuyPage()
        self.pages.append(page)
        return page


class VintedPerf(unittest.TestCase):
    def test_multi_query_rotation_et_compat(self):
        live = config()
        self.assertEqual(live["source_annonces"], "dossier")
        self.assertTrue(live["dry_run"])
        qs = requetes_catalogue(live)
        self.assertGreaterEqual(len(qs), 1)
        self.assertTrue(all("ddr5" in q.lower() or "ram" in q.lower() for q in qs))
        _ROTATION["i"] = 0
        vues = [prochaine_requete(live) for _ in range(len(qs) + 1)]
        self.assertEqual(vues[0], qs[0])
        self.assertEqual(vues[len(qs)], qs[0])
        url = url_recherche(live, query=qs[0])
        self.assertIn("order=newest_first", url)
        self.assertIn("catalog?", url)
        ancien = requetes_catalogue({"recherche_vinted": "ddr5 ram"})
        self.assertEqual(ancien, ["ddr5 ram"])
        mixte = requetes_catalogue(
            {"recherche_vinted": "ddr5 ram", "requetes_vinted": ["ddr5 16go", "ddr5 2x8"]}
        )
        self.assertEqual(mixte, ["ddr5 16go", "ddr5 2x8"])

    def test_sqlite_dedup_persistant_et_baisse_prix(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.assertTrue(doit_revoir(root, "4242", "40.00"))
            marquer_vu(root, "4242", 4000)
            vu, prix = prix_vu(root, "4242")
            self.assertTrue(vu)
            self.assertEqual(prix, 4000)
            self.assertFalse(doit_revoir(root, "4242", "40.00"))
            self.assertFalse(doit_revoir(root, "4242", "41.00"))
            self.assertTrue(doit_revoir(root, "4242", "35.00"))
            # Redémarrage simulé : nouvelle lecture SQLite, même fichier.
            self.assertFalse(doit_revoir(root, "4242", "40.00"))
            marquer_vu(root, "4242", 3500)
            self.assertFalse(doit_revoir(root, "4242", "35.00"))

    def test_produire_ignore_vus_puis_redepose_baisse(self):
        items = [
            dict(
                id="42424242",
                url="https://www.vinted.fr/items/42424242",
                titre="RAM DDR5 16 Go SO-DIMM",
                prix="40.00",
                description="Fonctionne parfaitement",
            )
        ]
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            page = FakeCatalogPage(items)
            n1 = produire_une_fois(root, cfg(intervalle_recherche_s=5), page, query="ddr5 16go")
            self.assertEqual(n1, 1)
            n2 = produire_une_fois(root, cfg(intervalle_recherche_s=5), page, query="ddr5 16go")
            self.assertEqual(n2, 0)
            items[0]["prix"] = "32.00"
            n3 = produire_une_fois(root, cfg(intervalle_recherche_s=5), page, query="ddr5 16go")
            self.assertEqual(n3, 1)
            self.assertTrue(list((root / "entree").glob("*.json")))

    def test_backoff_jitter_et_alerte(self):
        with patch("vinted_searcher.random.uniform", return_value=1.5):
            d1 = delai_backoff(1, base=30, plafond=900, jitter=True)
            d3 = delai_backoff(3, base=30, plafond=900, jitter=True)
        self.assertEqual(d1, 31.5)
        self.assertEqual(d3, 121.5)
        self.assertGreater(delai_backoff(8, jitter=False), delai_backoff(2, jitter=False))
        recu = []
        definir_alerte(recu.append)
        try:
            self.assertTrue(alerter_blocage("URGENT · Vinted bloqué (HTTP 429)"))
            self.assertIn("429", recu[0])
        finally:
            definir_alerte(None)

    def test_rejets_pieges_ddr5(self):
        pieges = [
            dict(titre="DDR5 16Go", description="boite vide"),
            dict(titre="DDR5 16Go", description="boîte vide"),
            dict(titre="DDR5 16Go facture seule"),
            dict(titre="DDR5 16Go radiateur seul"),
            dict(titre="Heatsink DDR5 16Go"),
            dict(titre="DDR5 16Go", description="ventilateur"),
            dict(titre="Waterblock DDR5"),
            dict(titre="Adaptateur DDR5 16Go"),
            dict(titre="Clé USB DDR5"),
            dict(titre="cle usb 16Go DDR5"),
            dict(titre="DDR5 16Go pour pieces"),
            dict(titre="DDR5 16Go pour pièces"),
            dict(titre="DDR5 16Go defectueux"),
            dict(titre="DDR5 16Go défectueux"),
            dict(titre="DDR5 16Go", description="ne s'allume pas"),
            dict(titre="DDR5 16Go non teste"),
            dict(titre="DDR5 16Go non testé"),
            dict(titre="DDR4 16Go"),
            dict(titre="DDR3 16Go"),
            dict(titre="GDDR5 16Go"),
            dict(titre="DDR5 16Go ECC"),
            dict(titre="DDR5 16Go RDIMM"),
            dict(titre="DDR5 16Go LRDIMM"),
        ]
        for extra in pieges:
            with self.subTest(extra=extra):
                self.assertTrue(analyse(dict(ITEM, **extra), cfg())["motif"])
        ok = analyse(ITEM, cfg())
        self.assertEqual(ok["motif"], "")

    def test_capacite_kit_score(self):
        cas = [
            ("DDR5 16 Go", 16, "16"),
            ("DDR5 2x8 Go", 16, "2x8"),
            ("DDR5 32 Go", 32, "32"),
            ("DDR5 2x16 Go", 32, "2x16"),
        ]
        for titre, go, kit in cas:
            with self.subTest(titre=titre):
                x = analyse(dict(ITEM, titre=titre, prix="40.00"), cfg())
                self.assertEqual(x["motif"], "", titre)
                self.assertEqual(x["go"], go)
                self.assertEqual(x["kit"], kit)
                self.assertEqual(x["prix_par_go"], prix_par_go(4000, go))
                self.assertEqual(x["score_affaire"], score_affaire(x["prix_par_go"]))
        self.assertEqual(score_affaire(2.00), "EXCELLENTE")
        self.assertEqual(score_affaire(2.50), "BONNE")
        self.assertEqual(score_affaire(3.20), "CORRECTE")
        total, label, valid = extraire_kit("ddr5 2x8 go")
        self.assertEqual((total, label, valid), (16, "2x8", True))

    def test_filtres_vendeur_permissifs_puis_stricts(self):
        base = cfg()
        self.assertEqual(base["avis_vendeur_min"], 0)
        self.assertEqual(float(base["note_vendeur_min"]), 0.0)
        self.assertEqual(base["vendeurs_bloques"], [])
        ok = analyse(ITEM, base)
        self.assertEqual(ok["motif"], "")
        avec_meta = analyse(
            dict(ITEM, vendeur="alice", avis_vendeur=1, note_vendeur=3.0),
            base,
        )
        self.assertEqual(avec_meta["motif"], "")
        bloque = analyse(
            dict(ITEM, vendeur="arnaqueur"),
            cfg(vendeurs_bloques=["arnaqueur"]),
        )
        self.assertEqual(bloque["motif"], "Vendeur bloqué")
        peu_avis = analyse(
            dict(ITEM, vendeur="bob", avis_vendeur=1),
            cfg(avis_vendeur_min=5),
        )
        self.assertEqual(peu_avis["motif"], "Vendeur insuffisant")
        note_basse = analyse(
            dict(ITEM, vendeur="bob", note_vendeur=2.5),
            cfg(note_vendeur_min=4.0),
        )
        self.assertEqual(note_basse["motif"], "Vendeur insuffisant")
        sans_meta = analyse(ITEM, cfg(avis_vendeur_min=10, note_vendeur_min=4.5))
        self.assertEqual(sans_meta["motif"], "")


class CheckoutPerf(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = dict(
            config(),
            dry_run=False,
            autorisation_plateforme=True,
            point_relais=["Intermarché Le Val d'Hazey — 19 rue Charles de Gaulle"],
        )
        ingest(self.root, ITEM, self.cfg)
        import json
        from searcher import database

        with database(self.root) as db:
            row = db.execute(
                "SELECT id,data,ts FROM events ORDER BY id DESC LIMIT 1"
            ).fetchone()
        self.x = dict(json.loads(row[1]), id=row[0], ts=row[2])

    async def test_latence_enregistree(self):
        page = FakeBuyPage()
        engine = Achat(self.root, self.cfg, page)
        engine.notifier = AsyncMock()
        orig_sleep = asyncio.sleep

        async def fast_sleep(_delay):
            await orig_sleep(0)

        asyncio.sleep = fast_sleep
        try:
            result = await engine.execute(self.x)
        finally:
            asyncio.sleep = orig_sleep
        self.assertIn("Paiement demandé", result)
        self.assertIn("détection", result)
        self.assertIn("checkout", result)
        self.assertIsNotNone(engine.derniere_latence)
        for cle in ("detection_ms", "checkout_ms", "total_ms"):
            self.assertGreaterEqual(engine.derniere_latence[cle], 0)
        from searcher import database

        with database(self.root) as db:
            row = db.execute(
                "SELECT detection_ms, checkout_ms, total_ms FROM latences ORDER BY id DESC LIMIT 1"
            ).fetchone()
            order = db.execute(
                "SELECT detection_ms, checkout_ms, total_ms FROM orders WHERE url=?",
                (self.x["url"],),
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertIsNotNone(order)
        self.assertTrue(engine.pending)

    async def test_page_chaude_reutilise_contexte(self):
        ctx = FakeContext()
        engine = Achat(self.root, self.cfg, None)
        engine.pw_context = ctx
        page = await engine.assurer_page()
        self.assertIsNotNone(page)
        self.assertEqual(ctx.created, 1)
        encore = await engine.assurer_page()
        self.assertIs(encore, page)
        self.assertEqual(ctx.created, 1)
        page.closed = True
        remplace = FakeBuyPage()
        ctx.pages = [remplace]
        chaud = await engine.assurer_page()
        self.assertIs(chaud, remplace)
        self.assertEqual(ctx.created, 1)

    async def test_abort_rechauffe_checkout_sans_relancer(self):
        page = FakeBuyPage({"relais": False})
        engine = Achat(self.root, self.cfg, page)
        engine.pw_context = FakeContext([page])
        orig_sleep = asyncio.sleep

        async def fast_sleep(_delay):
            await orig_sleep(0)

        asyncio.sleep = fast_sleep
        try:
            # Force un abort après ouverture checkout : relais hors liste.
            engine.cfg = dict(self.cfg, point_relais=["Adresse Relais Introuvable XYZ 999"])
            result = await engine.execute(self.x)
        finally:
            asyncio.sleep = orig_sleep
        self.assertIn("relais", result.lower())
        self.assertFalse(engine.pending)
        self.assertFalse(engine.lock.locked())
        self.assertTrue(any(u.startswith("https://www.vinted.fr/") for u in page.gotos))
        self.assertFalse(page.url.startswith("https://www.vinted.fr/checkout"))
        self.assertIs(engine.page, page)


if __name__ == "__main__":
    unittest.main(verbosity=2)
