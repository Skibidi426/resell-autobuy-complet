"""C8 · Reproductions hors ligne sur des annonces et une base jetables."""

import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import eclair
import moteur
import moteur_pc
import moteur_ram
import moteur_ssd
import nego
import nego_envoi
import nego_ia
import nego_x2
import ram
import ssd
import ventes
import vinted
from expert_mobile import montant


RAM = "RAM DDR5 2x16 Go DIMM"
SSD = "SSD Samsung NVMe 1 To"
PC = "PC portable Dell Latitude i5-10310U 8 Go SSD 256 Go"
DEBUT = '<html><script src="/_next/static/site.js"></script><script type="application/ld+json">'


def page(titre, prix, description="", vendue=False):
    produit = {"@type": "Product", "name": titre, "description": description,
               "offers": {"price": prix, "priceCurrency": "EUR",
                          "availability": "https://schema.org/" + ("OutOfStock" if vendue else "InStock")}}
    return (DEBUT + json.dumps(produit) + '</script><script>{"is_closed":'
            + json.dumps(vendue) + "}</script></html>")


def fiche(titre, prix, description=""):
    return vinted.Fiche(titre, description, "", prix, True, False, "alice", 12, 4.9, etat="Bon état")


class Socle(unittest.TestCase):
    def setUp(self):
        dossier = Path(self.enterContext(tempfile.TemporaryDirectory()))
        defauts = {cle: valeur for cle, (_, valeur) in moteur.REGLAGES.items()}
        config = moteur.Config("", set(), defauts, {}, {}, [], {})
        self.base = moteur.Base(config, dossier / "essai.db")
        for module in (ventes, moteur_ram, moteur_ssd, moteur_pc):
            module.preparer(self.base)
        self.telecharger = self.enterContext(patch.object(vinted, "telecharger", return_value=""))
        self.enterContext(patch.object(vinted, "garder_blocage"))

    def evaluer(self, calcul, titre, description="", prix=40):
        return calcul(self.base, annonce_id=42, titre=titre, url="fictive", image="", prix=prix,
                      total=prix + vinted.frais_protection(prix), etat="Bon état",
                      fiche=fiche(titre, prix, description))

    def relire(self, lecteur, table, titre, prix, contenu):
        annonce = vinted.Annonce(42, titre, "fictive", "", prix, prix + vinted.frais_protection(prix),
                                 "Bon état", "")
        with self.base.cnx() as db:
            lecteur.enregistrer(db, annonce)
            ligne = db.execute(f"SELECT * FROM {table} WHERE id=42").fetchone()
        self.telecharger.return_value = contenu
        return lecteur._analyser(ligne)


class Negociation(Socle):
    def verifier(self, famille, titre, prix, budget):
        self.telecharger.return_value = page(titre, prix)
        return nego.verifier(self.base, famille, 42, titre, "fictive", budget)

    def test_port_du_pc(self):
        offre = self.verifier("pc", PC, 100, 89)
        if offre:
            total = nego_x2.cout(offre.offre, self.base.get("pc_port"))
            self.assertLessEqual(montant(total), montant(89))

    def test_maximum_tout_compris(self):
        offre = self.verifier("ram", RAM, 100, 90)
        if offre:
            total = nego_x2.cout(offre.maximum, self.base.get("ram_port"))
            self.assertLessEqual(montant(total), montant(90))

    def test_pc_sans_processeur_identifie(self):
        self.assertIsNone(self.verifier("pc", "Dell XPS 13", 150, 200))

    def test_fiche_tronquee(self):
        nego.preparer(self.base)
        with self.base.cnx() as db:
            db.execute("INSERT INTO nego(id,vu_le,statut,message) VALUES (42,?,'ouverte',7)", (time.time(),))
        self.telecharger.return_value = DEBUT + '{"@type":"Product","offers":'
        with patch.object(nego.time, "sleep"):
            self.assertEqual(nego.fermees(self.base), [])


