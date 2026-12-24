"""Tests du tracker : lecture du statut, choix des annonces à relire, conseils de prix."""
import random
import tempfile
import time
import types
import unittest
import urllib.error
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
import sqlite3

import ventes as v
import vinted

T = float(int(time.time()))  # une date fixe ferait échouer les tests une fois dépassée de 60 jours


class Base:
    def __init__(self):
        self.chemin = Path(tempfile.mkdtemp()) / "t.db"
        with self.cnx() as db:
            db.executescript("""CREATE TABLE ram(id INTEGER, vu_le REAL, titre TEXT, url TEXT, prix REAL, classe TEXT, norme REAL, abime INTEGER, statut TEXT);
                                CREATE TABLE annonces(id INTEGER, vu_le REAL, titre TEXT, url TEXT, prix REAL, modele TEXT, stockage INTEGER, abime INTEGER, statut TEXT);""")
        v.preparer(self)

    @contextmanager
    def cnx(self):
        db = sqlite3.connect(self.chemin)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        finally:
            db.close()

    def ram(self, debut, n, classe, norme, age=30 * v.HEURE, abime=0, statut="vu"):
        with self.cnx() as db:
            db.executemany("INSERT INTO ram VALUES (?,?,?,?,?,?,?,?,?)",
                           [(debut + i, T - age, f"ram {i}", f"https://www.vinted.fr/items/{debut + i}", norme, classe, norme, abime, statut) for i in range(n)])


def page(ferme=False, reserve=False, cachee=False):
    j = lambda b: str(b).lower()
    return f'<html _next/static> x \\"is_closed\\":{j(ferme)},\\"is_reserved\\":{j(reserve)},\\"is_hidden\\":{j(cachee)} y'


class Statut(unittest.TestCase):
    def test_lecture(self):
        self.assertEqual(v.lire_statut(page()), "en_ligne")
        self.assertEqual(v.lire_statut(page(ferme=True)), "vendue")
        self.assertEqual(v.lire_statut(page(reserve=True)), "reservee")
        self.assertEqual(v.lire_statut(page(cachee=True)), "supprimee")
        self.assertEqual(v.lire_statut("<html>autre chose</html>"), "inconnu")  # la page a changé : on ne devine pas


