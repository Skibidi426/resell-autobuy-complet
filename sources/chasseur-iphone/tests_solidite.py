"""Tests de solidité : ce qui arrêtait la surveillance ou faussait l'argent (audits du 23/12)."""
import asyncio
import collections
import json
import tempfile
import threading
import time
import types
import unittest
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import aiohttp
import discord

import analyse
import autobuy
import discord_bot
import eclair
import envoi
import expert_mobile
import moteur
import moteur_pc
import moteur_ram
import moteur_ssd
import nego
import pc_discord
import ram
import ssd
import ram_discord
import ssd_discord
import tableau
import vinted


SCANNERS = (("annonces", moteur.Scanner), ("ram", moteur_ram.ScannerRam), ("ssd", moteur_ssd.ScannerSsd), ("pc", moteur_pc.ScannerPC))


def base_neuve(dossier):
    return moteur.Base(moteur.charger_config(), Path(dossier) / "t.db")


class Cotisations(unittest.TestCase):
    """Le taux réglé dans le CRM compte aussi dans les alertes Discord, le calcul à la main et les offres."""

    def setUp(self):
        d = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(d.cleanup)
        self.base = base_neuve(d.name)
        for module in (moteur_pc, moteur_ram, moteur_ssd):
            module.preparer(self.base)

    def regler(self, taux):
        expert_mobile.regler(self.base, expert_mobile.REGLAGES | {"taux": taux})

    def evaluations(self):
        commun = dict(annonce_id=1, url="u", image="", prix=60, total=63.7, etat="Bon état", fiche=None)
        return (
            (moteur.evaluer(self.base, titre="iPhone 13 128 Go écran cassé", modele_vinted="", **commun), discord_bot.embed_evaluation),
            (moteur_pc.evaluer_pc(self.base, titre="Dell Latitude 5420 i5-1145G7 16 Go SSD 256 Go", modele_vinted="", **commun), pc_discord.embed_pc),
            (moteur_ram.evaluer_ram(self.base, titre="Corsair Vengeance 32 Go DDR5 6000 2x16", **commun), ram_discord.embed_ram),
            (moteur_ssd.evaluer_ssd(self.base, titre="SSD Samsung 990 Pro 2 To NVMe", **commun), ssd_discord.embed_ssd),
            (moteur.calculer(self.base, "iPhone 13", 60, 128, ["ecran"]), discord_bot.embed_evaluation),
        )

    def test_marge_apres_cotisations(self):
        avant = self.evaluations()
        self.regler(12.3)
        for (a, embed), (b, _) in zip(avant, self.evaluations()):
            with self.subTest(type(a).__name__, titre=a.titre):
                revente = getattr(a, "valeur", None) or a.revente
                self.assertEqual(a.social, 0)
                self.assertAlmostEqual(b.social, revente * 0.123, delta=0.011)
                self.assertAlmostEqual(a.marge - b.marge, b.social, places=2)
                self.assertEqual(autobuy.cout_et_revente(b)[1], revente - b.social)
                self.assertNotIn("cotisations", embed(a, False).description)
                self.assertIn(f"cotisations {moteur.euros(b.social)}", embed(b, False).description)
                c = json.loads(b.calcul_json())
                self.assertAlmostEqual(c["revente"] - c["total"] - c["port"] - c["cotisations"] - sum(p for _, p in c["reparations"]), c["marge"], places=2)

    def test_prix_maximum(self):
        for taux in (0, 12.3):
            self.regler(taux)
            prix = moteur.prix_max_achat(self.base, "iPhone 13", 128, ["ecran"], 40)
            self.assertAlmostEqual(moteur.calculer(self.base, "iPhone 13", prix, 128, ["ecran"]).marge, 40, delta=0.02)

    def test_offre_sur_la_ram(self):
        barrette = ram.lire_ram("Corsair Vengeance 32 Go DDR5 6000 2x16")
        avant = nego.valeur_ram(self.base, barrette)[0]
        self.regler(12.3)
        self.assertAlmostEqual(avant - nego.valeur_ram(self.base, barrette)[0], moteur_ram.estimer(self.base, barrette)[0] * 0.123, places=2)

    def test_bouton_calcul(self):
        self.regler(12.3)
        ev = self.evaluations()[0][0]
        row = {"id": 1, "titre": "t", "url": "https://exemple.test", "calcul": ev.calcul_json()}
        self.assertIn(f"− Cotisations : {moteur.euros(ev.social)}", discord_bot.embed_calcul_ligne(self.base, row).description)


