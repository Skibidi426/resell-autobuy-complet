"""Boucle Nuit #8 : détecteur de signaux d'arnaque et questions de vérification pré-achat."""
from __future__ import annotations

import asyncio
import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace as NS

import anti_arnaque as A
import assistant_nego
import radar_pepites as R
from assistant_ram import Handler, Serveur
from searcher import config, database

RACINE = Path(__file__).resolve().parents[1]
MOTS = ("marge", "revente", "resell", "bénéfice", "benefice", "urssaf")


def _event(root, url, titre, description="", prix=0, niche="", go=0, **extra):
    item = dict(url=url, titre=titre, description=description, prix=prix, disponible=True, niche=niche, go=go, **extra)
    with database(root) as db:
        db.execute("INSERT INTO events(url, data, ts, ms) VALUES(?,?,?,?)", (url, json.dumps(item), 1.0, 0))


def _sans_fuite(tc, texte):
    bas = str(texte or "").lower()
    for mot in MOTS:
        tc.assertNotIn(mot, bas, mot)


class SignauxRouges(unittest.TestCase):
    def test_paypal_amis(self):
        r = A.evaluer_risque_annonce("iPhone 12 64 Go", "Paiement PayPal entre amis uniquement, état correct", prix_cts=15000)
        self.assertEqual(r["niveau"], "rouge")
        self.assertTrue(any("PayPal" in s for s in r["signaux"]))

    def test_whatsapp_et_autres_hors_plateforme(self):
        for desc in ("Contactez-moi sur WhatsApp", "Écrivez sur Telegram", "Paiement par Lydia", "Virement bancaire accepté",
                     "Paiement hors Vinted possible", "Wero accepté", "Snapchat pour discuter"):
            r = A.evaluer_risque_annonce("iPhone 12 64 Go écran cassé", desc, prix_cts=9000, pannes=["ecran"])
            self.assertEqual(r["niveau"], "rouge", desc)

    def test_numero_telephone(self):
        r = A.evaluer_risque_annonce("iPhone 12", "Appelez-moi au 06 12 34 56 78 pour plus d'informations", prix_cts=12000)
        self.assertEqual(r["niveau"], "rouge")
        self.assertTrue(any("téléphone" in s for s in r["signaux"]))

    def test_clone(self):
        r = A.evaluer_risque_annonce("iPhone 13 Pro clone 1:1", "neuf sous blister jamais utilisé", prix_cts=9000)
        self.assertEqual(r["niveau"], "rouge")
        self.assertTrue(any("clone" in s for s in r["signaux"]))
        r = A.evaluer_risque_annonce("iPhone 14 Android", "fonctionne très bien, tout est ok", prix_cts=20000)
        self.assertEqual(r["niveau"], "rouge")

    def test_trouve_code_oublie(self):
        r = A.evaluer_risque_annonce("iPhone 11", "Trouvé dans le train, code oublié", prix_cts=4000)
        self.assertEqual(r["niveau"], "rouge")
        self.assertTrue(any("trouvé" in s for s in r["signaux"]))
        self.assertTrue(any("Code oublié" in s for s in r["signaux"]))

    def test_prix_bas_sans_panne(self):
        r = A.evaluer_risque_annonce("iPhone 13 128 Go", "Très bon état, fonctionne parfaitement, vendu avec boîte",
                                     prix_cts=7000, prix_revente_cts=30000)
        self.assertEqual(r["niveau"], "rouge")
        self.assertIn("Prix anormalement bas sans panne déclarée — risque arnaque ou défaut caché", r["signaux"])
        # Avec une panne déclarée, le prix bas n'est pas un signal rouge.
        r = A.evaluer_risque_annonce("iPhone 13 128 Go écran cassé", "Écran cassé, iCloud déconnecté, batterie 88 %, Face ID ok",
                                     prix_cts=7000, prix_revente_cts=30000, pannes=["ecran"])
        self.assertNotEqual(r["niveau"], "rouge")
        # La règle vise les iPhone, pas la RAM.
        r = A.evaluer_risque_annonce("DDR4 16 Go SO-DIMM", "barrette DDR4 16 Go SODIMM", prix_cts=1000,
                                     prix_revente_cts=2800, categorie="ddr4")
        self.assertNotEqual(r["niveau"], "rouge")


