"""Câblage des alertes urgentes 3DS / captcha vers Discord, sans passerelle live."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

from achat import Achat
from salon_reglages import alerter_discord, brancher_alertes
from searcher import config, ingest
import reglages


ITEM = dict(
    titre="RAM DDR5 16 Go SO-DIMM",
    description="Fonctionne parfaitement",
    url="https://www.vinted.fr/items/42",
    disponible=True,
    prix="40",
)


class Alertes(unittest.IsolatedAsyncioTestCase):
    async def test_dm_et_autocop(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            mp = NS(send=AsyncMock())
            cop = NS(send=AsyncMock())
            texte = (
                "URGENT · 3DS détecté avant paiement.\n"
                "RAM DDR5 16 Go SO-DIMM · 40.00 €\n"
                "https://www.vinted.fr/items/42"
            )
            ok = await alerter_discord(texte, 11, mp=mp, cop=cop, root=root)
            self.assertTrue(ok)
            mp.send.assert_awaited()
            cop.send.assert_awaited()
            dm = mp.send.call_args.args[0]
            salon = cop.send.call_args.args[0]
            for blob in (dm, salon):
                self.assertIn("URGENCE", blob)
                self.assertIn("RAM DDR5 16 Go SO-DIMM", blob)
                self.assertIn("40.00 €", blob)
                self.assertIn("https://www.vinted.fr/items/42", blob)
                self.assertIn("<@11>", blob)
            self.assertTrue(reglages.dernieres_alertes(root))

    async def test_brancher_notifier_sur_achat(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            ingest(root, ITEM, dict(config(), dry_run=True))
            engine = Achat(root, dict(config(), dry_run=False, autorisation_plateforme=True))
            mp = NS(send=AsyncMock())
            cop = NS(send=AsyncMock())
            panneaux = NS(cop=cop)
            brancher_alertes(engine, 11, mp=mp, panneaux=panneaux)
            engine.annonce_en_cours = dict(ITEM, prix=4000)
            await engine.alerter_urgence("URGENT · CAPTCHA détecté avant achat.")
            self.assertTrue(mp.send.await_count)
            self.assertTrue(cop.send.await_count)
            msg = mp.send.call_args.args[0]
            self.assertIn("CAPTCHA", msg)
            self.assertIn(ITEM["titre"], msg)
            self.assertIn(ITEM["url"], msg)
            self.assertIn("40.00 €", msg)

    async def test_notifier_prefere_a_trace(self):
        engine = Achat(Path(tempfile.mkdtemp()), config())
        engine.trace = AsyncMock()
        mp = NS(send=AsyncMock())
        brancher_alertes(engine, 5, mp=mp, panneaux=None)
        await engine.alerter_urgence("URGENT · 3DS")
        mp.send.assert_awaited()
        engine.trace.assert_not_called()


if __name__ == "__main__":
    unittest.main()
