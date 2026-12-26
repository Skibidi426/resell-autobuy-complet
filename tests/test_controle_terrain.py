"""Mode Terrain : checklist main propre, recalcul du prix sur place, API CRM et Discord /terrain."""
import json
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import controle_terrain as CT  # noqa: E402
from assistant_ram import Handler, Serveur  # noqa: E402

# IMEI de test valide (clé de Luhn correcte) et sa variante fausse.
IMEI_OK = "490154203237518"
IMEI_KO = "490154203237519"


class Checklist(unittest.TestCase):
    def test_trois_eliminatoires_et_cinq_rapides(self):
        c = CT.checklist_terrain()
        self.assertEqual(c["duree_secondes"], 60)
        self.assertEqual([x["code"] for x in c["eliminatoires"]], ["icloud_off", "imei_ok", "sans_mdm"])
        self.assertEqual([x["code"] for x in c["rapides"]],
                         ["face_id", "ecran_origine", "batterie_ok", "cameras_audio", "charge_chassis"])
        self.assertTrue(all(x["eliminatoire"] for x in c["eliminatoires"]))
        self.assertFalse(any(x["eliminatoire"] for x in c["rapides"]))

    def test_ecran_eteint(self):
        c = CT.checklist_terrain(ecran_allume=False)
        self.assertFalse(c["ecran_allume"])
        self.assertIn("note", c["eliminatoires"][0])

    def test_luhn(self):
        self.assertTrue(CT.imei_valide(IMEI_OK))
        self.assertTrue(CT.imei_valide("49 015420 323751 8"))
        self.assertFalse(CT.imei_valide(IMEI_KO))
        self.assertFalse(CT.imei_valide("12345"))
        self.assertFalse(CT.imei_valide(""))


class Verdicts(unittest.TestCase):
    def test_stop_icloud(self):
        r = CT.evaluer_terrain("iPhone 13", 12000, bloquants_ko=["icloud_off"])
        self.assertEqual(r["verdict"], "STOP")
        self.assertEqual(r["prix_max_recommande_cts"], 0)
        self.assertIn("iCloud", r["raison"])

    def test_stop_mdm(self):
        r = CT.evaluer_terrain("iPhone 13", 12000, bloquants_ko=["sans_mdm"])
        self.assertEqual(r["verdict"], "STOP")
        self.assertEqual(r["prix_max_recommande_cts"], 0)
        self.assertIn("MDM", r["raison"])

    def test_stop_imei_luhn_invalide(self):
        r = CT.evaluer_terrain("iPhone 13", 12000, imei=IMEI_KO)
        self.assertEqual(r["verdict"], "STOP")
        self.assertEqual(r["prix_max_recommande_cts"], 0)
        self.assertFalse(r["imei_valide"])
        self.assertIn("Luhn", r["raison"])

    def test_imei_valide_ne_bloque_pas(self):
        r = CT.evaluer_terrain("iPhone 13", 12000, imei=IMEI_OK)
        self.assertEqual(r["verdict"], "ACHETER")
        self.assertTrue(r["imei_valide"])

    def test_acheter_prix_convenu_passe(self):
        # iPhone 13 : revente 310 €, marge 55 €, budget 230 € -> prix max 230 €.
        r = CT.evaluer_terrain("iPhone 13", 12000)
        self.assertEqual(r["verdict"], "ACHETER")
        self.assertEqual(r["prix_max_recommande_cts"], 23000)
        self.assertEqual(r["marge_au_prix_convenu_cts"], 19000)
        self.assertEqual(r["marge_au_prix_recommande_cts"], 8000)

    def test_renegocier_batterie_surprise_centimes_exacts(self):
        # Batterie iPhone 13 = 30 € : budget 230 - 30 = 200 € -> prix max 200 €.
        r = CT.evaluer_terrain("iPhone 13", 22000, defauts_decouverts=["batterie"])
        self.assertEqual(r["verdict"], "RENEGOCIER")
        self.assertEqual(r["cout_pieces_cts"], 3000)
        self.assertEqual(r["decote_pieces_cts"], 3000)
        self.assertEqual(r["prix_max_recommande_cts"], 20000)
        self.assertEqual(r["marge_au_prix_convenu_cts"], 31000 - 22000 - 3000)
        self.assertEqual(r["marge_au_prix_recommande_cts"], 31000 - 20000 - 3000)
        self.assertEqual(r["phrase_vendeur"],
                         "Comme il faut aussi remplacer la batterie, je peux aller jusqu'à 200 € maximum aujourd'hui.")

    def test_renegocier_camera_surprise(self):
        # Caméra iPhone 13 = 52 € : budget 230 - 52 = 178 € -> arrondi bas 175 €.
        r = CT.evaluer_terrain("iPhone 13", 19000, defauts_decouverts=["camera"])
        self.assertEqual(r["verdict"], "RENEGOCIER")
        self.assertEqual(r["cout_pieces_cts"], 5200)
        self.assertEqual(r["prix_max_recommande_cts"], 17500)
        self.assertEqual(r["prix_max_recommande_cts"] % 500, 0)

    def test_panne_prevue_pas_une_surprise(self):
        r = CT.evaluer_terrain("iPhone 13", 15000, pannes_prevues=["batterie"], defauts_decouverts=["batterie"])
        self.assertEqual(r["defauts_surprise"], [])
        self.assertEqual(r["cout_pieces_cts"], 3000)
        self.assertEqual(r["decote_pieces_cts"], 0)

    def test_face_id_malus_revente(self):
        r = CT.evaluer_terrain("iPhone 12 Pro Max", 30000, pannes_prevues=["ecran"], defauts_decouverts=["face_id"])
        self.assertEqual(r["malus_revente_cts"], 6600)
        self.assertEqual(r["prix_max_recommande_cts"], 7000)
        self.assertEqual(r["verdict"], "RENEGOCIER")
        self.assertIn("Face ID ne fonctionne pas", r["phrase_vendeur"])

    def test_stop_non_rentable(self):
        r = CT.evaluer_terrain("iPhone 11", 10000, defauts_decouverts=["ecran", "face_id", "camera", "chassis"])
        self.assertEqual(r["verdict"], "STOP")
        self.assertEqual(r["prix_max_recommande_cts"], 0)

    def test_prix_max_multiple_de_5_euros(self):
        for modele in ("iPhone 11", "iPhone 12", "iPhone 13 Pro", "iPhone 14", "iPhone 15 Pro"):
            for defauts in ([], ["batterie"], ["ecran"], ["vitre_arriere", "camera"]):
                r = CT.evaluer_terrain(modele, 5000, defauts_decouverts=defauts)
                self.assertEqual(r["prix_max_recommande_cts"] % 500, 0, (modele, defauts))

    def test_modele_abrege(self):
        self.assertEqual(CT.evaluer_terrain("13 pro", 10000)["modele"], "iPhone 13 Pro")

    def test_entrees_invalides(self):
        for args in (("iPhone 99", 1000), ("", 1000)):
            with self.assertRaises(ValueError):
                CT.evaluer_terrain(*args)
        with self.assertRaises(ValueError):
            CT.evaluer_terrain("iPhone 13", 10.5)
        with self.assertRaises(ValueError):
            CT.evaluer_terrain("iPhone 13", -1)
        with self.assertRaises(ValueError):
            CT.evaluer_terrain("iPhone 13", 1000, defauts_decouverts=["ecran_magique"])
        with self.assertRaises(ValueError):
            CT.evaluer_terrain("iPhone 13", 1000, bloquants_ko=["autre"])


