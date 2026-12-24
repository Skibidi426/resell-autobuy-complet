"""C9 · Contre-exemples hors ligne. Les socles C1, C7 et C8 isolent les données."""

import asyncio
import io
import json
import subprocess
import tempfile
import time
import unittest
import urllib.error
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from PIL import Image

import alarme
import analyse
import autocop
import brouillons
import brouillons_pc
import crm_conseil
import crm_lecture
import crm_stock
import discord_bot
import eclair
import expert_discord
import moteur_pc
import moteur_ram
import moteur_ssd
import nego
import nego_ia
import nego_suite
import nego_x2
import pc
import ram
import sauvegarde
import ssd
import tests_revue_codex as c1
import tests_revue2_codex as c7
import tests_revue3_codex as c8
import tri
import veille
import ventes_discord
from expert_mobile import montant


class Achats(c8.Socle):
    def test_fraction_du_kit(self):
        ev = self.evaluer(moteur_ram.evaluer_ram, "Kit RAM DDR5 32 Go 2x16 Go DIMM",
                          "Je vends 16 Go du kit. Fonctionne.")
        self.assertFalse(not isinstance(ev, str) and autocop.admissible(ev))

    def test_prix_par_module(self):
        self.base.set("plafond_achat", 120)
        offre = nego_x2.evaluer(self.base, 42, c8.fiche(c8.RAM, 168, "Prix par module"))
        self.assertIsNone(offre)

    def test_offre_piece(self):
        decision = dict(action="offre", euros=38, message="Bonjour, je propose {prix} pièce pour les deux.")
        try:
            action, _, texte = nego_ia.valider(decision, 38, 43, 0, "")
        except ValueError:
            return
        self.assertFalse(action == "offre" and "€ pièce" in texte, texte)

    def test_port_tour(self):
        titre = "PC fixe i5-10400 RAM 16 Go SSD 512 Go"
        self.telecharger.return_value = c8.page(titre, 100)
        offre = nego.verifier(self.base, "pc", 42, titre, "fictive", 95)
        if offre:
            total = nego_x2.cout(offre.maximum, self.base.get("pc_port_fixe"))
            self.assertLessEqual(montant(total), montant(95))

    def test_negocier_de_nouveau(self):
        nego.preparer(self.base)
        self.telecharger.return_value = c8.page(c8.RAM, 100)
        nego.proposer(self.base, "ram", 42)
        nego_suite.envoyee(self.base, 42)
        nego_suite.ecrire(self.base, 42, message=7)
        avant = nego_suite.lire(self.base, 42)
        nego.proposer(self.base, "ram", 42)
        apres = nego_suite.lire(self.base, 42)
        cles = ("etape", "derniere", "relance_le", "message")
        self.assertEqual([apres[k] for k in cles], [avant[k] for k in cles])

    def test_kit_ssd(self):
        ev = self.evaluer(moteur_ssd.evaluer_ssd, "Kit de 4 To SSD Samsung NVMe",
                          "Un SSD de 4 To avec son câble.")
        self.assertTrue(isinstance(ev, str) or ev.exclue or ev.ssd.nb == 1, ev)

    def test_usure_totale(self):
        ev = self.evaluer(moteur_ssd.evaluer_ssd, c8.SSD, "Usure 100 %")
        self.assertTrue(isinstance(ev, str) or ev.exclue, ev)

    def test_zero_secteur(self):
        ev = self.evaluer(moteur_ssd.evaluer_ssd, c8.SSD, "SMART : 0 secteur défectueux")
        self.assertFalse(ev.exclue)

    def test_batterie_dangereuse(self):
        ev = self.evaluer(partial(moteur_pc.evaluer_pc, modele_vinted=""), c8.PC,
                          "La batterie, gonflée, est à remplacer.", 80)
        self.assertTrue(isinstance(ev, str) or ev.exclue, ev)

    def test_vente_emballage(self):
        prix = c8.Apprentissage.prix_apres_controle(
            self, c8.page(c8.SSD, 200, "Boîte vide sans le SSD", vendue=True)
        )
        self.assertIsNone(prix)

    def test_barrettes_differentes(self):
        texte = ventes_discord.rediger(self.base, "RAM DDR5 8 Go + 16 Go DIMM")
        self.assertNotIn("2x12 Go", texte)

    def test_surchauffe(self):
        texte = ventes_discord.rediger(self.base, c8.PC + " en surchauffe, s'éteint tout seul")
        self.assertNotIn("**Prix**", texte)


