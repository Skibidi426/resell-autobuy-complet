"""FIN-02 : concordance au centime entre bénéfice par article, comptabilité, fiscalité et trésorerie."""
from __future__ import annotations

import gc
import tempfile
import time
import unittest
from pathlib import Path

import compta_export
import crm
import fiscalite_resell as F
import tresorerie_resell as T

# Jeu de référence (centimes entiers, montants inventés).
A = dict(achat=12033, frais=455, pieces=2517, vente=25099)   # vendu avec réparation
B = dict(achat=8010, frais=333, pieces=0, vente=15050)       # vendu sans réparation
C = dict(achat=9999, frais=199, pieces=1234)                 # en stock, invendu
D = dict(achat=5001, frais=101, pieces=0)                    # annulé : ignoré partout


def benefice(x):
    return x["vente"] - x["achat"] - x["frais"] - x["pieces"]


def cout(x):
    return x["achat"] + x["frais"] + x["pieces"]


class ConcordanceFinanciereV1(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.ids = {}
        self.ids["A"] = self._deal("A réparé", "iphone", A, "vendu", A["vente"])
        self.ids["B"] = self._deal("B sans réparation", "ddr5", B, "vendu", B["vente"])
        self.ids["C"] = self._deal("C en stock", "iphone", C, "en_vente")
        self.ids["D"] = self._deal("D annulé", "ddr5", D, "annule")
        # Carnet de pièces de A : 30,17 € payés, 5,00 € remboursés => 25,17 € nets.
        with crm.database(self.root) as db:
            db.execute(
                "INSERT INTO pieces_posees(deal_id,type,etat,fournisseur,cout_cts,created_at,rembourse_cts)"
                " VALUES(?,?,?,?,?,?,?)",
                (self.ids["A"], "ecran", "neuve_compatible", "F", 3017, time.time(), 500),
            )

    def _deal(self, titre, niche, x, statut, vente=None):
        return crm.ajouter_inventaire(self.root, dict(
            niche=niche, titre=titre, prix_achat_cts=x["achat"], frais_vinted_cts=x["frais"],
            cout_reparation_cts=x["pieces"], statut=statut, prix_revente_reel_cts=vente,
        ))["id"]

    def _photo(self):
        inv = crm.lister_inventaire(self.root)
        par_id = {i["id"]: i for i in inv}
        compta = compta_export._totaux(compta_export._lignes(self.root))
        treso = T.resume_tresorerie(self.root)
        fisc = F.calculer_fiscalite(root=self.root, periode="tout")
        livre = {l["designation"]: l["marge_nette_eur"] for l in T.lignes_livre_police(self.root)}
        return dict(
            marges={k: crm.marge_realisee_cts(par_id[v]) for k, v in self.ids.items()},
            pnl=crm.pnl(inv)["pnl_realise_cts"],
            compta={k: compta[k] for k in ("achats", "frais", "pieces", "ventes", "profit")},
            treso={k: treso[k] for k in (
                "capital_initial_cts", "ventes_nettes_cts", "ventes_encaissees_cts",
                "cotisations_urssaf_cts", "depenses_stock_non_vendu_cts", "immobilise_total_cts",
                "cash_disponible_cts", "valeur_totale_cts", "taux_urssaf")},
            fisc={k: fisc[k] for k in ("ca_encaisse_cts", "total_urssaf_cts", "benefice_net_net_cts")},
            livre=livre,
        )

    def _verifier(self, p):
        attendu_a, attendu_b = benefice(A), benefice(B)
        self.assertEqual(p["marges"], {"A": attendu_a, "B": attendu_b, "C": 0, "D": 0})
        profit = attendu_a + attendu_b
        self.assertEqual(p["pnl"], profit)
        self.assertEqual(p["compta"]["profit"], profit)
        self.assertEqual(p["compta"]["ventes"], A["vente"] + B["vente"])
        self.assertEqual(p["compta"]["achats"], A["achat"] + B["achat"] + C["achat"])
        self.assertEqual(p["compta"]["frais"], A["frais"] + B["frais"] + C["frais"])
        self.assertEqual(p["compta"]["pieces"], A["pieces"] + C["pieces"])
        t = p["treso"]
        self.assertEqual(t["ventes_encaissees_cts"], A["vente"] + B["vente"])
        self.assertEqual(t["ventes_nettes_cts"], profit - t["cotisations_urssaf_cts"])
        self.assertEqual(t["depenses_stock_non_vendu_cts"], cout(C))
        self.assertEqual(t["immobilise_total_cts"], cout(C))
        self.assertEqual(t["cash_disponible_cts"], t["capital_initial_cts"] + profit - t["cotisations_urssaf_cts"] - cout(C))
        self.assertEqual(t["valeur_totale_cts"], t["capital_initial_cts"] + profit - t["cotisations_urssaf_cts"])
        f = p["fisc"]
        self.assertEqual(f["ca_encaisse_cts"], A["vente"] + B["vente"])
        self.assertEqual(f["benefice_net_net_cts"], profit - f["total_urssaf_cts"])
        self.assertEqual(f["total_urssaf_cts"], t["cotisations_urssaf_cts"])
        self.assertEqual(p["livre"]["A réparé"], T._eur(attendu_a - T._cotisations(A["vente"], t["taux_urssaf"])))
        self.assertEqual(p["livre"]["B sans réparation"], T._eur(attendu_b - T._cotisations(B["vente"], t["taux_urssaf"])))
        for bloc in ("marges", "compta", "treso", "fisc"):
            for cle, v in p[bloc].items():
                if cle != "taux_urssaf":
                    self.assertIs(type(v), int, f"{bloc}.{cle} n'est pas un entier de centimes")

    def test_concordance_sans_urssaf(self):
        self._verifier(self._photo())

    def test_concordance_avec_urssaf(self):
        F.enregistrer_taux_urssaf({"taux_urssaf": 0.123}, root=self.root)
        p = self._photo()
        self.assertAlmostEqual(p["treso"]["taux_urssaf"], 0.123)
        self._verifier(p)

    def test_urssaf_arrondi_par_vente_egale_livre(self):
        # 100,05 € à 10 % = 1000,5 centimes : l'arrondi par vente et l'arrondi sur le total divergent.
        F.enregistrer_taux_urssaf({"taux_urssaf": 0.1}, root=self.root)
        for k in ("A", "B"):
            crm.modifier_inventaire(self.root, self.ids[k], {"prix_revente_reel_cts": 10005})
        t = T.resume_tresorerie(self.root)
        f = F.calculer_fiscalite(root=self.root, periode="tout")
        livre = sum(T._cotisations(10005, 0.1) for _ in range(2))
        self.assertEqual(t["cotisations_urssaf_cts"], livre)
        self.assertEqual(f["total_urssaf_cts"], livre)
        self.assertEqual(f["benefice_net_net_cts"], t["ventes_nettes_cts"])

    def test_identique_apres_reouverture(self):
        F.enregistrer_taux_urssaf({"taux_urssaf": 0.123}, root=self.root)
        avant = self._photo()
        gc.collect()  # ferme toute connexion restante ; les lectures suivantes rouvrent la base
        self.assertTrue((self.root / "crm.sqlite").is_file())
        apres = self._photo()
        self.assertEqual(avant, apres)
        self._verifier(apres)


if __name__ == "__main__":
    unittest.main()

