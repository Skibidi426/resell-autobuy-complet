"""Défauts trouvés à la relecture des modules objectifs, étiquettes, capital,
diagnostic, rentabilité et calendrier. Hors ligne, dossiers temporaires."""
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import allocation_capital
import calendrier_publication
import commandes_objectifs_etiquettes
import diagnostic_iphone
import etiquettes_stock
import objectifs_resell
import rentabilite_horaire


def points(*echecs):
    return {cle: cle not in echecs for cle in diagnostic_iphone.POINTS}


class Corrections(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def diagnostic(self, *echecs, **champs):
        data = dict(modele="iPhone 13", batterie_pct=88, etat_cosmetique="bon", points=points(*echecs))
        return diagnostic_iphone.valider_diagnostic(dict(data, **champs))

    def test_annonce_dit_les_defauts_constates(self):
        for cle, texte in diagnostic_iphone.DEFAUTS_ANNONCE.items():
            with self.subTest(point=cle):
                fiche = self.diagnostic(cle)
                self.assertEqual(fiche["statut"], "pret_revente")
                self.assertIn(texte, fiche["texte_vinted"])
                self.assertNotIn("prêt à l'emploi", fiche["texte_vinted"])
        sain = self.diagnostic()["texte_vinted"]
        self.assertIn("prêt à l'emploi", sain)
        self.assertNotIn("À savoir", sain)

    def test_chaque_point_est_bloquant_ou_annonce(self):
        """Un point ajouté plus tard ne doit pas pouvoir échouer en silence."""
        couverts = set(diagnostic_iphone.POINTS_BLOQUANTS) | set(diagnostic_iphone.DEFAUTS_ANNONCE)
        self.assertEqual(set(diagnostic_iphone.POINTS) - couverts, {"nettoyage_complet"})

    def test_nombres_infinis_refuses(self):
        for cle in objectifs_resell.CLES_OBJECTIFS:
            for valeur in ("nan", "inf", "-inf", float("nan"), float("inf")):
                with self.subTest(cle=cle, valeur=valeur), self.assertRaises(ValueError):
                    objectifs_resell.definir_objectifs({cle: valeur}, root=self.root)
        with self.assertRaises(ValueError):
            self.diagnostic(batterie_pct="inf")
        payload = objectifs_resell.payload_progression(self.root)
        json.dumps(payload, allow_nan=False)

    def test_fichier_des_temps_jamais_choisi_par_l_adresse(self):
        ailleurs = self.root / "ailleurs.json"
        ailleurs.write_text(json.dumps({"lots": {"1": {"minutes": 999}}}), encoding="utf-8")
        vente = dict(id=1, titre="RAM DDR5", niche="ddr5", statut="vendu", prix_revente_reel_cts=6000, prix_achat_cts=3000)
        p = rentabilite_horaire.payload_horaire(self.root, query={"chemin": str(ailleurs)}, inventaire=[vente])
        self.assertEqual(p["global"]["minutes"], rentabilite_horaire.BAREME_MINUTES["ram_ddr5"])

    def test_lot_en_vente_pas_compte_comme_vendu(self):
        lot = dict(id=1, titre="RAM DDR5", niche="ddr5", prix_revente_reel_cts=6000, prix_achat_cts=3000)
        for statut, attendu in (("en_vente", 0), ("recu", 0), ("annule", 0), ("vendu", 1), ("", 1)):
            with self.subTest(statut=statut):
                p = rentabilite_horaire.payload_horaire(self.root, inventaire=[dict(lot, statut=statut)])
                self.assertEqual(p["global"]["nb_ventes"], attendu)

    def test_alerte_concentration_sur_le_stock_reel(self):
        def codes(*niches):
            stock = [dict(id=i, titre=n, niche=n, statut="recu", prix_achat_cts=10000) for i, n in enumerate(niches)]
            return [a["code"] for a in allocation_capital.calculer_allocation(stock, budget_libre=500)["alertes"]]

        self.assertIn("concentration", codes("iphone", "iphone", "iphone"))
        self.assertNotIn("concentration", codes("iphone", "iphone", "ddr5", "ddr5"))
        self.assertNotIn("concentration", codes("iphone"), "un seul achat n'est pas une concentration")

    def test_etiquette_sans_prix_cible(self):
        fiche = etiquettes_stock.fiche_depuis_lot(dict(id=3, titre="iPhone", prix_achat_cts=5000))
        self.assertIsNone(fiche["marge_nette_eur"])
        self.assertIn("<th>Marge nette estimée</th><td>—</td>", etiquettes_stock.generer_html_etiquette(fiche))
        self.assertEqual(commandes_objectifs_etiquettes._euros(fiche["marge_nette_eur"]), "—")
        self.assertEqual(commandes_objectifs_etiquettes._euros(1234.5), "1 234,50 €")

    def test_calendrier_en_francais(self):
        lot = dict(id=1, titre="iPhone 13", statut="recu", created_at=1)
        p = calendrier_publication.payload_calendrier(
            self.root, inventaire=[lot], maintenant=datetime(2026, 12, 25, 8, tzinfo=calendrier_publication.FUSEAU))
        self.assertEqual(p["creneaux"][0]["jour_semaine"], "vendredi")


if __name__ == "__main__":
    unittest.main()