class Corrections(c7.Socle):
    def test_eau_apres_et(self):
        ev = self.evaluer("Pas de chargeur et il a pris l'eau")
        self.assertTrue(ev.exclue, ev.marge)

    def test_compte_non_dissocie(self):
        self.base.set("ignorer_risques", False)
        ev = self.evaluer("Le compte Apple n'est pas dissocié")
        self.assertTrue(ev.exclue, ev.marge)

    def test_verification_apres_corruption(self):
        photo = self.brouillons / "42" / "photo.jpg"
        photo.parent.mkdir(parents=True)
        photo.write_bytes(b"photo A")
        archive = sauvegarde.sauvegarder()
        next((self.copies / "photos").glob("*.jpg")).write_bytes(b"photo B")
        with self.assertRaises(sauvegarde.Abimee):
            sauvegarde.verifier(archive)


class DiscordEtStock(c1.Socle):
    def interaction(self, membre=c1.MOI):
        client = Mock(base=self.base, proprietaire_id=c1.MOI)
        client.get_channel.return_value = None
        return SimpleNamespace(client=client, user=SimpleNamespace(id=membre), response=AsyncMock(), guild_id=1)

    def test_port_pris_pour_le_prix(self):
        texte = "iPhone 13 128 Go écran cassé\nLivraison 4 €\n160 €\navec protection acheteurs"
        reponse, fiche, doutes = expert_discord.lire_texte(self.base, c1.MOI, texte)
        self.assertTrue(doutes or montant(fiche["achat"]) == 15171, reponse)

    def test_achat_autre_membre(self):
        async def clic():
            i = self.interaction(8)
            await discord_bot.BoutonAnnonce("achete", 42).callback(i)
            if i.response.send_modal.called:
                formulaire = i.response.send_modal.call_args.args[0]
                formulaire.prix._value, formulaire.pieces._value = "85", "0"
                await formulaire.on_submit(i)

        with self.base.cnx() as db:
            db.execute("INSERT INTO annonces(id,vu_le,modele,prix,total,statut) VALUES (42,?,?,80,84.70,'alerte')",
                       (time.time(), c1.MODELE))
        asyncio.run(clic())
        self.assertEqual(self.base.annonce(42)["statut"], "alerte")

    def test_centimes_apres_euro(self):
        async def saisir():
            formulaire = discord_bot.ModalAchat(dict(calcul="", modele=c1.MODELE, stockage=128, total=85, id=42))
            formulaire.prix._value, formulaire.pieces._value = "85€50", "0"
            await formulaire.on_submit(self.interaction())

        asyncio.run(saisir())
        achats = self.base.suivi(c1.MOI)
        if achats:
            self.assertEqual(montant(achats[0]["prix_achat"]), 8550)

    def test_vente_rejouee(self):
        numero = self.base.ajouter_achat(c1.MOI, "Lot", 100, quantite=3)
        i = self.interaction()
        i.id = 123
        discord_bot.enregistrer_commandes(i.client)
        groupe = next(a.args[0] for a in i.client.tree.add_command.call_args_list if a.args[0].name == "suivi")
        vendre = groupe.get_command("vente").callback
        for _ in range(2):
            asyncio.run(vendre(i, numero, 60, quantite=1))
        vendues = [f for f in self.fiches() if f["statut"] == "Vendu"]
        self.assertEqual((len(vendues), montant(self.base.bilan(c1.MOI)["chiffre"])), (1, 6000))

    def test_alarme_un_abonne_injoignable(self):
        """Des messages privés fermés chez l'un ne privent pas les autres de l'alarme."""
        for numero in (1, 2, 3):
            self.base.abonner(numero, 0)
        prevenus = []

        def ouvrir(demande, timeout):
            corps = json.loads(demande.data)
            if corps.get("recipient_id") == "1":
                raise urllib.error.HTTPError(demande.full_url, 403, "Forbidden", {}, None)
            if "content" in corps:
                prevenus.append(demande.full_url.split("/")[-2])
            return io.BytesIO(json.dumps({"id": corps.get("recipient_id")}).encode())

        with patch.object(alarme.urllib.request, "urlopen", ouvrir):
            self.assertEqual(alarme.mp_discord(self.base, "Essai", "texte", "lien"), 2)
            self.assertEqual(prevenus, ["2", "3"])
        refus = Mock(side_effect=urllib.error.URLError("coupure"))
        with patch.object(alarme.urllib.request, "urlopen", refus), self.assertRaises(OSError):
            alarme.mp_discord(self.base, "Essai", "texte", "lien")

    def test_ecran_intact(self):
        f = dict(modele=c1.MODELE, travaux="Batterie remplacée, écran d'origine intact")
        self.assertNotIn("écran remplacé", crm_conseil.annonce(f)["titre"])

    def test_defaut_en_fin_de_notes(self):
        defaut = "La batterie gonfle."
        notes = "Détail. " * 375 + defaut
        saisie = SimpleNamespace(champs=[Mock(get=Mock(return_value=v)) for v in ("90", "", "", notes)],
                                 boost=Mock(get=Mock(return_value=False)))
        with patch.object(brouillons_pc.messagebox, "showwarning"):
            if not brouillons_pc.Formulaire.validate(saisie):
                return
        image = io.BytesIO()
        Image.new("RGB", (4, 4)).save(image, "PNG")
        choix, notes = saisie.result
        try:
            brouillons.creer("42", [image.getvalue()], notes, choix)
        except ValueError:
            return
        self.assertTrue(brouillons.lire("42")["notes"].endswith(defaut))


