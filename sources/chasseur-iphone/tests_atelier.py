"""Tests sur base jetable, aucune requête externe."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import discord
from aiohttp import web
from playwright.async_api import async_playwright

import brouillons
import crm_flux
import crm_local
import crm_stock as stock
import expert_discord
import expert_mobile as expert
import moteur
import ventes


class Tests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        dossier = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(
            patch.object(brouillons, "DOSSIER", Path(dossier) / "Brouillons")
        )
        self.base = moteur.Base(moteur.charger_config(), Path(dossier) / "test.db")
        stock.preparer(self.base)
        ventes.preparer(self.base)
        self.f = {
            "modele": "iPhone 13",
            "achat": 80,
            "port": 5,
            "protection": 4.70,
            "pieces": 60,
            "cible": 190,
            "objectif": 40,
            "reserve": 15,
            "frais": 2,
        }

    def test_marge(self):
        c = expert.calcul(self.f)
        self.assertEqual((c["cout"], c["marge"], c["maximum"]), (151.70, 23.30, 64.09))
        # Au plafond, l'objectif est atteint au centime près, protection recalculée comprise.
        p = c["maximum"]
        au_plafond = dict(
            self.f, achat=p, protection=expert.protection(expert.montant(p)) / 100
        )
        self.assertAlmostEqual(expert.calcul(au_plafond)["marge"], 40, delta=0.011)
        # Achat en main propre : pas de protection, donc un plafond plus haut.
        c = expert.calcul(dict(self.f, protection=0))
        self.assertEqual(c["maximum"], 68)
        for valeur in ("Infinity", -1, 1e20):
            with self.assertRaises(ValueError):
                expert.montant(valeur)

    def test_expertise(self):
        d = dict.fromkeys(expert.CHAINE, "")
        d.update(
            modele="iPhone 13",
            stockage="128",
            prix="80",
            defauts="Écran cassé",
            pieces_estimees="5",
        )
        with patch("vinted.telecharger", side_effect=AssertionError):
            f, texte = expert.evaluer(self.base, d)
            self.assertEqual(f["pieces"], 60)
            self.assertIn("iPhone 13", texte)
            d["prix"] = ""
            self.assertNotIn("plafond pour", expert.evaluer(self.base, d)[1])
        self.assertGreaterEqual(len(expert.catalogue(self.base)), 20)
        self.assertTrue(any(x["modele"] == "iPhone 16" for x in expert.ecrans()))

    def test_workflow(self):
        b = self.base
        for _ in range(2):
            stock.sauver(b, 5, self.f, "expert1")
        self.assertEqual(len(stock.liste(b, 5)), 1)
        self.assertEqual(len(b.suivi(5)), 0)
        self.assertFalse(stock.liste(b, 7))
        piste = stock.liste(b, 5)[0]
        stock.sauver(b, 5, dict(piste, statut="À réparer"))
        self.assertEqual(len(b.suivi(5)), 1)
        with self.assertRaises(ValueError):
            stock.sauver(b, 5, piste)
        r = stock.liste(b, 5)[0]
        stock.sauver(b, 5, dict(r, statut="Vendu", vente=198))
        self.assertEqual(stock.liste(b, 5)[0]["calcul"]["realise"], 46.3)
        self.assertAlmostEqual(b.bilan(5)["benefice"], 46.3)

    def test_regressions(self):
        d = dict.fromkeys(expert.CHAINE, "")
        d.update(
            modele="iPhone 16e", prix="10", pieces_estimees="5", revente_estimee="400"
        )
        self.assertNotIn("plafond pour", expert.evaluer(self.base, d)[1])
        d.update(modele="iPhone 14 Pro", defauts="Écran noir")
        f, t = expert.evaluer(self.base, d)
        self.assertNotIn("plafond pour", t)
        self.assertEqual(f["objectif"], 90)
        b = self.base
        for _ in range(2):
            stock.sauver(
                b, 5, dict(self.f, boost=10, statut="À vendre", nonce="1" * 32)
            )
        self.assertEqual(len(b.suivi(5)), 1)
        old = stock.liste(b, 5)[0]
        with b.cnx() as db:
            sid = db.execute("select id from suivi").fetchone()[0]
        b.vendre(5, sid, 200, 0)
        self.assertEqual(stock.liste(b, 5)[0]["calcul"]["realise"], 40.30)
        with self.assertRaises(ValueError):
            stock.sauver(b, 5, dict(old, statut="Vendu", vente=90))
        self.assertAlmostEqual(b.bilan(5)["benefice"], 40.30)
        stock.supprimer(b, 5, stock.liste(b, 5)[0])
        self.assertEqual(stock.liste(b, 5), [])
        self.assertFalse(crm_flux.donnees(b, 5)["journal"])

    def test_import_ecran(self):
        a = {"modele": "iPhone 13", "titre": "iPhone 13 128 Go écran cassé"}
        crm_flux.diagnostic_archive(self.base, a, {})
        self.assertEqual(a["pieces"], 60)
        self.assertEqual(a["ecran_inclus"], 60)

    def test_remboursements(self):
        b = self.base
        stock.sauver(
            b,
            5,
            dict(self.f, statut="Vendu", vente=200, remboursement=15, recu_vendeur=20),
        )
        r = stock.liste(b, 5)[0]
        self.assertAlmostEqual(r["calcul"]["realise"], 53.3)
        self.assertAlmostEqual(b.bilan(5)["benefice"], 53.3)
        stock.sauver(b, 5, dict(r, statut="À vendre", retour=True))
        nouveau = stock.liste(b, 5)[0]
        self.assertIsNone(nouveau["vente"])
        self.assertEqual(nouveau["calcul"]["cout"], 131.70)
        self.assertEqual(nouveau["statut"], "À vendre")
        self.assertEqual(b.bilan(5)["benefice"], 0)

    def test_edition_pendant_couverture(self):
        import os

        ref = "2412"
        photo = Path(__file__).with_name("icone_serveur.png").read_bytes()
        brouillons.creer(ref, [photo])
        rep = brouillons.chemin(ref)
        f = dict(
            brouillons.lire(ref),
            statut="à relire",
            titre="Avant",
            description="Test",
            prix="10",
            couverture="en attente",
        )
        brouillons.enregistrer(rep, f)

        def attendre(*args, **kwargs):
            brouillons.enregistrer(rep, dict(f, titre="Après", prix="25"))
            dest = brouillons.DOSSIER / "generated_images" / "nouvelle.png"
            dest.parent.mkdir()
            dest.write_bytes(photo)
            return {"chemin": str(dest)}

        with (
            patch.dict(os.environ, {"CODEX_HOME": str(brouillons.DOSSIER)}),
            patch.object(brouillons, "demander", side_effect=attendre),
        ):
            brouillons.generer_couverture(ref)
        self.assertEqual(brouillons.lire(ref)["titre"], "Après")
        self.assertEqual(brouillons.lire(ref)["prix"], "25")

    def test_lot(self):
        b = self.base
        ident = b.ajouter_achat(5, "Lot test", 100, quantite=5)
        d = {"id": "s" + str(ident), "n": 2, "avant": 5, "prix": 70, "frais": 3}
        with self.assertRaises(ValueError):
            stock.vendre_lot(b, 6, d)
        stock.vendre_lot(b, 5, d)
        with self.assertRaises(ValueError):
            stock.vendre_lot(b, 5, d)
        self.assertEqual(b.bilan(5)["investi_stock"], 60)
        self.assertEqual(b.bilan(5)["benefice"], 27)

    async def test_discord(self):
        c = discord.Client(intents=discord.Intents.none())
        c.tree = discord.app_commands.CommandTree(c)
        c.base = self.base
        expert_discord.commandes(c)
        self.assertIsNotNone(c.tree.get_command("expert"))
        self.assertEqual(len(expert_discord.Analyse().to_dict()["components"]), 2)
        c.proprietaire_id = 1
        self.base.interne(expert_discord.CLE, "2")
        salon = SimpleNamespace(
            id=2,
            guild=SimpleNamespace(default_role=0),
            permissions_for=lambda r: SimpleNamespace(view_channel=False),
        )
        self.assertTrue(expert_discord.autorise(c, SimpleNamespace(id=1), salon))
        self.assertFalse(expert_discord.autorise(c, SimpleNamespace(id=4), salon))

    async def test_interface(self):
        import os
        import socket

        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        runner = web.AppRunner(crm_local.application(self.base, 5, port))
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        await web.SockSite(runner, sock).start()
        url = f"http://127.0.0.1:{port}"
        self.base.ajouter_achat(5, "Lot RAM", 100, quantite=5)
        ref = "1234567890123456789"
        brouillons.creer(
            ref, [Path(__file__).with_name("icone_serveur.png").read_bytes()]
        )
        brouillons.enregistrer(
            brouillons.chemin(ref),
            dict(
                brouillons.lire(ref),
                statut="à relire",
                titre="Article",
                description="Test",
                prix="40",
            ),
        )
        erreurs = []
        async with async_playwright() as pw:
            nav = await pw.chromium.launch(channel="chrome", headless=True)
            page = await nav.new_page(viewport={"width": 1360, "height": 850})
            page.on("pageerror", lambda e: erreurs.append(str(e)))
            page.set_default_timeout(4000)
            self.assertEqual(
                (await page.request.post(url + "/fiche", data={})).status, 403
            )
            await page.goto(url)
            await page.wait_for_selector(".hero")
            if os.getenv("CRM_APERCU"):
                await page.screenshot(path=os.getenv("CRM_APERCU"))
            await page.click("#new")
            await page.fill("[name=modele]", "iPhone 13")
            await page.fill("[name=achat]", "85")
            await page.set_input_files(
                "#photos", Path(__file__).with_name("icone_serveur.png")
            )
            await page.select_option("[name=statut]", "À réparer")
            await page.click("#save")
            await page.get_by_text("iPhone 13", exact=False).first.wait_for()
            await page.locator("tr[data-id]").first.click()
            await page.wait_for_function(
                "document.querySelector('#galerie img')?.naturalWidth > 0"
            )
            await page.keyboard.press("Escape")
            for tab in [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 0]:
                await page.click(f"nav [data-tab='{tab}']")
                if await page.locator("[data-draft]").count():
                    await page.locator("[data-draft]").first.click()
                    await page.fill("#draftform [name=titre]", "Test local")
                    await page.click("#sauveDraft")
                    await page.wait_for_selector("#draft", state="hidden")
                    self.assertEqual(brouillons.lire(ref)["titre"], "Test local")
                if tab == 3:
                    await page.locator("button[data-part]").first.click()
                    self.assertTrue(float(await page.input_value("[name=pieces]")) > 0)
                    await page.keyboard.press("Escape")
                if tab == 1:
                    await page.get_by_role("button", name="Vendre").click()
                    await page.fill("#venteLot [name=prix]", "42")
                    await page.click("#venteLot button.primary")
                    await page.get_by_text("4 unités", exact=False).first.wait_for()
            await page.set_viewport_size({"width": 390, "height": 840})
            self.assertTrue(
                await page.evaluate("document.body.scrollWidth <= innerWidth")
            )
            self.assertFalse(erreurs, erreurs)
            await nav.close()