class SignauxAmbre(unittest.TestCase):
    def test_description_courte(self):
        r = A.evaluer_risque_annonce("iPhone 12 64 Go", "ok", prix_cts=12000)
        self.assertEqual(r["niveau"], "ambre")
        self.assertTrue(any("Description" in s for s in r["signaux"]))
        # Sous 80 €, une description courte ne suffit pas.
        r = A.evaluer_risque_annonce("iPhone 8", "ok", prix_cts=3000)
        self.assertEqual(r["niveau"], "vert")

    def test_icloud_face_id_batterie_non_precises(self):
        r = A.evaluer_risque_annonce("iPhone 12 écran cassé", "Écran cassé mais le téléphone s'allume encore",
                                     prix_cts=8000, pannes=["ecran"])
        self.assertEqual(r["niveau"], "ambre")
        texte = " | ".join(r["signaux"])
        self.assertIn("iCloud", texte)
        self.assertIn("Face ID", texte)
        self.assertIn("batterie", texte)

    def test_vendeur_sans_avis(self):
        r = A.evaluer_risque_annonce("iPhone 12 64 Go", "Très bon état, fonctionne parfaitement, boîte et câble",
                                     prix_cts=15000, avis_vendeur=0)
        self.assertEqual(r["niveau"], "ambre")
        self.assertTrue(any("avis" in s for s in r["signaux"]))
        r = A.evaluer_risque_annonce("iPhone 12 64 Go", "Très bon état, fonctionne parfaitement, boîte et câble",
                                     prix_cts=15000, avis_vendeur=12)
        self.assertEqual(r["niveau"], "vert")


class CasVertsEtFuite(unittest.TestCase):
    def test_vert(self):
        r = A.evaluer_risque_annonce("iPhone 12 écran cassé", "Écran cassé, iCloud déconnecté, batterie 85 %, Face ID et True Tone OK",
                                     prix_cts=8000, prix_revente_cts=22000, pannes=["ecran"])
        self.assertEqual(r["niveau"], "vert")
        self.assertEqual(r["score_risque"], 0)
        self.assertEqual(r["signaux"], [])
        self.assertTrue(1 <= len(r["questions_vendeur"]) <= 3)
        self.assertTrue(r["message_verif"])

    def test_questions_bornees_et_score_entier(self):
        r = A.evaluer_risque_annonce("iPhone 12 écran cassé", "ok", prix_cts=9000, pannes=["ecran"])
        self.assertTrue(1 <= len(r["questions_vendeur"]) <= 3)
        self.assertIsInstance(r["score_risque"], int)
        self.assertTrue(0 <= r["score_risque"] <= 100)

    def test_pas_de_fuite_interne(self):
        cas = [
            dict(titre="iPhone 12", description="PayPal entre proches", prix_cts=15000, prix_revente_cts=25000),
            dict(titre="iPhone 12 écran cassé", description="écran cassé", prix_cts=8000, prix_revente_cts=22000, pannes=["ecran"]),
            dict(titre="iPhone 13", description="Très bon état, fonctionne parfaitement", prix_cts=5000, prix_revente_cts=30000),
            dict(titre="iPhone 12", description="Très bon état, fonctionne parfaitement, boîte", prix_cts=15000),
        ]
        for c in cas:
            r = A.evaluer_risque_annonce(c.pop("titre"), c.pop("description"), **c)
            _sans_fuite(self, r["message_verif"])
            for q in r["questions_vendeur"]:
                _sans_fuite(self, q)
        self.assertEqual(A.filtrer_texte_vendeur("Bonjour\nMa marge est de 40 €\nMerci"), "Bonjour\nMerci")


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)


