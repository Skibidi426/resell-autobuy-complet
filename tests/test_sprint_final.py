"""Régressions du sprint final : Réparation, filtre RAM, prix nul, santé SQLite."""
from __future__ import annotations

import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import crm
import reparation_crm as RC
from diagnostic_iphone import POINTS, enregistrer_diagnostic
from searcher import analyse, config, ingest

CFG = dict(config(), niches_actives=["ddr5", "iphone"], plafond_euros="400.00", plafond_livre_euros="400.00")
RAM = "RAM DDR5 16 Go SO-DIMM"


def annonce(titre, description, prix="40.00", n=1):
    return dict(url=f"https://www.vinted.fr/items/{n}-x", titre=titre, description=description, prix=prix, disponible=True)


def ram(description, titre=RAM, prix="40.00"):
    return analyse(annonce(titre, description, prix), config())


class Temporaire(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)


class Reparation(Temporaire):
    def stock(self, titre):
        return crm.ajouter_inventaire(self.root, dict(
            titre=titre, niche="iphone", statut="recu", prix_achat_cts=15000, prix_revente_estime_cts=30000))["id"]

    def controle(self, rate="cameras", **champs):
        enregistrer_diagnostic(dict(modele="iPhone 13", batterie_pct=95, etat_cosmetique="bon",
                                    points={p: p != rate for p in POINTS}, **champs), root=self.root)

    def fiches(self, **q):
        return RC.collecter_opportunites(self.root, query=q)["opportunites"]

    def test_controle_rate_ne_touche_que_son_telephone(self):
        self.stock("iPhone 13 bleu parfait état")
        noir = self.stock("iPhone 13 noir parfait état")
        self.controle(reference_lot=str(noir))
        fiches = self.fiches(source="stock")
        self.assertEqual([f["titre"] for f in fiches], ["iPhone 13 noir parfait état"])
        self.assertIn("camera_hs", fiches[0]["pannes"])

    def test_controle_sans_article_reste_a_part(self):
        self.stock("iPhone 13 bleu parfait état")
        self.controle(rate="face_id")  # point bloquant : le contrôle est « à reprendre »
        self.assertEqual([f["titre"] for f in self.fiches(source="stock")], ["iPhone 13"])

    def test_iphones_refuses_visibles(self):
        cas = [("iPhone 13 128 Go", "bloqué iCloud, vendu pour pièces"),
               ("iPhone 14 128 Go", "Face ID ne marche pas, micro grésille"),
               ("iPhone 11 64 Go", "caméra HS, photo floue")]
        for n, (titre, description) in enumerate(cas, 1):
            x = analyse(annonce(titre, description, n=n), CFG)
            self.assertEqual(x["niche"], "iphone", titre)
            self.assertTrue(x["motif"], titre)
            ingest(self.root, annonce(titre, description, n=n), CFG, time.perf_counter())
        self.assertEqual({f["titre"] for f in self.fiches()}, {t for t, _ in cas})

    def test_accessoire_et_ram_restent_exclus(self):
        for n, (titre, description) in enumerate([("Coque iPhone 13", "neuve, vitre arrière cassée"), (RAM, "instable")], 1):
            ingest(self.root, annonce(titre, description, n=n), CFG, time.perf_counter())
        self.assertEqual(self.fiches(), [])
        self.assertTrue(RC.est_telephone(dict(titre="iPhone 13 écran cassé + coque")))

    def test_ancienne_ligne_iphone_notee_ddr5(self):
        self.assertTrue(RC.est_telephone(dict(niche="ddr5", titre="iPhone 13 128 Go", description="bloqué iCloud")))
        self.assertFalse(RC.est_telephone(dict(niche="ddr5", titre=RAM)))

    def test_benefice_sur_la_cote_prudente(self):
        r = RC.payload_simuler(dict(modele="iPhone 13", prix_achat=90, defauts=["ecran_casse"]))
        self.assertEqual((r["prix_revente_eur"], r["cote_marche_eur"]), (190.0, 310.0))
        self.assertAlmostEqual(r["benefice_net_eur"], 190 - r["cout_total_eur"], places=2)
        choisi = RC.payload_simuler(dict(modele="iPhone 13", prix_achat=90, defauts=[], prix_revente_estime=250))
        self.assertEqual(choisi["prix_revente_eur"], 250.0)


