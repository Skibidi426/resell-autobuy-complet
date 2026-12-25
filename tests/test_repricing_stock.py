"""Suivi colis/stock, repricing doux et route GET /api/stock/repricing."""
from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace

import crm
from assistant_ram import Handler, Serveur
from repricing_stock import (
    analyser_repricing_et_alertes,
    analyser_stock,
    charger_articles_stock,
)
from searcher import config
from serveur_crm import traiter_get

MAINTENANT = 1_800_000_000.0  # timestamp fixe pour des durées stables
JOUR = 86400.0


def _article(**kwargs):
    base = dict(
        id=1,
        titre="DDR5 16Go",
        niche="ddr5",
        statut="en_vente",
        prix_achat_cts=4000,
        frais_vinted_cts=270,
        cout_reparation_cts=0,
        prix_revente_estime_cts=8000,
        created_at=MAINTENANT - 10 * JOUR,
        updated_at=MAINTENANT - 10 * JOUR,
    )
    base.update(kwargs)
    return base


class RepricingFonctions(unittest.TestCase):
    def test_stagnation_propose_baisse_douce(self):
        articles = [
            _article(id=1, jours_en_ligne=8, prix_revente_estime_cts=8000),
        ]
        out = analyser_repricing_et_alertes(articles, maintenant=MAINTENANT)
        self.assertEqual(len(out["propositions_repricing"]), 1)
        prop = out["propositions_repricing"][0]
        self.assertGreaterEqual(prop["baisse_pct"], 5.0)
        self.assertLessEqual(prop["baisse_pct"], 12.0)
        self.assertLess(prop["prix_propose_eur"], prop["prix_actuel_eur"])
        self.assertGreaterEqual(prop["marge_proposee_eur"], 10.0)
        self.assertFalse(prop["application_auto"])
        self.assertIn("capital_immobilise_eur", out)
        self.assertIn("profit_latent_eur", out)

    def test_pas_de_repricing_avant_seuil(self):
        articles = [_article(jours_en_ligne=5, updated_at=MAINTENANT - 5 * JOUR)]
        out = analyser_repricing_et_alertes(articles, jours_stagnation=5, maintenant=MAINTENANT)
        self.assertEqual(out["propositions_repricing"], [])

    def test_baisse_plafonnee_a_12_pct(self):
        articles = [_article(jours_en_ligne=40, prix_revente_estime_cts=12000)]
        out = analyser_repricing_et_alertes(articles, maintenant=MAINTENANT)
        prop = out["propositions_repricing"][0]
        self.assertLessEqual(prop["baisse_pct"], 12.0)
        self.assertGreaterEqual(prop["baisse_pct"], 5.0)
        self.assertAlmostEqual(prop["prix_propose_eur"], 105.6, places=2)

    def test_jamais_sous_marge_min(self):
        # Coût 42.70 €, prix 54 €, marge 11.30 € : une baisse de 5 % casserait le plancher 52.70 €.
        articles = [
            _article(
                jours_en_ligne=12,
                prix_achat_cts=4000,
                frais_vinted_cts=270,
                cout_reparation_cts=0,
                prix_revente_estime_cts=5400,
            )
        ]
        out = analyser_repricing_et_alertes(
            articles, marge_min_eur=10.0, maintenant=MAINTENANT
        )
        self.assertEqual(len(out["propositions_repricing"]), 1)
        prop = out["propositions_repricing"][0]
        self.assertGreaterEqual(prop["prix_propose_eur"], 52.70)
        self.assertGreaterEqual(prop["marge_proposee_eur"], 10.0)
        self.assertLess(prop["prix_propose_eur"], 54.0)

    def test_aucune_baisse_si_marge_deja_au_plancher(self):
        articles = [
            _article(
                jours_en_ligne=20,
                prix_achat_cts=4000,
                frais_vinted_cts=270,
                prix_revente_estime_cts=5270,  # marge = 10.00 € pile
            )
        ]
        out = analyser_repricing_et_alertes(
            articles, marge_min_eur=10.0, maintenant=MAINTENANT
        )
        self.assertEqual(out["propositions_repricing"], [])

    def test_vendu_ignore_pour_repricing_et_capital(self):
        articles = [
            _article(id=1, statut="vendu", prix_revente_reel_cts=9000, jours_en_ligne=30),
            _article(id=2, statut="en_vente", jours_en_ligne=9),
        ]
        out = analyser_repricing_et_alertes(articles, maintenant=MAINTENANT)
        ids = [p["id"] for p in out["propositions_repricing"]]
        self.assertEqual(ids, [2])
        self.assertEqual(out["capital_immobilise_eur"], 42.70)

    def test_colis_en_retard_alerte_relais(self):
        articles = [
            _article(
                id=7,
                statut="en_transit",
                titre="iPhone 13",
                jours_en_transit=9,
                prix_revente_estime_cts=0,
            )
        ]
        out = analyser_repricing_et_alertes(
            articles, jours_retard_colis=7, maintenant=MAINTENANT
        )
        self.assertEqual(len(out["colis_en_retard"]), 1)
        alerte = out["colis_en_retard"][0]
        self.assertEqual(alerte["id"], 7)
        self.assertGreater(alerte["jours_en_transit"], 7)
        self.assertIn("Mundial Relay", alerte["alerte"])
        self.assertIn("Intermarché Le Val d'Hazey", alerte["alerte"])
        self.assertTrue(alerte["a_verifier"])

    def test_colis_dans_les_delais_pas_d_alerte(self):
        articles = [_article(statut="en_transit", jours_en_transit=7)]
        out = analyser_repricing_et_alertes(
            articles, jours_retard_colis=7, maintenant=MAINTENANT
        )
        self.assertEqual(out["colis_en_retard"], [])

    def test_a_reparer_pret_studio_capital_et_temps(self):
        articles = [
            _article(
                id=3,
                statut="a_reparer",
                pret_studio=True,
                jours_immobilise=4,
                prix_achat_cts=5000,
                frais_vinted_cts=300,
                cout_reparation_cts=2000,
                prix_revente_estime_cts=11000,
            ),
            _article(
                id=4,
                statut="en_reparation",
                pret_studio=False,
                jours_immobilise=2,
            ),
        ]
        out = analyser_repricing_et_alertes(articles, maintenant=MAINTENANT)
        self.assertEqual(len(out["prets_studio"]), 1)
        pret = out["prets_studio"][0]
        self.assertEqual(pret["id"], 3)
        self.assertTrue(pret["pret_studio"])
        self.assertEqual(pret["capital_immobilise_eur"], 73.0)
        self.assertEqual(pret["temps_immobilise_jours"], 4.0)
        self.assertIn("Studio Photo", pret["estimation"])
        self.assertEqual(out["capital_immobilise_eur"], 115.70)
        self.assertGreater(out["profit_latent_eur"], 0)

    def test_stock_json_puis_crm(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        stock = {
            "articles": [
                _article(id=11, statut="en_ligne", jours_en_ligne=11),
                _article(id=12, statut="en_transit", jours_en_transit=10),
            ]
        }
        (root / "stock.json").write_text(json.dumps(stock), encoding="utf-8")
        articles, source = charger_articles_stock(root)
        self.assertEqual(source, str(root / "stock.json"))
        self.assertEqual(len(articles), 2)
        out = analyser_stock(root, maintenant=MAINTENANT)
        self.assertEqual(len(out["propositions_repricing"]), 1)
        self.assertEqual(len(out["colis_en_retard"]), 1)

        (root / "stock.json").unlink()
        crm.ajouter_inventaire(
            root,
            dict(
                niche="ddr5",
                titre="Barrette CRM",
                prix_achat_cts=3000,
                frais_vinted_cts=200,
                prix_revente_estime_cts=7000,
                statut="en_vente",
            ),
        )
        # Force l'ancienneté : updated_at vient d'être posé à maintenant réel.
        with crm.database(root) as db:
            db.execute(
                "UPDATE inventaire SET created_at=?, updated_at=?",
                (time.time() - 9 * JOUR, time.time() - 9 * JOUR),
            )
        articles, source = charger_articles_stock(root)
        self.assertEqual(source, "crm")
        self.assertEqual(articles[0]["titre"], "Barrette CRM")
        out = analyser_stock(root)
        self.assertEqual(len(out["propositions_repricing"]), 1)

    def test_liste_vide_json_propre(self):
        out = analyser_repricing_et_alertes([], maintenant=MAINTENANT)
        self.assertEqual(out["propositions_repricing"], [])
        self.assertEqual(out["colis_en_retard"], [])
        self.assertEqual(out["capital_immobilise_eur"], 0.0)
        self.assertEqual(out["profit_latent_eur"], 0.0)
        json.dumps(out)


class RepricingRoutes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.httpd = Serveur(("127.0.0.1", 0), Handler)
        self.httpd.origin = "http://127.0.0.1:" + str(self.httpd.server_port)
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
        self.thread.join(timeout=5)

    def _get(self, path):
        # 3 s était trop juste sous Windows CI : overview ouvre ram.sqlite
        # (timeout SQLite 5 s) et un dépassement laissait WinError 32 au teardown.
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        conn.request(
            "GET", path, headers={"Host": "127.0.0.1:" + str(self.httpd.server_port)}
        )
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data

    def test_payload_traiter_get(self):
        (self.root / "stock.json").write_text(
            json.dumps({"articles": [_article(jours_en_ligne=9)]}),
            encoding="utf-8",
        )
        payload, code = traiter_get("/api/stock/repricing", self.root, config())
        self.assertEqual(code, 200)
        self.assertTrue(payload["ok"])
        self.assertIn("propositions_repricing", payload)
        self.assertIn("colis_en_retard", payload)
        self.assertIn("capital_immobilise_eur", payload)
        self.assertIn("profit_latent_eur", payload)
        self.assertTrue(payload["dry_run"])
        self.assertEqual(payload["source_annonces"], "dossier")
        self.assertFalse(payload["autocop"])
        self.assertIsNone(traiter_get("/api/crm/overview", self.root, config()))
        payload_sys, code_sys = traiter_get("/api/systeme/sante", self.root, config())
        self.assertEqual(code_sys, 200)
        self.assertTrue(payload_sys["ok"])

    def test_route_http_repricing_et_routes_existantes(self):
        crm.ajouter_inventaire(
            self.root,
            dict(
                niche="ddr5",
                titre="Stock HTTP",
                prix_achat_cts=4000,
                frais_vinted_cts=270,
                prix_revente_estime_cts=8000,
                statut="en_vente",
            ),
        )
        with crm.database(self.root) as db:
            db.execute(
                "UPDATE inventaire SET created_at=?, updated_at=?",
                (time.time() - 8 * JOUR, time.time() - 8 * JOUR),
            )
        code, body = self._get("/api/stock/repricing")
        self.assertEqual(code, 200)
        data = json.loads(body)
        self.assertTrue(data["ok"])
        self.assertGreaterEqual(len(data["propositions_repricing"]), 1)
        self.assertIn("capital_immobilise_eur", data)
        self.assertIn("profit_latent_eur", data)
        self.assertFalse(data["application_auto"])

        code, body = self._get("/api/stock/kanban")
        self.assertEqual(code, 200)
        self.assertIn("en_ligne", json.loads(body))
        code, body = self._get("/api/crm/overview")
        self.assertEqual(code, 200)
        code, body = self._get("/api/systeme/sante")
        self.assertEqual(code, 200)
        code, body = self._get("/api/checkouts/historique")
        self.assertEqual(code, 200)
        code, body = self._get("/api/compta/export.csv")
        self.assertEqual(code, 200)
        code, body = self._get("/")
        self.assertEqual(code, 200)
        code, _ = self._get("/api/stock/inconnu")
        self.assertEqual(code, 404)

    def test_query_params_et_host(self):
        (self.root / "stock.json").write_text(
            json.dumps(
                {
                    "articles": [
                        _article(id=1, jours_en_ligne=6, statut="en_ligne"),
                    ]
                }
            ),
            encoding="utf-8",
        )
        code, body = self._get("/api/stock/repricing?jours_stagnation=5")
        self.assertEqual(code, 200)
        self.assertEqual(len(json.loads(body)["propositions_repricing"]), 1)
        code, body = self._get("/api/stock/repricing?jours_stagnation=10")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["propositions_repricing"], [])

        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        conn.request("GET", "/api/stock/repricing", headers={"Host": "evil.example"})
        resp = conn.getresponse()
        resp.read()
        conn.close()
        self.assertEqual(resp.status, 403)


if __name__ == "__main__":
    unittest.main()