class Messagerie(Socle):
    def setUp(self):
        super().setUp()
        self.base.set("plafond_achat", 100)
        nego_x2.preparer(self.base)
        self.offre = nego_x2.evaluer(self.base, 42, fiche("RAM DDR4 2x16 Go DIMM", 58))
        nego_x2.reserver(self.base, self.offre)
        self.messages = []
        self.clics = []

    async def simuler(self, prix, modele, plafond=None):
        etat = nego_x2.etat(self.base, 42)
        champ = AsyncMock()
        champ.evaluate.side_effect = lambda _: champ.fill.call_args.args[0] if champ.fill.called else ""

        async def cliquer(trial=False, **options):
            if not trial:
                texte = champ.fill.call_args.args[0]
                self.clics.append(texte)
                self.messages.append(texte)

        def decider(donnees):
            if plafond is not None:
                nego_x2.modifier(self.base, 42, etat["statut"], plafond=plafond)
            return {"action": "offre", "euros": prix, "message": modele}

        fil = Mock()
        fil.get_by_role.return_value.click = cliquer
        fil.get_by_text.return_value.first.wait_for = AsyncMock()
        with (patch.object(nego_envoi, "actif", return_value=True),
              patch.object(nego_envoi.autocop, "session", return_value="connecte"),
              patch.object(nego_envoi, "zone", return_value=champ),
              patch.object(nego_envoi, "historique", side_effect=lambda *args: self.messages.copy()),
              patch.object(nego_envoi.nego_ia, "decider", side_effect=decider)):
            try:
                await nego_envoi.negocier(SimpleNamespace(base=self.base), fil, self.offre, etat, "fil fictif")
            except ValueError:
                pass  # Une décision rejetée par le validateur ne doit produire aucun clic.

    def test_plafond_abaisse_pendant_la_decision(self):
        asyncio.run(self.simuler(42, "Bonjour, {prix} pour le kit ?", plafond=39))
        self.assertEqual(self.clics, [])

    def test_offre_par_barrette(self):
        asyncio.run(self.simuler(38, "Bonjour, je propose {prix} par barrette pour les deux."))
        self.assertEqual(self.clics, [])

    def test_prix_unitaire_dans_six_langues(self):
        def accepte(texte):
            try:
                return bool(nego_ia.valider({"action": "offre", "euros": 40, "message": texte}, 35, 43, 0, ""))
            except ValueError:
                return False

        for texte in ("Bonjour, {prix} la barrette ?", "Bonjour, {prix} l’unité ?", "Hi, {prix} each?", "Hallo, {prix} pro Riegel?", "Ciao, {prix} ciascuna?", "Hola, ¿{prix} cada una?", "Hallo, {prix} per stuk?"):
            self.assertFalse(accepte(texte), texte)
        for texte in ("Bonjour, {prix} pour les deux barrettes vous irait ?", "Hi, would you take {prix} for the kit?", "Hallo, wären {prix} für das Kit okay?", "Ciao, accetteresti {prix} per il kit?"):
            self.assertTrue(accepte(texte), texte)

    def test_offre_deja_ecrite_dans_le_fil(self):
        debut = "Bonjour, 38 € pour le kit ?"
        nego_x2.modifier(self.base, 42, "attente", message=debut, tour=1, derniere=38)
        self.messages = [debut, "Je peux faire 48 €.", "Je propose 42 € pour le kit."]
        asyncio.run(self.simuler(42, "Je propose {prix} pour le kit."))
        self.assertEqual(self.clics, [])


