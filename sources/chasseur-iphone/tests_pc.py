"""Tests de la partie PC portables (sans réseau). Lancer : python tests_pc.py"""
import tempfile
import unittest
from pathlib import Path

import moteur
import moteur_pc
import pc
import vinted
from analyse import diagnostiquer


def lire(titre, modele="", desc=""):
    s = pc.lire_specs(titre, modele, desc)
    return s, pc.diagnostiquer_pc(f"{titre}\n{desc}", s)


def cles(titre, desc="", modele=""):
    return {c for c, _ in lire(titre, modele, desc)[1].reparations}


class TestLecture(unittest.TestCase):
    def test_processeur(self):
        for t, m, attendu in [
            ("Dell latitude 5580 core i5 6 Ème génération", "", "intel6"), ("HP EliteBook x360 1030 G2 i5 8GB", "", "intel7"),
            ("Dell Latitude E6420", "", "intel2"), ("Dell Latitude 7490", "", "intel8"), ("Dell Latitude 3310", "", "intel8"),
            ("Lenovo ThinkPad T480 i5", "", "intel8"), ("ThinkPad T14 Gen 2", "", "intel11"), ("ThinkPad X1 Carbon 5th gen", "", "intel7"),
            ("HP 840 G3 elitebook", "", "intel6"), ("HP 250 g6", "", "intel7"), ("Asus X512JA i7-10th SSD", "", "intel10"),
            ("Asus ZenBook UX425EA", "", "intel11"), ("Portatile Asus R704V 17,3 6GB", "", "intel3"), ("Asus X1502VA", "", "intel13"),
            ("Ordinateur asus x53s", "", "intel2"), ("Acer Aspire A515-51G", "", "intel7"), ("Acer Aspire A317-32", "", "bas"),
            ("Laptop", "Asus E402", "bas"), ("PC portable i5 1135G7 8Go/256Go", "", "intel11"), ("Lenovo IdeaPad 3 Ryzen 5 5500U", "", "ryzen5"),
            ("Celeron N4020 4Go 64Go", "", "bas"), ("Laptop N100 8GB", "", "n100"), ("MacBook Air M1", "MacBook Air 2020", "mac_m1"),
            ("MacBook Air 12\" Retina 512GB M5 8RAM", "MacBook Pro 2016", "mac2016"), ("HP ZBook i5 512gb ssd 16gb Ram", "", ""), ("Ordinateur", "", "")]:
            self.assertEqual(pc.lire_specs(t, m).classe, attendu, t)

    def test_ddr3_pas_recent(self):
        self.assertEqual(pc.lire_specs("HP EliteBook G8", "", "8 Go DDR3").classe, "intel5")

    def test_memoire_disque(self):
        for t, ram, disque, sorte in [("i5-8250U - 16 Go RAM - SSD 256 Go", 16, 256, "SSD"), ("i5 8GB RAM 238GB SSD", 8, 256, "SSD"),
                                      ("RAM: 6 GB, Hard Disk da 750 GB", 6, 750, "HDD"), ("8Go/256Go", 8, 256, ""), ("4 Go RAM / 64 Go eMMC", 4, 64, "eMMC")]:
            s = pc.lire_specs("PC portable " + t)
            self.assertEqual((s.ram, s.stockage, s.disque), (ram, disque, sorte), t)

    def test_gamer(self):
        for t, m, d, prix in [("Asus TUF F15 RTX 3060 16Go", "", "", "jeu rtx 3060"), ("Asus TUF Gaming", "", "", "serie tuf"), ("PC portable gamer RTX3050Ti", "", "", "jeu rtx 3050 ti"),
                              ("Asus ROG Laptop", "", "i7, GTX 780m 4 Gb", ""), ("Asus ROG", "", "i7-6700HQ GTX 950M 4GB DDR5 dedicados", "jeu gtx 950m")]:
            self.assertEqual(pc.lire_specs(t, m, d).classe_prix, prix, t)
        self.assertEqual(pc.lire_specs("PC gamer i5 12400F RTX 3060", fixe=True).classe_prix, "fixe intel12 rtx 3060")
        self.assertTrue(pc.lire_specs("Asus TUF F15").prisee)
        self.assertFalse(pc.lire_specs("HP 250 G6").prisee)

    def test_modele_vinted_douteux(self):
        """Un vieux Lenovo classé « Legion 5 » par son vendeur."""
        self.assertTrue(pc.lire_specs("Ich verkaufe mit Maus", "Legion 5", "Laptop seit 3 Wochen").douteuse)
        self.assertFalse(pc.lire_specs("Lenovo Legion 5", "Legion 5").douteuse)
        self.assertTrue(pc.lire_specs("Dell Laptop", "Latitude 7340", "In sehr gutem Zustand und funktioniert einwandfrei.").douteuse)
        self.assertFalse(pc.lire_specs("Dell Latitude 7340", "Latitude 7340").douteuse)
        self.assertFalse(pc.lire_specs("PC Dell", "Latitude 7340", "Dell Latitude 7340, i5-1345U").douteuse)

    def test_macbook_recent_par_annee(self):
        for t, m, attendu in [("MacBook Air 2025", "", "mac_m4"), ("Macbook air 13 2024", "", "mac_m3"), ("MacBook Pro 2021", "", "mac_m1"), ("MacBook Air 2017", "", "mac2017")]:
            self.assertEqual(pc.lire_specs(t, m).classe, attendu, t)

    def test_macbook_12_pouces(self):
        """MacBook A1534 à 120 € : pris pour un Air 2020 à cause du champ modèle de Vinted."""
        for t in ("MacBook Air (A1534) rose gold, partial defect", "MacBook 12 rosa", 'MacBook Retina 12"', "MacBook 12 pouces"):
            s = pc.lire_specs(t, "MacBook Air 2020")
            self.assertEqual((s.classe, s.nom[:11]), ("mac2015", 'MacBook 12"'), t)
        self.assertEqual(pc.lire_specs("MacBook 12 pouces 2017", "").classe, "mac2017")
        self.assertEqual(pc.lire_specs("MacBook Air A1466", "MacBook Air 2020").classe, "mac2012")
        self.assertEqual(pc.lire_specs("MacBook Air A2179", "MacBook Air 2020").classe, "mac2020")
        self.assertEqual(pc.lire_specs("MacBook Air 13 i5 2020", "").classe, "mac2020")

    def test_systeme_impossible_a_installer(self):
        d = lire("MacBook Air (A1534)", desc="The MacBook powers on, but many of the keyboard keys do not work and OS X is unable to be installed. "
                 "It is therefore being sold as faulty and is recommended for spare parts only.")[1]
        self.assertTrue(any(r.startswith("Système impossible") for r in d.risques), d.risques)
        for t in ("Windows 11 installé, prêt à l'emploi", "Windows 11 can be installed", "macOS à jour, réinstallé"):
            self.assertFalse(any(r.startswith("Système") for r in lire("PC portable HP", desc=t)[1].risques), t)

    def test_titre_avant_champ_vinted(self):
        self.assertEqual(pc.lire_specs("MacBook Pro 13 Apple", "MacBook Air 2022").nom, "MacBook Pro M2")
        self.assertEqual(pc.lire_specs("MacBook", "MacBook Air 2022").nom, "MacBook Air M2")

    def test_ram_pas_vram(self):
        self.assertEqual(pc.lire_specs("Asus ROG", "", "Memória RAM 8 GB, GTX 950M 4GB DDR5 dedicados").ram, 8)
        self.assertEqual(pc.lire_specs("PC gamer", "", "RTX 3050 6 Go, 16 Go de RAM").ram, 16)

    def test_lot_de_composants(self):
        self.assertTrue(pc.pas_un_pc("Pac ordinateur", "Bonjour, je vends tous ces composants d'ordinateur -clavier - batterie DELL neuve -radiateur -carte wifi"))
        self.assertFalse(pc.pas_un_pc("PC gamer", "PC monté avec des composants de qualité, ordinateur très rapide"))

    def test_ecran_de_rechange(self):
        """« Écran complet ordinateur ASUS R510J » à 25 € : la partie écran seule, comptée comme un PC de 10e génération."""
        for t in ("Écran complet ordinateur ASUS R510J", "Ecran pc portable HP 15", "Écran LCD Lenovo T480", "LCD assembly Dell XPS", "Bloc écran Acer"):
            self.assertTrue(pc.pas_un_pc(t), t)
        for t in ("PC portable écran 15 pouces", "Asus Vivobook écran OLED", "Écran tactile Lenovo Yoga i5"):
            self.assertFalse(pc.pas_un_pc(t), t)
        for t, g in (("Asus R510J", 4), ("Asus X550JK", 4), ("Asus N551JM", 4), ("Asus X512JA", 10), ("Asus X509JA", 10), ("Asus X515JA", 10), ("Asus X415JA", 10)):
            self.assertEqual(pc.lire_specs(t).gen, g, t)

    def test_boite_vide(self):
        for t in ("Boite vide MacBook pro 16 pouces 2019", "Boîte seule MacBook Air M2", "MacBook Pro empty box", "Scatola vuota MacBook", "MacBook Air nur OVP", "Lege doos MacBook"):
            self.assertTrue(pc.pas_un_pc(t), t)
        self.assertTrue(pc.pas_un_pc("MacBook Pro 16 2019", "Boite vide"))
        for t in ("MacBook Air M2 avec boîte", "PC portable HP + boîte d'origine", "MacBook Pro 2019, box and charger included"):
            self.assertFalse(pc.pas_un_pc(t), t)

    def test_information_nest_pas_formation(self):
        self.assertFalse(pc.pas_un_pc("Portable gamer asus ROG", "plus d'informations en message privé"))
        self.assertTrue(pc.pas_un_pc("Formation informatique"))

    def test_pas_un_pc(self):
        for t in ("Chargeur Dell 65W", "Placa Base MSI GL73 i7-8750H", "Carte mère PC dell", "Sacoche pc portable", "Lot de 4 ordinateurs", "iMac M1",
                  "Recherche pc portable", "Toshiba Satellite Windows XP"):
            self.assertTrue(pc.pas_un_pc(t), t)
        for t in ("MacBook Air écran panoramique et rétro-éclairage LED", "PC portable HP avec chargeur", "Lenovo ThinkPad T480 + sacoche", "Ordinateur portable"):
            self.assertFalse(pc.pas_un_pc(t), t)