class Boucles(unittest.TestCase):
    def test_une_boucle_plantee_repart(self):
        essais = []

        async def boucle():
            essais.append(1)
            if len(essais) < 3:
                raise ConnectionError("Discord coupé")
        bot = types.SimpleNamespace(is_closed=lambda: False)
        asyncio.run(discord_bot.ChasseurBot.increvable(bot, "essai", boucle, repos=0))
        self.assertEqual(len(essais), 3)

    def test_vinted_bloque_pendant_que_discord_est_coupe(self):
        """Avant : la boucle iPhone s'arrêtait pour toujours. Et /reprendre relançait une lecture en pleine pause."""
        journal = []

        class Scanner:
            def tour(self, *a):
                journal.append("lecture")
                raise vinted.BlocageVinted("test")

        async def coupe(*a, **k):
            raise ConnectionError("Discord coupé")

        async def scenario():
            with tempfile.TemporaryDirectory() as d:
                bot = types.SimpleNamespace(base=base_neuve(d), scanner=Scanner(), eclairs=types.SimpleNamespace(rappels=lambda c: (None, None)), bloque_jusqua=0.0, tour_en_cours=False,
                                            maj_statut=coupe, wait_until_ready=lambda: asyncio.sleep(0), salon_alertes=lambda: asyncio.sleep(0, None))
                bot.message_salon = lambda t, c=0: discord_bot.ChasseurBot.message_salon(bot, t, c)
                fermetures = iter([False] * 6 + [True] * 9)
                bot.is_closed = lambda: next(fermetures)

                async def attendre(s):
                    journal.append(f"attente {round(s / 60)} min")  # comme si /reprendre réveillait la boucle tout de suite
                bot.attendre = attendre
                await discord_bot.ChasseurBot.boucle_scan(bot)
        asyncio.run(scenario())
        self.assertEqual(journal.count("lecture"), 1)                       # une seule lecture malgré cinq réveils
        self.assertEqual(journal[1:], ["attente 30 min"] * (len(journal) - 1))


class Eclair(unittest.TestCase):
    def envoyer(self, marge, seuil, coupe=False):
        recus = []

        class Cible:
            async def send(self, t, **k):
                if coupe:
                    raise ConnectionError("réseau")
                recus.append(t)
                return types.SimpleNamespace(edit=lambda **k: asyncio.sleep(0))
        bot = types.SimpleNamespace(base=types.SimpleNamespace(get=lambda c: 0, abonnes=lambda: [{"user_id": 1, "seuil": seuil}]), get_user=lambda i: Cible(), get_channel=lambda i: Cible())

        async def scenario():
            e = eclair.Eclairs(bot)
            e.lancer(1, "iPhone", "u", 50.0, "salon", marge)
            return await e.completer(1, discord.Embed(title="x"), None)
        return asyncio.run(scenario()), recus

    def test_seuil_des_mp(self):
        self.assertEqual(self.envoyer(75, 200), (False, []))           # sous son seuil : pas de MP
        self.assertEqual(self.envoyer(250, 200)[0], True)

    def test_mp_quand_la_marge_monte(self):
        """Éclair à 75 € sous son seuil de 80 €, puis 100 € après lecture : il doit recevoir le MP."""
        e = eclair.Eclairs(types.SimpleNamespace())
        e._prevenus = {1: {7}}
        self.assertTrue(e.a_eu_un_mp(1, 7))
        self.assertFalse(e.a_eu_un_mp(1, 8))
        self.assertFalse(e.a_eu_un_mp(2, 7))

    def test_lue_au_tour_suivant(self):
        """Illisible une fois, puis lue : la personne prévenue par l'éclair doit recevoir l'alerte complète."""
        e = eclair.Eclairs(types.SimpleNamespace())
        e._prevenus = {1: {7}, 2: {7}}
        asyncio.run(e.annuler(1, ""))
        asyncio.run(e.annuler(2, "déjà vendue"))
        self.assertEqual((e.a_eu_un_mp(1, 7), e.a_eu_un_mp(2, 7)), (False, True))

    def test_coupure_reseau(self):
        self.assertEqual(self.envoyer(250, 200, coupe=True), (False, []))  # « False » : l'alerte complète part normalement


