"""Cotes iPhone prudente et marché : affichées ensemble, seule la prudente décide."""
from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import argus_vinted
from assistant_ram import history
import filtre_iphone
import simulateur_croissance as SIM
from filtre_iphone import REVENTE, cotes_revente
from niches import analyse_iphone
from searcher import config, database, ingest

CFG = dict(config(), niches_actives=["ddr5", "iphone"], plafond_euros="400.00", plafond_livre_euros="400.00")
SANS_COTE = dict(cote_prudente_cts=None, cote_marche_cts=None)
IPHONE = dict(titre="iPhone 13 128 Go", description="Fonctionne parfaitement, batterie 90 %", prix="200.00", categorie="iphone",
              vendeur="alice", note_vendeur=4.9, avis_vendeur=120)


class DeuxCotes(unittest.TestCase):
    def test_valeurs(self):
        self.assertEqual(cotes_revente("iPhone 13", 128), dict(cote_prudente_cts=19000, cote_marche_cts=31000))
        self.assertEqual(cotes_revente("iPhone 13", 256), dict(cote_prudente_cts=22500, cote_marche_cts=34500))
        for inconnu in ("", None, "iPhone 8", "DDR5 16 Go"):
            with self.subTest(modele=inconnu):
                self.assertEqual(cotes_revente(inconnu, 128), SANS_COTE)

    def test_la_prudente_ne_depasse_jamais_le_marche(self):
        for modele in REVENTE:
            with self.subTest(modele=modele):
                x = cotes_revente(modele)
                self.assertLess(x["cote_prudente_cts"], x["cote_marche_cts"])

    def test_opportunite_affiche_les_deux_sans_changer_la_note(self):
        fiche = SIM._evaluer_opportunite(dict(IPHONE))
        self.assertEqual((fiche["cote_prudente_cts"], fiche["cote_marche_cts"]), (19000, 31000))
        with patch.dict(filtre_iphone.REVENTE_CONSEILLEE, {"iPhone 13": 9000.0}):
            autre = SIM._evaluer_opportunite(dict(IPHONE))
        self.assertEqual(autre["cote_marche_cts"], 900000)
        for cle in ("score_opportunite", "verdict", "marge_estimee_eur", "facteurs"):
            self.assertEqual(autre[cle], fiche[cle], cle)

    def test_opportunite_ram_sans_cote(self):
        fiche = SIM._evaluer_opportunite(dict(titre="RAM DDR5 16 Go SO-DIMM", description="Testée", prix="40.00", categorie="ddr5"))
        self.assertEqual({k: fiche[k] for k in SANS_COTE}, SANS_COTE)

    def test_la_cote_marche_ne_decide_rien(self):
        annonce = dict(IPHONE, url="https://www.vinted.fr/items/42-iphone", disponible=True)
        x = analyse_iphone(annonce, CFG)
        with patch.dict(filtre_iphone.REVENTE_CONSEILLEE, {"iPhone 13": 9000.0}):
            self.assertEqual(analyse_iphone(annonce, CFG), x)

    def test_flux_affiche_les_cotes_sans_les_enregistrer(self):
        """Des champs ajoutés à la fiche enregistrée feraient resignaler tous les iPhone déjà vus."""
        iphone = dict(IPHONE, url="https://www.vinted.fr/items/42-iphone", disponible=True)
        ram = dict(url="https://www.vinted.fr/items/43-ram", titre="RAM DDR5 16 Go SO-DIMM", prix="40.00",
                   description="Fonctionne parfaitement", disponible=True)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            for annonce in (iphone, ram):
                self.assertTrue(ingest(Path(tmp), annonce, CFG, time.perf_counter()))
                self.assertFalse(ingest(Path(tmp), annonce, CFG, time.perf_counter()))
            with database(Path(tmp)) as db:
                for (data,) in db.execute("SELECT data FROM events").fetchall():
                    self.assertFalse(set(SANS_COTE) & set(json.loads(data)))
            lignes = {x["niche"]: x for x in history(Path(tmp), cfg=CFG)}
        self.assertEqual((lignes["iphone"]["cote_prudente_cts"], lignes["iphone"]["cote_marche_cts"]), (19000, 31000))
        self.assertFalse(set(SANS_COTE) & set(lignes["ddr5"]))

    def test_argus(self):
        lignes = [dict(modele="iPhone 13", capacite_go=128, prix_cts=20000, parti_vite=0),
                  dict(modele="DDR5 SO-DIMM", capacite_go=16, prix_cts=4000, parti_vite=0)]
        with tempfile.TemporaryDirectory() as tmp, patch.object(argus_vinted, "_observations_flux", return_value=lignes):
            fiches = {m["modele"]: m for m in argus_vinted.resume(Path(tmp))["modeles"]}
        self.assertEqual((fiches["iPhone 13"]["cote_prudente_cts"], fiches["iPhone 13"]["cote_marche_cts"]), (19000, 31000))
        self.assertEqual({k: fiches["DDR5 SO-DIMM"][k] for k in SANS_COTE}, SANS_COTE)


if __name__ == "__main__":
    unittest.main()