class Choix(unittest.TestCase):
    def test_rien_de_trop_recent(self):
        b = Base()
        b.ram(1, 10, "ddr4 portable 8", 20, age=2 * v.HEURE)
        self.assertIsNone(v.a_controler(b, T))

    def test_la_ram_est_relue_plus_tot(self):
        b = Base()
        b.ram(1, 10, "ddr4 portable 8", 20, age=12 * v.HEURE)
        a = v.a_controler(b, T, random.Random(1))
        self.assertEqual(a["type"], "ram")
        v.noter(b, a, "en_ligne", T)
        with b.cnx() as db:
            self.assertEqual(db.execute("SELECT prochain FROM devenir").fetchone()[0], a["vu_le"] + 3 * v.JOUR)  # puis à J+3, pas huit heures après
            db.executemany("INSERT INTO annonces VALUES (?,?,'x','u',100,'iPhone 13',128,0,'vu')", [(900 + i, T - 12 * v.HEURE) for i in range(9)])
            db.execute("DELETE FROM ram")
        self.assertIsNone(v.a_controler(b, T, random.Random(1)))      # les iPhone, eux, attendent 20 heures

    def test_la_moins_connue_d_abord(self):
        b, r = Base(), random.Random(1)
        b.ram(1, 40, "ddr4 portable 8", 20)
        b.ram(100, 40, "ddr5 portable 16", 60)
        b.ram(200, 40, "ddr3 portable 4", 5)        # sous 12 € : pas intéressant
        b.ram(300, 40, "ddr4 fixe 16", 40, abime=1)  # abîmée : fausserait les prix
        b.ram(400, 2, "ddr4 fixe 32", 80)            # vue deux fois : n'apprendra rien
        b.ram(500, 40, "ddr5 fixe 64", 700)          # hors budget
        vues = []
        for _ in range(20):
            a = v.a_controler(b, T, r)
            vues.append(a["classe"])
            v.noter(b, a, "vendue", T)
        self.assertEqual(set(vues), {"ddr4 portable 8", "ddr5 portable 16"})
        self.assertEqual(vues.count("ddr4 portable 8"), 10)  # à égalité

    def test_calendrier(self):
        b = Base()
        b.ram(1, 5, "ddr4 portable 8", 20, age=30 * v.HEURE)
        a = v.a_controler(b, T, random.Random(1))
        v.noter(b, a, "en_ligne", T)
        with b.cnx() as db:
            r = db.execute("SELECT * FROM devenir").fetchone()
        self.assertEqual(r["prochain"], a["vu_le"] + 3 * v.JOUR)
        v.noter(b, dict(r), "en_ligne", T + 2 * v.JOUR)
        with b.cnx() as db:
            r = db.execute("SELECT * FROM devenir").fetchone()
        self.assertEqual((r["prochain"], r["controles"]), (a["vu_le"] + 7 * v.JOUR, 2))
        v.noter(b, dict(r), "en_ligne", T + 7 * v.JOUR)
        with b.cnx() as db:
            r = db.execute("SELECT * FROM devenir").fetchone()
        self.assertEqual((r["statut"], r["prochain"], r["controles"]), ("restee", None, 3))

    def test_pas_deux_fois_la_meme(self):
        b, r = Base(), random.Random(3)
        b.ram(1, 12, "ddr4 portable 8", 20)
        ids = []
        while (a := v.a_controler(b, T, r)):
            ids.append(a["id"])
            v.noter(b, a, "en_ligne", T)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertGreaterEqual(len(ids), 10)

    def test_les_alertes_passent_devant(self):
        b, r = Base(), random.Random(5)
        b.ram(1, 40, "ddr4 portable 8", 20)
        with b.cnx() as db:
            db.executemany("INSERT INTO annonces VALUES (?,?,?,?,?,?,?,?,?)",
                           [(900 + i, T - 30 * v.HEURE, "x", "u", 5.0 + 60 * i, "iPhone 13", 128, 1, "alerte" if i < 6 else "vu") for i in range(9)])
        vues = []
        for _ in range(8):
            a = v.a_controler(b, T, r)
            vues.append((a["type"], a["id"]))
            v.noter(b, a, "vendue", T)
        alertes = [i for t, i in vues if t == "alerte"]
        self.assertGreaterEqual(len(alertes), 4)                 # elles comptent quatre fois plus que la RAM
        self.assertTrue(set(alertes) <= set(range(900, 906)))     # quel que soit leur prix, mais seulement de vraies alertes
        self.assertEqual(v.bilan(b, "alerte", "toutes").part, 1.0)

    def test_page_et_suppression(self):
        b = Base()
        b.ram(1, 12, "ddr4 portable 8", 20, age=30 * v.HEURE)
        with b.cnx() as db:
            db.execute("UPDATE ram SET vu_le=?", (time.time() - 30 * v.HEURE,))
        vraie = vinted.telecharger
        try:
            vinted.telecharger = lambda u: page(ferme=True)
            self.assertEqual(v.un_controle(b)[1], "vendue")

            def absente(u):
                raise vinted.AnnonceIntrouvable(u)
            vinted.telecharger = absente
            self.assertEqual(v.un_controle(b)[1], "supprimee")
            vinted.telecharger = lambda u: "<html _next/static> page inconnue"
            self.assertEqual(v.un_controle(b)[1], "inconnu")
            vinted.telecharger = lambda u: "<html><script src='https://ct.captcha-delivery.com/c.js'></script></html>"
            with self.assertRaises(vinted.BlocageVinted):  # un refus arrête le tracker, il ne compte pas comme une page illisible
                v.un_controle(b)
        finally:
            vinted.telecharger = vraie
        self.assertEqual(v.compte(b), {"vendue": 1, "supprimee": 1, "inconnu": 1})

    def test_dernier_prix_avant_la_vente(self):
        """Vue à 80 €, baissée à 50 € puis vendue : le bot doit apprendre 50 €. « norme » suit la même baisse."""
        def vendue(prix):
            return page(ferme=True) + ('<script type="application/ld+json">{"@type":"Product","name":"RAM","offers":{"price":%s}}</script>' % prix)
        for lu, attendu in ((50, (50, 40)), (80, (80, 64)), (90, (90, 72)), (1, (80, 64)), (900, (80, 64)), ('"?"', (80, 64))):
            b = Base()
            a = {"type": "ram", "id": 1, "classe": "c", "titre": "t", "url": "u", "prix": 80, "norme": 64, "vu_le": time.time() - 30 * v.HEURE}
            with patch.object(v, "a_controler", return_value=a), patch.object(vinted, "telecharger", return_value=vendue(lu)):
                self.assertEqual(v.un_controle(b)[1], "vendue")
            with b.cnx() as db:
                self.assertEqual(tuple(db.execute("SELECT prix, norme FROM devenir").fetchone()), attendu, lu)

    def test_panne_sur_une_page(self):
        b = Base()
        a = {"type": "ram", "id": 1, "classe": "c", "titre": "t", "url": "u", "prix": 80, "norme": 64, "vu_le": time.time() - 30 * v.HEURE}
        with patch.object(v, "a_controler", return_value=a), patch.object(vinted, "telecharger", side_effect=urllib.error.HTTPError("u", 500, "x", None, None)):
            self.assertEqual(v.un_controle(b)[1], "inconnu")
        with b.cnx() as db:
            self.assertGreater(db.execute("SELECT prochain FROM devenir").fetchone()[0], time.time() + v.JOUR / 2)

    def test_une_page_illisible_ne_bloque_pas(self):
        b, vues = Base(), []
        b.ram(1, 6, "ddr4 portable 8", 20)
        while (a := v.a_controler(b, T, random.Random(len(vues)))) and len(vues) < 20:
            vues.append(a["id"])
            v.noter(b, a, "inconnu", T)
        self.assertEqual(len(vues), len(set(vues)))
        self.assertEqual(v.bilan(b, "ram", "ddr4 portable 8").suivies, 0)  # et elle ne compte pour rien