class CoupureInternet(unittest.TestCase):
    """Une annonce n'est signalée qu'une fois : si l'envoi échoue sans nouvel essai, l'affaire est perdue sans trace."""

    def alerter(self, nom, pannes, erreur=None):
        """Internet tombe : les `pannes` premiers envois échouent. Rend ceux qui sont arrivés."""
        arrives, essais = [], collections.Counter()

        def cible(qui):
            async def send(content=None, **k):
                essais[qui] += 1
                if essais[qui] <= pannes:
                    raise erreur or OSError(11001, "getaddrinfo failed")
                arrives.append(qui)
            return types.SimpleNamespace(send=send)

        async def complet(*a):
            return False
        reglages = {"marge_mp": 50, "ram_marge_mp": 50, "ssd_marge_mp": 50, "pc_marge_mp": 50, "marge_min": 10,
                    "salon": 5, "ram_salon": 5, "ssd_salon": 5, "pc_salon": 5, "role": 0}
        bot = types.SimpleNamespace(
            base=types.SimpleNamespace(get=reglages.get, abonnes=lambda: [{"user_id": 1, "seuil": 10}, {"user_id": 2, "seuil": 900}]),
            get_user=lambda i: cible(f"mp{i}"), get_channel=lambda i: cible("salon"), achat=types.SimpleNamespace(alerte=lambda *a: None),
            eclairs=types.SimpleNamespace(completer=complet, a_eu_un_mp=lambda *a: False))
        bot._diffuser = lambda ev: discord_bot.ChasseurBot._diffuser(bot, ev)
        ev = types.SimpleNamespace(annonce_id=9, url="u", marge=80.0, prix=40.0, modele="iPhone 13", stockage=128, douteuse=False,
                                   **{k: types.SimpleNamespace(nom="x", douteuse=False) for k in ("ram", "ssd", "specs")})
        module, journal, embed, fonction = {
            "iphone": (discord_bot, "journaliser_alerte", "embed_evaluation", None),
            "ram": (ram_discord, "journaliser_ram", "embed_ram", "diffuser_ram"),
            "ssd": (ssd_discord, "journaliser_ssd", "embed_ssd", "diffuser_ssd"),
            "pc": (pc_discord, "journaliser_pc", "embed_pc", "diffuser_pc")}[nom]
        with patch.object(module, journal), patch.object(module, embed, lambda *a: discord.Embed(title="x")), \
                patch.object(autobuy, "lancer_auto"), patch.object(envoi, "ATTENTES", (0, 0, 0)), patch.object(discord_bot, "vue_annonce", lambda *a: None):
            if fonction:
                asyncio.run(getattr(module, fonction)(bot, ev, lambda *a: None))
            else:
                asyncio.run(discord_bot.ChasseurBot.diffuser(bot, ev))
        return sorted(arrives)

    def test_l_alerte_arrive_quand_meme(self):
        for nom in ("iphone", "ram", "ssd", "pc"):
            attendu = ["mp1", "mp2", "salon"] if nom in ("ram", "ssd") else ["mp1", "salon"]  # la RAM et les SSD ont leur propre seuil
            for pannes, erreur in ((0, None), (2, None), (2, asyncio.TimeoutError()), (1, aiohttp.ServerDisconnectedError())):
                with self.subTest(nom=nom, pannes=pannes, erreur=erreur):
                    self.assertEqual(self.alerter(nom, pannes, erreur), attendu)

    def test_refus_de_discord_sans_insister(self):
        refus = discord.Forbidden(types.SimpleNamespace(status=403, reason="non"), "MP fermés")
        for nom in ("iphone", "ram", "ssd", "pc"):
            with self.subTest(nom), self.assertLogs("chasseur", "WARNING"):
                self.assertEqual(self.alerter(nom, 1, refus), [])

    def test_erreur_imprevue_dans_le_journal(self):
        async def scenario():
            async def casse():
                raise KeyError("oubli")
            envoi.lancer(asyncio.get_running_loop(), casse(), "Alerte RAM")
            await asyncio.sleep(0.05)
        with self.assertLogs("chasseur", "ERROR") as vus:
            asyncio.run(scenario())
        self.assertIn("Alerte RAM", vus.output[0])


