"""Simulateur : ce que le filtre a lu, et pourquoi le chercheur écarte l'annonce."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from searcher import config
from serveur_crm import payload_lecture_annonce


def lire(titre, description, prix="40", **cfg):
    return payload_lecture_annonce(dict(titre=titre, description=description, prix=prix), dict(config(), **cfg))


class LectureSimulateur(unittest.TestCase):
    def test_motifs_cites(self):
        x = lire("iPhone 13 128 Go", "caméra HS, bloqué iCloud")
        self.assertEqual((x["niche"], x["verdict"]), ("iphone", "refus"))
        self.assertTrue(x["motif"])
        cites = " ".join(p["extrait"] for p in x["refus"]).lower()
        self.assertIn("camera", cites.replace("é", "e"))
        self.assertIn("icloud", cites)

    def test_ram_en_panne_ecartee(self):
        """Les règles seules répondent « autobuy » : l'écran doit dire que le chercheur la refuse."""
        x = lire("RAM DDR5 16 Go SO-DIMM", "ne démarre plus, erreurs memtest")
        self.assertEqual((x["niche"], x["verdict"]), ("ddr5", "refus"))
        self.assertTrue(x["motif"])

    def test_bonne_ram(self):
        x = lire("RAM DDR5 16 Go SO-DIMM", "Fonctionne parfaitement", prix="40,00")
        self.assertEqual((x["motif"], x["verdict"], x["refus"]), ("", "ok", []))

    def test_iphone_lu_meme_si_sa_niche_est_coupee(self):
        x = lire("iPhone 13 128 Go", "Fonctionne parfaitement, batterie 90 %", niches_actives=["ddr5"])
        self.assertEqual(x["niche"], "iphone")
        self.assertNotEqual(x["motif"], "Type, état ou pertinence")

    def test_saisie_incomplete_refusee(self):
        for corps in (None, [], {}, dict(titre="iPhone 13"), dict(titre=" ", description="ok"),
                      dict(titre="iPhone 13", description="ok"), dict(titre="iPhone 13", description="ok", prix="abc")):
            with self.subTest(corps=corps), self.assertRaises(ValueError):
                payload_lecture_annonce(corps, config())


if __name__ == "__main__":
    unittest.main()
