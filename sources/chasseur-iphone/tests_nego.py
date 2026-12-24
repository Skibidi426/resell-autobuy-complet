"""Tests du radar « à négocier » et des RAM mystère (sans réseau). Lancer : python tests_nego.py"""
import json
import tempfile
import time
import types
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

import moteur
import moteur_ram
import nego
import ram
import vinted


class TestNego(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.base = moteur.Base(moteur.charger_config(), Path(self.d.name) / "t.db")
        moteur_ram.preparer(self.base)
        import moteur_pc
        moteur_pc.preparer(self.base)
        nego.preparer(self.base)
        self.vrai = vinted.telecharger, vinted.lire_fiche, vinted.lire_recherche, nego.time.sleep
        vinted.telecharger = lambda url, priorite=False: url
        nego.time.sleep = lambda s: None

    def tearDown(self):
        vinted.telecharger, vinted.lire_fiche, vinted.lire_recherche, nego.time.sleep = self.vrai
        self.d.cleanup()

    def fiche(self, titre, prix, desc="Bon état de fonctionnement", **k):
        return vinted.Fiche(**{**dict(titre=titre, description=desc, image="", prix=prix, disponible=True, reserve=False, vendeur="bob", avis=7, note=5.0), **k})

    def test_offre(self):
        offre, maximum = nego.calculer(89, 60, "ram")
        self.assertTrue(39 <= offre <= 48 <= maximum <= 60)
        self.assertIsNone(nego.calculer(46, 45, "ram"))       # il faudrait diviser le prix par deux : on n'insulte personne
        for v, p in ((89, 60), (178, 120), (60, 50)):
            c = nego.calculer(v, p, "ram")
            if c:
                self.assertLessEqual(c[0], c[1])
                self.assertGreaterEqual(c[0], int(p * (1 - nego.REMISE_MAX)))

    def test_lot_a_l_unite(self):
        lot, notes = nego.valeur_ram(self.base, ram.lire_ram("6 carte mémoire pour portable 8GB DDR4"))
        self.assertTrue(85 < lot < 130, lot)   # 6 barrettes à ~20 €, pas à 30 €
        self.assertIn("6 barrettes", notes[0])

    def test_langue_du_vendeur(self):
        self.assertIn("Accetteresti 45 €", nego.texte_offre("Vendo due moduli RAM Kingston identici, il prezzo è per entrambi", 45))
        self.assertIn("Wären 45 €", nego.texte_offre("Verkaufe RAM Riegel, funktioniert, guter Zustand", 45))
        self.assertIn("accepteriez 45 €", nego.texte_offre("3 cartes mémoire 8GB DDR4 Occasion", 45))

    def test_passage(self):
        with self.base.cnx() as db:
            for i, t, p in ((1, "3 cartes mémoire 8GB DDR4", 38.0), (2, "Kit 32 Go ram Corsair ddr4 so-dimm 2666 MHz", 120.0), (3, "Lot de 5 ddr4 - 2666V - 8gb", 400.0)):
                db.execute("INSERT INTO ram (id, vu_le, titre, url, prix, total, classe, statut) VALUES (?, ?, ?, ?, ?, ?, 'x', 'vu')", (i, time.time() - 6 * 3600, t, f"u{i}", p, p))
        fiches = {"u1": self.fiche("3 cartes mémoire 8GB DDR4", 38.0), "u2": None}   # la 2e est vendue
        vinted.lire_fiche = lambda h: fiches[h]
        recues = []
        self.assertEqual(nego.passe(self.base, recues.append), 1)
        n = recues[0]
        self.assertEqual((n.id, n.prix), (1, 38.0))
        self.assertGreater(n.marge(n.offre), n.marge(n.maximum))
        self.assertIn(str(n.offre), n.message)
        self.assertEqual(nego.passe(self.base, recues.append), 0)                     # jamais deux fois la même

    def test_message_discord(self):
        import nego_discord
        f = self.fiche("3 cartes mémoire 8GB DDR4", 60.0)
        e = nego_discord.embed_nego(nego.Nego(1, "ram", "RAM DDR4", f.titre, "https://www.vinted.fr/items/1", "", 60.0, 45, 58, 86.0, f)).to_dict()
        self.assertIn("Propose 45 €", e["description"])
        self.assertIn("45 €", e["fields"][2]["value"])

    def test_mode_calme(self):
        """Compte Vinted suspendu : bot cinq fois plus lent, aucune alarme, puis tout repart tout seul."""
        import time, alarme, discord_bot
        rythme = lambda: discord_bot.ChasseurBot.rythme(types.SimpleNamespace(base=self.base), "ram_intervalle")
        normal, envois = rythme(), []
        vrai = alarme.publier, alarme.mp_discord
        alarme.publier = alarme.mp_discord = lambda *a, **k: envois.append(a)
        try:
            self.base.interne("calme_jusqua", time.time() + 3600)
            self.assertIn("mode calme", alarme.sonner(self.base, "t", "x", fois=1)); self.assertEqual(envois, [])
            self.assertEqual(rythme(), normal * 5)
            self.base.interne("calme_jusqua", time.time() - 1)
            self.assertEqual(self.base.calme_jusqua(), 0)
            self.assertEqual(rythme(), normal)
        finally:
            alarme.publier, alarme.mp_discord = vrai

    def test_ssd(self):
        """Un SSD un peu trop cher se négocie, mais seulement si on connaît son marché et sa marque."""
        import time
        import moteur_ssd
        moteur_ssd.preparer(self.base)
        vieux = time.time() - 6 * 3600
        with self.base.cnx() as db:
            db.executemany("INSERT INTO ssd (id, vu_le, titre, url, prix, total, classe, norme, abime, statut) VALUES (?,?,?,'u',?,?,'nvme 1000',?,0,'vu')",
                           [(i, vieux, "SSD NVMe 1 To Kingston NV2", 120.0 + i, 127.0 + i, 120.0 + i) for i in range(15)]
                           + [(50, vieux, "SSD Crucial P3 1 To NVMe", 80.0, 84.7, 80.0), (51, vieux, "SSD NVMe 1 To", 80.0, 84.7, 80.0)])
        l = [c for c in nego.candidats(self.base, 50) if c[1] == "ssd"]
        self.assertIn(50, [c[2] for c in l])
        self.assertNotIn(51, [c[2] for c in l])      # marque pas écrite : trop de faux
        f = vinted.Fiche(titre="SSD Crucial P3 1 To NVMe", description="Très bon état, testé", image="", prix=80.0, disponible=True, reserve=False, vendeur="bob", avis=20, note=4.9)
        vinted.lire_fiche = lambda h: f
        n = nego.verifier(self.base, "ssd", 50, f.titre, "u")
        self.assertLess(n.offre, 80)
        self.assertGreaterEqual(n.marge(n.maximum), 14)
        self.assertIn("CrystalDiskInfo", n.notes[0])
        f.description = "Récupéré, pas testé"
        self.assertIsNone(nego.verifier(self.base, "ssd", 50, f.titre, "u"))

    def test_page_illisible(self):
        """Une page en erreur ne doit arrêter ni le ménage du salon, ni la recherche des suivantes. Un blocage, si."""
        bonne = self.fiche("Lot 3 barrettes 8GB DDR4 SO-DIMM", 38.0)

        def lire(erreur):
            def f(url):
                if url == "casse":
                    raise erreur
                return bonne if url == "ok" else None
            return f
        with self.base.cnx() as db:
            for i, url, age in ((1, "casse", 0), (2, "vendue", 0), (3, "casse", 5 * 86400)):
                db.execute("INSERT INTO nego (id, vu_le, type, titre, url, prix, statut, message) VALUES (?, ?, 'ram', 't', ?, 30, 'ouverte', ?)", (i, time.time() - age, url, i * 10))
        with patch.object(nego, "candidats", return_value=[(9, "ram", 11, "x", "casse", 38.0), (8, "ram", 12, bonne.titre, "ok", 38.0)]):
            for erreur in (vinted.BlocageVinted("403"), urllib.error.URLError("coupé")):
                vinted.lire_fiche = lire(erreur)
                for f in (lambda: nego.fermees(self.base), lambda: nego.passe(self.base, print)):
                    with self.assertRaises(type(erreur)):
                        f()
            for erreur in (ValueError("étrange"), vinted.PageEnErreur("panne"), urllib.error.HTTPError("x", 500, "x", None, None)):
                vinted.lire_fiche, vues = lire(erreur), []
                with self.subTest(type(erreur).__name__), self.assertLogs("chasseur", "WARNING"):
                    nego.passe(self.base, lambda n: vues.append(n.id))
                    self.assertEqual(vues, [12])
            with self.assertLogs("chasseur", "WARNING"):
                self.assertEqual(sorted(nego.fermees(self.base)), [(2, 20), (3, 30)])  # la 1 reste : rien ne dit qu'elle est vendue

    def test_ram_mystere(self):
        """« Barrette de memoire » à 15 € : gardée pour que Claude lise l'étiquette ; si le vendeur dit le type, elle est évaluée normalement."""
        fichier = Path(self.d.name) / "mysteres.jsonl"
        moteur_ram.journaliser_mystere.__defaults__ = (fichier,)
        s = moteur_ram.ScannerRam(self.base)
        with self.base.cnx() as db:
            db.execute("INSERT INTO ram (id, vu_le, titre, statut) VALUES (99, 0, 'vieille', 'vu')")
        def tour(id_, titre, prix, desc):
            a = types.SimpleNamespace(id=id_, titre=titre, url=f"https://www.vinted.fr/items/{id_}", image="", prix=prix, total=prix + 1.5, etat="Bon état", modele_vinted="")
            vinted.lire_recherche, vinted.lire_fiche = lambda h: [a], lambda h: self.fiche(titre, prix, desc)
            return s.tour()
        self.assertEqual(tour(1, "Barrette de memoire", 15.0, "Je vends cette barrette").fiches, 1)
        self.assertEqual(json.loads(fichier.read_text(encoding="utf-8"))["id"], 1)
        self.assertEqual(len(tour(2, "Barrette de memoire", 15.0, "DDR4 16 Go 3200 MHz SO-DIMM").alertes), 1)
        for i, (t, desc) in enumerate((("6go ram", "ram 6go 2+4"), ("Memoria ram", "Memoria ram DDR3 Samsung 2gb"), ("Barette Ram", "Capacité : 2 Go, DDR3 SDRAM, SO-DIMM"),
                                       ("Samsung ram 512 mb ddr-ram PC-3200U", "2 Stück"), ("Barrette ram", "2x512MB pour vieux PC"),
                                       ("Fausse RAM abordable", "pour faire une blague"), ("Banchi di memorie Ram per pc portatile", "512+512 Pc 2800"))):
            tour(50 + i, t, 10.0, desc)
        self.assertEqual(len(fichier.read_text(encoding="utf-8").splitlines()), 1)      # vieilles ou minuscules : pas la peine
        self.assertEqual(tour(3, "Barrette de memoire", 200.0, "Je vends").fiches, 0)   # trop cher pour deviner
        self.assertEqual(tour(4, "Barrette ram DDR2", 10.0, "Je vends").fiches, 0)


if __name__ == "__main__":
    unittest.main(verbosity=1)