class FicheIllisible(unittest.TestCase):
    """Une annonce que le bot n'arrive pas à lire ne doit pas bloquer toutes les autres."""

    def tour(self, table, scanner, erreur, tours=1):
        with tempfile.TemporaryDirectory() as d:
            base = base_neuve(d)
            s = scanner(base)
            with base.cnx() as db:
                for i, potentiel in ((1, 900), (2, 100)):
                    db.execute(f"INSERT INTO {table} (id, vu_le, titre, url, prix, total, statut, potentiel) VALUES (?, ?, 'x', 'x', 50, 55, 'candidat', ?)",
                               (i, time.time(), potentiel))
            lues = []

            def analyser(row, *_):
                lues.append(row["id"])
                if row["id"] == 1:
                    raise erreur
                with base.cnx() as db:
                    db.execute(f"UPDATE {table} SET statut='analyse' WHERE id=?", (row["id"],))
            s._analyser = analyser
            s.eclair = lambda row: None
            arret = None
            with patch.object(vinted, "telecharger", return_value=""), patch.object(vinted, "lire_recherche", return_value=[]):
                for _ in range(tours):
                    try:
                        s.tour()
                    except Exception as e:
                        arret = type(e)
            with base.cnx() as db:
                return lues, arret, db.execute(f"SELECT statut FROM {table} WHERE id=1").fetchone()[0]

    def test_la_suivante_est_lue_quand_meme(self):
        for table, scanner in SCANNERS:
            for erreur in (ValueError("page étrange"), vinted.PageEnErreur("panne"), urllib.error.HTTPError("x", 500, "panne", None, None)):
                with self.subTest(table=table, erreur=type(erreur).__name__), self.assertLogs("chasseur", "WARNING"):
                    self.assertEqual(self.tour(table, scanner, erreur), ([1, 2], None, "candidat"))

    def test_abandonnee_apres_trois_essais(self):
        for table, scanner in SCANNERS:
            with self.subTest(table=table), self.assertLogs("chasseur", "WARNING"):
                self.assertEqual(self.tour(table, scanner, ValueError("page étrange"), tours=5), ([1, 2, 1, 1], None, "ignore"))

    def test_vinted_bloque_ou_reseau_coupe_arrete_tout(self):
        for table, scanner in SCANNERS:
            for erreur in (vinted.BlocageVinted("403"), urllib.error.URLError("coupé")):
                with self.subTest(table=table, erreur=type(erreur).__name__):
                    self.assertEqual(self.tour(table, scanner, erreur), ([1], type(erreur), "candidat"))


class TexteEnorme(unittest.TestCase):
    def test_rien_ne_fige(self):
        """Une annonce de 20 000 caractères sans espace prenait 14 s : pendant ce temps, aucune autre n'était lue."""
        for motif in ("a", "1", "2x", "0.", "a-", "16 go ", "ne pas ", "santé "):
            texte = (motif * 20000)[:20000]
            debut = time.process_time()  # le temps de calcul seul : un PC occupé ne fausse pas le test
            analyse.diagnostiquer(texte, 80)
            ram.diagnostiquer_ram(texte)
            ram.lire_ram("RAM", texte)
            ssd.diagnostiquer_ssd(texte)
            ssd.lire_ssd("SSD 1 To", texte)
            vinted.RE_ATTR.findall(texte)
            self.assertLess(time.process_time() - debut, 5, motif)

    def test_adresse_toujours_reperee(self):
        for texte in ("écris-moi : jean.dupont+ram@exemple.fr", "jean@exemple.com"):
            self.assertTrue(ram.diagnostiquer_ram(texte).arnaques, texte)