class Radar(Base):
    def _jeu(self):
        _event(self.root, "https://www.vinted.fr/items/11", "iPhone 12 64 Go écran cassé",
               "écran cassé, fonctionne, iCloud ok, batterie 85 %, Face ID ok", 8000, "iphone")
        _event(self.root, "https://www.vinted.fr/items/12", "iPhone 12 128 Go écran cassé",
               "écran cassé, contact WhatsApp uniquement", 8000, "iphone")
        _event(self.root, "https://www.vinted.fr/items/13", "iPhone 13 128 Go batterie HS",
               "batterie HS", 15000, "iphone")

    def test_rouges_exclus_par_defaut_et_inclus_sur_demande(self):
        self._jeu()
        p = R.radar_pepites(self.root)
        titres = [x["titre"] for x in p["pepites"]]
        self.assertIn("iPhone 12 64 Go écran cassé", titres)
        self.assertNotIn("iPhone 12 128 Go écran cassé", titres)
        self.assertGreaterEqual(p["nb_risques_exclus"], 1)
        self.assertFalse(p["inclure_risques"])
        for x in p["pepites"]:
            self.assertIn(x["risque"]["niveau"], ("vert", "ambre"))
            self.assertIn("message_verif", x["risque"])
            _sans_fuite(self, x["risque"]["message_verif"])
        inclus = R.radar_pepites(self.root, query={"inclure_risques": "1"})
        rouges = [x for x in inclus["pepites"] if x["titre"] == "iPhone 12 128 Go écran cassé"]
        self.assertEqual(len(rouges), 1)
        self.assertEqual(rouges[0]["risque"]["niveau"], "rouge")
        self.assertTrue(inclus["inclure_risques"])
        with self.assertRaises(R.ErreurRadar):
            R.radar_pepites(self.root, query={"inclure_risques": "2"})

    def test_ambre_signale(self):
        self._jeu()
        p = R.radar_pepites(self.root)
        ambres = [x for x in p["pepites"] if x["titre"] == "iPhone 13 128 Go batterie HS"]
        self.assertEqual(len(ambres), 1)
        self.assertEqual(ambres[0]["risque"]["niveau"], "ambre")

    def test_embed_pepites(self):
        self._jeu()
        carte = R.embed_pepites(R.radar_pepites(self.root, query={"limite": 5}))
        texte = "\n".join(f.value for f in carte.fields)
        self.assertNotIn("WhatsApp", texte)
        self.assertIn("⚠️", texte)
        inclus = R.embed_pepites(R.radar_pepites(self.root, query={"limite": 5, "inclure_risques": "1"}))
        texte = "\n".join(f.value for f in inclus.fields)
        self.assertIn("🔴", texte)


class Http(Base):
    def setUp(self):
        super().setUp()
        self.httpd = Serveur(("127.0.0.1", 0), Handler)
        self.httpd.origin = "http://127.0.0.1:%d" % self.httpd.server_port
        self.httpd.instance = "test"
        self.httpd.root = self.root
        self.httpd.cfg = dict(config(), port=self.httpd.server_port)
        self.httpd.worker = NS(is_alive=lambda: True)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)

    def _stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)

    def req(self, methode, chemin, corps=None):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        entetes = {"Host": "127.0.0.1:%d" % self.httpd.server_port}
        data = None
        if corps is not None:
            data = json.dumps(corps).encode("utf-8")
            entetes["Content-Type"] = "application/json"
            entetes["Origin"] = self.httpd.origin
        conn.request(methode, chemin, body=data, headers=entetes)
        resp = conn.getresponse()
        brut = resp.read()
        conn.close()
        try:
            return resp.status, json.loads(brut or b"{}")
        except ValueError:
            return resp.status, brut.decode("utf-8", "replace")

    def test_api_radar_inclure_risques(self):
        Radar._jeu(self)
        code, p = self.req("GET", "/api/radar/pepites")
        self.assertEqual(code, 200, p)
        self.assertNotIn("iPhone 12 128 Go écran cassé", [x["titre"] for x in p["pepites"]])
        self.assertTrue(all("risque" in x for x in p["pepites"]))
        code, p = self.req("GET", "/api/radar/pepites?inclure_risques=1")
        self.assertEqual(code, 200, p)
        self.assertIn("iPhone 12 128 Go écran cassé", [x["titre"] for x in p["pepites"]])
        code, p = self.req("GET", "/api/radar/pepites?inclure_risques=oui-non")
        self.assertEqual(code, 400, p)

    def test_api_nego_risque(self):
        code, plan = self.req("POST", "/api/nego/calculer", {
            "titre": "iPhone 12 écran cassé", "description": "écran cassé, paiement PayPal entre amis",
            "prix_annonce_euros": "80"})
        self.assertEqual(code, 200, plan)
        self.assertEqual(plan["risque"]["niveau"], "rouge")
        self.assertTrue(plan["alerte_risque"])
        self.assertIn("Risque", plan["verdict_risque"])
        _sans_fuite(self, plan["risque"]["message_verif"])
        code, plan = self.req("POST", "/api/nego/calculer", {
            "titre": "iPhone 12 écran cassé", "description": "écran cassé, iCloud déconnecté, batterie 85 %, Face ID ok",
            "prix_annonce_euros": "80"})
        self.assertEqual(code, 200, plan)
        self.assertEqual(plan["risque"]["niveau"], "vert")
        self.assertFalse(plan["alerte_risque"])


