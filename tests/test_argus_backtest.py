"""Coûts de réparation, argus dynamique, backtest anti-piège et routes HTTP."""
import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace

import argus_vinted
import couts_reparation
import crm
from assistant_ram import Handler, Serveur
from searcher import config


class CoutsReparation(unittest.TestCase):
    def test_tables_completes_et_ecrans(self):
        modeles = set(couts_reparation.COUTS_PIECES)
        for nom in ("iPhone 11", "iPhone 12 mini", "iPhone 14 Plus", "iPhone 15 Pro Max"):
            self.assertIn(nom, modeles)
        self.assertEqual(len(modeles), 19)
        self.assertEqual(couts_reparation.COUTS_PIECES["iPhone 11"]["ecran_type"], "lcd")
        self.assertEqual(couts_reparation.COUTS_PIECES["iPhone 15 Pro"]["ecran_type"], "oled")
        for table in couts_reparation.COUTS_PIECES.values():
            for piece in ("ecran", "batterie", "vitre_arriere", "connecteur_charge", "camera"):
                self.assertGreater(table[piece], 0)

    def test_marge_et_roi(self):
        marge = couts_reparation.calculer_marge_reparation(
            "iPhone 13", ["ecran_casse"], 120, 260
        )
        self.assertEqual(
            set(marge),
            {"cout_pieces", "frais_vinted", "frais_port", "marge_nette", "roi_pct"},
        )
        self.assertEqual(marge["cout_pieces"], couts_reparation.COUTS_PIECES["iPhone 13"]["ecran"])
        self.assertEqual(marge["frais_port"], couts_reparation.FRAIS_PORT)
        attendu = round(260 - 120 - marge["cout_pieces"] - marge["frais_vinted"] - marge["frais_port"], 2)
        self.assertEqual(marge["marge_nette"], attendu)
        self.assertGreater(marge["roi_pct"], 0)
        # Sans défaut et doublons : coût nul.
        self.assertEqual(couts_reparation.calculer_marge_reparation("iPhone 12", [], 200, 220)["cout_pieces"], 0.0)
        self.assertEqual(
            couts_reparation.cout_pieces("iPhone 12", ["batterie_faible", "batterie_faible"]),
            couts_reparation.COUTS_PIECES["iPhone 12"]["batterie"],
        )

    def test_modele_inconnu(self):
        with self.assertRaisesRegex(ValueError, "inconnu"):
            couts_reparation.calculer_marge_reparation("iPhone 9", [], 100, 200)
        with self.assertRaisesRegex(ValueError, "inconnu"):
            couts_reparation.cout_pieces("Galaxy S21", [])


