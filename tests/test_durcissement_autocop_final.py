"""Tests de non-régression — durcissement Autocop, boucle Discord et timeouts Vinted."""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import achat
import discord_achat
import pilote
import reglages
import regles_autocop as R
import vinted_searcher as VS
import threading
from http.client import HTTPConnection
from types import SimpleNamespace
from assistant_ram import Handler, Serveur
from searcher import config, ingest


class VerrouDdr5Autocop(unittest.TestCase):
    """Point B : l'autocop refuse strictement tout ce qui n'est pas DDR5 <= 50 €."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = dict(
            config(),
            dry_run=True,
            autocop=True,
            plafond_euros="50.00",
            plafond_livre_euros="50.00",
            niches_actives=["ddr5", "iphone"],
        )
        pilote.sauvegarder(
            self.root,
            dict(budget_euros=50.0, plafond_euros=50.0, arme=True, confirme=True, regles=[]),
        )

    def _ddr5(self, prix=3500):
        return dict(
            id=1,
            url="https://www.vinted.fr/items/1001",
            titre="RAM DDR5 16 Go SO-DIMM",
            description="Fonctionne parfaitement",
            prix=prix,
            go=16,
            format="SO-DIMM",
            niche="ddr5",
            disponible=True,
            motif="",
            ts=time.time(),
            avis_vendeur=15,
            note_vendeur=4.9,
        )

    def _iphone(self, prix=4000):
        return dict(
            id=2,
            url="https://www.vinted.fr/items/1002",
            titre="iPhone 13 128 Go",
            description="Très bon état, batterie 90%",
            prix=prix,
            go=128,
            format="",
            niche="iphone",
            disponible=True,
            motif="",
            ts=time.time(),
            avis_vendeur=15,
            note_vendeur=4.9,
        )

    def test_valid_refuse_iphone_en_mode_auto_mais_accepte_en_manuel(self):
        eng = achat.Achat(self.root, self.cfg, None)
        iphone = self._iphone(prix=4000)
        eng.mode_auto = False
        self.assertTrue(eng.valid(iphone))
        eng.mode_auto = True
        self.assertFalse(eng.valid(iphone))

    def test_valid_refuse_niche_custom_et_ddr5_au_dessus_de_50(self):
        eng = achat.Achat(self.root, self.cfg, None)
        eng.mode_auto = True
        custom = dict(self._ddr5(prix=3000), niche="custom", titre="SSD NVMe 1 To")
        self.assertFalse(eng.valid(custom))
        self.assertFalse(eng.valid(self._ddr5(prix=5100)))
        self.assertTrue(eng.valid(self._ddr5(prix=4500)))

    def test_latest_auto_refuse_iphone_et_total_au_dessus_de_50(self):
        ddr5_raw = dict(
            url="https://www.vinted.fr/items/2001",
            titre="RAM DDR5 16 Go SO-DIMM",
            description="Fonctionne parfaitement",
            prix="35.00", avis_vendeur=15, note_vendeur=4.9,
            disponible=True,
        )
        self.assertTrue(ingest(self.root, ddr5_raw, self.cfg))
        ev = [x for x in discord_achat.fresh(self.root, 0) if x["url"] == ddr5_raw["url"]][-1]
        self.assertFalse(
            achat.latest(self.root, ev, reserve=True, total_centimes=5001, auto=True)
        )
        self.assertTrue(
            achat.latest(self.root, ev, reserve=True, total_centimes=4500, auto=True)
        )

        iphone_raw = dict(
            url="https://www.vinted.fr/items/2002",
            titre="iPhone 13 128 Go",
            description="Fonctionne parfaitement, batterie 90%",
            prix="45.00", avis_vendeur=15, note_vendeur=4.9,
            disponible=True,
        )
        self.assertTrue(ingest(self.root, iphone_raw, self.cfg))
        ev_ip = [x for x in discord_achat.fresh(self.root, 0) if x["url"] == iphone_raw["url"]][-1]
        self.assertFalse(
            achat.latest(self.root, ev_ip, reserve=True, total_centimes=4500, auto=True)
        )

    def test_evaluer_annonce_downgrade_autocop_si_annonce_non_ddr5_ou_trop_chere(self):
        regle = R.valider_regle(
            dict(
                id="ddr5-auto",
                nom="DDR5 Auto",
                niche="ddr5",
                mode="autocop",
                prix_max_article=50.0,
                prix_max_livre=50.0,
                mots_requis=["ddr5"],
                actif=True,
            )
        )
        # Annonce iPhone qui mentionne DDR5 dans la description : jamais autocop.
        dec_ip = R.evaluer_annonce_regles(
            dict(
                titre="iPhone 13 128 Go",
                description="Échange possible contre RAM DDR5 16 Go, fonctionne parfaitement",
                prix=40,
                niche="iphone",
                avis_vendeur=20,
                note_vendeur=5.0,
            ),
            [regle],
        )
        self.assertNotEqual(dec_ip.decision, "autocop")

        # Annonce DDR5 avec frais de port portant le total livré au-dessus de 50 €.
        regle_large = R.valider_regle(
            dict(
                id="ddr5-auto-2",
                nom="DDR5 Auto 2",
                niche="ddr5",
                mode="autocop",
                prix_max_article=50.0,
                prix_max_livre=0.0,
                mots_requis=["ddr5"],
                actif=True,
            )
        )
        dec_cher = R.evaluer_annonce_regles(
            dict(
                titre="RAM DDR5 16 Go SO-DIMM",
                description="Fonctionne parfaitement",
                prix=48.0,
                port=5.0,
                niche="ddr5",
                avis_vendeur=20,
                note_vendeur=5.0,
            ),
            [regle_large],
        )
        self.assertEqual(dec_cher.decision, "autobuy")
        self.assertIn("50", dec_cher.raison_downgrade)


class SimulateurDefautsDdr5(unittest.TestCase):
    """Point H : /api/autocop/simuler analyse d'abord les défauts avant les règles."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.httpd = Serveur(("127.0.0.1", 0), Handler)
        self.httpd.origin = f"http://127.0.0.1:{self.httpd.server_port}"
        self.httpd.instance = "test"
        self.httpd.root = self.root
        self.httpd.cfg = dict(config(), dry_run=True, port=self.httpd.server_port)
        self.httpd.worker = SimpleNamespace(is_alive=lambda: True)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)

    def _stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def _simuler(self, corps):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        headers = {
            "Host": f"127.0.0.1:{self.httpd.server_port}",
            "Content-Type": "application/json",
            "Origin": self.httpd.origin,
        }
        conn.request("POST", "/api/autocop/simuler", body=json.dumps(corps).encode("utf-8"), headers=headers)
        resp = conn.getresponse()
        data = json.loads(resp.read().decode("utf-8"))
        conn.close()
        return resp.status, data

    def test_ram_en_panne_jamais_autobuy_et_defauts_non_vides(self):
        code, sim = self._simuler(
            dict(
                prix="25",
                titre="RAM DDR5 16 Go SO-DIMM",
                description="HS ne démarre plus, erreurs memtest, pour pièces",
                avis_vendeur=20,
                note_vendeur=4.9,
            )
        )
        self.assertEqual(code, 200)
        self.assertEqual(sim["decision"], "rejet")
        self.assertTrue(sim["defauts"], "Une RAM en panne ne doit jamais afficher Défauts : aucun")
        self.assertTrue(sim["red_flags"])

    def test_ram_douteuse_signalee_vague_avec_defauts(self):
        code, sim = self._simuler(
            dict(
                prix="30",
                titre="RAM DDR5 16 Go SO-DIMM",
                description="Barrette non testée, pas de PC pour vérifier",
                avis_vendeur=20,
                note_vendeur=4.9,
            )
        )
        self.assertEqual(code, 200)
        self.assertNotEqual(sim["decision"], "autocop")
        self.assertTrue(sim["defauts"] or sim["red_flags"])

    def test_bonne_ram_reste_acceptee(self):
        code, sim = self._simuler(
            dict(
                prix="35",
                titre="RAM DDR5 16 Go SO-DIMM",
                description="Fonctionne parfaitement, testée OK",
                avis_vendeur=20,
                note_vendeur=4.9,
            )
        )
        self.assertEqual(code, 200)
        self.assertEqual(sim["decision"], "autobuy")
        self.assertEqual(sim["defauts"], [])
        self.assertEqual(sim["red_flags"], [])


