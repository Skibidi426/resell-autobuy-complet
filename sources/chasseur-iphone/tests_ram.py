"""Tests de la partie RAM (sans réseau). Lancer : python tests_ram.py"""
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path

import moteur
import moteur_pc
import moteur_ram
import ram
import vinted


class TestLecture(unittest.TestCase):
    def test_type_format_capacite(self):
        for titre, attendu in [
            ("Barrette mémoire 4Go SK Hynix 1Rx16 PC4-2400T-SC0-11 SO-DIMM", (4, "portable", 4, 1)),
            ("G.Skill Aegis RAM DDR4 16 Go (2 × 8 Go) 3200 MHz CL16", (4, "fixe", 16, 2)),
            ("Kit mémoire ddr4 so-dimm 32 Go (2 × 16 Go) 3200 MHz SK hynix", (4, "portable", 32, 2)),
            ("Crucial Pro RAM DDR5 32Go Kit (2x16Go) 6000MHz CL36", (5, "", 32, 2)),
            ("HP original 32 GB (2x16 GB) DDR5-4800 UDIMM | M323R2GA3BB0-CQK (Samsung Chip)", (5, "fixe", 32, 2)),
            ("60|Samsung - Barrette de mémoire Sodimm - M471A1K43BB1 CRC - 8 Go DDR4 2400 MHz", (4, "portable", 8, 1)),
            ("Samsung M471A1K43CB1-CTD 8 Go", (4, "portable", 8, 1)),
            ("Lot de 5 ddr4 - 2666V - 8gb", (4, "", 40, 5)),
            ("120|ram kingston 32 gb per portatile – 2 banchi da 16 gb ddr4 2666", (4, "portable", 32, 2)),
            ("Ram DDR4 16GB (8GBx2)  2133Mhz HyperX Fury", (4, "fixe", 16, 2)),
            ("16 (8+8)Go so-dimm DDR4 2400T", (4, "portable", 16, 2)),
            ("Ram SODIMM 2*8gb DDR4 3200", (4, "portable", 16, 2)),
            ("Lot_ddr4 16go", (4, "", 16, 1)), ("Memoria ram Gskill dd3 cl9 4gx2", (3, "", 8, 2)),
            ("Xpg lancer blade 2x16go 6000mhz", (5, "fixe", 32, 2)), ("Ram 8gb 2133t", (4, "", 8, 1)),
            ("RAM DDR4 ECC Registered 32 Go serveur", (4, "serveur", 32, 1)),
            ("8+8 ddr4 3200 g.skill", (4, "", 16, 2)),
            ("SK Hynix 16GB 2Rx8 PC4-3200AA-SE1-11", (4, "portable", 16, 1)),
            ("Micron 16GB 1Rx8 PC5-4800B-SA0-1010-XT", (5, "portable", 16, 1)),
            ("Micron 16GB 1Rx8 PC5-4800B-UA0-1010", (5, "fixe", 16, 1)),
            ("Samsung 32GB 2Rx4 PC4-3200AA-RB2-12", (4, "serveur", 32, 1)),
        ]:
            r = ram.lire_ram(titre)
            self.assertEqual((r.type, r.format, r.total, r.nb), attendu, titre)

    def test_vieille_ram(self):
        for t in ("Barrette mémoire Hynix DDR2 2 Go PC2-6400U (800 MHz)", "Ram Elpida 128 Mo sdram PC133", "RAM 2 Go 2x1 Go ddr1 400 Transcend"):
            self.assertEqual(ram.lire_ram(t).type, 2, t)

    def test_capacite_douteuse(self):
        r = ram.lire_ram("Lot de 2 barrettes de RAM 8 Go Crucial DDR4 2666MHz")
        self.assertEqual((r.total, r.capacite_douteuse), (8, True))
        r = ram.lire_ram("Lot de 2 barrettes de RAM 8 Go Crucial DDR4 2666MHz", "Deux barrettes de 8 Go, soit 16 Go au total")
        self.assertEqual((r.total, r.nb, r.capacite_douteuse), (16, 2, False))
        self.assertEqual(ram.lire_ram("G.Skill Trident Royal Z 128GB ou 64GB DDR4").total, 64)

    def test_vraies_descriptions(self):
        r = ram.lire_ram("4x RAM 8GB", "4x SK Hynix DDR3 RAM Modules – 8GB Total\nSpecifications:\n- Type: DDR3\n- Capacity: 2GB per module\n- Total capacity: 8GB\n- Speed: 1333 MHz (PC3-10600U)")
        self.assertEqual((r.type, r.format, r.total, r.nb), (3, "fixe", 8, 4))
        r = ram.lire_ram("2 barrettes RAM DDR4 8 Go", "16 Go au total")
        self.assertEqual((r.total, r.nb), (16, 2))
        r = ram.lire_ram("Ram ddr5 32", "2 barrettes de 16")
        self.assertEqual((r.type, r.total, r.nb), (5, 32, 2))
        self.assertEqual(ram.lire_ram("Ram ddr5", "2 barrettes de 16 euros").total, 0)
        self.assertEqual(ram.lire_ram("Micron 16GB PC5-4800B-SA0").mhz, 4800)
        self.assertNotEqual(ram.lire_ram("G.Skill Trident DDR4 64GB", "Le fabricant est SK Hynix (qualité serveur)").format, "serveur")

    def test_hors_sujet(self):
        for t in ("Adaptateur mémoire RAM ddr4 PC portable vers PC fixe", "Carte mère processeur ram alim", "SSD 256 Go + RAM 8 Go", "Corsair Vengeance RGB Light Enhancement Kit",
                  "Radiateur pour ram ddr5", "Dissipateurs RAM DDR5 noirs", "Échange ram ddr4 contre ddr5", "PC gamer 32 Go DDR5 RTX 4070", "PC portable 16 Go DDR5",
                  "Barrettes lumineuses factices ddr5", "Ordinateur portable HP 16 Go DDR4"):
            self.assertTrue(ram.pas_de_la_ram(t), t)
        for t in ("Barrette RAM Samsung 8GB DDR4 - PC portable", "Corsair Vengeance LPX 16GB", "RAM corsair con dissipatore", "RAM DDR5 32 Go avec radiateur",
                  "RAM pour PC gamer 32 Go DDR5", "PC portable : barrette RAM 16 Go DDR4", "Laptop RAM DDR5 16GB", "Échange ou vends RAM DDR5 32 Go", "Corsair DDR5 32 Go (échange possible)"):
            self.assertFalse(ram.pas_de_la_ram(t), t)

    def test_risques(self):
        for t in ("Lot 15 barrettes RAM PC  Non testées", "RAM DDR4 8 Go HS", "Moduli RAM non so se funzionano", "ram ddr4 untested",
                  "DDR5 32 Go, une barrette sur deux morte", "DDR5 32 Go. Le pc ne démarre pas avec", "DDR5 16 Go, pin abîmée", "DDR5 32 Go instable en XMP",
                  "RAM 16 Go, broches tordues", "DDR5 32 Go, pas pu la tester", "DDR5 32 Go, jamais essayée", "DDR5 32 Go, je ne garantis pas le fonctionnement", "RAM DDR5, une des barrettes n'est pas reconnue", "DDR5 32 Go, plantages aléatoires", "DDR4 16 Go, un slot de la barrette est cassé"):
            self.assertTrue(ram.diagnostiquer_ram(t).risques, t)
        for t in ("RAM testée et fonctionnelle", "Fonctionne parfaitement, aucune erreur memtest", "Testée avec memtest 8 h, sans erreur", "memtest sans erreur", "RAM DDR4 8 Go très bon état",
                  "DDR5 32 Go, jamais instable, aucun plantage", "Barrettes sans pin abîmée", "RAM vendue car ma carte mère est morte", "Ram ok carte mère morte", "Les broches ne sont pas abîmées", "Barrettes parfaitement reconnues et stables en XMP"):
            self.assertFalse(ram.diagnostiquer_ram(t).risques, t)