class Materiel(Socle):
    def test_capacite_du_kit(self):
        ev = self.evaluer(moteur_ram.evaluer_ram, "Kit de 16 Go DDR5 DIMM")
        self.assertEqual(ev.ram.total, 16)

    def test_capacite_du_remplacement(self):
        ev = self.evaluer(moteur_ram.evaluer_ram, "RAM DDR5 8 Go DIMM", "Je passe à 64 Go au total.")
        self.assertEqual(ev.ram.total, 8)

    def offre_kit(self, description):
        self.base.set("plafond_achat", 120)
        return nego_x2.evaluer(self.base, 42, fiche(RAM, 168, description))

    def test_emballage_seul(self):
        self.assertIsNone(self.offre_kit("Je vends la boîte vide sans les barrettes."))

    def test_barrettes_non_detectees(self):
        self.assertIsNone(self.offre_kit("Elles ne sont plus détectées par le BIOS."))

    def test_memtest_sans_erreur(self):
        ev = self.evaluer(moteur_ram.evaluer_ram, RAM, "Testées, 0 erreur sur MemTest86.")
        self.assertFalse(ev.exclue)

    def test_prix_illisible(self):
        """Aucune alerte sur l'ancien prix : la page est relue au tour suivant, trois fois au plus."""
        with self.assertRaisesRegex(vinted.PageEnErreur, "prix illisible") as erreur:
            self.relire(moteur_ram.ScannerRam(self.base), "ram", RAM, 40, page(RAM, "?"))
        self.assertTrue(vinted.une_seule_annonce(erreur.exception))

    def test_titre_pc_actualise(self):
        ev = self.relire(moteur_pc.ScannerPC(self.base), "pc", PC, 80, page(PC + " pour pièces", 80))
        self.assertIsNone(ev)

    def disque(self, titre=SSD, description="", prix=40):
        with self.base.cnx() as db:
            db.executemany("INSERT INTO ssd(id,vu_le,classe,norme,statut) VALUES (?,?,'nvme 1000',120,'vu')",
                           [(i, time.time()) for i in range(moteur_ssd.APPRIS_MIN)])
        return self.evaluer(moteur_ssd.evaluer_ssd, titre, description, prix)

    def test_voies_pci_express(self):
        ev = self.disque(SSD + " PCI Express x4", prix=120)
        self.assertEqual(ev.ssd.nb, 1)

    def test_disque_vendu_individuellement(self):
        ev = self.disque(SSD + " - lot de 4", "Prix par disque, un seul SSD inclus.", 120)
        self.assertTrue(isinstance(ev, str) or ev.exclue or ev.ssd.nb == 1, ev)

    def test_sante_nulle(self):
        ev = self.disque(description="Santé 0 %.")
        self.assertTrue(isinstance(ev, str) or ev.exclue, ev)

    def test_ecriture_impossible(self):
        ev = self.disque(description="Impossible d'écrire sur le disque.")
        self.assertTrue(isinstance(ev, str) or ev.exclue, ev)


    def test_phrases_voisines(self):
        """Les mêmes règles, dans l'autre sens : une annonce saine ne doit pas être perdue ni mal comptée."""
        for titre, texte, attendu in (("RAM DDR4 16 Go", "Kit de 2 barrettes de 8 Go", (16, 2)), ("Lot de 4 barrettes 8 Go DDR4", "", (32, 4)),
                                      ("RAM DDR4 2x8 Go", "Vendue suite passage à 64 Go", (16, 2)), ("RAM DDR4 2x8 Go", "Montées en 2x8 Go dans mon PC", (16, 2)),
                                      ("RAM DDR4", "2x16 Go. Je suis passé à 2x32 Go", (32, 2))):
            lue = ram.lire_ram(titre, texte)
            self.assertEqual((lue.total, lue.nb), attendu, titre + texte)
        for texte in ("Boîte d'origine fournie", "Vendue sans la boîte", "Aucune erreur sous memtest", "Elles sont bien reconnues"):
            self.assertFalse(ram.pas_de_la_ram(RAM, texte) or ram.diagnostiquer_ram(texte).risques, texte)
        for texte in ("Mon PC ne les reconnaît pas", "Elle n'est plus détectée", "10 erreurs sur memtest"):
            self.assertTrue(ram.diagnostiquer_ram(texte).risques, texte)
        for titre, texte, attendu in (("Lot de 2 SSD Samsung 1 To", "chacun 1 To", 2), ("Lot de 2 SSD Samsung 1 To", "30 € chacun", 1), (SSD, "0 % d'usure", 1)):
            self.assertEqual(ssd.lire_ssd(titre, texte).nb, attendu, texte)
        for texte in ("Livré sans boîte", "Lecture et écriture 3500 Mo/s", "vitesse d'écriture impossible à battre"):
            self.assertFalse(ssd.pas_un_ssd(SSD, texte) or ssd.diagnostiquer_ssd(texte).risques, texte)


