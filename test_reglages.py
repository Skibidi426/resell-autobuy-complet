"""Persistance des réglages live, sans secrets ni Discord."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import reglages
from searcher import analyse, config


ITEM = dict(
    url="https://www.vinted.fr/items/42",
    titre="RAM DDR5 16 Go SO-DIMM",
    description="Fonctionne parfaitement",
    disponible=True,
    prix="40.00",
)


class Reglages(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.fichier = Path(tmp.name) / "reglages.json"
        self.root = Path(tmp.name)
        patcher = patch.object(reglages, "FICHIER", self.fichier)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_overlay_persiste_et_fusionne(self):
        base = dict(config(), plafond_euros="50.00", plafond_livre_euros="50.00")
        reglages.enregistrer(
            {
                "plafond_euros": "42.50",
                "plafond_livre_euros": "48.00",
                "budget_jour": "120",
                "format_ram": "sodimm",
                "mots_exclus": "mineur, hs-test",
            },
            fichier=self.fichier,
            cfg=base,
        )
        overlay = json.loads(self.fichier.read_text(encoding="utf-8"))
        self.assertEqual(overlay["plafond_euros"], "42.50")
        self.assertEqual(overlay["format_ram"], "sodimm")
        self.assertNotIn("token", overlay)
        live = reglages.fusionner(base, fichier=self.fichier)
        self.assertEqual(live["plafond_euros"], "42.50")
        self.assertEqual(live["budget_jour"], "120.00")
        self.assertEqual(live["mots_exclus"], ["mineur", "hs-test"])

    def test_refuse_cles_secretes_et_inconnues(self):
        with self.assertRaises(ValueError):
            reglages.enregistrer({"token": "abc"}, fichier=self.fichier, cfg=config())
        with self.assertRaises(ValueError):
            reglages.valider({"mots_exclus": ["password-secret-value-too-long-xxxxx"]})

    def test_config_relit_overlay(self):
        reglages.enregistrer(
            {"format_ram": "dimm", "source_annonces": "dossier"},
            fichier=self.fichier,
            cfg=config(),
        )
        live = config()
        self.assertEqual(live["format_ram"], "dimm")
        self.assertEqual(live["source_annonces"], "dossier")

    def test_mot_exclu_rejette_annonce(self):
        cfg = dict(config(), mots_exclus=["rgb gaming"], format_ram="any")
        ok = analyse(ITEM, cfg)
        self.assertEqual(ok["motif"], "")
        ko = analyse(dict(ITEM, titre="RAM DDR5 16 Go SO-DIMM RGB gaming"), cfg)
        self.assertEqual(ko["motif"], "Mot exclu")

    def test_pause_reprise(self):
        self.assertFalse(reglages.pause_active(self.root))
        reglages.pauser(self.root)
        self.assertTrue((self.root / "PAUSE").exists())
        reglages.reprendre(self.root)
        self.assertFalse(reglages.pause_active(self.root))

    def test_resume_statut(self):
        texte = reglages.resume(self.root, config())
        self.assertIn("Source", texte)
        self.assertIn("Budget jour", texte)
        self.assertIn("Format RAM", texte)


if __name__ == "__main__":
    unittest.main()