class AntiFuite(unittest.TestCase):
    def test_phrase_vendeur_sans_fuite(self):
        cas = [
            ("iPhone 13", 12000, None, None, None),
            ("iPhone 13", 22000, None, ["batterie"], None),
            ("iPhone 13", 19000, None, ["camera", "ecran"], None),
            ("iPhone 11", 15000, None, None, None),
            ("iPhone 13", 12000, None, None, ["icloud_off"]),
            ("iPhone 13", 12000, None, None, ["sans_mdm"]),
            ("iPhone 13", 12000, None, None, ["imei_ok"]),
            ("iPhone 11", 10000, None, ["ecran", "face_id", "camera", "chassis"], None),
            ("iPhone 12 Pro Max", 30000, ["ecran"], ["face_id"], None),
        ]
        verdicts = set()
        for modele, prix, prevues, dec, bloq in cas:
            r = CT.evaluer_terrain(modele, prix, pannes_prevues=prevues, defauts_decouverts=dec, bloquants_ko=bloq)
            verdicts.add(r["verdict"])
            phrase = r["phrase_vendeur"]
            self.assertTrue(phrase)
            self.assertFalse(CT.phrase_contient_fuite(phrase), phrase)
            for mot in ("marge", "revente", "resell", "fournisseur", "bénéfice", "profit"):
                self.assertNotIn(mot, phrase.lower())
            # Le prix de revente estimé ne doit jamais apparaître dans la phrase.
            self.assertNotIn(CT.euros_cts(r["prix_revente_estime_cts"]), phrase)
        self.assertEqual(verdicts, {"ACHETER", "RENEGOCIER", "STOP"})


