r"""Tests hors ligne du pilote autocop (règles, budget, correspondance)."""
import sys, tempfile
import unittest
from pathlib import Path
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pilote


class Pilote(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_analyse_reference(self):
        r = pilote.analyser_reference("ddr5 ram 16go en dessous de 70€")
        self.assertEqual(r["go"], 16)
        self.assertEqual(r["max_centimes"], 7000)
        self.assertIsNone(r["format"])
        r2 = pilote.analyser_reference("RAM DDR5 SO-DIMM 32 go max 45,50 €")
        self.assertEqual(r2["go"], 32)
        self.assertEqual(r2["format"], "SO-DIMM")
        self.assertEqual(r2["max_centimes"], 4550)

    def test_correspond(self):
        regle = pilote.analyser_reference("ddr5 ram 16go en dessous de 70€")
        ok = dict(
            titre="Barrette RAM DDR5 16 Go",
            description="testée",
            go=16,
            format="DIMM",
            prix=6900,
            vendeur="alice_fiable",
            note_vendeur=4.9,
            nb_avis=80,
            nb_ventes=120,
            anciennete_jours=800,
        )
        self.assertTrue(pilote.correspond(ok, regle, pilote.budget_centimes({"budget_euros": 100})))
        # trop cher pour la règle
        cher = dict(ok, prix=7100)
        self.assertFalse(pilote.correspond(cher, regle, pilote.budget_centimes({"budget_euros": 100})))
        # mauvaise capacité
        mauv = dict(ok, go=32)
        self.assertFalse(pilote.correspond(mauv, regle, pilote.budget_centimes({"budget_euros": 100})))
        # au-dessus du budget global du pilote
        self.assertFalse(pilote.correspond(ok, regle, pilote.budget_centimes({"budget_euros": 20})))

    def test_persistence(self):
        e = pilote.charger(self.root)
        e["budget_euros"] = 70.0
        e["arme"] = True
        e["regles"] = [pilote.analyser_reference("ddr5 16go sous 70€")]
        pilote.sauvegarder(self.root, e)
        e2 = pilote.charger(self.root)
        self.assertEqual(e2["budget_euros"], 70.0)
        self.assertTrue(e2["arme"])
        self.assertEqual(len(e2["regles"]), 1)
        self.assertEqual(e2["regles"][0]["go"], 16)

    def test_budget_bornes(self):
        self.assertEqual(pilote.budget_centimes({"budget_euros": 15000}), pilote.BUDGET_MAX_GLOBAL)
        self.assertEqual(pilote.budget_centimes({"budget_euros": "nawak"}), 5000)
        self.assertEqual(pilote.budget_centimes({}), 5000)


if __name__ == "__main__":
    unittest.main(verbosity=2)
