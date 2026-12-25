"""CRM SQLite, P&L, export CSV et API locale 127.0.0.1."""
import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace

from assistant_ram import Handler, Serveur
from searcher import config
import crm


class CrmSqlite(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_schema_crud_pnl_csv(self):
        deal = crm.ajouter_inventaire(
            self.root,
            dict(
                niche="ddr5",
                titre="DDR5 16Go",
                url="https://www.vinted.fr/items/1",
                vendeur="alice",
                prix_achat_cts=4000,
                frais_vinted_cts=270,
                cout_reparation_cts=0,
                prix_revente_estime_cts=5500,
                statut="achete",
            ),
        )
        self.assertEqual(deal["statut"], "achete")
        self.assertEqual(deal["cout_total_cts"], 4270)
        maj = crm.modifier_inventaire(
            self.root,
            deal["id"],
            dict(statut="vendu", prix_revente_reel_cts=6000),
        )
        self.assertEqual(maj["marge_realisee_cts"], 1730)
        liste = crm.lister_inventaire(self.root)
        comptes = crm.pnl(liste)
        self.assertEqual(comptes["pnl_realise_cts"], 1730)
        self.assertGreater(comptes["roi_pct"], 0)
        csv = crm.export_csv(self.root)
        self.assertIn("DDR5 16Go", csv)
        self.assertIn("prix_achat_cts", csv)
        crm.noter_flux(
            self.root,
            dict(titre="DDR5 16Go", prix=4000, motif="", niche="ddr5", url="u"),
        )
        self.assertTrue(crm.lister_flux(self.root, niche="ddr5"))
        crm.noter_alerte(self.root, "3DS test", type_="3ds", composant="edge")
        self.assertTrue(crm.lister_alertes(self.root))
        crm.noter_sante(self.root, "searcher", statut="ok")
        self.assertEqual(crm.lire_sante(self.root)["searcher"]["statut"], "ok")
        crm.supprimer_inventaire(self.root, deal["id"])
        self.assertEqual(crm.lister_inventaire(self.root), [])

    def test_overview_kpis(self):
        crm.ajouter_inventaire(
            self.root,
            dict(titre="Kit", prix_achat_cts=3000, prix_revente_estime_cts=4500),
        )
        vue = crm.overview(self.root, config())
        for cle in (
            "scanned",
            "deals",
            "bought",
            "investi_cts",
            "pnl_realise_cts",
            "pnl_latent_cts",
            "roi_pct",
            "sante",
            "niches",
        ):
            self.assertIn(cle, vue)
        self.assertEqual(vue["bought"], 1)
        self.assertEqual(vue["pnl_latent_cts"], 1500)


class CrmHttp(unittest.TestCase):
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

    def _req(self, method, path, body=None, origin=True):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        headers = {"Host": f"127.0.0.1:{self.httpd.server_port}"}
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

    def test_routes_crm_et_legacy(self):
        code, body, _ = self._req("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn(b"Resell CRM", body)
        code, body, _ = self._req("GET", "/etat/0")
        self.assertEqual(code, 200)
        etat = json.loads(body)
        self.assertIn("alive", etat)

        code, body, _ = self._req(
            "POST",
            "/api/crm/inventaire",
            dict(titre="Deal API", prix_achat_cts=2500, prix_revente_estime_cts=4000),
        )
        self.assertEqual(code, 201)
        deal = json.loads(body)
        code, body, _ = self._req("GET", "/api/crm/inventaire")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)[0]["titre"], "Deal API")
        code, body, _ = self._req(
            "PATCH",
            f"/api/crm/inventaire/{deal['id']}",
            dict(statut="en_vente"),
        )
        self.assertEqual(json.loads(body)["statut"], "en_vente")
        code, body, _ = self._req("GET", "/api/crm/overview")
        vue = json.loads(body)
        self.assertEqual(vue["bought"], 1)
        code, body, _ = self._req("GET", "/api/crm/flux")
        self.assertEqual(code, 200)
        code, body, _ = self._req("GET", "/api/crm/niches")
        self.assertTrue(any(n["id"] == "ddr5" for n in json.loads(body)))
        code, body, _ = self._req("GET", "/api/crm/alertes")
        self.assertEqual(code, 200)
        code, body, ctype = self._req("GET", "/api/crm/export.csv")
        self.assertEqual(code, 200)
        self.assertIn("text/csv", ctype)
        self.assertIn(b"Deal API", body)
        code, body, _ = self._req("DELETE", f"/api/crm/inventaire/{deal['id']}")
        self.assertTrue(json.loads(body)["deleted"])
        code, body, _ = self._req("POST", "/stop", {})
        self.assertTrue(json.loads(body)["stop"])
        self.assertTrue((self.root / "STOP").exists())


if __name__ == "__main__":
    unittest.main()
