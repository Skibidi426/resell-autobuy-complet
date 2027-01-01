"""Tests des exports comptables et des routes /api/compta + /api/stock."""
import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace

import compta_export
import crm
from assistant_ram import Handler, Serveur

DEAL = dict(
    niche="ddr5",
    titre="Barrette DDR5 <promo>",
    url="https://www.vinted.fr/items/42",
    vendeur="bob",
    prix_achat_cts=4000,
    frais_vinted_cts=270,
    cout_reparation_cts=130,
    prix_revente_estime_cts=5500,
    statut="achete",
)


class ComptaFonctions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_base_absente_exports_valides(self):
        csv = compta_export.export_csv(self.root)
        self.assertIsInstance(csv, bytes)
        self.assertEqual(csv[:3], b"\xef\xbb\xbf")
        self.assertIn(b";", csv)
        html = compta_export.export_html(self.root)
        self.assertIsInstance(html, str)
        self.assertIn("<!DOCTYPE html>", html)
        self.assertIn("Aucune opération", html)
        kanban = compta_export.synthese_kanban(self.root)
        self.assertEqual(set(kanban), {
            "achete", "en_transit", "a_reparer", "pret_studio", "en_ligne", "vendu",
        })
        self.assertTrue(all(v["nombre"] == 0 for v in kanban.values()))

    def test_base_vide_exports_valides(self):
        crm.ajouter_inventaire(self.root, dict(DEAL))  # crée la base
        crm.supprimer_inventaire(self.root, 1)
        csv = compta_export.export_csv(self.root)
        self.assertEqual(csv[:3], b"\xef\xbb\xbf")
        self.assertNotIn(b"DDR5", csv)
        self.assertEqual(compta_export.synthese_kanban(self.root)["achete"]["nombre"], 0)

    def test_csv_bom_separateur_et_filtre_mois(self):
        crm.ajouter_inventaire(self.root, dict(DEAL))
        csv = compta_export.export_csv(self.root).decode("utf-8-sig")
        lignes = [l for l in csv.splitlines() if l.strip()]
        entetes = lignes[0].split(";")
        self.assertIn("mois", entetes)
        self.assertIn("profit_net_eur", entetes)
        self.assertGreaterEqual(len(lignes), 2)
        tout = compta_export.export_csv(self.root)
        self.assertEqual(tout[:3], b"\xef\xbb\xbf")
        self.assertNotIn(b",", tout.split(b"\r\n")[0])

    def test_profit_des_ventes_sans_le_stock(self):
        # 140 € gagnés, 420 € encore en stock : la synthèse annonçait une perte.
        for deal in (dict(DEAL, statut="vendu", prix_achat_cts=16000, frais_vinted_cts=500, cout_reparation_cts=4000,
                          prix_revente_reel_cts=34500), dict(DEAL, prix_achat_cts=42000)):
            crm.ajouter_inventaire(self.root, deal)
        t = compta_export._totaux(crm.lister_inventaire(self.root))
        self.assertEqual((t["profit"], t["roi_pct"]), (14000, 68.29))
        self.assertGreater(t["achats"], 42000)  # les achats du stock restent affichés
        self.assertIn("140,00 €", compta_export.export_html(self.root))

    def test_html_chiffres_totaux_et_echappement(self):
        crm.ajouter_inventaire(self.root, dict(DEAL))
        html = compta_export.export_html(self.root)
        self.assertIn("#F6F9FC", html)
        self.assertIn("#0A2540", html)
        self.assertIn("#E3E8EE", html)
        self.assertIn("tabular-nums", html)
        self.assertIn("44,00 €", html)  # coût total 4400 cts
        self.assertIn("Bénéfice net", html)
        self.assertIn("ROI", html)
        self.assertNotIn("<promo>", html)  # titre échappé
        self.assertIn("&lt;promo&gt;", html)
        crm.modifier_inventaire(
            self.root, 1, dict(statut="vendu", prix_revente_reel_cts=6000)
        )
        html = compta_export.export_html(self.root)
        self.assertIn("60,00 €", html)
        self.assertIn("36,36", html)  # ROI = 1600/4400 = 36,36 %

    def test_kanban_mapping_statuts(self):
        crm.ajouter_inventaire(self.root, dict(DEAL, statut="achete"))
        crm.ajouter_inventaire(self.root, dict(DEAL, url="u2", statut="recu"))
        crm.ajouter_inventaire(self.root, dict(DEAL, url="u3", statut="en_reparation"))
        crm.ajouter_inventaire(self.root, dict(DEAL, url="u4", statut="en_vente"))
        crm.ajouter_inventaire(self.root, dict(DEAL, url="u5", statut="vendu"))
        crm.ajouter_inventaire(
            self.root, dict(DEAL, url="u6", statut="vendu", prix_revente_reel_cts=6000)
        )
        crm.ajouter_inventaire(self.root, dict(DEAL, url="u7", statut="annule"))
        kb = compta_export.synthese_kanban(self.root)
        self.assertEqual(kb["achete"]["nombre"], 1)
        self.assertEqual(kb["a_reparer"]["nombre"], 2)  # recu + en_reparation
        self.assertEqual(kb["en_ligne"]["nombre"], 1)  # en_vente
        self.assertEqual(kb["vendu"]["nombre"], 2)
        # capital = cout_total 4400 cts par deal
        self.assertEqual(kb["achete"]["capital_immobilise_cts"], 4400)
        self.assertEqual(kb["a_reparer"]["capital_immobilise_cts"], 8800)
        self.assertEqual(kb["en_transit"]["nombre"], 0)
        self.assertEqual(kb["pret_studio"]["nombre"], 0)
        # annulé : rien du tout
        total = sum(v["nombre"] for v in kb.values())
        self.assertEqual(total, 6)

    def test_mois_filtre_sans_donnees(self):
        crm.ajouter_inventaire(self.root, dict(DEAL))
        csv = compta_export.export_csv(self.root, mois="1999-01").decode("utf-8-sig")
        self.assertEqual([l for l in csv.splitlines() if l.strip()], [csv.splitlines()[0]])
        html = compta_export.export_html(self.root, mois="1999-01")
        self.assertIn("1999-01", html)
        self.assertIn("Aucune opération", html)


