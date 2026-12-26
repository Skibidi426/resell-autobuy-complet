"""Assistant de négociation Vinted + Leboncoin : calcul, anti-fuite, API CRM, Discord /nego."""
from __future__ import annotations

import asyncio
import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace as NS

import assistant_nego as N

RACINE = Path(__file__).resolve().parents[1]
INTERDITS = ("marge", "revente", "resell", "bénéfice", "benefice", "urssaf", "profit", "plafond", "budget")

CAS_MESSAGES = [
    ("iPhone 12 64Go écran cassé", 9000, "vinted"),
    ("iPhone 13 128Go batterie 78%", 15000, "vinted"),
    ("iPhone 12 écran cassé", 25000, "leboncoin"),
    ("iPhone 11 vitre arrière cassée et batterie 75%", 7000, "leboncoin"),
    ("iPhone 12", 12050, "vinted"),
    ("iPhone 13 mini écran fissuré face id hs", 11000, "vinted"),
    ("DDR5 32 Go", 6000, "vinted"),
    ("DDR4 sodimm 16Go", 2000, "leboncoin"),
]


class Calcul(unittest.TestCase):
    def test_centimes_exacts_et_euros_convertis(self):
        a = N.calculer_plan_nego("iPhone 12 écran cassé", prix_annonce_centimes=12050)
        b = N.calculer_plan_nego("iPhone 12 écran cassé", prix_annonce_euros="120,50")
        c = N.calculer_plan_nego("iPhone 12 écran cassé", prix_annonce_euros=120.5)
        for p in (a, b, c):
            self.assertEqual(p["prix_annonce_centimes"], 12050)
        self.assertEqual(a["prix_max_rentable_centimes"], b["prix_max_rentable_centimes"])
        for cle in ("prix_max_rentable_centimes", "offre_ouverture_centimes", "contre_offre_max_centimes",
                    "marge_ouverture_centimes", "marge_plafond_centimes"):
            self.assertIsInstance(a[cle], int, cle)

    def test_prix_invalide_refuse(self):
        for mauvais in (0, -5, True, 12.5, "abc"):
            with self.subTest(prix=mauvais), self.assertRaises(ValueError):
                N.calculer_plan_nego("iPhone 12", prix_annonce_centimes=mauvais)
        with self.assertRaises(ValueError):
            N.calculer_plan_nego("iPhone 12")
        with self.assertRaises(ValueError):
            N.calculer_plan_nego("iPhone 12", prix_annonce_euros="-3")

    def test_budget_230_tout_compris_et_marge_55(self):
        p = N.calculer_plan_nego("iPhone 12 écran cassé", prix_annonce_centimes=25000)
        self.assertTrue(p["faisable"])
        self.assertEqual(p["budget_max_centimes"], 23000)
        self.assertEqual(p["marge_nette_cible_centimes"], 5500)
        self.assertLessEqual(p["cout_total_plafond_centimes"], 23000)
        self.assertGreaterEqual(p["marge_plafond_centimes"], 5500)
        self.assertEqual(p["contre_offre_max_centimes"], p["prix_max_rentable_centimes"])
        # Un euro de plus au plafond casserait la marge cible ou le budget.
        plus = p["prix_max_rentable_centimes"] + 100
        if plus <= 25000:
            from diagnostic_reparation import estimer_frais_cts
            total = plus + estimer_frais_cts(plus, "vinted") + p["cout_pieces_centimes"]
            self.assertTrue(total > 23000 or p["marge_plafond_centimes"] - (plus - p["prix_max_rentable_centimes"]) < 5500
                            or p["prix_max_rentable_centimes"] == 25000)

    def test_budget_reduit_borne_le_plafond(self):
        large = N.calculer_plan_nego("iPhone 13", prix_annonce_centimes=20000)
        serre = N.calculer_plan_nego("iPhone 13", prix_annonce_centimes=20000, budget_max_centimes=12000)
        self.assertLess(serre["prix_max_rentable_centimes"], large["prix_max_rentable_centimes"])
        self.assertLessEqual(serre["cout_total_plafond_centimes"], 12000)

    def test_plafond_borne_au_prix_annonce(self):
        p = N.calculer_plan_nego("iPhone 13 128Go batterie 78%", prix_annonce_centimes=15000)
        self.assertEqual(p["statut_prix"], "deja_pepite")
        self.assertEqual(p["prix_max_rentable_centimes"], 15000)
        self.assertLessEqual(p["offre_ouverture_centimes"], 15000)

    def test_statuts_negociable_et_trop_cher(self):
        base = N.calculer_plan_nego("iPhone 12 écran cassé", prix_annonce_centimes=25000)
        plafond = base["prix_max_rentable_centimes"]
        proche = N.calculer_plan_nego("iPhone 12 écran cassé", prix_annonce_centimes=plafond + plafond * 20 // 100)
        self.assertEqual(proche["statut_prix"], "negociable")
        loin = N.calculer_plan_nego("iPhone 12 écran cassé", prix_annonce_centimes=plafond * 3)
        self.assertEqual(loin["statut_prix"], "trop_cher")
        self.assertTrue(loin["messages"])

    def test_arrondi_ouverture_5_euros_et_plancher(self):
        for plafond in range(500, 60000, 137):
            offre = N._arrondir_ouverture(plafond, 10**6)
            self.assertLessEqual(offre, plafond)
            self.assertGreaterEqual(offre * 100, plafond * 75, plafond)
            if plafond >= 2500:
                self.assertGreaterEqual(offre * 100, plafond * 80 - 100, plafond)
                self.assertLessEqual(offre * 100, plafond * 85 + 100, plafond)
            if offre != plafond * 80 // 100:
                self.assertEqual(offre % 100, 0, (plafond, offre))  # 5 EUR, ou 1 EUR pour les petits plafonds
        self.assertEqual(N._arrondir_ouverture(10000, 10000), 8000)
        self.assertEqual(N._arrondir_ouverture(9000, 5000), 5000)

    def test_exclusions_icloud_imei_carte_mere(self):
        for titre, mot in (
            ("iPhone 11 icloud bloqué écran cassé", "iCloud"),
            ("iPhone 12 imei blacklisté", "IMEI"),
            ("iPhone XR pour pièces carte mère HS", "carte mère"),
        ):
            with self.subTest(titre=titre):
                p = N.calculer_plan_nego(titre, prix_annonce_centimes=5000)
                self.assertFalse(p["faisable"])
                self.assertEqual(p["statut_prix"], "a_eviter")
                self.assertIn(mot, p["motif_refus"])
                self.assertEqual(p["messages"], [])
                self.assertIsNone(p["offre_ouverture_centimes"])

    def test_hors_budget_irrecuperable(self):
        p = N.calculer_plan_nego("iPhone 15 Pro Max écran cassé", prix_annonce_centimes=20000, budget_max_centimes=3000)
        self.assertFalse(p["faisable"])
        self.assertEqual(p["messages"], [])

    def test_taux_urssaf_reduit_la_marge_et_mention(self):
        zero = N.calculer_plan_nego("iPhone 12 écran cassé", prix_annonce_centimes=9000, taux_urssaf=0)
        plus = N.calculer_plan_nego("iPhone 12 écran cassé", prix_annonce_centimes=9000, taux_urssaf=0.123)
        self.assertIn("avant URSSAF", zero["mention_marge_urssaf"])
        self.assertIn("après cotisations", plus["mention_marge_urssaf"])
        self.assertLess(plus["marge_plafond_centimes"], zero["marge_plafond_centimes"])

    def test_frais_explicites(self):
        p = N.calculer_plan_nego("iPhone 12 écran cassé", prix_annonce_centimes=25000, frais_port_protection_centimes=0)
        self.assertEqual(p["frais_plafond_centimes"], 0)

    def test_modele_et_pannes_explicites(self):
        p = N.calculer_plan_nego("", modele="iPhone 12", pannes=["ecran", "batterie"], prix_annonce_euros="100")
        self.assertTrue(p["faisable"])
        self.assertEqual(p["pannes"], ["ecran", "batterie"])
        self.assertIn("écran fissuré", p["messages"][2]["texte"])

    def test_ram_ddr4_ddr5(self):
        for titre, gen in (("DDR5 32 Go", "ddr5"), ("DDR5 2x16Go", "ddr5"), ("DDR4 sodimm 16Go", "ddr4"), ("DDR4 dimm 2x8", "ddr4")):
            with self.subTest(titre=titre):
                p = N.calculer_plan_nego(titre, prix_annonce_centimes=1500)
                self.assertEqual(p["type_annonce"], gen)
                self.assertTrue(p["faisable"], p.get("motif_refus"))
                self.assertEqual(len(p["messages"]), 3)
                self.assertLessEqual(p["offre_ouverture_centimes"], p["prix_max_rentable_centimes"])
                self.assertGreaterEqual(p["marge_plafond_centimes"], p["marge_nette_cible_centimes"])
        hs = N.calculer_plan_nego("DDR4 16Go HS pour pièces", prix_annonce_centimes=500)
        self.assertFalse(hs["faisable"])
        self.assertEqual(hs["messages"], [])

    def test_trois_messages_et_tons(self):
        p = N.calculer_plan_nego("iPhone 12 écran cassé", prix_annonce_centimes=9000, plateforme="leboncoin")
        self.assertEqual([m["ton"] for m in p["messages"]], ["poli", "rapide", "argumente"])
        self.assertEqual([m["libelle"] for m in p["messages"]], ["Poli & courtois", "Rapide / paiement immédiat", "Argumenté sur la panne"])
        self.assertIn("récupérer", p["messages"][1]["texte"])
        offre = N.euros_message(p["offre_ouverture_centimes"])
        for m in p["messages"]:
            self.assertIn(offre + " €", m["texte"])

    def test_non_fuite_messages(self):
        for titre, prix, plat in CAS_MESSAGES:
            for taux in (0, 0.123):
                p = N.calculer_plan_nego(titre, prix_annonce_centimes=prix, plateforme=plat, taux_urssaf=taux)
                if not p["faisable"]:
                    continue
                self.assertEqual(len(p["messages"]), 3, titre)
                for m in p["messages"]:
                    bas = m["texte"].lower()
                    for mot in INTERDITS:
                        self.assertNotIn(mot, bas, (titre, m["ton"], mot))
                    self.assertFalse(N.message_contient_fuite(m["texte"]))


class Api(unittest.TestCase):
    def setUp(self):
        from assistant_ram import Handler, Serveur
        from searcher import config

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.httpd = Serveur(("127.0.0.1", 0), Handler)
        self.httpd.origin = f"http://127.0.0.1:{self.httpd.server_port}"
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

    def _post(self, chemin, corps, **modifs):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        headers = {
            "Host": f"127.0.0.1:{self.httpd.server_port}",
            "Origin": self.httpd.origin,
            "Content-Type": "application/json",
        }
        for cle, valeur in modifs.items():
            nom = cle.replace("_", "-").title()
            if valeur is None:
                headers.pop(nom, None)
            else:
                headers[nom] = valeur
        conn.request("POST", chemin, body=json.dumps(corps).encode("utf-8"), headers=headers)
        rep = conn.getresponse()
        brut = rep.read()
        conn.close()
        try:
            return rep.status, json.loads(brut or b"{}")
        except ValueError:
            return rep.status, {}

    def test_calcul_valide(self):
        code, p = self._post("/api/nego/calculer", {"titre": "iPhone 12 écran cassé", "prix_annonce_euros": "90"})
        self.assertEqual(code, 200)
        self.assertTrue(p["ok"])
        self.assertTrue(p["faisable"])
        self.assertEqual(p["prix_annonce_centimes"], 9000)
        self.assertEqual(len(p["messages"]), 3)
        self.assertFalse(p["envoi_automatique"])
        self.assertIn("prix_max_rentable_texte", p)

    def test_exclusion_via_api(self):
        code, p = self._post("/api/nego/calculer", {"annonce": "iPhone 12 icloud bloqué", "prix": 60})
        self.assertEqual(code, 200)
        self.assertFalse(p["faisable"])
        self.assertEqual(p["messages"], [])

    def test_erreurs_400(self):
        for corps in (
            {},
            {"titre": "iPhone 12"},
            {"titre": "iPhone 12", "prix_annonce_centimes": "9000"},
            {"titre": "iPhone 12", "prix_annonce_centimes": -1},
            {"titre": "iPhone 12", "prix": 90, "plateforme": "ebay"},
            {"titre": "iPhone 12", "prix": 90, "champ_inconnu": 1},
            {"titre": "iPhone 12", "prix": 90, "pannes": ["moteur"]},
            {"titre": 12, "prix": 90},
            {"titre": "iPhone 12", "prix": 90, "taux_urssaf": "abc"},
        ):
            with self.subTest(corps=corps):
                code, _ = self._post("/api/nego/calculer", corps)
                self.assertEqual(code, 400)
        code, _ = self._post("/api/nego/inexistant", {})
        self.assertEqual(code, 404)

    def test_securite_origin_host_et_type(self):
        corps = {"titre": "iPhone 12 écran cassé", "prix": 90, "enregistrer": True}
        for chemin in ("/api/nego/calculer", "/api/nego/suivi"):
            for modifs in ({"Origin": None}, {"Origin": "http://evil.example"}, {"Host": "evil.example:1234"}, {"Content_Type": "text/plain"}):
                with self.subTest(chemin=chemin, modifs=modifs):
                    code, _ = self._post(chemin, corps, **modifs)
                    self.assertEqual(code, 403)
        self.assertFalse((self.root / N.SUIVI_FICHIER).exists())

    def test_suivi_local(self):
        code, p = self._post("/api/nego/suivi", {"titre": "iPhone 12 écran cassé", "prix": 90,
                                                 "url": "https://www.vinted.fr/items/123456", "enregistrer": True})
        self.assertEqual(code, 200)
        self.assertEqual(len(p["offres"]), 1)
        offre = p["offres"][0]
        self.assertEqual(offre["etat"], "préparée")
        self.assertFalse(offre["envoye"])
        self.assertEqual(offre["version"], 1)
        self.assertTrue(offre["empreinte"])
        code, p = self._post("/api/nego/suivi", {"titre": "iPhone 12 écran cassé", "prix": 90,
                                                 "url": "https://www.vinted.fr/items/123456", "enregistrer": True})
        self.assertEqual(len(p["offres"]), 1)
        self.assertEqual(p["offres"][0]["version"], 2)
        code, _ = self._post("/api/nego/suivi", {"titre": "iPhone 12 icloud bloqué", "prix": 60, "enregistrer": True})
        self.assertEqual(code, 400)
        code, _ = self._post("/api/nego/suivi", {"titre": "iPhone 12", "prix": 60, "url": "https://evil.example/x", "enregistrer": True})
        self.assertEqual(code, 400)
        code, p = self._post("/api/nego/suivi", {})
        self.assertEqual(code, 200)
        self.assertEqual(len(p["offres"]), 1)


class Interface(unittest.TestCase):
    def test_bouton_modale_et_csp(self):
        js = (RACINE / "static" / "app.js").read_text(encoding="utf-8")
        html = (RACINE / "tableau.html").read_text(encoding="utf-8")
        self.assertIn("boutonNegocier(demandeNegoFlux(a)", js)
        self.assertIn("boutonNegocier(demandeNegoReparation(x))", js)
        self.assertIn("api('api/nego/calculer', demande)", js)
        self.assertIn("api('api/nego/suivi', corps)", js)
        bloc = js.split("Assistant de négociation (Boucle nuit 3)")[1].split("initAlertesFlux();")[0]
        self.assertNotIn("innerHTML", bloc)
        self.assertNotIn("onclick", bloc)
        self.assertIn("text: 'Copier'", bloc)
        self.assertIn("'Copié'", bloc)
        self.assertIn("Enregistrer dans le suivi d'offres", bloc)
        self.assertNotIn("onclick=", html)


class Discord(unittest.TestCase):
    def _client(self):
        import discord
        from discord import app_commands
        import rapport_nuit

        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        rapport_nuit.enregistrer_commandes(client, 42, lambda: Path("."), lambda: {}, None)
        return client

    def test_commande_enregistree_avec_parametres(self):
        client = self._client()
        cmd = client.tree.get_command("nego")
        self.assertIsNotNone(cmd)
        self.assertIsNotNone(client.tree.get_command("reparation"))
        self.assertIsNotNone(client.tree.get_command("bilan"))
        params = {p.name: p for p in cmd.parameters}
        self.assertEqual(set(params), {"prix", "annonce", "plateforme"})
        self.assertTrue(params["prix"].required)
        self.assertTrue(params["annonce"].required)
        self.assertFalse(params["plateforme"].required)
        self.assertEqual({c.value for c in params["plateforme"].choices}, {"vinted", "leboncoin"})

    def _interaction(self, uid):
        envois = []

        class Reponse:
            async def send_message(self, contenu=None, **kw):
                envois.append(("refus", contenu, kw))

            async def defer(self, **kw):
                envois.append(("defer", None, kw))

        class Suivi:
            async def send(self, contenu=None, **kw):
                envois.append(("suite", contenu, kw))

        return NS(user=NS(id=uid), response=Reponse(), followup=Suivi()), envois

    def test_proprietaire_uniquement_et_sortie(self):
        cmd = self._client().tree.get_command("nego")
        intrus, envois = self._interaction(7)
        asyncio.run(cmd.callback(intrus, "90", "iPhone 12 écran cassé", None))
        self.assertEqual(envois[0][0], "refus")
        self.assertTrue(envois[0][2].get("ephemeral"))

        proprio, envois = self._interaction(42)
        asyncio.run(cmd.callback(proprio, "250", "iPhone 12 écran cassé", None))
        carte = [e for e in envois if e[0] == "suite"][0][2]["embed"]
        self.assertIn("Trop cher", carte.title)
        champs = {f.name: f.value for f in carte.fields}
        self.assertIn("🎯 Plafond rentable", champs)
        self.assertIn("💬 Offre d'ouverture", champs)
        self.assertIn("avant URSSAF", champs["📈 Marge nette estimée"])
        self.assertIn("écran fissuré", champs["📋 Message argumenté (copier-coller)"])
        for mot in ("marge nette", "revente", "urssaf"):
            self.assertNotIn(mot, champs["📋 Message argumenté (copier-coller)"].lower())

        proprio, envois = self._interaction(42)
        asyncio.run(cmd.callback(proprio, "50", "iPhone 11 icloud bloqué", None))
        carte = [e for e in envois if e[0] == "suite"][0][2]["embed"]
        self.assertIn("À éviter", carte.title)
        self.assertNotIn("📋 Message argumenté (copier-coller)", [f.name for f in carte.fields])

        proprio, envois = self._interaction(42)
        asyncio.run(cmd.callback(proprio, "abc", "iPhone 12", None))
        self.assertIn("impossible", [e for e in envois if e[0] == "suite"][0][1])


if __name__ == "__main__":
    unittest.main()