class TestPannes(unittest.TestCase):
    def test_reparables(self):
        for d, cle in [("vendu sans chargeur", "chargeur"), ("charger not included", "chargeur"), ("ohne Netzteil", "chargeur"), ("senza caricatore", "chargeur"),
                       ("pas de disque dur", "ssd"), ("ohne Festplatte", "ssd"), ("sin disco duro", "ssd"), ("batterie HS", "batterie"), ("De batterij loopt snel leeg", "batterie"), ("la batterie se décharge vite", "batterie"),
                       ("ne tient plus la charge", "batterie"), ("aktuell läuft er nur mit angeschlossenem Netzteil", "batterie"), ("fonctionne que sur secteur", "batterie"),
                       ("écran cassé", "ecran"), ("the screen is cracked", "ecran"), ("Bildschirm defekt", "ecran"), ("il manque deux touches", "clavier"),
                       ("some keys not working", "clavier"), ("charnière cassée", "charniere"), ("broken hinge", "charniere")]:
            self.assertIn(cle, cles("HP EliteBook 840 G5", d), d)
        for d in ("avec chargeur d'origine", "charger included", "batterie neuve", "batterie tient 5 heures", "écran parfait", "clavier rétroéclairé", "SSD 256 Go",
                  "inklusive Netzteil", "aucune touche ne manque", "charnières solides"):
            self.assertFalse(cles("HP EliteBook 840 G5", d), d)

    def test_pannes_en_portugais(self):
        self.assertIn(pc.POUR_PIECES_PC, lire("Macbook", "MacBook Air 2020", "MacBook por piezas")[1].risques)
        self.assertTrue(lire("Acer Aspire 5 A515-54 para peças, não liga", "", "Não liga, LED de carga acende. Vende-se para peças ou reparação")[1].risques)

    def test_pannes_en_espagnol(self):
        """ASUS TUF à 180 € : batterie et carte réseau en panne, pas comprises."""
        c = cles("Asus Tuf Gaming Ryzen 7", "La tarjeta de red presenta ocasionalmente el error código 45. Falta una tecla del teclado y solo funciona con teclado externo. Y la batería va un poco mal.")
        self.assertLessEqual({"wifi", "clavier", "batterie"}, c)
        self.assertFalse(cles("PC portable HP", "Wi-Fi 6, batterie en bon état, tout va bien"))

    def test_vieux_macbook_mal_date(self):
        """MacBook Pro de 2007 à 90 €, année « 2024 » choisie sur Vinted : 614 € de marge annoncés."""
        self.assertTrue(pc.lire_specs("Ordinateur Macbook pro – Fonctionne parfaitement avec chargeur", "MacBook Pro 2024", "Clavier AZERTY, Grand pavé tactile").douteuse)
        self.assertFalse(pc.lire_specs("MacBook Pro 2024", "MacBook Pro 2024").douteuse)
        self.assertFalse(pc.lire_specs("MacBook Air", "MacBook Air 2022", "Puce M2, 8 Go").douteuse)

    def test_macbook_recent_ecran_mort(self):
        """MacBook Air 15 M3 à 380 € : « l'écran est à changer car aucun visuelle », pas compris."""
        self.assertEqual(cles("MacBook 15 pouces M3", "MacBook 15 pouces M3 2024 en très bon état de fonctionnement, l’écran est à changer car aucun visuelle, le clavier s’allume et un bruit de démarrage"), {"ecran_mac_m"})

    def test_ecran_mac_plus_cher(self):
        self.assertEqual(cles("MacBook Pro 2018", "défaut à l'écran"), {"ecran_mac"})

    def test_risques(self):
        for d in ("ne s'allume plus", "geht nicht mehr an", "mot de passe BIOS oublié", "BIOS locked", "verre d'eau renversé dessus", "Abholung bitte in Hamburg",
                  "carte mère HS", "vendu pour pièces", "s'éteint tout seul"):
            self.assertTrue(lire("HP EliteBook 840 G5", "", d)[1].risques, d)
        for d in ("réinitialisé, sans mot de passe", "s'allume et fonctionne", "Windows 11 installé", "vendu pour pièces : écran cassé, le reste marche",
                  "envoi rapide"):
            self.assertFalse(lire("HP EliteBook 840 G5", "", d)[1].risques, d)
        self.assertTrue(lire("MacBook Air 2017", "", "bloqué iCloud")[1].risques)

    def test_clavier_neerlandais(self):
        """Acer Aspire 3 à 100 € : annonce néerlandaise, clavier QWERTY sur les photos, pas compté."""
        self.assertTrue(lire("Acer Aspire 3 A315-56-577F laptop", desc="Te koop: Acer Aspire 3 met: Intel Core i5 processor "
                             "10e-generatie 8GB geheugen 512GB SSD schijf 15.6\" scherm Inclusief originele adapter")[1].clavier_etranger)
        self.assertFalse(lire("PC portable Acer Aspire 3 i5", desc="Je vends mon ordinateur avec son chargeur")[1].clavier_etranger)

    def test_what_nest_pas_whatsapp(self):
        self.assertFalse(diagnostiquer("What is included: laptop and charger. What's in the box").arnaques)
        self.assertTrue(diagnostiquer("contactez moi sur whats").arnaques)
        self.assertTrue(diagnostiquer("WhatsApp 0612345678").arnaques)


