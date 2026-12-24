"""Simulation isolée, photos locales et messagerie HTML hors connexion."""

import time
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from playwright.async_api import async_playwright

import moteur
import moteur_ram
import nego
import nego_envoi as envoi
import nego_ia
import nego_x2 as x
import ram
import vinted


class TestsX2(IsolatedAsyncioTestCase):
    def setUp(self):
        dossier = TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        base = self.base = moteur.Base(
            moteur.charger_config(), Path(dossier.name) / "test.db"
        )
        moteur_ram.preparer(base)
        nego.preparer(base)
        x.preparer(base)
        base.set("ram_port", 3.5)
        base.set("plafond_achat", 100)
        base.set("nego_budget", 100)
        self.bot = NS(base=base, bloque_jusqua=0)
        self.enterContext(
            patch.object(
                vinted, "telecharger", side_effect=AssertionError("réseau interdit")
            )
        )

    def test_plage(self):
        for heure in [6, 9, 13, 18, 19, 23]:
            date = datetime(2026, 1, 1, heure, 51)
            for _ in range(50):
                t = x.prochain(date)
                self.assertTrue(t > date and 9 <= t.hour < 19)
                if heure in (9, 13):
                    self.assertTrue(1020 <= (t - date).total_seconds() <= 2340)
        date = datetime(2026, 1, 1, 12)
        self.assertFalse(x.echeance(self.base, date))
        suivant = datetime.fromtimestamp(float(self.base.interne("nego_x2_prochain")))
        self.assertTrue(x.echeance(self.base, suivant))
        self.assertFalse(x.echeance(self.base, suivant))
        self.assertFalse(x.echeance(self.base, datetime(2026, 1, 1, 19)))

    def test_plafond(self):
        self.assertEqual(x.calculer(100, 58, 3.5, 100), (38, 43))
        for prix in range(1, 151):
            for port in [0, 3.5, 9]:
                offre = x.calculer(100, prix, port, 48)
                if offre:
                    self.assertGreater(x.cout(prix, port), 50)
                    self.assertLessEqual(x.cout(offre[1], port), 48)
                    self.assertGreaterEqual(offre[0] * 100, prix * 65)
                    self.assertLessEqual(offre[0], offre[1])
        for prix in [0, 30, 90]:
            self.assertIsNone(x.calculer(100, prix, 3.5, 100))

    def test_cibles(self):
        for titre in ("DDR4 2x8 Go", "DDR5 2x32 Go", "DDR4 4x8 Go"):
            self.assertTrue(x.eligible(ram.lire_ram(titre)))
        for titre in ("DDR3 2x8 Go", "DDR5 1x16 Go", "DDR5 32Go"):
            self.assertFalse(x.eligible(ram.lire_ram(titre)))
        with self.base.cnx() as db:
            db.execute(
                "INSERT INTO ram(id,vu_le,titre,prix,classe) VALUES(1,?,'Kit DDR5 2x32 Go Corsair',58,'x')",
                (time.time() - 18000,),
            )
        with patch.object(moteur_ram, "estimer", return_value=(100, "test", [])):
            self.assertEqual(x.choisir(self.base), 1)
            fiche = vinted.Fiche(
                "Kit DDR5 2x32 Go Corsair",
                "Bon état",
                "",
                "",
                True,
                False,
                vendeur="test",
                avis=12,
                note=5,
            )
            fiche.prix = 58
            n = x.evaluer(self.base, 1, fiche)
            self.assertEqual(n.maximum, 43)
            self.assertTrue(x.reserver(self.base, n))
            self.assertFalse(x.reserver(self.base, n))
            self.assertIsNone(x.choisir(self.base))
            fiche.reserve = True
            self.assertIsNone(x.evaluer(self.base, 1, fiche))

    def test_validation(self):
        for prix, texte in [
            (44, "Bonjour {prix} ?"),
            (40, "Envoyez {prix} via paypal"),
            (40, "Je donne 80 €"),
            (39, "Bonjour {prix} ?"),
        ]:
            with self.assertRaises(ValueError):
                nego_ia.valider(
                    {"action": "offre", "euros": prix, "message": texte}, 38, 43, 39, ""
                )
        self.assertEqual(
            nego_ia.valider({"action": "fin"}, 38, 43, 39, "Non merci")[0], "fin"
        )

    async def test_messages(self):
        n = NS(
            id=55,
            fiche=NS(vendeur="test", description="Test"),
            titre="Kit DDR5 2x16",
            prix=58,
            maximum=43,
            offre=38,
            valeur=96.5,
        )
        x.reserver(self.base, n)
        async with async_playwright() as pw:
            chrome = await pw.chromium.launch(channel="chrome", headless=True)
            contexte = await chrome.new_context(offline=True)
            initiale = await contexte.new_page()
            cdp = await chrome.new_browser_cdp_session()
            session = await contexte.new_cdp_session(initiale)
            cible = (await session.send("Target.getTargetInfo"))["targetInfo"][
                "targetId"
            ]
            async with envoi.onglet(
                NS(contexte=contexte, cdp=cdp, cible=cible)
            ) as page_test:
                self.assertNotEqual(page_test, initiale)
                self.assertEqual(page_test.url, "about:blank")
            self.assertFalse(initiale.is_closed())
            page = initiale
            page.set_default_timeout(1200)
            await page.set_content("""<a href="/items/55">Kit</a><p>Aucun message</p>
            <textarea></textarea><button onclick="ajout(document.querySelector('textarea').value);document.querySelector('textarea').value=''">Envoyer</button>
            <script>function ajout(s){let p=document.createElement('p');p.dataset.testid='message-text';p.textContent=s;document.body.append(p)}</script>""")

            async def tour():
                return await envoi.negocier(
                    self.bot, page, n, x.etat(self.base, 55), page.url
                )

            with (
                patch.object(envoi, "actif", return_value=True),
                patch.object(envoi, "verifier"),
                patch.object(nego_ia, "decider") as ia,
            ):
                ia.return_value = {
                    "action": "offre",
                    "euros": 38,
                    "message": "Bonjour, {prix} pour le kit ?",
                }
                self.assertTrue(await tour())
                self.assertFalse(await tour())
                ia.assert_called_once()
                await page.evaluate("ajout('Je peux faire 48 €')")
                ia.return_value = {
                    "action": "offre",
                    "euros": 43,
                    "message": "Merci, est-ce possible à {prix} ?",
                }
                self.assertTrue(await tour())
                await page.evaluate("ajout('OK pour 43 €')")
                ia.return_value = {"action": "accord", "euros": 43, "message": ""}
                self.assertFalse(await tour())
                self.assertEqual(x.etat(self.base, 55)["statut"], "accord")
                self.assertEqual(x.etat(self.base, 55)["tour"], 2)
            await chrome.close()