class Conseil(unittest.TestCase):
    def remplir(self, b, statut, prix, debut):
        for i, p in enumerate(prix):
            v.noter(b, {"type": "ram", "id": debut + i, "classe": "ddr4 portable 8", "titre": "t", "url": "u", "prix": p, "norme": p, "vu_le": T - 30 * v.HEURE}, statut, T)

    def test_pas_d_avis_trop_tot(self):
        b = Base()
        self.remplir(b, "vendue", [20, 22, 24, 26], 1)
        x = v.bilan(b, "ram", "ddr4 portable 8")
        self.assertIsNone(x.conseil)
        self.assertEqual(x.confiance, "pas assez de ventes")

    def test_conseil_prudent(self):
        b = Base()
        self.remplir(b, "vendue", [16, 18, 20, 22, 24], 1)
        self.remplir(b, "en_ligne", [40, 45, 50], 50)
        self.remplir(b, "supprimee", [1, 1, 1, 1], 80)  # ne prouve rien : ignorée partout
        x = v.bilan(b, "ram", "ddr4 portable 8")
        self.assertEqual((x.vendues, x.suivies, x.normal, x.en_ligne), (5, 8, 20, 45))
        self.assertEqual(x.conseil, (20, 18, 17))
        self.assertEqual(x.confiance, "premier avis")
        self.assertIsNone(v.prix_vendu(b, "ram", "ddr4 portable 8"))  # pas assez pour changer les alertes
        self.remplir(b, "vendue", [20] * 10, 200)
        self.assertAlmostEqual(v.prix_vendu(b, "ram", "ddr4 portable 8"), 18.4)

    def test_vieilles_ventes_oubliees(self):
        b = Base()
        self.remplir(b, "vendue", [40] * 20, 1)
        with b.cnx() as db:
            db.execute("UPDATE devenir SET fini_le=?", (time.time() - 61 * v.JOUR,))
        self.assertIsNone(v.prix_vendu(b, "ram", "ddr4 portable 8"))
        self.remplir(b, "vendue", [20] * 15, 100)
        self.assertAlmostEqual(v.prix_vendu(b, "ram", "ddr4 portable 8"), 18.4)

    def test_peu_de_ventes_a_un_prix_haut(self):
        """15 parties à 40 € mais 85 encore là à 25 € : 40 € n'est pas un prix de vente fiable."""
        b = Base()
        self.remplir(b, "vendue", [40] * 15, 1)
        self.remplir(b, "en_ligne", [25] * 85, 100)
        x = v.bilan(b, "ram", "ddr4 portable 8")
        self.assertEqual((x.confiance, x.conseil), ("premier avis", (25, 23, 23)))
        self.assertIsNone(v.prix_vendu(b, "ram", "ddr4 portable 8"))

    def test_base_sans_table(self):
        self.assertIsNone(v.prix_vendu(types.SimpleNamespace(), "ram", "x"))