class Argent(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.base = base_neuve(self.d.name)

    def tearDown(self):
        self.d.cleanup()

    def test_lot_vendu_en_plusieurs_fois(self):
        i = self.base.ajouter_achat(1, "RAM DDR4 5×8 Go PC portable", 67.48, quantite=5)
        self.assertEqual(self.base.vendre(1, i, 40, 0, 2), 13.01)
        b = self.base.bilan(1)
        self.assertEqual((b["en_stock"], round(b["investi_stock"], 2), round(b["benefice"], 2)), (1, 40.49, 13.01))
        self.base.vendre(1, i, 40, 0, 2)
        self.base.vendre(1, i, 20, 0)
        b = self.base.bilan(1)
        self.assertEqual((b["en_stock"], round(b["benefice"], 2), round(b["chiffre"], 2)), (0, 32.52, 100))
        self.assertIsNone(self.base.vendre(1, 999, 5))
        self.assertIsNone(self.base.vendre(2, i, 5))                   # le suivi d'un autre

    def test_ventes_au_meme_instant(self):
        """Quatre ventes d'une barrette saisies en même temps : le lot de cinq doit en garder une, au bon prix."""
        i = self.base.ajouter_achat(1, "RAM DDR4 5×8 Go PC portable", 50, quantite=5)
        depart = threading.Barrier(4)

        def vendre(_):
            depart.wait()
            return self.base.vendre(1, i, 20, 0, 1)
        with ThreadPoolExecutor(4) as f:
            self.assertEqual(list(f.map(vendre, range(4))), [10] * 4)
        b = self.base.bilan(1)
        self.assertEqual((b["vendus"], b["en_stock"], round(b["investi_stock"], 2), round(b["benefice"], 2)), (4, 1, 10, 40))
        self.assertEqual(sum(l["quantite"] for l in self.base.suivi(1)), 5)

    def test_corriger_une_vente(self):
        i = self.base.ajouter_achat(1, "RAM DDR4 5×8 Go PC portable", 50, quantite=5)
        self.assertEqual(self.base.vendre(1, i, 100, 0), 50)
        self.assertEqual(self.base.vendre(1, i, 90, 0, 2), 40)  # déjà vendu en entier : c'est le prix du tout qui est corrigé
        self.assertEqual(round(self.base.bilan(1)["benefice"], 2), 40)

    def test_double_clic_sur_achete(self):
        with self.base.cnx() as db:
            db.execute("INSERT INTO annonces (id, vu_le, titre, url, prix, total, modele, stockage, statut) VALUES (77, 0, 't', 'u', 90, 95, 'iPhone 12', 64, 'alerte')")
        row, dits = self.base.annonce(77), []

        async def cliquer():
            for _ in range(2):
                modal = discord_bot.ModalAchat(row)
                modal.prix._value, modal.pieces._value, modal.note._value = "100", "40", ""
                reponse = types.SimpleNamespace(send_message=lambda texte, **k: dits.append(texte) or asyncio.sleep(0))
                await modal.on_submit(types.SimpleNamespace(user=types.SimpleNamespace(id=1), client=types.SimpleNamespace(base=self.base, proprietaire_id=1), response=reponse))
        asyncio.run(cliquer())
        self.assertIn("Ajouté", dits[0])
        self.assertIn("Déjà dans ton suivi", dits[1])
        self.assertEqual((self.base.bilan(1)["achats"], self.base.bilan(1)["investi_stock"]), (1, 140))
        self.base.ajouter_achat(2, "iPhone 12", 100, annonce_id=77)  # le suivi de quelqu'un d'autre

    def test_lot_reconnu_tout_seul(self):
        """Le bouton « Acheté » ne demande pas la quantité : elle est écrite dans le nom."""
        for modele, n in (("RAM DDR4 40 Go (5×8)", 5), ("RAM DDR4 5×8 Go PC portable", 5), ("RAM DDR4 16 Go (2x8)", 2), ("iPhone 13", 1), ("SSD NVMe 1 To", 1), (None, 1)):
            self.assertEqual(moteur.taille_lot(modele), n, modele)
        i = self.base.ajouter_achat(1, "RAM DDR4 40 Go (5×8)", 67.48)
        self.assertEqual(self.base.vendre(1, i, 40, 0, 2), 13.01)

    def test_annuler_une_vente(self):
        i = self.base.ajouter_achat(1, "RAM DDR4 5×8 Go PC portable", 67.48)
        self.base.vendre(1, i, 40, 0, 2)
        vente = next(r["id"] for r in self.base.suivi(1) if r["prix_vente"] is not None)
        self.assertEqual(self.base.supprimer_suivi(1, vente), "annulee")
        r = self.base.suivi(1)
        self.assertEqual((len(r), r[0]["quantite"], round(r[0]["prix_achat"], 2)), (1, 5, 67.48))  # tout est revenu
        self.base.vendre(1, i, 40, 0, 2)
        self.base.vendre(1, i, 60, 0)
        vente = next(r["id"] for r in self.base.suivi(1) if r["lot_id"])
        self.assertEqual(self.base.supprimer_suivi(1, vente), "annulee")                          # le reste du lot est déjà vendu
        self.assertEqual((self.base.bilan(1)["en_stock"], round(self.base.bilan(1)["investi_stock"], 2)), (1, 26.99))
        self.assertEqual((self.base.supprimer_suivi(1, i), self.base.supprimer_suivi(1, i)), ("supprime", ""))

    def test_frais_et_vente_simple(self):
        i = self.base.ajouter_achat(1, "iPhone 13", 100, pieces=20)
        self.assertEqual(self.base.vendre(1, i, 180, 5), 55)

    def test_plan_apres_une_vente(self):
        tableau.moteur_ram.preparer(self.base)
        tout = tableau.plan_ram(self.base, "RAM DDR4 5×8 Go PC portable", 67.48, 5)
        reste = tableau.plan_ram(self.base, "RAM DDR4 5×8 Go PC portable", 40.49, 3)
        self.assertEqual({o["envois"] for o in reste["options"]}, {2, 3})
        self.assertAlmostEqual(reste["seuil"], tout["seuil"], delta=0.01)
        self.assertEqual(len(tableau.plan_ram(self.base, "RAM DDR4 5×8 Go PC portable", 13.5, 1)["options"]), 1)

    def test_ancienne_base(self):
        """La colonne « quantite » s'ajoute toute seule, et le lot de 5 est reconnu."""
        with self.base.cnx() as db:
            db.execute("DROP TABLE suivi")
            db.execute("CREATE TABLE suivi (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, annonce_id INTEGER, modele TEXT, stockage INTEGER, prix_achat REAL, pieces REAL DEFAULT 0,"
                       " achete_le REAL, prix_vente REAL, frais_vente REAL DEFAULT 0, vendu_le REAL, note TEXT)")
            db.execute("INSERT INTO suivi (user_id, modele, prix_achat, achete_le) VALUES (1, 'RAM DDR4 5×8 Go PC portable', 67.48, 0), (1, 'iPhone 13', 100, 0)")
        self.assertEqual([r["quantite"] for r in sorted(base_neuve(self.d.name).suivi(1), key=lambda r: r["id"])], [5, 1])

    def test_port_compris_dans_l_achat(self):
        row = {"calcul": '{"total": 42.7, "port": 3.5, "reparations": []}', "total": 42.7}
        self.assertEqual(asyncio.run(self._modal(row)), "46.20")

    async def _modal(self, row):
        return discord_bot.ModalAchat(row).prix.default

    def test_iphone_en_panne_hors_du_marche(self):
        self._hors_du_marche("Écran cassé, le reste marche")

    def test_faux_prix_hors_du_marche(self):
        self._hors_du_marche("Prix fictif, faites une offre")

    def _hors_du_marche(self, description):
        with self.base.cnx() as db:
            db.execute("INSERT INTO annonces (id, vu_le, titre, url, image, prix, total, etat, modele, abime, statut) VALUES (5, ?, 'iPhone 13 128 Go', 'u', '', 90, 95.2, 'Bon état', 'iPhone 13', 0, 'candidat')", (time.time(),))
        s, vrai = moteur.Scanner(self.base), (vinted.telecharger, vinted.lire_fiche)
        vinted.telecharger = lambda u, priorite=False: u
        vinted.lire_fiche = lambda h: vinted.Fiche(titre="", description=description, image="", prix=90, disponible=True, reserve=False, vendeur="b")
        try:
            with self.base.cnx() as db:
                row = db.execute("SELECT * FROM annonces WHERE id=5").fetchone()
            s._analyser(row, 40) if s._analyser.__code__.co_argcount > 2 else s._analyser(row)
        finally:
            vinted.telecharger, vinted.lire_fiche = vrai
        with self.base.cnx() as db:
            self.assertEqual(db.execute("SELECT abime FROM annonces WHERE id=5").fetchone()[0], 1)


class Documentation(unittest.TestCase):
    def test_chaque_fichier_est_range(self):
        """documents.py refuse de tourner si un fichier du code n'est rangé nulle part."""
        import documents

        self.assertEqual(documents.oublies(), [])


if __name__ == "__main__":
    unittest.main()
