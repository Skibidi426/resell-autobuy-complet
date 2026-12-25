"""R5 : liste groupée des pièces à commander."""
import tempfile
import unittest
from pathlib import Path

import stock_pieces
import reparation_crm


class ListePiecesACommander(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_groupe_par_modele_et_piece_et_retire_le_stock(self):
        stock_pieces.enregistrer_mouvement(
            dict(type="entree", modele="iPhone 13", piece="ecran_oled", quantite=1, prix_unitaire=20),
            root=self.root,
        )
        out = stock_pieces.liste_pieces_a_commander(
            [
                ("iPhone 13", "ecran_oled"),
                ("iPhone 13", "ecran_oled"),
                ("iPhone 13", "batterie"),
                ("iPhone 12", "vitre_arriere"),
            ],
            root=self.root,
        )
        par = {(l["modele"], l["piece"]): l for l in out["lignes"]}
        ecran = par[("iPhone 13", "ecran_oled")]
        self.assertEqual(ecran["besoin"], 2)
        self.assertEqual(ecran["en_stock"], 1)
        self.assertEqual(ecran["a_commander"], 1)
        self.assertEqual(ecran["prix_unitaire_cts"], 7200)
        self.assertEqual(ecran["cout_total_cts"], 7200)
        batt = par[("iPhone 13", "batterie")]
        self.assertEqual(batt["besoin"], 1)
        self.assertEqual(batt["en_stock"], 0)
        self.assertEqual(batt["a_commander"], 1)
        self.assertEqual(batt["prix_unitaire_cts"], 3000)
        dos = par[("iPhone 12", "vitre_arriere")]
        self.assertEqual(dos["a_commander"], 1)
        self.assertEqual(dos["prix_unitaire_cts"], 3400)
        self.assertEqual(out["nb_a_commander"], 3)
        self.assertEqual(out["cout_total_cts"], 7200 + 3000 + 3400)

    def test_stock_suffisant_ne_commande_rien(self):
        stock_pieces.enregistrer_mouvement(
            dict(type="entree", modele="iPhone 13", piece="batterie", quantite=3, prix_unitaire=10),
            root=self.root,
        )
        out = stock_pieces.liste_pieces_a_commander(
            [("iPhone 13", "batterie"), ("iPhone 13", "batterie")],
            root=self.root,
        )
        ligne = out["lignes"][0]
        self.assertEqual(ligne["besoin"], 2)
        self.assertEqual(ligne["en_stock"], 3)
        self.assertEqual(ligne["a_commander"], 0)
        self.assertEqual(ligne["cout_total_cts"], 0)
        self.assertEqual(out["cout_total_cts"], 0)

    def test_entrees_invalides_ignorees(self):
        out = stock_pieces.liste_pieces_a_commander(
            [("Galaxy", "batterie"), ("iPhone 13", "inconnue"), None, ("iPhone 13", "batterie", 0)],
            root=self.root,
        )
        self.assertEqual(out["lignes"], [])
        self.assertEqual(out["nb_a_commander"], 0)


class PiecesDepuisFiches(unittest.TestCase):
    def test_seulement_le_stock_atelier_hors_donneurs(self):
        fiches = [
            dict(source="stock", historique=False, modele="iPhone 13", pieces=[dict(piece="ecran_oled")], donneur=dict(classe="")),
            dict(source="annonces", historique=False, modele="iPhone 13", pieces=[dict(piece="ecran_oled")], donneur=dict(classe="")),
            dict(source="stock", historique=True, modele="iPhone 13", pieces=[dict(piece="batterie")], donneur=dict(classe="")),
            dict(source="stock", historique=False, modele="iPhone 13", pieces=[dict(piece="camera")], donneur=dict(classe="donneur")),
        ]
        with tempfile.TemporaryDirectory() as nom:
            out = reparation_crm.pieces_a_commander_depuis_fiches(fiches, Path(nom))
        self.assertEqual(len(out["lignes"]), 1)
        self.assertEqual(out["lignes"][0]["piece"], "ecran_oled")
        self.assertEqual(out["lignes"][0]["besoin"], 1)


if __name__ == "__main__":
    unittest.main()
