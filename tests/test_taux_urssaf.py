"""Taux URSSAF configurable : défaut 0 %, saisie, exports et refus."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
from datetime import datetime
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace as NS

from assistant_ram import Handler, Serveur
from fiscalite_resell import (
    TAUX_ACRE,
    TAUX_COTISATIONS,
    TAUX_URSSAF_DEFAUT,
    calculer_fiscalite,
    enregistrer_taux_urssaf,
    exporter_declaration_urssaf_csv,
    payload_resume,
    resoudre_taux_urssaf,
    valider_taux_urssaf,
)
from rentabilite_horaire import calculer_rentabilite
from searcher import config
from securite_vinted import FUSEAU
from serveur_crm import traiter_get, traiter_post

MAINTENANT = datetime(2026, 3, 15, 12, 0, tzinfo=FUSEAU)


def _vente(**kwargs):
    base = dict(
        niche="ddr5",
        titre="DDR5 16Go",
        statut="vendu",
        prix_achat_cts=4000,
        frais_vinted_cts=500,
        cout_reparation_cts=0,
        prix_revente_reel_cts=10000,
        created_at=MAINTENANT.timestamp(),
        updated_at=MAINTENANT.timestamp(),
    )
    base.update(kwargs)
    return base


class TauxUrssafValidation(unittest.TestCase):
    def test_defaut_zero(self):
        self.assertEqual(TAUX_URSSAF_DEFAUT, 0.0)
        self.assertEqual(resoudre_taux_urssaf(), 0.0)
        self.assertEqual(config()["taux_urssaf"], 0.0)
        self.assertEqual(valider_taux_urssaf(0), 0.0)
        self.assertEqual(valider_taux_urssaf("0"), 0.0)
        self.assertEqual(valider_taux_urssaf("0 %", pourcent=True), 0.0)

    def test_accepte_fraction_et_pourcentage(self):
        self.assertEqual(valider_taux_urssaf(0.062), 0.062)
        self.assertEqual(valider_taux_urssaf(6.2), 0.062)
        self.assertEqual(valider_taux_urssaf("6,2"), 0.062)
        self.assertEqual(valider_taux_urssaf("12.3 %"), 0.123)
        self.assertEqual(valider_taux_urssaf(12.3, pourcent=True), 0.123)
        self.assertEqual(valider_taux_urssaf(100, pourcent=True), 1.0)
        self.assertEqual(valider_taux_urssaf(1.0), 1.0)

    def test_refuse_invalides(self):
        for valeur in (-0.01, -1, 100.1, 250, "abc", "", None, True, False, float("nan")):
            with self.subTest(valeur=valeur):
                with self.assertRaises(ValueError):
                    if valeur in (100.1, 250):
                        valider_taux_urssaf(valeur, pourcent=True)
                    else:
                        valider_taux_urssaf(valeur)
        with self.assertRaises(ValueError):
            valider_taux_urssaf(-1, pourcent=True)
        with self.assertRaises(ValueError):
            valider_taux_urssaf(101, pourcent=True)
        with self.assertRaises(ValueError):
            valider_taux_urssaf("pas un taux", pourcent=True)


class TauxUrssafCalculs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ops = [_vente()]

    def test_defaut_zero_euro_urssaf(self):
        out = calculer_fiscalite(
            root=self.root, operations=self.ops, periode="tout", maintenant=MAINTENANT
        )
        self.assertEqual(out["taux_cotisations"], 0.0)
        self.assertEqual(out["cotisations_cts"], 0)
        self.assertEqual(out["total_urssaf_cts"], 0)
        self.assertEqual(out["total_urssaf_eur"], 0.0)
        # 100 - 40 - 5 = 55
        self.assertEqual(out["benefice_net_net_cts"], 5500)

    def test_changer_taux_met_a_jour_calculs_et_export(self):
        for taux, cotis in ((TAUX_ACRE, 620), (TAUX_COTISATIONS, 1230), (0.062, 620), (6.2, 620)):
            with self.subTest(taux=taux):
                enregistrer_taux_urssaf({"taux_urssaf": taux}, root=self.root)
                out = calculer_fiscalite(
                    root=self.root,
                    operations=self.ops,
                    periode="tout",
                    maintenant=MAINTENANT,
                )
                attendu = 0.062 if float(taux) > 1 else float(taux)
                self.assertAlmostEqual(out["taux_cotisations"], attendu, places=6)
                self.assertEqual(out["cotisations_cts"], cotis)
                self.assertEqual(out["total_urssaf_cts"], cotis)
                csv = exporter_declaration_urssaf_csv(
                    root=self.root,
                    operations=self.ops,
                    periode="tout",
                    maintenant=MAINTENANT,
                ).decode("utf-8-sig")
                self.assertIn(f"{attendu:.3f}", csv)
                self.assertIn(f"{cotis / 100:.2f}", csv)

        enregistrer_taux_urssaf({"taux_urssaf": TAUX_COTISATIONS}, root=self.root)
        horaire = calculer_rentabilite(
            inventaire=self.ops,
            temps={"lots": {}},
            root=self.root,
            maintenant=MAINTENANT,
        )
        self.assertAlmostEqual(horaire["taux_urssaf"], TAUX_COTISATIONS, places=6)
        self.assertEqual(horaire["global_"]["urssaf_eur"], 12.3)

    def test_cfg_et_overlay(self):
        self.assertEqual(
            resoudre_taux_urssaf(cfg={"taux_urssaf": 0.123}),
            0.123,
        )
        enregistrer_taux_urssaf({"taux_pct": 6.2}, root=self.root)
        self.assertEqual(
            resoudre_taux_urssaf(root=self.root, cfg={"taux_urssaf": 0.123}),
            0.062,
        )
        resume = payload_resume(
            self.root,
            query={"periode": "tout"},
            cfg={"taux_urssaf": 0.0, "dry_run": True},
            operations=self.ops,
            maintenant=MAINTENANT,
        )
        self.assertEqual(resume["cotisations_cts"], 620)

    def test_enregistrer_refuse_invalides(self):
        for corps in (
            {"taux_pct": -1},
            {"taux_pct": 100.1},
            {"taux_urssaf": "abc"},
            {"taux_pct": "n/a"},
            {},
        ):
            with self.subTest(corps=corps):
                with self.assertRaises(ValueError):
                    enregistrer_taux_urssaf(corps, root=self.root)
        self.assertFalse((self.root / "simulation" / "fiscalite.json").exists())


class TauxUrssafHttp(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        import crm

        crm.ajouter_inventaire(
            self.root,
            dict(
                niche="ddr5",
                titre="DDR5 HTTP",
                prix_achat_cts=4000,
                frais_vinted_cts=500,
                prix_revente_estime_cts=10000,
                statut="achete",
            ),
        )
        crm.modifier_inventaire(
            self.root, 1, dict(statut="vendu", prix_revente_reel_cts=10000)
        )
        self.httpd = Serveur(("127.0.0.1", 0), Handler)
        self.httpd.origin = f"http://127.0.0.1:{self.httpd.server_port}"
        self.httpd.instance = "test"
        self.httpd.root = self.root
        self.httpd.cfg = dict(config(), port=self.httpd.server_port)
        self.httpd.worker = NS(is_alive=lambda: True)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)

    def _stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)

    def _req(self, method, path, body=None):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        headers = {"Host": f"127.0.0.1:{self.httpd.server_port}"}
        data = None
        if method != "GET":
            headers["Origin"] = self.httpd.origin
            headers["Content-Type"] = "application/json"
            data = json.dumps(body or {}).encode("utf-8")
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        brut = resp.read()
        conn.close()
        return resp.status, brut

    def test_routes_defaut_puis_taux_configure(self):
        payload, code = traiter_get(
            "/api/fiscalite/resume?periode=tout", self.root, config()
        )
        self.assertEqual(code, 200)
        self.assertEqual(payload["total_urssaf_cts"], 0)
        code, body = self._req("GET", "/api/fiscalite/taux")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["taux_urssaf"], 0.0)

        code, body = self._req("POST", "/api/fiscalite/taux", {"taux_pct": 12.3})
        self.assertEqual(code, 200)
        self.assertAlmostEqual(json.loads(body)["taux_urssaf"], 0.123)
        payload, _ = traiter_get(
            "/api/fiscalite/resume?periode=tout", self.root, config()
        )
        self.assertEqual(payload["cotisations_cts"], 1230)
        code, csv = self._req("GET", "/api/fiscalite/declaration.csv?periode=tout")
        self.assertEqual(code, 200)
        self.assertIn(b"0.123", csv)
        self.assertIn(b"12.30", csv)

        traite = traiter_post(
            "/api/fiscalite/taux", {"taux_pct": 6.2}, self.root, config()
        )
        self.assertEqual(traite[1], 200)
        payload, _ = traiter_get(
            "/api/fiscalite/resume?periode=tout", self.root, config()
        )
        self.assertEqual(payload["cotisations_cts"], 620)

    def test_post_refuse_taux_invalides(self):
        for corps in (
            {"taux_pct": -5},
            {"taux_pct": 150},
            {"taux_urssaf": "abc"},
            {"taux_pct": "douze"},
        ):
            with self.subTest(corps=corps):
                code, body = self._req("POST", "/api/fiscalite/taux", corps)
                self.assertEqual(code, 400)
                self.assertIn("error", json.loads(body))
        payload, _ = traiter_get(
            "/api/fiscalite/resume?periode=tout", self.root, config()
        )
        self.assertEqual(payload["cotisations_cts"], 0)


if __name__ == "__main__":
    unittest.main()