class Alertes(unittest.TestCase):
    def test_salon_manquant(self):
        async def scenario():
            bot = Mock(lecture=None)
            bot.base.get.return_value = 7
            bot.base.abonnes.return_value = [dict(user_id=8, seuil=20)]
            bot.get_user.return_value = AsyncMock()
            bot.get_channel.return_value = AsyncMock()
            bot.get_channel.return_value.send.side_effect = TimeoutError("Salon indisponible")
            alertes = eclair.Eclairs(bot)
            alertes.lancer(42, c8.PC, "fictive", 80, "pc_salon", 90)
            return await alertes.completer(42, Mock(), None)

        with (patch.object(eclair.autobuy, "SIMULATION", True), patch.object(eclair, "bouton_achat"),
              patch.object(eclair.toutes_discord, "garder")):
            self.assertFalse(asyncio.run(scenario()))

    def test_tri_icloud(self):
        ev = SimpleNamespace(titre="iPhone 13 bloqué iCloud", etat="Bon état",
                             fiche=SimpleNamespace(description="Envoi rapide et soigné dans un carton solide."))
        self.assertTrue(tri.trop_flou(ev))

    def test_neuf_mysteres(self):
        dossier = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with patch.multiple(veille, MYSTERES=dossier / "ram.jsonl", MYSTERES_VUS=dossier / "vus.txt"):
            debut = time.time() - 1800
            veille.MYSTERES.write_text("".join(json.dumps(dict(id=i, heure=debut + i)) + "\n"
                                               for i in range(9)), encoding="utf-8")
            vus = veille.mysteres() + veille.mysteres()
            self.assertCountEqual([a["id"] for a in vus], range(9))


