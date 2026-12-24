"""Tests des SSD : lecture des annonces, pièges, valeur."""
import tempfile
import types
import unittest
from pathlib import Path

import autobuy
import moteur
import moteur_ssd
import ssd as x
import vinted


class Lecture(unittest.TestCase):
    def test_titres(self):
        for titre, type_, cap, gamme in (
            ("SSD Samsung 990 Pro 2To", "nvme", 2000, 2), ("Samsung 870 EVO 1 To", "sata", 1000, 1), ("Crucial MX500 500 Go", "sata", 512, 1),
            ("SSD NVMe M.2 512GB SK Hynix BC711", "nvme", 512, 0), ("Kingston A400 240GB", "sata", 256, 1), ("WD Black SN850X 1TB NVMe", "nvme", 1000, 2),
            ("Disque dur SSD 2,5 pouces 256 Go KingSpec", "sata", 256, -1), ("SSD interne Crucial P3 1 To", "nvme", 1000, 1), ("ssd m.2 sata 128 go", "sata", 128, -2),
            ("SSD 480 GB SATA III Kingston", "sata", 512, 1), ("Samsung T7 1To SSD externe", "externe", 1000, 1), ("Samsung PM981a 256 Go", "nvme", 256, 0),
            ("Ssd 970 evo plus 500gb", "nvme", 512, 2), ("Festplatte SSD 1TB Samsung 860 EVO", "sata", 1000, 1), ("Nvme 1tb Lexar NM790", "nvme", 1000, 2),
            ("Samsung 9100 PRO 4 TB", "nvme", 4000, 2), ("SSD MSI Spatium S270 480 Go", "sata", 512, 1), ("Ediloca en760 1 to", "sata", 1000, -1),
        ):
            s = x.lire_ssd(titre)
            self.assertEqual((s.type, s.capacite, s.gamme), (type_, cap, gamme), titre)
            self.assertEqual(x.pas_un_ssd(titre), "", titre)

    def test_vitesse_n_est_pas_la_capacite(self):
        self.assertEqual(x.lire_ssd("SSD NVMe 1 To", "lecture 3500 MB/s, écriture 500 Mo/s").capacite, 1000)
        self.assertEqual(x.lire_ssd("Samsung 980 Pro NVMe", "Capacité 500 Go, très rapide").capacite, 512)
        self.assertEqual(x.lire_ssd("Samsung 970 evo").capacite, 0)  # 970 est le modèle

    def test_usure(self):
        s = x.lire_ssd("SSD Crucial MX500 1To", "Santé 87 % sur CrystalDiskInfo, 12 500 heures")
        self.assertEqual((s.sante, s.heures), (87, 12500))
        self.assertEqual(x.lire_ssd("SSD 1To nvme", "98% de vie restante").sante, 98)
        self.assertIsNone(x.lire_ssd("SSD 1To nvme", "Envoi sous 24h, -10% pour un lot").sante)
        self.assertIsNone(x.lire_ssd("SSD 1To nvme", "Envoi sous 48h").heures)
        for d, sante in (("SMART : 3 % restant", 3), ("il reste 8 % de vie", 8), ("endurance 95 % utilisée", 5), ("0 % d'usure", 100), ("état : 5 % d'usure", 95), ("99,8 % de santé", None), ("usure 12 %", 88)):
            self.assertEqual(x.lire_ssd("SSD 1 To", d).sante, sante, d)

    def test_nombre(self):
        self.assertEqual(x.lire_ssd("Lot de 3 SSD 256 Go SATA").nb, 3)
        self.assertEqual(x.lire_ssd("2x SSD 512Go NVMe Samsung").nb, 2)
        self.assertEqual(x.lire_ssd("SSD NVMe Gen4 x4 1To").nb, 1)
        self.assertEqual(x.lire_ssd("Samsung PM991a nvme m.2  SSD 1tb").nb, 1)  # « M.2 SSD » n'est pas « 2 SSD »
        self.assertEqual(x.lire_ssd("Samsung PM871b M.2 SSD Festplatte 128 GB, SATA").nb, 1)
        self.assertEqual(x.lire_ssd("SSD Samsung 860 evo 250gb 10 pièce").nb, 10)
        self.assertEqual(x.lire_ssd("Pack 2 SSD Hypertec 480gb M.2 Sata").nb, 2)
        for t in ("Kingston NV2 1 To PCIe 4.0 x4 NVMe", "Samsung 980 PRO PCIe 4.0 x4 NVMe M.2 2TB", "Kingston 512go pcIe 3.0 x2", "SSD NVMe x4 1To", "SSD Gen3x4 512 Go"):
            self.assertEqual(x.lire_ssd(t).nb, 1, t)  # « x4 » : la vitesse. Lu 4 disques, une perte de 30 € devenait +215 €
        self.assertEqual(x.lire_ssd("2x Samsung 512GB M.2").nb, 2)
        self.assertEqual(x.lire_ssd("Lot de deux SSD 500 Go Crucial MX500").nb, 2)
        self.assertEqual(x.lire_ssd("Trois SSD Samsung 870 EVO 250 Go").nb, 3)

    def test_etiquettes_trompeuses(self):
        self.assertTrue(x.lire_ssd("Samsung 1080 PRO SSD NVMe 4TB").faux)              # ce modèle n'existe pas
        self.assertEqual(x.lire_ssd("SSD T500 pro").capacite, 0)                       # T500 est le modèle
        self.assertEqual(x.lire_ssd("ssd plus M.2 NVMe 250gb").type, "nvme")
        self.assertEqual((x.lire_ssd("bx500 480 go").capacite, x.lire_ssd("bx500 480 go").annoncee), (512, 480))
        self.assertIsNone(x.lire_ssd("SSD 1To nvme", "Très bon état, remise de 10 %").sante)
        self.assertIsNone(x.lire_ssd("SSD 1To", "Etat neuf. -20 % des 2 achats").sante)
        self.assertEqual(x.lire_ssd("SSD 512 Go NVMe x2").nb, 2)
        for t in ("SSD 250 ou 500 Go au choix SATA", "SSD 250/500 Go SATA"):
            self.assertEqual(x.lire_ssd(t).capacite, 256, t)  # le prix affiché est celui du plus petit
        self.assertTrue(x.lire_ssd("SSD 2 To", "capacité réelle 128 Go").faux)
        self.assertTrue(x.lire_ssd("SSD 2 To", "en réalité il fait 64 Go").faux)
        self.assertFalse(x.lire_ssd("SSD 1 To", "capacité réelle 931 Go").faux)
        for t in ("16GB ram ddr4 + 500GB ssd + 500gb sata", "Dell Enterprise 1.92TB sas ssd", "OWC Aura Pro X2 SSD 1TB Apple MacBook"):
            self.assertNotEqual(x.pas_un_ssd(t), "", t)

    def test_type_pas_precise(self):
        s = x.lire_ssd("SSD 500 Go")
        self.assertEqual((s.type, s.type_deduit, s.classe), ("sata", True, ""))  # compté au moins cher, et n'apprend rien au marché


