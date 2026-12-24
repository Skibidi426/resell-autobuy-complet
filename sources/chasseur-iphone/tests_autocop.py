"""Tests isolés avec Chrome hors ligne, données fictives et réseau intercepté."""

import asyncio
import contextlib
import sqlite3
import tempfile
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import AsyncMock, patch

import autocop as ac
import discord
import discord_bot
import eclair
from moteur import NOTE_REPUBLIEE
from playwright.async_api import async_playwright


class Base:
    def __init__(self, path):
        self.path = path

    @contextlib.contextmanager
    def cnx(self):
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            with db:
                yield db

    def calme_jusqua(self):
        return 0


class Regles(unittest.TestCase):
    def test_ddr5(self):
        def oui(t, d="Fonctionne parfaitement", e="Bon état"):
            return ac.conforme(t, d, e)

        self.assertTrue(oui("Kit RAM DDR5 2x16 Go DIMM"))
        self.assertTrue(oui("RAM DDR5 16 Go SO-DIMM"))
        self.assertTrue(oui("RAM DDR5 32 Go pour PC fixe"))
        self.assertTrue(oui("Kit RAM DDR5 2x8 Go DIMM", e="Très bon état"))
        for t in (
            "DDR4 RAM 16 Go DIMM",
            "DDR5 RAM 64 Go DIMM",
            "DDR5 32 Go ECC serveur",
            "DDR5 RAM 8 Go DIMM",
            "DDR5 16 Go DIMM pour pièces",
            "RAM 16 Go 5600 MHz DIMM",
            "DDR5 RAM 32 Go DIMM boîte vide",
            "RAM DDR5 32 Go DIMM 16 Go ou 32 Go",
            "RAM DDR5 2x32 Go SO-DIMM",
        ):
            self.assertFalse(oui(t), t)
        self.assertFalse(oui("DDR5 RAM 16 Go DIMM", "HS"))
        self.assertFalse(oui("DDR5 RAM 16 Go DIMM", e="Satisfaisant"))
        self.assertFalse(oui("DDR5 RAM 16 Go DIMM", ""))

    def test_aucun_paiement_au_moindre_doute(self):
        """Annonces inventées : AUTOCOP paie sans confirmation, donc un seul mot inconnu ou ambigu doit suffire à l'arrêter."""
        titre = "Kit RAM DDR5 32 Go 2x16 Go 6000 MHz PC fixe DIMM Corsair Vengeance"
        for d in (
            "Fonctionne parfaitement, testée.", "Neuves, jamais déballées.", "Testée, prix ferme, envoi rapide et soigné.",
            "Fonctionne très bien, je ne m'en sers plus.", "Testée sans problème, n'hésitez pas à me poser vos questions.",
            "Marche nickel, je n'en ai plus besoin.", "Achetée neuve en 2025, parfait état, avec boîte.", "Testée à 100 %, colis protégé.",
            "Testée à 100 %, 6000 MHz CL30.", "Corsair CMK32GX5M2B6000C36, testée, 6000 MHz, 36-36-36-76.", "Testée avec memtest 8 h, sans erreur.",
            "Envoi sous 24 h, testée.", "Neuve, garantie 2 ans.", "2 barrettes de 16 Go, testées.", "Testées, 2x16GB 5600MHz.", "Kit de 32 Go (2x16 Go), fonctionnelles.",
        ):
            self.assertEqual(ac.doute(titre, d), "", d)
            self.assertTrue(ac.conforme(titre, d, "Très bon état"), d)
        for d in (
            # panne ou abîmée
            "Ne s'allume pas avec.", "Fonctionne pas.", "Marche plus.", "Une seule barrette fonctionne.", "Une fonctionne.", "Une barrette est neuve.",
            "Provoque des écrans bleus.", "Broche tordue, fonctionne.", "Testée KO.", "Marche par intermittence.", "Fonctionne une fois sur deux.",
            "Fonctionnent mais une barrette chauffe énormément.", "Fonctionnel à 50 %.", "Fonctionne ?", "❌ Fonctionne", "À tester.", "Vendue en l'état.",
            # autre chose que de la mémoire
            "Boîte seule, neuve.", "Juste le dissipateur, neuf.", "Neuf, autocollants.", "Kit RGB neuf pour mémoire DDR5.", "Porte-clés neuf.",
            "Contrefaçon neuve.", "Copie chinoise, fonctionne.", "Neuve, vendue sans la mémoire.",
            # prix ou disponibilité
            "Neuve, prix pour une barrette.", "Fonctionne, 40 € l'une.", "Neuve, le vrai prix est 150 €.", "Neuve, vendue.", "Neuve, réservée.",
            "Neuve, faire offre avant achat.", "J'achète ce kit neuf.", "Neuve, WhatsApp uniquement.",
            # des mots connus, mais un nombre qui change le sens
            "Testée, 1 sur 2 fonctionne.", "Fonctionne 1 jour sur 2.", "1/2 testée.", "Testées, vends 1.", "Neuves, vendu 1 et 1.", "Testée 16 Go sur 32 Go.",
            "Neuf. 45", "Neuf, 90 les 2.", "Neuf 2 x 45", "Fonctionne en 1x16.", "Fonctionne à 2400 MHz.", "1hs testée.", "Fonctionne 2 h.",
            "La RAM a fonctionné.", "A bien marché 2 ans.",
            # rien ne prouve qu'elle marche, ou langue non comprise
            "", "Vendue car changement de configuration.", "Works but one stick is dead.", "Funziona, prezzo per una.",
        ):
            self.assertFalse(ac.conforme(titre, d, "Très bon état"), d)
        self.assertFalse(ac.conforme("Boîte RAM DDR5 32 Go 2x16 Go DIMM Corsair", "Neuve", "Neuf"))
        self.assertFalse(ac.conforme("Autocollant DDR5 32 Go 2x16 Go DIMM Corsair", "Neuf", "Neuf"))

    def test_vendeur_inconnu_jamais_paye_automatiquement(self):
        """Une DDR5 à 50 € vaut trois fois plus : c'est aussi le prix d'une arnaque. Sans avis lisibles et bons, c'est au propriétaire de cliquer."""
        t = "RAM DDR5 16 Go SO-DIMM"

        def ev(notes=(), **vendeur):
            f = dict(titre=t, prix=40, description="Fonctionne parfaitement", disponible=True, reserve=False, avis=12, note=4.9) | vendeur
            return SimpleNamespace(titre=t, annonce_id=42, prix=40, total=42.5, port=4, etat="Bon état", exclue="", douteuse=False, notes=list(notes),
                                   fiche=SimpleNamespace(**f))

        self.assertTrue(ac.admissible(ev()))
        self.assertTrue(ac.admissible(ev(["Prix très bas : demande une photo de l'étiquette"])))
        for vendeur in ({"avis": None}, {"avis": 0}, {"avis": 2}, {"note": None}, {"note": 0.0}, {"note": 4.1}):
            self.assertFalse(ac.admissible(ev(**vendeur)), vendeur)
        self.assertFalse(ac.admissible(ev([NOTE_REPUBLIEE])))

    def test_plafonds_et_antidoublon(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Base(Path(tmp) / "test.db")

            def tenter(i, n, auto):
                return ac.verrou_paiement(base, i, n, auto, True)

            self.assertFalse(tenter(10, 5000, True))
            self.assertTrue(tenter(10, 4999, True))
            self.assertFalse(tenter(11, 1000, True))
            self.assertFalse(tenter(10, 4999, False))
            self.assertFalse(tenter(11, 10001, False))
            self.assertTrue(tenter(11, 10000, False))
            self.assertFalse(tenter(11, 10000, False))
            with base.cnx() as db:
                db.execute("UPDATE autocop_ordres SET jour='2000-01-01' WHERE automatique=1")
            self.assertTrue(tenter(12, 4900, True))
            with base.cnx() as db:
                db.execute("UPDATE autocop_ordres SET jour='2000-01-02' WHERE article=12")
            self.assertFalse(tenter(13, 102, True))
            self.assertTrue(tenter(13, 101, True))
            self.assertEqual(ac.centimes("nan"), 0)
            self.assertEqual(ac.centimes(49.999), 0)


class Boutons(unittest.IsolatedAsyncioTestCase):
    async def test_plafond_avant_chrome(self):
        a = ac.Achat()
        bot = SimpleNamespace(base=None)
        with patch("autobuy.prix_connu", return_value=100.01):
            self.assertIn("Aucun clic", await a.lancer(bot, 42, True))
        with patch("autobuy.prix_connu", return_value=50):
            self.assertIn("sans commande", await a.lancer(bot, 42, True, controle_seul=True))

    async def test_roles(self):
        for v in [
            discord_bot.vue_annonce(42, "https://www.vinted.fr/items/42"),
            eclair.bouton_achat(42),
        ]:
            for prefix, payer in [("autobuy:", False), ("autocop100:", True)]:
                bouton = next(b for b in v.children if b.custom_id == prefix + "42")
                achat = AsyncMock()
                i = SimpleNamespace(
                    response=AsyncMock(),
                    followup=AsyncMock(),
                    user=SimpleNamespace(id=9),
                    client=SimpleNamespace(
                        proprietaire_id=7, user=SimpleNamespace(id=4), achat=achat
                    ),
                    message=SimpleNamespace(author=SimpleNamespace(id=4)),
                )
                await bouton.callback(i)
                achat.lancer.assert_not_called()
                i.user.id = 7
                await bouton.callback(i)
                achat.lancer.assert_awaited_once_with(i.client, 42, payer)

    async def test_resultat_affiche_meme_si_discord_expire(self):
        """Le clic est parti : le propriétaire doit savoir ce qui s'est passé, au besoin en message privé."""
        refus = discord.HTTPException(SimpleNamespace(status=404, reason="Unknown interaction"), "expirée")
        achat = SimpleNamespace(lancer=AsyncMock(return_value="Paiement demandé pour 49.99 €."))
        i = SimpleNamespace(
            response=SimpleNamespace(defer=AsyncMock(side_effect=refus)),
            followup=SimpleNamespace(send=AsyncMock(side_effect=refus)),
            user=SimpleNamespace(id=7, send=AsyncMock()),
            client=SimpleNamespace(proprietaire_id=7, user=SimpleNamespace(id=4), achat=achat),
            message=SimpleNamespace(author=SimpleNamespace(id=4)),
        )
        with self.assertLogs("chasseur", "WARNING"):
            await ac.demande(i, 42, True)
        achat.lancer.assert_awaited_once_with(i.client, 42, True)
        self.assertIn("Paiement demandé", i.user.send.await_args.args[0])


ARTICLE = """<!doctype html><meta charset="utf-8"><header><a href="/inbox">Messages</a></header>
<h1>RAM DDR5 16 Go SO-DIMM</h1>
<script type="application/ld+json">{"@type":"Product","name":"RAM DDR5 16 Go SO-DIMM",
"description":"Fonctionne parfaitement","offers":{"availability":"https://schema.org/InStock","priceCurrency":"EUR","price":40}}</script>
<div data-testid="item-attributes-status">État<br>Bon état</div>
<div data-testid="item-sidebar-price-container">40,00 €<br>42,50 €<br>Frais Vinted inclus</div>
<button data-testid="item-buy-button">Acheter</button>
<script>let b=document.querySelector('button');b.__reactProps$test={onClick:()=>{}};
b.__reactFiber$test={memoizedProps:{itemId:42}};
b.onclick=()=>{sessionStorage.acheter='oui';location.href='/checkout?purchase_id=999'}</script>"""


def paiement(total="49,99", port="7,49", ident=42):
    return f"""<!doctype html><meta charset="utf-8"><main><a href="/items/{ident}-ram">RAM</a>
    <div data-testid="checkout-summary">Article 40,00 €<br>Livraison {port} €<br>
    Protection acheteurs 2,50 €<br>Total {total} €</div>
    <button data-testid="checkout-pay-button" onclick="sessionStorage.payer='oui'">Payer {total} €</button></main>"""


class EcranFictif(unittest.IsolatedAsyncioTestCase):
    async def test_3ds_prive(self):
        bot = SimpleNamespace(mp_proprietaire=AsyncMock(return_value=True))
        async with async_playwright() as pw:
            nav = await pw.chromium.launch(channel=ac.Achat().chrome.canal, headless=True)
            ctx = await nav.new_context(offline=True, service_workers="block")
            page = await ctx.new_page()
            await page.set_content("<p>Paiement sécurisé avec 3D Secure</p>")
            await ac.alerte_banque(bot, page, 42, 4599, 0.6)
            bot.mp_proprietaire.assert_not_awaited()
            await page.set_content('<iframe srcdoc="Confirmez votre paiement dans votre application bancaire 987654"></iframe>')
            await ac.alerte_banque(bot, page, 42, 4599, 3)
            bot.mp_proprietaire.assert_awaited_once()
            msg = bot.mp_proprietaire.await_args.args[0]
            self.assertIn("45.99", msg)
            self.assertIn("42", msg)
            self.assertNotIn("987654", msg)
            bot.mp_proprietaire.return_value = False
            with self.assertLogs(ac.log, level="WARNING"):
                await ac.alerte_banque(bot, page, 42, 4599, 3)
            self.assertEqual(bot.mp_proprietaire.await_count, 2)
            await nav.close()

    async def test_achat_sans_reseau(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Base(Path(tmp) / "simulation.db")
            bot = SimpleNamespace(base=base, bloque_jusqua=0)
            async with async_playwright() as pw:
                nav = await pw.chromium.launch(channel=ac.Achat().chrome.canal, headless=True)
                c = await nav.new_context(offline=True, service_workers="block")

                async def local(route):
                    if route.request.url == "https://www.vinted.fr/items/42":
                        await route.fulfill(
                            content_type="text/html; charset=utf-8", body=ARTICLE
                        )
                    elif (
                        route.request.url
                        == "https://www.vinted.fr/checkout?purchase_id=999"
                    ):
                        await route.fulfill(
                            content_type="text/html; charset=utf-8", body=paiement()
                        )
                    else:
                        await route.abort()

                await c.route("**/*", local)
                page = await c.new_page()
                await page.goto("https://www.vinted.fr/items/42")
                await page.evaluate("()=>sessionStorage.clear()")
                self.assertEqual(await ac.session(page), "connecte")
                await page.set_content(
                    '<header><a href="/member/signup" hidden>Connexion</a><button data-testid="header--profile-button">Profil</button></header>'
                )
                self.assertEqual(await ac.session(page), "connecte")
                await page.set_content(
                    '<header><button data-testid="header--login-button">Connexion</button><a href="/inbox">Messages</a></header>'
                )
                self.assertEqual(await ac.session(page), "deconnecte")
                await page.set_content(
                    '<header><a href="/member/123456">Profil</a></header>'
                )
                self.assertEqual(await ac.session(page), "connecte")
                await page.set_content(
                    '<header><a href="/member/signup">Connexion</a></header>'
                )
                self.assertEqual(await ac.session(page), "deconnecte")
                await page.set_content("<h1>Ta session a été bloquée</h1>")
                self.assertEqual(await page.evaluate(ac.SESSION),"bloque")
                self.assertTrue(ac.vinted.blocage_explicite("<h1>Ta session a été bloquée</h1>"))
                await page.set_content(ARTICLE)

                def commande():
                    a = ac.Achat()
                    a.chrome = SimpleNamespace(page=page, reduire=AsyncMock())
                    a.auto = True
                    return a

                with patch("autobuy.prix_connu", return_value=40):
                    rep = await commande().lancer(bot, 42, False)
                    self.assertIn("Aucun paiement", rep)
                    await page.wait_for_url("**/checkout?purchase_id=999")
                    self.assertEqual(
                        await page.evaluate("()=>sessionStorage.acheter"), "oui"
                    )
                    self.assertIsNone(await page.evaluate("()=>sessionStorage.payer"))
                    arg = dict(id="42", prix=4000, max=4999, payer=True, attendu=4999)
                    for html in [
                        paiement("50,00", "7,50"),
                        paiement(ident=43),
                        paiement("49,98"),
                        paiement().replace("Livraison", "Autre"),
                        paiement().replace("Total", "Total 49,99 €<br>Total"),
                        paiement("100,01", "57,51"),
                        paiement().replace("€", "$"),
                    ]:
                        await page.set_content(html)
                        self.assertIsNone(await page.evaluate(ac.CONTROLE, arg))
                        self.assertIsNone(
                            await page.evaluate("()=>sessionStorage.payer")
                        )
                    await page.goto("https://www.vinted.fr/items/42")
                    t = "RAM DDR5 16 Go SO-DIMM"
                    ev = SimpleNamespace(
                        titre=t,
                        annonce_id=42,
                        prix=40,
                        total=42.5,
                        port=4,
                        etat="Bon état",
                        exclue="",
                        douteuse=False,
                        notes=[],
                        fiche=SimpleNamespace(
                            titre=t,
                            prix=40,
                            description="Fonctionne parfaitement",
                            disponible=True,
                            reserve=False,
                            avis=12,
                            note=4.9,
                        ),
                    )
                    rep = await commande().lancer(bot, 42, True, ev)
                    self.assertIn("Paiement demandé", rep)
                    self.assertEqual(
                        await page.evaluate("()=>sessionStorage.payer"), "oui"
                    )
                    self.assertFalse(ac.verrou_paiement(base, 43, 0, True))
                await nav.close()