class Niches(unittest.TestCase):
    def test_suivie_mais_pas_comptee_avant_la_relecture(self):
        b = Base()
        lot = [(900 + i, f"manette {i}", f"https://www.vinted.fr/items/{900 + i}", 30.0 + i, T - 5 * v.HEURE) for i in range(4)]
        self.assertEqual((v.suivre_niche(b, "Manette PS5", lot), v.suivre_niche(b, "Manette PS5", lot)), (4, 0))  # jamais deux fois
        self.assertEqual(v.bilans(b), [])
        self.assertIsNone(v.a_controler(b, T, random.Random(1)))                       # trop tôt : 5 h seulement
        a = v.a_controler(b, T + 16 * v.HEURE, random.Random(1))
        self.assertEqual((a["type"], a["classe"], a["controles"]), ("niche", "Manette PS5", 0))
        v.noter(b, a, "vendue", T + 16 * v.HEURE)
        r = v.bilan(b, "niche", "Manette PS5")
        self.assertEqual((r.vendues, r.suivies, v.nom("niche", "Manette PS5")), (1, 1, "Manette PS5"))

    def test_le_tableau_ne_les_melange_pas_aux_annonces_ordinaires(self):
        import ventes_discord
        b = Base()
        with b.cnx() as db:
            for type_, n, vendues in (("alerte", 10, 6), ("ram", 20, 5), ("niche", 8, 8)):
                db.executemany("INSERT INTO devenir (type,id,classe,titre,url,prix,norme,vu_le,controles,statut,vendue_au_controle) VALUES (?,?,?,'t','u',30,30,?,1,?,?)",
                               [(type_, i, "toutes" if type_ == "alerte" else "Manette PS5" if type_ == "niche" else "ddr4 portable 16", T, "vendue" if i < vendues else "en_ligne",
                                 1 if i < vendues else None) for i in range(n)])
        champs = {f.name: f.value for f in ventes_discord.tableau(b).fields}
        self.assertIn("5 sur 20", champs["🎯 Mes alertes"])
        self.assertIn("Manette PS5", champs["🧪 Niches à l'essai"])


class Annonces(unittest.TestCase):
    def test_rien_d_invente(self):
        """Tout ce que le bot ne peut pas savoir reste entre crochets."""
        import annonce
        import pc
        import ram
        import ssd
        kit = annonce.de_ram(ram.lire_ram("2x8 go ddr4 2666 sodimm crucial"), 42)
        self.assertEqual(kit.titre, "RAM 16 Go (2x8 Go) DDR4 2666 MHz SODIMM PC portable Crucial")
        self.assertEqual((kit.afficher, kit.accepter), (45, 42))
        for a in (kit, annonce.de_ssd(ssd.lire_ssd("ssd nvme 1 to samsung 980 pro"), 90), annonce.de_pc(pc.lire_specs("Thinkpad T480 i5-8250U"), 120)):
            for l in a.description.split("\n"):
                if any(m in l for m in ("Testé", "Effacé", "Windows", "Batterie", "État", "Santé")):
                    self.assertIn("[", l)
            self.assertNotIn("diskpart", annonce.message(a))
            self.assertLess(len(annonce.message(a)), 1990)

    def test_annonces_honnetes(self):
        import annonce
        import pc
        import ssd
        self.assertIn("480 Go", annonce.de_ssd(ssd.lire_ssd("bx500 480 go"), 40).titre)       # pas 512
        self.assertIn("1,92 To", annonce._go(1920))
        flou = annonce.de_ssd(ssd.lire_ssd("ssd 1 to samsung"), 80)
        self.assertNotIn("SATA", flou.titre)
        self.assertIn("[NVMe ou SATA", flou.description)
        self.assertNotIn("SSD 500", annonce.de_pc(pc.lire_specs("Thinkpad T480 i5-8250U 16 Go RAM 500 Go"), 120).titre)

    def test_annonce_selon_l_ordinateur(self):
        """Un Mac n'a ni Windows ni BIOS, une tour n'a pas de batterie, et un défaut noté est écrit et retiré du prix."""
        import annonce
        import pc
        mac, tour, portable = (annonce.de_pc(pc.lire_specs(t), 300).description for t in ("MacBook Air M1 8 Go 256 Go", "PC fixe Ryzen 5 3600 RTX 3060 16 Go", "Thinkpad T480 i5-8250U 16 Go"))
        self.assertIn("iCloud", mac)
        self.assertNotIn("Windows", mac)
        self.assertNotIn("Batterie", tour)
        self.assertIn("Batterie", portable)

    def test_un_pc_n_est_pas_un_ssd(self):
        import ventes_discord
        for t in ("hp pavilion 16go ssd 512", "dell 5490 8go 256 ssd", "thinkpad t480 i5 16go ssd 256"):
            r = ventes_discord.reconnaitre(t)
            self.assertNotEqual(r and r[0], "ssd", t)
        self.assertEqual(ventes_discord.reconnaitre("ssd samsung 870 evo 1 to")[0], "ssd")

    def test_ecriture_courte(self):
        import ventes_discord
        _, _, s = ventes_discord.reconnaitre("thinkpad t480 i5-8250U 16go ssd 256")
        self.assertEqual((s.ram, s.stockage), (16, 256))


if __name__ == "__main__":
    unittest.main()