class Interface(c1.Socle):
    def setUp(self):
        super().setUp()
        crm_stock.sauver(self.base, c1.MOI, dict(modele=c1.MODELE, statut="Piste", achat=60,
                                                cible=200, pieces_inconnues="oui"))
        fiche, = self.fiches()
        source = Path(__file__).with_name("atelier.js").read_text(encoding="utf-8")
        page = """
        globalThis.crypto ??= require('node:crypto');
        const champs = {};
        function champ(k) {
            return champs[k] ??= {value:'', parentNode:{style:{}}, elements:{namedItem:champ},
                insertAdjacentHTML(){}, addEventListener(){}, reset(){}, focus(){}, showModal(){}};
        }
        const document = {querySelector:champ, querySelectorAll:()=>[], addEventListener(){}};
        const window = {addEventListener(){}};
        function afficherControles(){} function demanderConseil(){}
        """
        scenario = """
        db={reglages:REGLAGES,modeles:[],ecrans:[],brouillons:[],etapes:['Piste']};
        historique=()=>{};
        const noms=['modele','statut','pieces_inconnues','controles',...Object.keys(couts)];
        form.elements=Object.assign(noms.map(name=>Object.assign(champ(name),{name})),{namedItem:champ});
        ouvrir(FICHE);
        console.log($('#simulation').innerHTML || $('#simulation').textContent);
        """.replace("FICHE", json.dumps(fiche))
        resultat = subprocess.run(["node", "-"], input=page + source + scenario, capture_output=True,
                                  text=True, encoding="utf-8", timeout=15, check=True,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.affichage = resultat.stdout

    def test_pieces_non_chiffrees(self):
        self.assertNotIn("Marge estimée", self.affichage)
        self.assertNotIn("Prix d’achat maximum", self.affichage)


class Voisins(unittest.TestCase):
    """Les phrases voisines : une correction ne doit ni laisser passer un défaut, ni écarter une annonce saine."""

    def test_negation_et_nouvelle_phrase(self):
        for texte, risque in {"Pas de chargeur et il a pris l'eau": True, "no charger and it has water damage": True,
                              "Pas de rayures et il n'a jamais pris l'eau": False, "n'a jamais pris l'eau et j'ai la facture": False}.items():
            self.assertEqual("Dégât des eaux" in analyse.diagnostiquer(texte).risques, risque, texte)
        self.assertIn("ecran", dict(analyse.diagnostiquer("jamais ouvert et l'écran est cassé").reparations))
        self.assertFalse(analyse.diagnostiquer("Le compte Apple est dissocié").bloque)
        self.assertTrue(analyse.diagnostiquer("compte Apple pas encore désassocié").bloque)

    def test_batterie_de_pc(self):
        portable = pc.lire_specs("Dell Latitude i5-10210U", "", "")
        for texte, risque in {"La batterie, gonflée, est à remplacer.": True, "batterie, pas gonflée": False,
                              "batterie, non gonflée": False, "batterie changée, gonfleur offert": False}.items():
            self.assertEqual(bool(pc.diagnostiquer_pc(texte, portable).risques), risque, texte)

    def test_disques(self):
        for titre, nb in {"Kit de 4 To SSD Samsung NVMe": 1, "Lot de 4 SSD Samsung 1 To NVMe": 4, "Kit de 2 SSD 500 Go": 2, "Lot de 2 To SSD": 1}.items():
            self.assertEqual(ssd.lire_ssd(titre).nb, nb, titre)
        for texte, panne in {"SMART : 0 secteur défectueux": False, "secteurs réalloués : 0": False, "0 bad sectors": False,
                             "10 secteurs défectueux": True, "secteurs réalloués : 12": True, "0 secteur défectueux mais il est HS": True}.items():
            self.assertEqual("En panne" in ssd.diagnostiquer_ssd(texte).risques, panne, texte)
        self.assertEqual([ssd.lire_ssd("SSD Samsung 1 To NVMe", x).sante for x in ("Usure 100 %", "usure 0 %", "5% used")], [0, 100, 95])

    def test_prix_a_l_unite(self):
        for texte, unite in {"Prix par module": True, "price per module": True, "38 € pièce": True, "prix pour les deux modules": False,
                             "2GB per module": False, "Prix total 80 euros": False}.items():
            self.assertEqual(bool(ram.diagnostiquer_ram(texte).prix_unitaire), unite, texte)
        self.assertEqual([ram.lire_ram(x).composition for x in ("RAM DDR5 8 Go + 16 Go DIMM", "DDR4 8+8 Go")], ["8 + 16 Go", ""])

    def test_kit_entier_ou_non(self):
        for titre, texte, oui in (("Kit RAM DDR5 32 Go 2x16 Go DIMM", "Kit de 2 barrettes de 16 Go, fonctionne parfaitement.", True),
                                  ("RAM DDR5 32 Go (16 Go x2) DIMM", "Fonctionne parfaitement.", True),
                                  ("RAM DDR5 32 Go 2x16 DIMM", "16 Go seulement, fonctionne", False)):
            self.assertEqual(autocop.conforme(titre, texte, "Très bon état"), oui, texte)

    def test_prix_d_une_page(self):
        for texte, attendu in {"52,00 €\n55,30 €\nInclut la Protection acheteurs": (52.0, True), "120 €": (120.0, True),
                               "160 €\nIncl. protection acheteurs\nPort 3 €": (151.71, True),
                               "Prix neuf 900 €\n84,70 € avec protection": (80.0, False)}.items():
            self.assertEqual(crm_lecture.lire_prix(texte), attendu, texte)

    def test_ecran_remplace(self):
        for texte, change in {"écran d'origine remplacé": True, "écran remplacé, fonctionne": True, "batterie, écran": True,
                              "écran nickel": False, "écran non remplacé": False}.items():
            self.assertEqual(bool(crm_conseil.ecran_change(texte)), change, texte)

    def test_montants_tapes(self):
        for texte, valeur in {"85": 85, "85,50 €": 85.5, "85€50": 85.5, "1 200": 1200, "": 0, "85 euros": 85}.items():
            self.assertEqual(discord_bot.nombre(texte), valeur, texte)
        for texte in ("-5", "1e3", "nan", "85,505", "€85"):
            self.assertRaises(ValueError, discord_bot.nombre, texte)


class FauxPrix(c8.Socle):
    """« Prix fictif, faites une offre » : ce prix ne doit rien apprendre au bot."""

    def test_hors_du_marche(self):
        for lecteur, table, titre, prix in ((moteur_ram.ScannerRam(self.base), "ram", "RAM DDR4 16 Go 2x8 Go DIMM Corsair", 40),
                                            (moteur_ssd.ScannerSsd(self.base), "ssd", "SSD Samsung 970 EVO 1 To NVMe", 60),
                                            (moteur_pc.ScannerPC(self.base), "pc", "Dell Latitude 5400 i5-8265U 16 Go 256 Go SSD", 90)):
            for texte, compte in (("Fonctionne très bien", 0), ("Fonctionne très bien. Prix fictif, faites une offre", 1)):
                with self.subTest(table=table, texte=texte):
                    with self.base.cnx() as db:
                        db.execute(f"DELETE FROM {table}")
                    self.relire(lecteur, table, titre, prix, c8.page(titre, prix, texte))
                    with self.base.cnx() as db:
                        self.assertEqual(db.execute(f"SELECT abime FROM {table}").fetchone()[0], compte)


class Revente(c8.Socle):
    """Une pièce de PC à changer est écrite dans l'annonce et retirée du prix conseillé."""

    def test_un_defaut_baisse_le_prix(self):
        v = ventes_discord
        objet = "Thinkpad T480 i5-8350U 16 Go 256 Go"
        sain, use, seul = v.chiffrer(self.base, objet), v.chiffrer(self.base, objet + " batterie faible"), v.chiffrer(self.base, objet + " sans chargeur")
        self.assertAlmostEqual(sain[3] - use[3], moteur_pc.cout(self.base, "batterie"))
        self.assertAlmostEqual(sain[3] - seul[3], moteur_pc.cout(self.base, "chargeur"))
        texte = v.rediger(self.base, objet + " batterie faible")
        self.assertIn("batterie à remplacer", texte)
        self.assertNotIn("tient environ", texte)
        self.assertIn("Vendu sans chargeur", v.rediger(self.base, objet + " sans chargeur"))
        self.assertIn("pour pièces", v.rediger(self.base, objet + " écran cassé, batterie HS, clavier HS, sans chargeur, charnière cassée"))
        self.assertTrue(v.rediger(self.base, objet + " surchauffe et s'éteint").startswith("⛔"))