class Pieges(unittest.TestCase):
    def test_faux(self):
        for t in ("SSD externe 16 To", "SSD Portable 30TB USB-C", "Disque SSD 64To neuf"):
            self.assertTrue(x.lire_ssd(t).faux, t)
        self.assertFalse(x.lire_ssd("SSD 4To Samsung").faux)

    def test_pas_un_ssd(self):
        for t in ("Boîtier externe pour SSD NVMe", "Adaptateur M.2 vers SATA", "Disque dur Seagate Barracuda 1 To 3,5", "PC portable HP i5 SSD 256 Go", "Dell Latitude 5490 i5-8350U 16Go SSD 512",
                  "Câble SATA pour SSD", "SSD MacBook Air 2015 128 Go", "Carte extension Xbox Series 1 To Seagate", "Dissipateur SSD M.2 PS5", "Disque dur WD Red 4To NAS", "Clé USB 128 Go", "Cherche SSD 1 To",
                  "Disque dur 500 Go 5400 rpm 2,5", "Hdd toshiba 1tb", "Échange SSD 1 To contre 2 To", "SSD factice pour montage", "PS5 avec SSD 1 To", "Steam Deck SSD 512 Go", "Console Xbox SSD 1 To",
                  "Mini PC Intel N100 SSD 512", "Surface Pro SSD 256 Go", "Tablette 256 Go SSD", "SSD 1,92 To Samsung PM9A3 U.2"):
            self.assertNotEqual(x.pas_un_ssd(t), "", t)
        for t in ("SSD 512 Go pour PC portable", "Disque dur SSD Samsung 500 Go", "SSD M.2 1To avec dissipateur inclus", "Disque SSD Crucial BX500 240 Go", "SSD pour ordinateur 1To Kingston",
                  "SSD NVMe 1 To pour PS5", "PS5 SSD NVMe 1 To avec dissipateur", "SSD 1 To compatible Steam Deck", "SSD 2230 Steam Deck 1 To"):
            self.assertEqual(x.pas_un_ssd(t), "", t)

    def test_risques(self):
        self.assertIn("En panne", x.diagnostiquer_ssd("SSD plus détecté par le pc").risques)
        self.assertIn("En panne", x.diagnostiquer_ssd("vendu pour pièces, HS").risques)
        self.assertIn("Pas testé", x.diagnostiquer_ssd("Récupéré sur un PC, non testé").risques)
        for t in ("Le pc ne démarre pas avec", "se déconnecte tout seul", "très lent, à vérifier", "étiquette seule", "broche cassée", "connecteur abîmé", "échec SMART", "quelques plantages",
                  "chauffe et freeze", "pas pu le tester", "vendu en l'état", "s'affiche 2 To mais", "reconnu dans le bios mais ne s'installe pas", "puce dessoudée", "TBW dépassé",
                  "jamais essayé", "pas eu l'occasion de le tester", "je ne garantis pas le fonctionnement", "impossible à formater"):
            self.assertTrue(x.diagnostiquer_ssd("SSD 1 To. " + t).risques, t)
        for t in ("Testé et formaté, fonctionne parfaitement, aucun secteur défectueux", "aucune erreur, jamais de plantage", "retiré de ma PS5, parfait état", "vendu car mon pc est mort",
                  "jamais verrouillé, formaté", "Votre pc est très lent ? Passez au SSD", "échange possible contre 2 To", "testé, s'affiche bien 1 To", "jamais utilisé"):
            self.assertEqual(x.diagnostiquer_ssd("SSD 1 To. " + t).risques, [], t)


