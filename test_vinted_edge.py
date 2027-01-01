"""Chaîne complète source « vinted » dans le vrai Edge, sur des pages locales.

Aucune requête ne sort : toute page demandée est servie ou refusée ici.
"""
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import reglages
import scraper_vinted
import searcher
import vinted_searcher as vs
from test_vinted_searcher import CAPTCHA, CATALOGUE, FICHE


def producteur_arrete():
    thread = searcher._PRODUCTEUR["thread"]
    return thread is None or not thread.is_alive()


def attendre(condition, delai=180):  # Edge met jusqu'à 40 s à se fermer sur un PC chargé
    fin = time.monotonic() + delai
    while time.monotonic() < fin:
        if condition():
            return True
        time.sleep(0.05)
    return False


class ChaineVinted(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dossier = Path(tmp.name)
        self.root = self.dossier / "simulation"
        self.root.mkdir()
        self.demandes = []
        self.catalogue = CATALOGUE
        ouvrir = vs._ouvrir_contexte

        def servir(route):
            url = route.request.url
            self.demandes.append(url)
            corps = self.catalogue if "/catalog?" in url else FICHE if "/items/42424242" in url else None
            if corps is None:
                return route.abort()
            route.fulfill(content_type="text/html; charset=utf-8", body=corps)

        def ouvrir_local():
            pw, ctx, page = ouvrir()
            ctx.set_offline(True)
            ctx.route("**/*", servir)
            return pw, ctx, page

        def pause(root, secondes, arret=None):
            time.sleep(0.05 if secondes > 0 else 0)
            return not vs._doit_arreter(root, arret)

        for p in (
            patch.object(reglages, "FICHIER", self.dossier / "reglages.json"),
            patch.object(vs, "_ouvrir_contexte", ouvrir_local),
            patch.object(vs, "_pause", pause),
            patch.dict(os.environ, LOCALAPPDATA=str(self.dossier)),
        ):
            p.start()
            self.addCleanup(p.stop)

    def veille(self):
        t = threading.Thread(target=searcher.run, args=(self.root, searcher.config()), daemon=True)
        t.start()
        self.addCleanup(t.join, 15)
        self.addCleanup(attendre, producteur_arrete)
        self.addCleanup((self.root / "STOP").touch)

    def test_edge_catalogue_jusqu_a_la_base(self):
        reglages.enregistrer({"source_annonces": "vinted"})
        self.assertTrue(searcher.config()["dry_run"])
        self.veille()

        def importees():
            if not (self.root / "ram.sqlite").exists():
                return 0
            with searcher.database(self.root) as db:
                return db.execute("SELECT count(*) FROM events WHERE data LIKE '%42424242%'").fetchone()[0]

        self.assertTrue(attendre(importees), self.demandes)
        self.assertTrue(all(u.startswith(vs.VINTED) for u in self.demandes), self.demandes)
        # Retour au mode dossier depuis Discord : Edge se ferme, plus aucune lecture.
        reglages.enregistrer({"source_annonces": "dossier"})
        self.assertTrue(attendre(producteur_arrete))
        n = len(self.demandes)
        time.sleep(0.5)
        self.assertEqual(len(self.demandes), n)
        self.assertEqual(sum("/items/42424242" in u for u in self.demandes), 1)

    def test_edge_verification_met_en_pause(self):
        self.catalogue = CAPTCHA
        reglages.enregistrer({"source_annonces": "vinted"})
        with self.assertLogs("scraper_vinted", "WARNING") as journal:
            self.veille()
            self.assertTrue(attendre(lambda: scraper_vinted.lire_etat(self.root)["reprise_ts"] > time.time() + 1700))
        self.assertIn("Aucun contournement", journal.output[0])
        self.assertFalse(list((self.root / "entree").glob("*")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