class Argus(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_base_absente_reste_valide(self):
        for chemin in ("argus", "crm"):
            with self.subTest(chemin=chemin):
                res = argus_vinted.argus_dynamique(self.root, "iPhone 13", 128)
                self.assertIsNone(res["mediane_cts"])
                self.assertEqual(res["echantillon"], 0)
        self.assertEqual(argus_vinted.simuler_backtest(self.root, [])["total"], 0)
        self.assertFalse((self.root / "crm.sqlite").exists())

    def test_argus_statistiques(self):
        for prix, vite in ((150, True), (170, True), (200, False), (260, False), (180, True)):
            argus_vinted.enregistrer_annonce(self.root, "iPhone 13", 128, "bon", prix, parti_vite=vite)
        res = argus_vinted.argus_dynamique(self.root, "iPhone 13", 128)
        self.assertEqual(res["echantillon"], 5)
        self.assertEqual(res["mediane_cts"], 18000)
        self.assertEqual(res["p25_vente_rapide_cts"], 15000)
        self.assertEqual(res["prix_max_conseille_cts"], 13500)
        self.assertTrue((self.root / "simulation" / "argus_vinted.db").exists())
        self.assertEqual(argus_vinted.argus_dynamique(self.root, "iPhone 14")["echantillon"], 0)

    def test_enregistrement_et_champs(self):
        a = argus_vinted.enregistrer_annonce(self.root, "iPhone 12 Pro", 256, "correct", "349,90")
        self.assertEqual(a["prix_cts"], 34990)
        self.assertEqual(a["capacite_go"], 256)
        b = argus_vinted.enregistrer_annonce(self.root, "", 0, "bon", 100, titre="iPhone 15 Pro Max")
        self.assertEqual(b["modele"], "iPhone 15 Pro Max")
        with self.assertRaises(ValueError):
            argus_vinted.enregistrer_annonce(self.root, "", 0, "bon", 10)
        with self.assertRaises(ValueError):
            argus_vinted.enregistrer_annonce(self.root, "iPhone 13", 128, "hs", 10)

    def test_backtest_classes_et_lecture_seule_crm(self):
        crm.ajouter_inventaire(self.root, dict(titre="x", prix_achat_cts=1))
        for item in (
            dict(titre="iPhone 13 128 Go batterie 90%", prix=10000, niche="iphone"),
            dict(titre="iPhone 12 64 Go", prix=9000, motif="iCloud bloqué", niche="iphone"),
            dict(titre="DDR5 16Go 2x8", prix=3000, niche="ddr5"),
        ):
            crm.noter_flux(self.root, item)
        avant = (self.root / "crm.sqlite").stat().st_mtime_ns
        regles = [
            dict(
                id="backtest-13",
                nom="Backtest 13",
                niche="iphone",
                modeles=["iPhone 13"],
                prix_max_article=120.0,
                prix_revente_estime=250.0,
                marge_min_euros=20.0,
                max_achats_jour=0,
                budget_jour_regle=0.0,
            ),
            dict(
                id="backtest-ddr5",
                nom="Backtest DDR5",
                niche="ddr5",
                modeles=["16"],
                prix_max_article=40.0,
                marge_min_euros=5.0,
                max_achats_jour=0,
                budget_jour_regle=0.0,
            ),
        ]
        res = argus_vinted.simuler_backtest(self.root, regles, limite=10)
        self.assertEqual(res["total"], 3)
        self.assertEqual(len(res["achetees"]), 2)
        self.assertEqual(res["bloquees_anti_piege"][0]["modele"], "iPhone 12")
        self.assertTrue(any(r["modele"] == "iPhone 13" for r in res["achetees"]))
        self.assertFalse(any((self.root / "crm.sqlite").stat().st_mtime_ns < avant for _ in [0]))
        # Limite et règles vides.
        self.assertEqual(argus_vinted.simuler_backtest(self.root, [], limite=10)["total"], 3)
        self.assertEqual(set(res), {"total", "achetees", "bloquees_anti_piege", "ratees_a_5_euros", "ignorees", "compte"})

    def test_backtest_rate_a_cinq_euros(self):
        regles = [
            dict(
                id="rate",
                nom="Rate",
                niche="iphone",
                modeles=["iPhone 11"],
                prix_max_article=100.0,
                prix_revente_estime=260.0,
                marge_min_euros=0.0,
                max_achats_jour=0,
                budget_jour_regle=0.0,
            )
        ]
        argus_vinted.enregistrer_annonce(self.root, "iPhone 11", 64, "bon", 95, parti_vite=True)
        argus_vinted.enregistrer_annonce(self.root, "iPhone 11", 64, "bon", 104.5)
        argus_vinted.enregistrer_annonce(self.root, "iPhone 11", 64, "bon", 150)
        res = argus_vinted.simuler_backtest(self.root, regles, limite=5)
        self.assertEqual(res["compte"]["achetees"], 1)
        self.assertEqual(res["compte"]["ratees_a_5_euros"], 1)
        self.assertEqual(res["ratees_a_5_euros"][0]["ecart_cts"], 450)
        res = argus_vinted.simuler_backtest(
            self.root, [dict(regles[0], prix_max_article=0.0, marge_min_euros=200.0)], limite=5
        )
        self.assertEqual(res["compte"]["ratees_a_5_euros"], 0)
        self.assertEqual(res["compte"]["achetees"], 0)

    def test_resume(self):
        self.assertEqual(argus_vinted.resume(self.root)["modeles"], [])
        argus_vinted.enregistrer_annonce(self.root, "iPhone 14", 128, "bon", 300)
        self.assertEqual(argus_vinted.resume(self.root)["modeles"][0]["mediane_cts"], 30000)


class RoutesHttp(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.httpd = Serveur(("127.0.0.1", 0), Handler)
        self.httpd.origin = f"http://127.0.0.1:{self.httpd.server_port}"
        self.httpd.instance = "test"
        self.httpd.root = self.root
        self.httpd.cfg = dict(config(), port=self.httpd.server_port)
        self.httpd.worker = SimpleNamespace(is_alive=lambda: True)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)

    def _stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def _req(self, method, path, body=None, origin=True, host=None):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        headers = {"Host": host or f"127.0.0.1:{self.httpd.server_port}"}
        payload = None
        if body is not None:
            payload = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if origin and method != "GET":
            headers["Origin"] = self.httpd.origin
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data, resp.getheader("Content-Type")

    def test_get_resume_et_couts(self):
        code, body, ctype = self._req("GET", "/api/argus/resume")
        self.assertEqual(code, 200)
        self.assertIn("application/json", ctype)
        self.assertEqual(json.loads(body)["modeles"], [])
        code, body, _ = self._req("GET", "/api/reparation/couts")
        self.assertEqual(code, 200)
        self.assertIn("iPhone 15 Pro Max", body.decode())
        code, body, _ = self._req("GET", "/api/argus/resume?limite=abc")
        self.assertEqual(code, 400)
        self.assertIn("Limite", json.loads(body)["error"])

    def test_post_backtest(self):
        code, body, _ = self._req("POST", "/api/argus/backtest", {"regles": [], "limite": 50})
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["total"], 0)
        code, body, _ = self._req("POST", "/api/argus/backtest", {"regles": "x"})
        self.assertEqual(code, 400)
        code, body, _ = self._req("POST", "/api/argus/backtest", {"regles": []}, origin=False)
        self.assertEqual(code, 403)

    def test_controles_host_et_routes_existantes(self):
        code, _, _ = self._req("GET", "/api/argus/resume", host="mauvais:1")
        self.assertEqual(code, 403)
        code, body, _ = self._req("GET", "/etat/0")
        self.assertEqual(code, 200)
        self.assertIn("alive", json.loads(body))
        code, _, _ = self._req("GET", "/api/crm/overview")
        self.assertEqual(code, 200)


if __name__ == "__main__":
    unittest.main()