class Valeur(unittest.TestCase):
    def test_ajustements(self):
        haut, _ = x.ajuster(100, x.lire_ssd("Samsung 990 Pro 1To"))
        normal, d = x.ajuster(100, x.lire_ssd("Crucial P3 1To nvme"))
        bas, _ = x.ajuster(100, x.lire_ssd("SSD NVMe 1To Fikwot"))
        use, detail = x.ajuster(100, x.lire_ssd("Crucial P3 1To nvme", "santé 75 %"))
        self.assertEqual((haut, normal, bas, use), (115, 100, 80, 65))
        self.assertEqual(d, [])
        self.assertIn("santé 75 %", detail[0])


class Surveillance(unittest.TestCase):
    TITRE = "SSD Crucial P3 1 To NVMe"

    def setUp(self):
        self.dossier = tempfile.TemporaryDirectory()
        self.base = moteur.Base(moteur.charger_config(), Path(self.dossier.name) / "test.db")
        self.scanner = moteur_ssd.ScannerSsd(self.base)
        self.vrai = vinted.telecharger, vinted.lire_recherche, vinted.lire_fiche

    def tearDown(self):
        vinted.telecharger, vinted.lire_recherche, vinted.lire_fiche = self.vrai
        self.dossier.cleanup()

    def annonce(self, id_, titre, prix):
        return types.SimpleNamespace(id=id_, titre=titre, url=f"https://www.vinted.fr/items/{id_}", image="", prix=prix, total=round(prix + vinted.frais_protection(prix), 2),
                                     etat="Très bon état", modele_vinted="")

    def tour(self, annonces, desc="Testé, santé 98 %", **k):
        ev = []
        vinted.telecharger = lambda url, priorite=False: ev.append("fiche" if "/items/" in url else "page") or url
        vinted.lire_recherche = lambda h: annonces
        vinted.lire_fiche = lambda h: vinted.Fiche(**{**dict(titre="", description=desc, image="", prix=annonces[-1].prix, disponible=True, reserve=False, vendeur="bob"), **k})
        self.scanner.tour(lambda e: ev.append(e), sur_eclair=lambda e: ev.append("éclair"), sur_fausse=lambda i, r: ev.append(("fausse", r)))
        return ev

    def apprendre(self, n=15, prix=90.0):
        self.tour([self.annonce(100 + i, f"SSD NVMe 1 To Kingston NV2 {i}"[:24], prix + i) for i in range(n)])

    def test_pas_d_alerte_avant_d_avoir_appris(self):
        self.assertEqual(self.tour([self.annonce(1, self.TITRE, 20.0)]), ["page"])  # bonne affaire en apparence, mais prix du marché inconnu
        self.assertFalse(moteur_ssd.evaluer_ssd(self.base, annonce_id=1, titre=self.TITRE, url="", image="", prix=20, total=22, etat="", fiche=None).appris)

    def test_alerte_apres_apprentissage(self):
        self.apprendre()
        r = self.tour([self.annonce(1, self.TITRE, 30.0)])
        self.assertEqual(r[:3], ["page", "éclair", "fiche"])
        ev = r[3]
        self.assertTrue(ev.appris)
        self.assertLess(ev.valeur, 75)                       # prudent : bien en dessous des ~97 € demandés
        self.assertEqual(ev.ssd.sante, 98)
        self.assertEqual(self.tour([self.annonce(1, self.TITRE, 30.0)]), ["page"])  # une seule fois
        with self.base.cnx() as db:
            self.assertEqual(db.execute("SELECT statut FROM annonces WHERE id=1").fetchone()[0], "alerte")  # les boutons marchent

    def test_retiree_apres_lecture(self):
        self.apprendre()
        self.assertIn("Pas testé", self.tour([self.annonce(1, self.TITRE, 30.0)], desc="Récupéré, non testé")[3][1])
        self.assertIn("trop usé", self.tour([self.annonce(2, self.TITRE, 30.0)], desc="santé 45 %")[3][1])
        self.assertIn("plus disponible", self.tour([self.annonce(3, self.TITRE, 30.0)], disponible=False)[3][1])

    def test_les_pieges_n_apprennent_rien(self):
        self.tour([self.annonce(200 + i, t, 15.0) for i, t in enumerate(("Boîtier SSD NVMe 1 To", "SSD 16 To externe", "SSD NVMe 1 To HS", "Disque dur 1 To Barracuda", "SSD 1 To"))])
        self.assertIsNone(moteur_ssd.marche(self.base, "nvme 1000"))
        self.assertIsNone(moteur_ssd.marche(self.base, "sata 1000"))

    def test_releve_sans_biais(self):
        """Les annonces chères remontent bien plus loin dans le temps : seule la période commune compte."""
        def page(url):
            bas = int(url.split("price_from=")[1].split("&")[0])
            return [self.annonce(1000 - i, f"SSD NVMe 1 To Crucial P3 n{i}"[:23], 60.0) for i in range(20)] if bas == 60 else [self.annonce(990 - 50 * i, "SSD NVMe 1 To Crucial P3", 300.0) for i in range(20)] if bas == 200 else []
        vinted.telecharger, vinted.lire_recherche = lambda u, priorite=False: u, page
        self.scanner.relever(pause=0)
        m = moteur_ssd.marche(self.base, "nvme 1000")
        self.assertEqual(m["mediane"], 60.0)
        self.assertLess(m["n"], 25)

    def test_nombre_ecrit_devant(self):
        for titre, nb in (("8 Avexir E100 SSD 120 GB", 8), ("2 Discos SSD Kingston 240GB", 2), ("2 To SSD Samsung 870 EVO", 1), ("4 Tera SSD Crucial MX500", 1), ("2 tb ssd nvme", 1), ("SSD 512 gb", 1)):
            self.assertEqual(x.lire_ssd(titre).nb, nb, titre)

    def test_lot_et_sans_clic(self):
        self.base.set("autobuy_ram_seule", False)  # par défaut, un SSD ne s'ouvre jamais sans clic
        self.apprendre()
        def ev(titre, prix):
            return moteur_ssd.evaluer_ssd(self.base, annonce_id=1, titre=titre, url="", image="", prix=prix, total=prix + vinted.frais_protection(prix), etat="", fiche=None)
        un, trois = ev(self.TITRE, 30.0), ev("Lot de 3 SSD Crucial P3 1 To NVMe", 90.0)
        self.assertAlmostEqual(trois.valeur, un.valeur * 3 * 0.93, delta=0.1)
        self.assertTrue(ev("SSD Crucial P3 1 To NVMe", 9.0).douteuse)     # 9 € : trop beau, sûrement un faux
        self.assertEqual(autobuy.pourquoi_pas(self.base, ev("SSD Crucial P3 1 To NVMe", 9.0)), "pas assez sûre")
        self.assertIn("prudente", autobuy.pourquoi_pas(self.base, un))


if __name__ == "__main__":
    unittest.main()