class TestValeur(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.TemporaryDirectory()
        self.base = moteur.Base(moteur.charger_config(), Path(self.dossier.name) / "test.db")
        moteur_ram.preparer(self.base)

    def tearDown(self):
        self.dossier.cleanup()

    def ev(self, titre, prix, desc=""):
        f = vinted.Fiche(titre=titre, description=desc, image="", prix=prix, disponible=True, reserve=False, vendeur="bob")
        return moteur_ram.evaluer_ram(self.base, annonce_id=1, titre=titre, url="u", image="", prix=prix, total=prix + vinted.frais_protection(prix),
                                      etat="Très bon état", fiche=f)

    def test_coherence(self):
        def v(**k):
            r = ram.Ram(**{"type": 4, "format": "fixe", "total": 16, "nb": 2, "mhz": 3200, **k})
            return ram.ajuster(ram.valeur_base(r), r)[0]
        self.assertGreater(v(total=32), v())
        self.assertGreater(v(type=5, mhz=5600), v())
        self.assertGreater(v(rgb=True), v())
        self.assertLess(v(mhz=2133), v())
        self.assertLess(v(type=3, mhz=1600), v())

    def test_marge(self):
        ev = self.ev("Corsair Vengeance LPX DDR4 16 Go (2x8 Go) 3200 MHz", 30.0)
        self.assertFalse(ev.exclue)
        self.assertGreater(ev.marge, 20)
        self.assertLess(self.ev("Corsair Vengeance LPX DDR4 16 Go (2x8 Go) 3200 MHz", 70.0).marge, 5)

    def test_prudent(self):
        """Une barrette 8 Go pour PC portable se revend vers 20 €, même si beaucoup en demandent 40."""
        with self.base.cnx() as db:
            for i, p in enumerate((20, 22, 23, 25, 25, 28, 30, 35, 40, 40, 40, 40, 40, 60)):
                db.execute("INSERT INTO ram (id, vu_le, titre, classe, norme, statut) VALUES (?, ?, 'x', 'ddr4 portable 8', ?, 'vu')", (i + 10, time.time(), p))
        self.assertLessEqual(moteur_ram.estimer(self.base, ram.Ram(type=4, format="portable", total=8))[0], 23)

    def test_ddr5_rgb(self):
        """Une barrette DDR5 16 Go RGB à 190 € n'est pas une affaire : le bonus RGB mesuré sur la DDR4 ne vaut pas ici."""
        self.assertLess(self.ev("Klevv Cras V rgb DDR5 16gb 6000MT/s cl30", 190.0).marge, 0)

    def test_prix_par_barrette(self):
        ev = self.ev("4 barrettes DDR4 8 Go SO-DIMM", 25.0, "Prix par barrette")
        self.assertEqual(ev.ram.total, 8)
        ev = self.ev("G.Skill Trident Royal Z 128GB ou 64GB DDR4", 90.0, "Pour tout ceux qui me demande, oui je les vends séparément à 90€/u.\n4x16 pour 360€\n"
                     "Le fabricant des barrettes est soit SH Hynix (qualité serveur)\n- Capacité : 64 Go (4x16 Go)\n- Type de mémoire : DDR4 3200Mhz")
        self.assertEqual((ev.ram.total, ev.ram.nb), (16, 1))
        self.assertLess(ev.marge, 10)
        ev = self.ev("128Gb Samsung (32Gbx4) DDR5 5600MHz PC5-44800 CL46 2Rx8 UDIMM", 350.0, "M323R4GA3PB0-CWMOD\nPrix à l'unité")
        self.assertEqual(ev.ram.total, 32)

    def test_piege_connu(self):
        """Le 14 Plus bloqué iCloud est parti en quelques secondes : l'acheteur va sûrement le rendre, et il reviendra en ligne."""
        with self.base.cnx() as db:
            db.execute("INSERT INTO annonces (id, vu_le, titre, url, prix, total, statut, vendeur, details) VALUES (1, 0, 'iPhone 14 Plus', 'u', 99, 104, 'analyse', 'bob', 'téléphone bloqué : iCloud')")
            db.execute("INSERT INTO annonces (id, vu_le, titre, url, prix, total, statut, vendeur, details) VALUES (2, 0, 'iPhone 14', 'u', 99, 104, 'analyse', 'leo', 'faux prix : x')")
        self.assertTrue(self.base.piege_connu(9, "iPhone 14 Plus", 80.0, "bob"))   # bloqué : à n'importe quel prix
        self.assertTrue(self.base.piege_connu(9, "iPhone 14", 99.0, "leo"))
        self.assertFalse(self.base.piege_connu(9, "iPhone 14", 210.0, "leo"))      # il a mis le vrai prix
        self.assertFalse(self.base.piege_connu(9, "iPhone 14 Plus", 99.0, "eva"))
        f = vinted.Fiche(titre="iPhone 14 Plus", description="Plus d’information en dm", image="", prix=99.0, disponible=True, reserve=False, vendeur="eva")
        def ev(vendeur):
            f.vendeur = vendeur
            return moteur.evaluer(self.base, annonce_id=9, titre=f.titre, url="u", image="", prix=99.0, total=104.65, etat="Bon état", modele_vinted="", fiche=f)
        self.assertTrue(any("Infos en privé" in n for n in ev("eva").diag.notes))
        self.assertFalse(ev("eva").exclue)
        self.assertIn("bloqué", ev("bob").exclue)

    def test_reputation(self):
        def f(note, avis):
            return moteur.reputation(vinted.Fiche(titre="", description="", image="", prix=1.0, disponible=True, reserve=False, avis=avis, note=note))
        self.assertTrue(f(1.0, 1)[0])                       # MacBook Pro M5 à 600 €, photos de trois Mac différents
        self.assertEqual(f(5.0, 167), ("", ""))
        self.assertTrue(f(0.0, 0)[1] and not f(0.0, 0)[0])  # aucun avis : prévenir, pas exclure
        self.assertTrue(f(3.1, 9)[1] and not f(3.1, 9)[0])

    def test_exclusions(self):
        self.assertIn("arnaque", self.ev("RAM DDR5 32 Go", 60.0, "paiement paypal uniquement").exclue)
        self.assertIn("risques", self.ev("RAM DDR5 32 Go", 60.0, "je ne l'ai pas testée").exclue)
        self.assertIsInstance(self.ev("RAM DDR4 32 Go ECC Registered", 60.0), str)
        self.assertTrue(self.ev("Barrettes de RAM 16 Go", 10.0).douteuse)


class TestVitesse(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.TemporaryDirectory()
        self.base = moteur.Base(moteur.charger_config(), Path(self.dossier.name) / "test.db")
        self.scanner = moteur_ram.ScannerRam(self.base)
        with self.base.cnx() as db:
            db.execute("INSERT INTO ram (id, vu_le, titre, statut) VALUES (1, 0, 'vieille', 'vu')")  # pas le premier tour
        self.vrai = vinted.telecharger, vinted.lire_recherche, vinted.lire_fiche

    def tearDown(self):
        vinted.telecharger, vinted.lire_recherche, vinted.lire_fiche = self.vrai
        self.dossier.cleanup()

    def tour(self, titre, prix, fiche):
        """Rejoue un tour sans réseau. Renvoie la suite des événements, dans l'ordre."""
        ev = []
        a = types.SimpleNamespace(id=42, titre=titre, url="https://www.vinted.fr/items/42", image="", prix=prix, total=round(prix + vinted.frais_protection(prix), 2),
                                  etat="Très bon état", modele_vinted="")
        def telecharger(url, priorite=False):
            self.assertTrue(priorite, "la RAM passe devant")
            ev.append("fiche" if "/items/" in url else "page")
            return url
        vinted.telecharger, vinted.lire_recherche, vinted.lire_fiche = telecharger, lambda h: [a], lambda h: fiche
        self.scanner.tour(lambda e: ev.append(("alerte", e.annonce_id)), lambda e: ev.append(("éclair", e.annonce_id)), lambda i, r: ev.append(("fausse", r)))
        return ev

    def fiche(self, titre, prix, desc=""):
        return vinted.Fiche(titre=titre, description=desc, image="", prix=prix, disponible=True, reserve=False, vendeur="bob")

    DDR5 = "Samsung DDR5 8GB Ram 4800MHz SO-DIMM – insgesamt 16GB"  # la DDR5 à 35 € partie en moins de 3 minutes

    def test_eclair_avant_la_fiche(self):
        self.assertEqual(self.tour(self.DDR5, 35.0, self.fiche(self.DDR5, 35.0, "2 x 8 GB SO-DIMM, funktionieren")), ["page", ("éclair", 42), "fiche", ("alerte", 42)])

    def test_eclair_annulee(self):
        ev = self.tour(self.DDR5, 35.0, self.fiche(self.DDR5, 35.0, "defekt, not working"))
        self.assertEqual([e if isinstance(e, str) else e[0] for e in ev], ["page", "éclair", "fiche", "fausse"])
        self.assertIn("risques", ev[-1][1])

    def test_raison_claire(self):
        t = "Barrette DDR4 2x16 Go SO-DIMM Samsung 3200 MHz"
        self.assertIn("UNE barrette de 16 Go", self.tour(t, 55.0, self.fiche(t, 55.0, "Prix à l'unité"))[-1][1])
        with self.base.cnx() as db:
            self.assertIn("Prix à l'unité", db.execute("SELECT details FROM ram WHERE id=42").fetchone()[0])

    def test_eclair_deja_vendue(self):
        self.assertEqual(self.tour(self.DDR5, 35.0, None)[-1], ("fausse", "déjà vendue"))

    def test_pas_d_eclair_si_doute(self):
        for t, p in (("Barrettes de RAM 16 Go", 5.0), ("Lot de 2 barrettes de RAM DDR5 16 Go", 40.0), ("RAM DDR4 8 Go SO-DIMM", 10.0)):
            with self.base.cnx() as db:
                db.execute("DELETE FROM ram WHERE id=42")
            self.assertNotIn("éclair", [e[0] for e in self.tour(t, p, self.fiche(t, p)) if not isinstance(e, str)], t)

    def rejouer(self, scanner, titre, prix, fiche, modele=""):
        """Même chose pour les iPhone et les PC."""
        ev = []
        a = types.SimpleNamespace(id=77, titre=titre, url="https://www.vinted.fr/items/77", image="", prix=prix, total=round(prix + vinted.frais_protection(prix), 2),
                                  etat="Très bon état", modele_vinted=modele)
        vinted.telecharger = lambda url, priorite=False: ev.append("fiche" if "/items/" in url else "page") or url
        vinted.lire_recherche, vinted.lire_fiche = lambda h: [a], lambda h: fiche
        scanner.tour(lambda e: ev.append("alerte"), sur_eclair=lambda e: ev.append("éclair"), sur_fausse=lambda i, r: ev.append(("fausse", r)))
        return ev[:ev.index("fiche") + 2] if "fiche" in ev else ev

    def test_eclair_iphone(self):
        s = moteur.Scanner(self.base)
        self.assertEqual(self.rejouer(s, "iPhone 14 Plus 128 Go", 99.0, self.fiche("iPhone 14 Plus 128 Go", 99.0, "Très bon état, tout fonctionne, batterie 90 %"), "iPhone 14 Plus"),
                         ["page", "éclair", "fiche", "alerte"])
        s = moteur.Scanner(self.base)
        with self.base.cnx() as db:
            db.execute("DELETE FROM annonces")
        ev = self.rejouer(s, "iPhone 14 Plus 128 Go", 99.0, self.fiche("iPhone 14 Plus 128 Go", 99.0, "bloqué icloud"), "iPhone 14 Plus")
        self.assertEqual(ev[:3], ["page", "éclair", "fiche"])
        self.assertIn("bloqué", ev[3][1])
        with self.base.cnx() as db:
            db.execute("DELETE FROM annonces")
        self.assertNotIn("éclair", self.rejouer(moteur.Scanner(self.base), "Iphone", 90.0, self.fiche("Iphone", 90.0), "iPhone 14 Plus"))  # titre trop vague

    def test_eclair_pc(self):
        s = moteur_pc.ScannerPC(self.base)
        with self.base.cnx() as db:
            db.execute("INSERT INTO pc (id, vu_le, titre, statut, fixe) VALUES (1, 0, 'vieux', 'vu', 0)")
        t = "Lenovo ThinkPad T14 i5-10310U 16 Go 512 Go SSD"
        self.assertEqual(self.rejouer(s, t, 60.0, self.fiche(t, 60.0, "Je vends mon PC portable avec chargeur, fonctionne parfaitement")), ["page", "éclair", "fiche", "alerte"])
        with self.base.cnx() as db:
            db.execute("DELETE FROM pc WHERE id=77")
        self.assertNotIn("éclair", self.rejouer(moteur_pc.ScannerPC(self.base), "Gaming setup", 130.0, self.fiche("Gaming setup", 130.0)))

    def test_messages_discord(self):
        """D'abord titre + lien, rien d'autre ; puis le même message est complété ou retiré."""
        import asyncio
        import discord
        import eclair
        journal = []

        class Message:
            async def edit(self, **k):
                journal.append(("modifié", k))

        class Cible:
            async def send(self, texte, **k):
                journal.append(("envoyé", texte, k))
                return Message()
        bot = types.SimpleNamespace(base=types.SimpleNamespace(get=lambda c: 5, abonnes=lambda: [{"user_id": 1}]), get_user=lambda i: Cible(), get_channel=lambda i: Cible())

        async def scenario():
            e = eclair.Eclairs(bot)
            e.lancer(42, "Samsung DDR5 16GB", "https://www.vinted.fr/items/42", 35.0, "ram_salon")
            self.assertTrue(await e.completer(42, discord.Embed(title="complet"), None))
            self.assertFalse(await e.completer(42, discord.Embed(title="complet"), None))  # une seule fois
            e.lancer(43, "x", "https://www.vinted.fr/items/43", 1.0, "ram_salon")
            await e.annuler(43, "déjà vendue")
        asyncio.run(scenario())
        self.assertEqual(journal[0][:2], ("envoyé", "⚡ **35 €** · **Samsung DDR5 16GB**\n<https://www.vinted.fr/items/42>"))
        self.assertEqual([b.custom_id for b in journal[0][2]["view"].children], ["autobuy:42", "autocop100:42"])  # préparer ou payer
        self.assertEqual([j[0] for j in journal], ["envoyé", "envoyé", "modifié", "modifié"] * 2)
        self.assertIsNone(journal[2][1]["content"])
        self.assertIn("déjà vendue", journal[6][1]["embed"].title)

    def test_gammes_ddr3(self):
        for t, d in (("G.Skill Ripjaws X 16Go", 3), ("2x8Gb DDR PCL3", 3), ("Corsair XMS3 8GB", 3), ("G.Skill Ripjaws V 16Go DDR4 3200", 4), ("Kingston HyperX Fury 8 Go DDR4", 4)):
            self.assertEqual(ram.lire_ram(t).type, d, t)

    def test_file_prioritaire(self):
        # Les premières pages attendent que la demande prioritaire soit dans la file : aucun chronomètre à respecter.
        ordre, vraie, portail = [], vinted._lire_page, threading.Event()
        def lente(url):
            ordre.append(url)
            portail.wait(5)
            return url
        vinted._lire_page = lente
        try:
            fils = [threading.Thread(target=vinted.telecharger, args=(f"iphone{i}",)) for i in range(4)]
            for f in fils:
                f.start()
                time.sleep(0.01)
            fils.append(threading.Thread(target=vinted.telecharger, args=("ram", True)))
            fils[-1].start()
            time.sleep(0.3)
            portail.set()
            for f in fils:
                f.join(5)
        finally:
            vinted._lire_page = vraie
        self.assertEqual(len(ordre), 5)
        self.assertLessEqual(ordre.index("ram"), 2)

    def test_adresses_qui_tournent(self):
        u = "https://www.vinted.fr/catalog/3603-ram-units?order=newest_first&price_from=5&test=1"
        vues = [vinted.a_jour(u) for _ in range(vinted.VARIANTES)]
        self.assertEqual(len(set(vues)), vinted.VARIANTES)          # jamais deux fois la même en moins de 2 min 30
        self.assertEqual(vinted.a_jour(u), vues[0])                 # ensuite, la plus ancienne
        self.assertEqual(vinted.a_jour(u + "&price_to=50"), u + "&price_to=50")
        self.assertGreaterEqual(self.base.get("ram_intervalle") * vinted.VARIANTES, vinted.COPIE)

    def test_rythme_apres_freinage(self):
        import discord_bot
        b = types.SimpleNamespace(base=self.base)
        self.assertEqual(discord_bot.ChasseurBot.rythme(b, "ram_intervalle"), 25)
        self.base.interne("ralenti", time.time() + 60)
        self.assertEqual(discord_bot.ChasseurBot.rythme(b, "ram_intervalle"), 50)


if __name__ == "__main__":
    unittest.main(verbosity=1)
