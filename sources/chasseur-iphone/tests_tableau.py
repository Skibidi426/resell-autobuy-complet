"""Tests du site : calculs, et aucune annonce piégée ne peut y glisser du code."""
import json
import re
import tempfile
import time
import unittest
from unittest.mock import patch
from pathlib import Path

import moteur
import moteur_ram
import tableau


class Site(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.TemporaryDirectory()
        self.base = moteur.Base(moteur.charger_config(), Path(self.dossier.name) / "test.db")
        for m in (moteur_ram, tableau.moteur_pc, tableau.moteur_ssd):
            m.preparer(self.base)

    def tearDown(self):
        self.dossier.cleanup()

    def lire(self):
        page = tableau.fabriquer(self.base, Path(self.dossier.name) / "t.html").read_text(encoding="utf-8")
        return page, json.loads(re.search(r"^const D = (.*);$", page, re.M).group(1))

    def test_plan_du_lot(self):
        p = tableau.plan_ram(self.base, "RAM DDR4 5×8 Go PC portable", 67.48)
        self.assertEqual(p["seuil"], 13.5)
        self.assertEqual({o["envois"] for o in p["options"]}, {3, 5})
        for o in p["options"]:
            self.assertAlmostEqual(o["gain"], o["total"] - 67.48, delta=0.1)
            self.assertAlmostEqual(o["pire"], o["total"] * 0.75 - 67.48, delta=0.1)
        if round(p["options"][0]["total"]) == round(p["options"][1]["total"]):
            self.assertEqual(p["options"][0]["envois"], 3)  # à gain égal, le moins d'envois
        self.assertIsNone(tableau.plan_ram(self.base, "iPhone 13", 100))
        with patch.object(self.base, "cotisations", lambda prix: round(prix * 0.123, 2)):  # micro-entreprise : un gain net
            net = tableau.plan_ram(self.base, "RAM DDR4 5×8 Go PC portable", 67.48)
        for avant, apres in zip(p["options"], net["options"]):
            self.assertAlmostEqual(avant["gain"] - apres["gain"], avant["total"] * 0.123, delta=0.11)

    def test_annonce_piegee(self):
        with self.base.cnx() as db:
            db.execute("INSERT INTO annonces (id, vu_le, titre, url, prix, total, modele, abime, statut, marge) VALUES (1,?,?,?,10,11,'x',1,'alerte',5)",
                       (time.time(), "</script><script>alert(1)</script>", "javascript:alert(1)"))
        page, d = self.lire()
        self.assertEqual(page.count("<script>"), 1)
        self.assertEqual(d["alertes"][0]["url"], "")
        self.assertIn("alert(1)", d["alertes"][0]["titre"])  # affiché comme du texte

    def test_aucun_secret(self):
        self.base.interne("alarme_sujet", "chasseur-secret123")
        self.base.interne("autobuy_sujet", "autobuy-secret456")
        page, _ = self.lire()
        for s in ("secret123", "secret456", self.base.cfg.token or "pas-de-token"):
            self.assertNotIn(s, page)

    def test_iphones_casses(self):
        """Le prix maximum doit vraiment laisser 30 € : on refait le calcul à l'envers."""
        for c in tableau.iphones_casses(self.base):
            for cle, pannes in tableau.PANNES.items():
                if c[cle] > 0:
                    ev = moteur.calculer(self.base, c["nom"], c[cle], 128, pannes)
                    self.assertTrue(29.5 <= ev.marge <= 31.6, (c["nom"], cle, ev.marge))
            self.assertLess(c["ecran_dos"], c["ecran"] or 1)

    def test_references(self):
        with self.base.cnx() as db:
            db.executemany("INSERT INTO ram (id, vu_le, titre, classe, norme, abime, statut) VALUES (?,?,'x','ddr4 portable 8',?,0,'vu')", [(i, time.time(), 25 + i) for i in range(20)])
        _, d = self.lire()
        r = [x for x in d["refs"] if x["type"] == "ram"]
        self.assertEqual((len(r), r[0]["n"]), (1, 20))
        self.assertLess(r[0]["revente"], r[0]["bas"])  # jamais au-dessus des moins chers


if __name__ == "__main__":
    unittest.main()