class TestValeur(unittest.TestCase):
    def test_coherence(self):
        def v(**k):
            s = pc.Specs(**k)
            return pc.ajuster(pc.valeur_base(s), s)[0]
        std = dict(classe="intel8", gen=8, ram=8, stockage=256, disque="SSD")
        self.assertGreater(v(**{**std, "ram": 16}), v(**std))
        self.assertLess(v(**{**std, "disque": "HDD"}), v(**std))
        self.assertLess(v(**{**std, "gamme": 3}), v(**std))
        self.assertGreater(v(**{**std, "classe": "intel11", "gen": 11}), v(**std))
        self.assertGreater(v(classe="bas", ram=2, disque="eMMC", stockage=32), 0)


class TestRepublication(unittest.TestCase):
    def test_annonce_remise_en_ligne(self):
        """MacBook Air M2 à 320 € : même vendeur, mêmes photos, clôturée puis republiée 3 h 30 plus tard."""
        with tempfile.TemporaryDirectory() as d:
            base = moteur.Base(moteur.charger_config(), Path(d) / "test.db")
            with base.cnx() as db:
                db.executescript(moteur_pc.SCHEMA_PC)
                db.execute("INSERT INTO annonces (id, vu_le, titre, url, prix, total, statut, vendeur)"
                           " VALUES (1, 0, 'MacBook Air M2', 'u', 320, 336.7, 'alerte', 'bob')")

            def notes(id_, vendeur="bob", prix=320.0):
                f = vinted.Fiche(titre="MacBook Air M2", description="", image="", prix=prix, disponible=True,
                                 reserve=False, vendeur=vendeur)
                ev = moteur_pc.evaluer_pc(base, annonce_id=id_, titre="MacBook Air M2", url="u", image="", prix=prix,
                                          total=prix, etat="Très bon état", modele_vinted="", fiche=f)
                return ev.notes
            self.assertIn(moteur.NOTE_REPUBLIEE, notes(2))
            self.assertNotIn(moteur.NOTE_REPUBLIEE, notes(1))                  # la même annonce relue
            self.assertNotIn(moteur.NOTE_REPUBLIEE, notes(2, vendeur="lea"))
            self.assertNotIn(moteur.NOTE_REPUBLIEE, notes(2, prix=280.0))