class Api(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.httpd = Serveur(("127.0.0.1", 0), Handler)
        self.httpd.root = self.root
        self.httpd.origin = f"http://127.0.0.1:{self.httpd.server_port}"
        self.httpd.cfg = dict(port=self.httpd.server_port, taux_urssaf=0.0)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(5)
        self.tmp.cleanup()

    def _post(self, chemin, corps):
        with closing(HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)) as conn:
            data = json.dumps(corps).encode("utf-8")
            conn.request("POST", chemin, body=data, headers={
                "Content-Type": "application/json",
                "Origin": self.httpd.origin,
            })
            rep = conn.getresponse()
            brut = rep.read()
            return rep.status, json.loads(brut or b"{}")

    def test_200_acheter(self):
        code, r = self._post("/api/terrain/verifier", {"modele": "iPhone 13", "prix_convenu_cts": 12000})
        self.assertEqual(code, 200, r)
        self.assertEqual(r["verdict"], "ACHETER")
        self.assertTrue(r["ok"])
        self.assertEqual(len(r["checklist"]["eliminatoires"]), 3)

    def test_200_prix_en_euros_et_renegocier(self):
        code, r = self._post("/api/terrain/verifier",
                             {"modele": "iPhone 13", "prix_convenu_euros": "220", "defauts_decouverts": ["batterie"]})
        self.assertEqual(code, 200, r)
        self.assertEqual(r["prix_convenu_cts"], 22000)
        self.assertEqual(r["verdict"], "RENEGOCIER")
        self.assertEqual(r["prix_max_recommande_cts"], 20000)

    def test_200_stop_imei(self):
        code, r = self._post("/api/terrain/verifier", {"modele": "iPhone 13", "prix_convenu_cts": 12000, "imei": IMEI_KO})
        self.assertEqual(code, 200, r)
        self.assertEqual(r["verdict"], "STOP")

    def test_400(self):
        for corps in (
            {"prix_convenu_cts": 12000},
            {"modele": "iPhone 13"},
            {"modele": "Nokia", "prix_convenu_cts": 12000},
            {"modele": "iPhone 13", "prix_convenu_cts": "12,5"},
            {"modele": "iPhone 13", "prix_convenu_cts": 12000, "defauts_decouverts": ["clavier"]},
            {"modele": "iPhone 13", "prix_convenu_cts": 12000, "inconnu": 1},
        ):
            code, r = self._post("/api/terrain/verifier", corps)
            self.assertEqual(code, 400, (corps, r))
            self.assertIn("error", r)

    def test_404_route_inconnue(self):
        code, _ = self._post("/api/terrain/autre", {"modele": "iPhone 13"})
        self.assertEqual(code, 404)

    def test_lecture_seule(self):
        self._post("/api/terrain/verifier", {"modele": "iPhone 13", "prix_convenu_cts": 12000})
        self.assertFalse((self.root / "crm.sqlite").exists())


class Discord(unittest.TestCase):
    def test_rendu_embed(self):
        try:
            import discord  # noqa: F401
        except ImportError:
            self.skipTest("discord.py absent")
        r, err = CT.evaluer_pour_discord("iPhone 13", "220", "batterie")
        self.assertIsNone(err)
        self.assertEqual(r["verdict"], "RENEGOCIER")
        carte = CT.embed_terrain(r)
        champs = {f.name: f.value for f in carte.fields}
        stop = next(v for k, v in champs.items() if "STOP" in k)
        self.assertIn("iCloud", stop)
        self.assertIn("IMEI", stop)
        self.assertIn("MDM", stop)
        self.assertEqual(champs["🎯 Prix max rentable"], "200 €")
        self.assertIn("200 €", champs["🗣️ À dire au vendeur"])
        self.assertIn("RENÉGOCIER", carte.description)
        self.assertEqual(carte.color.value, 0xF59E0B)

    def test_erreur_discord(self):
        r, err = CT.evaluer_pour_discord("iPhone 13", "abc")
        self.assertIsNone(r)
        self.assertTrue(err)

    def test_commande_enregistree(self):
        try:
            import discord
            from discord import app_commands
        except ImportError:
            self.skipTest("discord.py absent")
        import rapport_nuit

        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        rapport_nuit.enregistrer_commandes(client, 1, lambda: ROOT, lambda: {})
        commande = client.tree.get_command("terrain")
        self.assertIsNotNone(commande)
        self.assertEqual([p.name for p in commande.parameters], ["modele", "prix", "defauts"])
        self.assertFalse(commande.parameters[2].required)


class Interface(unittest.TestCase):
    def test_panneau_dans_iife_sans_inline(self):
        js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        html = (ROOT / "tableau.html").read_text(encoding="utf-8")
        self.assertIn('id="mode-terrain"', html)
        self.assertIn('id="terrain-ouvrir"', html)
        self.assertIn("Mode Terrain (Main propre)", html)
        self.assertNotIn("onclick=", html.lower())
        debut = js.index("/* Mode Terrain (main propre)")
        self.assertLess(js.index("function initTerrain"), js.rindex("})();"))
        bloc = js[debut:js.index("})();", debut)]
        self.assertIn("api/terrain/verifier", bloc)
        self.assertNotIn("innerHTML", bloc)
        self.assertNotIn("onclick", bloc)


if __name__ == "__main__":
    unittest.main()