class FiltreRam(unittest.TestCase):
    def test_prix_nul_refuse_partout(self):
        self.assertEqual(ram("Fonctionne parfaitement", prix="0.00")["motif"], "Prix nul ou négatif")
        for niches in (["ddr5", "iphone"], ["iphone"]):
            x = analyse(annonce("iPhone 13 128 Go", "Fonctionne parfaitement, batterie 90 %", "0.00"), dict(CFG, niches_actives=niches))
            self.assertEqual(x["motif"], "Prix nul ou négatif")

    def test_sans_erreur_accepte(self):
        for d in ("Fonctionne parfaitement, sans erreur", "Fonctionne parfaitement, aucune erreur",
                  "Testée memtest, sans aucune erreur", "Memtest passé : 0 erreur, fonctionne parfaitement"):
            with self.subTest(d):
                self.assertEqual(ram(d)["motif"], "")

    def test_vraie_erreur_refusee(self):
        for d in ("erreurs memtest", "10 erreurs au memtest", "Sans erreur sous Windows mais erreurs memtest",
                  "Aucune erreur au début puis une erreur après une heure", "Ne tourne pas sans erreur",
                  "Fonctionne, plante à la moindre erreur", "Fonctionne, détectée par erreur en 8 Go"):
            with self.subTest(d):
                self.assertTrue(ram(d)["motif"])

    def test_mise_a_niveau_du_vendeur(self):
        for d in ("Vendue suite au passage à 64 Go, fonctionne parfaitement",
                  "Vendu suite au passage à 64 Go, fonctionne parfaitement",
                  "Je passe à 2x32 Go, fonctionne parfaitement",
                  "Fonctionne parfaitement, vendue suite au passage de 16 Go à 64 Go"):
            with self.subTest(d):
                x = ram(d)
                self.assertEqual((x["motif"], x["go"]), ("", 16))

    def test_capacite_douteuse_toujours_refusee(self):
        cas = [(RAM, "Remplacée par 32 Go, fonctionne parfaitement"), (RAM, "Fonctionne parfaitement, 32 Go"),
               ("RAM DDR5 32 Go SO-DIMM", "Suite au passage à 16 Go, fonctionne parfaitement"),
               ("RAM DDR5 SO-DIMM", "Vendue suite au passage à 64 Go, fonctionne parfaitement"),
               (RAM, "8 Go. Vendue suite au passage à 64 Go"), (RAM, "Vendu, merci")]
        for titre, d in cas:
            with self.subTest(d):
                self.assertTrue(ram(d, titre)["motif"])


class Sante(Temporaire):
    def test_etat_identique_pas_reecrit_a_chaque_tour(self):
        with patch.object(crm, "_ecrire_sante", wraps=crm._ecrire_sante) as ecrire:
            for _ in range(50):
                self.assertTrue(crm.noter_sante(self.root, "discord", detail="watch"))
            self.assertEqual(ecrire.call_count, 1)
            crm.noter_sante(self.root, "discord", statut="bloque", detail="captcha", erreurs=1)
            self.assertEqual(ecrire.call_count, 2)
            with patch.object(crm, "SANTE_INTERVALLE_S", 0):
                crm.noter_sante(self.root, "discord", statut="bloque", detail="captcha", erreurs=1)
            self.assertEqual(ecrire.call_count, 3)
        self.assertEqual(crm.lire_sante(self.root)["discord"]["statut"], "bloque")

    def test_base_verrouillee_sans_exception_ni_longue_attente(self):
        crm.noter_sante(self.root, "searcher")
        with closing(sqlite3.connect(self.root / "crm.sqlite", isolation_level=None)) as autre:
            autre.execute("BEGIN IMMEDIATE")
            with patch.object(crm, "SANTE_ATTENTE_S", 0.1), self.assertLogs("crm", "WARNING") as journal:
                self.assertFalse(crm.noter_sante(self.root, "searcher", statut="pause"))
                self.assertFalse(crm.noter_sante(self.root, "searcher", statut="pause"))
            autre.execute("ROLLBACK")
        self.assertEqual(len(journal.records), 1)
        self.assertIsNone(journal.records[0].exc_info)
        with patch.object(crm, "SANTE_INTERVALLE_S", 0):
            self.assertTrue(crm.noter_sante(self.root, "searcher", statut="pause"))

    def test_ecritures_concurrentes(self):
        crm.noter_sante(self.root, "depart")
        echecs = []

        def noter(n):
            for i in range(5):
                if not crm.noter_sante(self.root, f"fil{n}", detail=str(i)):
                    echecs.append((n, i))

        with patch.object(crm, "SANTE_ATTENTE_S", 30):
            fils = [threading.Thread(target=noter, args=(n,)) for n in range(6)]
            for f in fils:
                f.start()
            for f in fils:
                f.join()
        self.assertEqual(echecs, [])
        sante = crm.lire_sante(self.root)
        self.assertEqual({sante[f"fil{n}"]["detail"] for n in range(6)}, {"4"})


if __name__ == "__main__":
    unittest.main()
