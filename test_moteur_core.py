"""Tests unitaires du moteur : pending, 3DS, relais, plafonds."""
import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from achat import Achat, RELAIS_OK, relais_autorise
from searcher import (
    analyse,
    cents,
    config,
    ingest,
    plafond_article_centimes,
    plafond_livre_centimes,
)
import pilote


ITEM = dict(
    titre="RAM DDR5 16 Go SO-DIMM",
    description="Fonctionne parfaitement",
    url="https://www.vinted.fr/items/42",
    disponible=True,
    prix="40",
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


class FakeResp:
    def __init__(self, status=200):
        self.status = status


class FakeHandle:
    def __init__(self, value):
        self._value = value

    async def json_value(self):
        return self._value


class FakePage:
    def __init__(self, scenario):
        self.scenario = scenario
        self.url = "https://www.vinted.fr/"
        self.controle_calls = 0
        self.pay_calls = 0

    def is_closed(self):
        return bool(self.scenario.get("closed"))

    async def goto(self, url, **kwargs):
        self.url = url
        if self.scenario.get("goto_status", 200) != 200:
            return FakeResp(self.scenario["goto_status"])
        return FakeResp(200)

    async def wait_for_function(self, *args, **kwargs):
        if self.scenario.get("fiche_error"):
            raise RuntimeError("fiche")
        return FakeHandle(self.scenario.get("fiche", FICHE_OK))

    async def wait_for_url(self, *args, **kwargs):
        if self.scenario.get("checkout_timeout"):
            raise TimeoutError("checkout")
        self.url = "https://www.vinted.fr/checkout?purchase_id=1"

    async def evaluate(self, script, arg=None):
        s = script if isinstance(script, str) else ""
        if "sessionStorage.setItem" in s:
            return None
        if "item-buy-button" in s and "b.click" in s:
            return self.scenario.get("verify", True)
        if s == RELAIS_OK or "k.length<8" in s:
            return self.scenario.get("relais", True)
        if "mangopay" in s or "card|credit|cvv" in s:
            return self.scenario.get("carte", False)
        if "application bancaire" in s:
            if self.scenario.get("tds_after_pay"):
                return self.pay_calls > 0
            return self.scenario.get("tds", False)
        if "captcha-delivery" in s and "header--login-button" not in s:
            return self.scenario.get("captcha", False)
        if "header--login-button" in s and "const read" not in s:
            if self.scenario.get("captcha"):
                return "verification"
            return self.scenario.get("session", "connecte")
        if isinstance(arg, dict) and "prix" in arg:
            self.controle_calls += 1
            if arg.get("payer"):
                self.pay_calls += 1
                if self.scenario.get("final_fail"):
                    return None
                return self.scenario.get("total", 4999)
            if self.scenario.get("unstable"):
                return 4999 if self.controle_calls % 2 else 4888
            if self.scenario.get("no_total"):
                return None
            if self.scenario.get("total_changes_after_stable") and self.controle_calls > 2:
                return 5100
            return self.scenario.get("total", 4999)
        return self.scenario.get("evaluate_default")


def _cfg(**over):
    base = dict(
        config(),
        dry_run=False,
        autorisation_plateforme=True,
        point_relais=["Intermarché Le Val d'Hazey — 19 rue Charles de Gaulle"],
        alerte_bancaire=True,
    )
    base.update(over)
    return base


class MoteurCore(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = _cfg()
        ingest(self.root, ITEM, self.cfg)
        self.x = self._fresh()

    def _fresh(self):
        import json
        from searcher import database

        with database(self.root) as db:
            row = db.execute(
                "SELECT id,data,ts FROM events ORDER BY id DESC LIMIT 1"
            ).fetchone()
        return dict(json.loads(row[1]), id=row[0], ts=row[2])

    async def _run(self, scenario):
        engine = Achat(self.root, self.cfg, FakePage(scenario))
        engine.notifier = AsyncMock()
        orig_sleep = asyncio.sleep

        async def fast_sleep(_delay):
            await orig_sleep(0)

        asyncio.sleep = fast_sleep
        try:
            result = await engine.execute(self.x)
        finally:
            asyncio.sleep = orig_sleep
        return engine, result

    async def test_pending_reset_relais(self):
        engine, result = await self._run({"relais": False})
        self.assertIn("relais", result.lower())
        self.assertFalse(engine.pending)

    async def test_pending_reset_carte(self):
        engine, result = await self._run({"carte": True})
        self.assertIn("carte", result.lower())
        self.assertFalse(engine.pending)

    async def test_pending_reset_total_instable(self):
        engine, result = await self._run({"unstable": True})
        self.assertTrue(result)
        self.assertFalse(engine.pending)

    async def test_pending_reset_total_change_apres_stable(self):
        engine, result = await self._run({"total_changes_after_stable": True})
        self.assertIn("instable", result.lower())
        self.assertFalse(engine.pending)

    async def test_pending_reset_controle_final(self):
        engine, result = await self._run({"final_fail": True})
        self.assertIn("Contrôle final", result)
        self.assertFalse(engine.pending)

    async def test_pending_reset_checkout_absent(self):
        engine, result = await self._run({"checkout_timeout": True})
        self.assertIn("récapitulatif", result.lower())
        self.assertFalse(engine.pending)

    async def test_pending_reset_exception(self):
        engine = Achat(self.root, self.cfg, FakePage({"fiche_error": True}))
        orig_sleep = asyncio.sleep

        async def fast_sleep(_delay):
            await orig_sleep(0)

        asyncio.sleep = fast_sleep
        try:
            with self.assertRaises(RuntimeError):
                await engine.execute(self.x)
        finally:
            asyncio.sleep = orig_sleep
        self.assertFalse(engine.pending)

    async def test_pending_reste_apres_paiement(self):
        engine, result = await self._run({})
        self.assertIn("Paiement demandé", result)
        self.assertTrue(engine.pending)

    async def test_alerte_3ds_callback(self):
        engine, result = await self._run({"tds_after_pay": True})
        engine.notifier.assert_awaited()
        msg = engine.notifier.await_args.args[0]
        self.assertIn("URGENT", msg)
        self.assertIn("3DS", msg)
        self.assertIn("3DS", result)
        self.assertTrue(engine.pending)

    async def test_alerte_3ds_avant_paiement(self):
        engine, result = await self._run({"tds": True})
        engine.notifier.assert_awaited()
        self.assertIn("3DS", engine.notifier.await_args.args[0])
        self.assertIn("Pause", result)
        self.assertFalse(engine.pending)
        self.assertEqual(engine.page.pay_calls, 0)

    async def test_alerte_captcha_avant_paiement(self):
        engine, result = await self._run({"captcha": True})
        engine.notifier.assert_awaited()
        self.assertIn("CAPTCHA", engine.notifier.await_args.args[0])
        self.assertIn("Pause", result)
        self.assertFalse(engine.pending)
        self.assertEqual(engine.page.pay_calls, 0)

    def test_relais_strict(self):
        liste = ["Intermarché Le Val d'Hazey — 19 rue Charles de Gaulle"]
        page_ok = "Point de retrait : Intermarché Le Val d'Hazey — 19 rue Charles de Gaulle"
        self.assertTrue(relais_autorise(page_ok, liste))
        self.assertTrue(
            relais_autorise(
                "intermarche le val d hazey 19 rue charles de gaulle", liste
            )
        )
        # Ancien bug : les 12 premiers caractères suffisaient.
        self.assertFalse(relais_autorise("Retrait Intermarché Centre Ville", liste))
        self.assertFalse(relais_autorise("Intermarché", liste))
        self.assertNotIn("slice(0,12)", RELAIS_OK)
        self.assertNotIn("k.slice(0,12)", RELAIS_OK)

    def test_plafonds_alignes(self):
        cfg = config()
        self.assertEqual(plafond_article_centimes(cfg), cents(cfg["plafond_euros"]))
        self.assertEqual(
            plafond_livre_centimes(cfg),
            cents(cfg.get("plafond_livre_euros", cfg["plafond_euros"])),
        )
        trop_cher = analyse(dict(ITEM, prix="50.01"), cfg)
        self.assertEqual(trop_cher["motif"], "Prix hors budget")
        ok = analyse(dict(ITEM, prix="50.00"), cfg)
        self.assertEqual(ok["motif"], "")
        engine = Achat(self.root, dict(cfg, dry_run=True), None)
        x = dict(ok, ts=time.time(), motif="")
        self.assertTrue(engine.valid(x))
        self.assertFalse(engine.valid(dict(x, prix=5001)))
        # Le pilote compare le prix ARTICLE ; le total livré est un autre plafond.
        regle = pilote.analyser_reference("ddr5 ram 16go en dessous de 70€")
        self.assertTrue(
            pilote.correspond(
                dict(
                    titre="RAM DDR5 16 Go",
                    description="",
                    go=16,
                    format="",
                    prix=6900,
                    vendeur="alice_fiable",
                    note_vendeur=4.9,
                    nb_avis=80,
                    nb_ventes=120,
                    anciennete_jours=800,
                ),
                regle,
                10000,
            )
        )
        self.assertFalse(
            pilote.correspond(
                dict(titre="RAM DDR5 16 Go", description="", go=16, format="", prix=7100),
                regle,
                10000,
            )
        )
        self.assertLessEqual(plafond_article_centimes(cfg), plafond_livre_centimes(cfg) or 10**9)

    def test_dry_run_defaut(self):
        self.assertTrue(config()["dry_run"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