class BoucleDiscordNonBloquante(unittest.IsolatedAsyncioTestCase):
    """Point G : watch() n'appelle plus SQLite/disque en synchrone à chaque tick 50 ms."""

    async def test_noter_sante_throttle_et_relire_offloade(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = dict(config(), dry_run=True, proprietaire_id=42, mp_id=99)
            engine = achat.Achat(root, cfg, None)

            client = MagicMock()
            client.wait_until_ready = AsyncMock()
            channel = MagicMock()
            channel.type = discord_achat.discord.ChannelType.private
            channel.recipient = MagicMock(id=42)
            channel.id = 99
            channel.send = AsyncMock()

            sante_calls = []
            relire_calls = []

            def fake_sante(*args, **kwargs):
                sante_calls.append(time.perf_counter())

            def fake_relire(c):
                relire_calls.append(time.perf_counter())
                return True

            async def stop_bientot():
                await asyncio.sleep(0.35)
                (root / "STOP").touch()

            with (
                patch.object(reglages, "relire", side_effect=fake_relire),
                patch.object(discord_achat, "fresh", return_value=[]),
                patch("vinted_searcher.lire_alertes_ipc", return_value=[]),
                patch("crm.noter_sante", side_effect=fake_sante),
            ):
                t_stop = asyncio.create_task(stop_bientot())
                await discord_achat.watch(client, engine, time.time(), channel)
                await t_stop

            # Avant le correctif : ~7 appels noter_sante et ~14 appels relire en 0.35 s.
            self.assertLessEqual(len(sante_calls), 1)
            self.assertLessEqual(len(relire_calls), 3)


class ResilienceTimeoutVinted(unittest.TestCase):
    """Timeouts Playwright 30 s : récupération DOM catalogue et poursuite sur fiche lente."""

    def test_lire_catalogue_recupere_dom_si_goto_timeout(self):
        html = (
            '<a href="/items/123456-ram-ddr5-16go" '
            'title="RAM DDR5 16 Go, marque: Crucial, 35,00 €"></a>'
        )
        page = MagicMock()
        page.goto.side_effect = TimeoutError("Page.goto: Timeout 30000ms exceeded.")
        page.content.return_value = html
        page.evaluate.return_value = []
        items = VS.lire_catalogue_page(page, config())
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], "123456")

    def test_produire_une_fois_continue_apres_timeout_fiche(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = dict(config(), intervalle_recherche_s=0)
            catalogue = [
                dict(
                    id="9001",
                    url="https://www.vinted.fr/items/9001",
                    titre="RAM DDR5 16 Go",
                    prix="35.00", avis_vendeur=15, note_vendeur=4.9,
                    description="",
                    photos=[],
                ),
                dict(
                    id="9002",
                    url="https://www.vinted.fr/items/9002",
                    titre="RAM DDR5 16 Go SO-DIMM",
                    prix="38.00",
                    description="Fonctionne parfaitement",
                    photos=[],
                ),
            ]
            with (
                patch.object(VS, "lire_catalogue_page", return_value=catalogue),
                patch.object(VS, "lire_fiche_page", side_effect=TimeoutError("Timeout 30000ms")),
                patch.object(VS, "_pause", return_value=True),
            ):
                depos = VS.produire_une_fois(root, cfg, MagicMock(), vus=set())
            # La 1re fiche a expiré mais la 2e (déjà complète) est bien déposée.
            self.assertEqual(depos, 1)


if __name__ == "__main__":
    unittest.main()
