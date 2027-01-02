"""Basculer dossier / vinted sans navigateur live."""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from searcher import (
    assurer_producteur,
    config,
    run,
    scan,
    source_vinted_active,
)
from vinted_searcher import ecrire_annonce, fiche_vers_json


FICHE = dict(
    titre="RAM DDR5 16 Go SO-DIMM",
    description="Fonctionne parfaitement",
    prix="40.00",
    disponible=True,
)


class SourceAnnonces(unittest.TestCase):
    def test_drapeaux(self):
        self.assertFalse(source_vinted_active(dict(config(), source_annonces="dossier")))
        self.assertTrue(source_vinted_active(dict(config(), source_annonces="vinted")))

    def test_dossier_scan_sans_producteur(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            inbox = root / "entree"
            inbox.mkdir()
            payload = fiche_vers_json("https://www.vinted.fr/items/42", FICHE)
            (inbox / "local.json").write_text(json.dumps(payload), encoding="utf-8")
            cfg = dict(config(), dry_run=True, source_annonces="dossier")
            self.assertIsNone(assurer_producteur(root, cfg))
            scan(root, cfg)
            self.assertTrue((inbox / "local.traite").exists())

    def test_vinted_depose_puis_searcher_importe(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            payload = fiche_vers_json("https://www.vinted.fr/items/4242", FICHE)
            ecrire_annonce(root, payload)
            scan(root, dict(config(), dry_run=True, source_annonces="vinted"))
            self.assertTrue(list((root / "entree").glob("*.traite")))

    def test_producteur_demarre_et_sarrete_avec_la_source(self):
        started = threading.Event()
        stopped = threading.Event()

        def faux_boucle(root, cfg, arret=None):
            started.set()
            while arret is None or not arret.is_set():
                if (Path(root) / "STOP").exists():
                    break
                time.sleep(0.01)
            stopped.set()

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            with patch("scraper_vinted.boucle_sync", faux_boucle):
                thread = assurer_producteur(
                    root, dict(config(), source_annonces="vinted")
                )
                self.assertIsNotNone(thread)
                self.assertTrue(started.wait(1))
                assurer_producteur(root, dict(config(), source_annonces="dossier"))
                self.assertTrue(stopped.wait(1))

    def test_run_dossier_n_ouvre_pas_vinted(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cfg = dict(
                config(),
                dry_run=True,
                source_annonces="dossier",
                intervalle_ms=100,
            )
            worker = threading.Thread(target=run, args=(root, cfg), daemon=True)
            worker.start()
            time.sleep(0.25)
            (root / "STOP").touch()
            worker.join(15)  # large : une machine de CI chargée met parfois plus de 2 s à s'arrêter
            self.assertFalse(worker.is_alive())
            self.assertIsNone(assurer_producteur(root, cfg))


if __name__ == "__main__":
    unittest.main()