class LecturesDuVingtTrois(unittest.TestCase):
    def test_ram_prise_pour_le_disque(self):
        s = pc.lire_specs("Pc gamer : i7 | 32go ram | SSD | RTX 2080 | windows 11")
        self.assertEqual((s.ram, s.stockage), (32, None))
        s = pc.lire_specs("PC portable HP i5 16 Go RAM 256 Go SSD")
        self.assertEqual((s.ram, s.stockage), (16, 256))

    def test_hp_amd(self):
        for t in ("PC portable HP ProBook 445 G7", "HP EliteBook 845 G8", "Elitebook 745 g5"):
            self.assertTrue(pc.lire_specs(t).classe.startswith("ryzen"), t)
        self.assertEqual(pc.lire_specs("HP ProBook 440 G6").classe, "intel8")
        self.assertEqual(pc.lire_specs("HP EliteBook 840 G5").classe, "intel8")


class ModeleCocheParErreur(unittest.TestCase):
    def test_le_titre_gagne_sur_le_formulaire(self):
        s = pc.lire_specs("Ordinateur portale DELL  latitude 3590", "Alienware m17", "Intel i3 8e génération")
        self.assertEqual((s.serie, s.classe_prix), ("", "intel8"))
        self.assertFalse(s.prisee)

    def test_une_vraie_serie_reste(self):
        for titre, modele, serie in (("Gaming laptop", "Predator Triton 300", "predator"), ("Pc gamer", "Legion 5", "legion"), ("Lenovo Legion5 15imh05h", "Legion 5", "legion"),
                                     ("Acer Nitro 5", "Nitro 5", "nitro"), ("Dell G15 Gaming", "G15", "g15")):
            self.assertEqual(pc.lire_specs(titre, modele).serie, serie, titre)


class VieuxHP(unittest.TestCase):
    def test_pavilion_de_2012(self):
        for t, g in (("HP Pavilion g6", 3), ("Portatil hp pavelion g6", 3), ("HP Pavilion dv7", 2), ("HP Pavilion 15 i5-8250U", 8)):
            self.assertEqual(pc.lire_specs(t).gen, g, t)


if __name__ == "__main__":
    unittest.main(verbosity=1)