class Apprentissage(Socle):
    def prix_apres_controle(self, contenu):
        annonce = dict(type="ssd", classe="nvme 1000", titre=SSD, url="fictive",
                       id=42, prix=80, norme=80, vu_le=time.time() - ventes.JOUR)
        # Une vente non comparable suffirait à franchir le seuil de confiance.
        for i in range(ventes.FIABLE - 1):
            prix = 60 if i % 2 == 0 else 100
            ventes.noter(self.base, dict(annonce, id=i, prix=prix, norme=prix), "vendue")
        self.telecharger.return_value = contenu
        with patch.object(ventes, "a_controler", return_value=annonce):
            ventes.un_controle(self.base)
        return ventes.prix_vendu(self.base, "ssd", "nvme 1000")

    def test_vente_devenue_un_lot(self):
        prix = self.prix_apres_controle(page(SSD + " - lot de 3", 210, vendue=True))
        if prix is not None:
            self.assertLessEqual(montant(prix), montant(70 * ventes.NEGO))

    def test_vente_disque_en_panne(self):
        contenu = page(SSD, 80, "En panne, vendu pour pièces.", vendue=True)
        self.assertIsNone(self.prix_apres_controle(contenu))

    def test_vente_prix_fictif(self):
        contenu = page(SSD, 200, "Ne pas acheter, prix fictif.", vendue=True)
        self.assertIsNone(self.prix_apres_controle(contenu))


class Pages(unittest.TestCase):
    def test_blocage_avec_balise(self):
        contenu = "<html><h1><span>Ta session a été bloquée</span></h1></html>"
        self.assertTrue(vinted.blocage_explicite(contenu))

    def test_montant_dans_le_titre(self):
        contenu = ('<html><img data-testid="product-item-id-42--image--img" '
                   'alt="RAM DDR5, 15 €, marque: Crucial, état: Très bon état, 120.00 €, 126.70 €"></html>')
        with patch.multiple(vinted, _vides={}, _erreurs=0), patch.object(vinted, "garder_blocage"):
            annonces = vinted.lire_recherche(contenu)
        self.assertEqual([(montant(a.prix), montant(a.total)) for a in annonces], [(12000, 12670)])


class Eclairs(unittest.TestCase):
    def setUp(self):
        self.salon = AsyncMock()
        bot = Mock()
        bot.lecture = None
        bot.base.abonnes.return_value = []
        bot.base.get.return_value = 7
        bot.get_channel.return_value = self.salon
        self.alertes = eclair.Eclairs(bot)
        self.enterContext(patch.object(eclair.autobuy, "SIMULATION", True))
        self.enterContext(patch.object(eclair, "bouton_achat"))
        self.enterContext(patch.object(eclair.toutes_discord, "garder"))

    def lancer(self):
        self.alertes.lancer(42, PC, "fictive", 80, "pc_salon")

    def test_doublon_pendant_la_mise_a_jour(self):
        async def scenario():
            self.salon.send.return_value.edit.side_effect = lambda **contenu: self.lancer()
            self.lancer()
            await self.alertes.completer(42, Mock(), None)
            await asyncio.gather(*self.alertes.taches.values())

        asyncio.run(scenario())
        self.assertEqual(self.salon.send.await_count, 1)

    def test_eclair_disparu_avant_confirmation(self):
        async def scenario():
            self.lancer()
            return await self.alertes.completer(42, Mock(), None)

        reponse = SimpleNamespace(status=404, reason="Message supprimé")
        self.salon.send.return_value.edit.side_effect = eclair.discord.NotFound(reponse, "Message supprimé")
        self.assertFalse(asyncio.run(scenario()))