class Discord(Base):
    def test_nego_champ_risque(self):
        plan = assistant_nego.plan_depuis_commande("80", "iPhone 12 écran cassé clone 1:1", "vinted", self.root, {})
        self.assertEqual(plan["risque"]["niveau"], "rouge")
        carte = assistant_nego.embed_nego(plan)
        noms = [f.name for f in carte.fields]
        self.assertIn("🛡️ Risque / Vérif", noms)
        valeur = [f.value for f in carte.fields if f.name == "🛡️ Risque / Vérif"][0]
        self.assertIn("Question à poser", valeur)

        plan = assistant_nego.plan_depuis_commande(
            "80", "iPhone 12 écran cassé, iCloud déconnecté, batterie 85 %, Face ID ok", "vinted", self.root, {})
        # Le titre seul sert de description : pas de rouge attendu ici.
        self.assertNotEqual(plan["risque"]["niveau"], "rouge")

    def test_pepites_discord_filtre_rouge(self):
        import discord
        import rapport_nuit
        from discord import app_commands

        Radar._jeu(self)
        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        rapport_nuit.enregistrer_commandes(client, 42, lambda: self.root, lambda: {"proprietaire_id": 42}, None)
        cmd = client.tree.get_command("pepites")
        envois = []

        class Reponse:
            async def defer(self, **kw):
                envois.append(("defer", None, kw))

            async def send_message(self, contenu=None, **kw):
                envois.append(("refus", contenu, kw))

        class Suivi:
            async def send(self, contenu=None, **kw):
                envois.append(("suite", contenu, kw))

        intr = NS(user=NS(id=42), response=Reponse(), followup=Suivi())
        asyncio.run(cmd.callback(intr, "tout"))
        carte = [e for e in envois if e[0] == "suite"][0][2]["embed"]
        texte = "\n".join(f.value for f in carte.fields)
        self.assertNotIn("écran cassé](https://www.vinted.fr/items/12)", texte)
        self.assertNotIn("items/12", texte)
        self.assertIn("⚠️", texte)


class Interface(unittest.TestCase):
    def test_ui_risque_sans_js_inline(self):
        js = (RACINE / "static" / "app.js").read_text(encoding="utf-8")
        css = (RACINE / "static" / "stripe.css").read_text(encoding="utf-8")
        self.assertIn("Copier questions de vérif", js)
        self.assertIn("blocRisqueNego", js)
        self.assertIn("Vigilance", js)
        self.assertIn(".nego-risque-rouge", css)
        bloc = js[js.index("Bandeau de risque"):js.index("function lignePepite")]
        self.assertNotIn("innerHTML", bloc)
        self.assertNotIn("onclick", bloc)


if __name__ == "__main__":
    unittest.main()