class ComptaRoutes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.httpd = Serveur(("127.0.0.1", 0), Handler)
        self.httpd.origin = f"http://127.0.0.1:{self.httpd.server_port}"
        self.httpd.instance = "test"
        self.httpd.root = self.root
        self.httpd.cfg = dict(port=self.httpd.server_port)
        self.httpd.worker = SimpleNamespace(is_alive=lambda: True)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)

    def _stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def _req(self, chemin):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        headers = {"Host": f"127.0.0.1:{self.httpd.server_port}"}
        conn.request("GET", chemin, body=None, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data, resp.getheader("Content-Type")

    def test_host_refuse(self):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        conn.request("GET", "/api/stock/kanban", headers={"Host": "evil.example"})
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        self.assertEqual(resp.status, 403)
        json.loads(data)

    def test_route_export_csv(self):
        crm.ajouter_inventaire(self.root, dict(DEAL))
        code, body, ctype = self._req("/api/compta/export.csv")
        self.assertEqual(code, 200)
        self.assertIn("text/csv", ctype)
        self.assertEqual(body[:3], b"\xef\xbb\xbf")
        self.assertIn(b";", body)
        self.assertIn(b"profit_net_eur", body)

    def test_route_export_html(self):
        crm.ajouter_inventaire(self.root, dict(DEAL))
        code, body, ctype = self._req("/api/compta/export.html")
        self.assertEqual(code, 200)
        self.assertIn("text/html", ctype)
        html = body.decode("utf-8")
        self.assertIn("<!DOCTYPE html>", html)
        self.assertIn("Barrette DDR5 &lt;promo&gt;", html)

    def test_route_kanban(self):
        crm.ajouter_inventaire(self.root, dict(DEAL))
        code, body, ctype = self._req("/api/stock/kanban")
        self.assertEqual(code, 200)
        self.assertIn("application/json", ctype)
        kb = json.loads(body)
        self.assertEqual(kb["achete"]["nombre"], 1)
        self.assertEqual(kb["achete"]["capital_immobilise_cts"], 4400)
        code, body, _ = self._req("/api/stock/kanban")
        self.assertEqual(code, 200)


if __name__ == "__main__":
    unittest.main()
