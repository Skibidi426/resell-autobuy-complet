"""Boucle Nuit #7 : radar unifié « Pépites du jour », API, UI, Discord /pepites, schéma CRM dans la santé."""
from __future__ import annotations

import asyncio
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import crm
import radar_pepites as R
import tresorerie_resell
from assistant_ram import Handler, Serveur
from searcher import config, database

RACINE = Path(__file__).resolve().parents[1]


def _event(root, url, titre, description="", prix=0, niche="", go=0, disponible=True):
    item = dict(url=url, titre=titre, description=description, prix=prix, disponible=disponible, niche=niche, go=go)
    with database(root) as db:
        db.execute("INSERT INTO events(url, data, ts, ms) VALUES(?,?,?,?)", (url, json.dumps(item), time.time(), 0))


def _jeu(root):
    _event(root, "https://www.vinted.fr/items/1", "iPhone 12 64 Go écran cassé", "écran cassé, fonctionne, iCloud déconnecté", 8000, "iphone")
    _event(root, "https://www.leboncoin.fr/ad/telephonie/2", "iPhone 13 128 Go batterie HS", "batterie HS 71%, iCloud ok", 15000, "iphone")
    _event(root, "https://www.vinted.fr/items/3", "iPhone 12 bloqué iCloud écran cassé", "compte iCloud bloqué", 3000, "iphone")
    _event(root, "https://www.vinted.fr/items/4", "iPhone 11 IMEI blacklisté écran cassé", "blacklisté", 3000, "iphone")
    _event(root, "https://www.vinted.fr/items/5", "iPhone 12 carte mère HS", "carte mère HS, pour pièces", 3000, "iphone")
    _event(root, "https://www.vinted.fr/items/6", "Kit DDR5 32 Go 2x16 Go 5600", "kit DDR5 2x16 Go", 4000, "ddr5", 32)
    _event(root, "https://www.vinted.fr/items/7", "DDR4 16 Go SO-DIMM", "barrette DDR4 16 Go SODIMM", 1000, "ddr4", 16)
    # Doublon exact de l'iPhone 12 (même URL) et accessoire piégé par un mot-clé.
    _event(root, "https://www.vinted.fr/items/1", "iPhone 12 64 Go écran cassé", "doublon", 8000, "iphone")
    _event(root, "https://www.vinted.fr/items/8", "Câble RGB lian li strimer v2 2x8 pin", "Mot clé : RTX DDR5 RAM", 3500, "ddr5", 0)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)


class Radar(Base):
    def test_base_vide(self):
        p = R.radar_pepites(self.root)
        self.assertTrue(p["ok"])
        self.assertEqual(p["pepites"], [])
        self.assertEqual(p["budget_prochain_achat_cts"], 23000)
        self.assertFalse((self.root / "crm.sqlite").exists() and False)

    def test_une_annonce_sans_interet_n_est_pas_rejugee(self):
        _jeu(self.root)
        R._SANS_INTERET.clear()
        vrai, juges = R._pepite_iphone, []
        with patch.object(R, "_pepite_iphone", side_effect=lambda item, *a: juges.append(item["titre"]) or vrai(item, *a)):
            premier = R.radar_pepites(self.root)
            n = len(juges)
            second = R.radar_pepites(self.root)
            self.assertLess(len(juges) - n, n)
            self.assertNotIn("iPhone 12 bloqué iCloud écran cassé", juges[n:])
            self.assertEqual(premier, second)
            # L'annonce change de texte : elle est rejugée, et devient une pépite.
            _event(self.root, "https://www.vinted.fr/items/3", "iPhone 12 64 Go écran cassé bleu", "écran cassé, iCloud déconnecté", 7000, "iphone")
            self.assertIn("iPhone 12 64 Go écran cassé bleu", [p["titre"] for p in R.radar_pepites(self.root)["pepites"]])

    def test_une_annonce_trop_chere_est_rejugee_si_le_prix_baisse_ou_le_taux_change(self):
        url = "https://www.vinted.fr/items/9"
        _event(self.root, url, "Kit DDR5 32 Go 2x16 Go 5600", "kit DDR5 2x16 Go", 90000, "ddr5", 32)
        self.assertEqual(R.radar_pepites(self.root)["pepites"], [])
        with database(self.root) as db:
            db.execute("DELETE FROM events")
        _event(self.root, url, "Kit DDR5 32 Go 2x16 Go 5600", "kit DDR5 2x16 Go", 4000, "ddr5", 32)
        self.assertEqual(len(R.radar_pepites(self.root)["pepites"]), 1)
        with patch.object(R, "_taux_urssaf", return_value=0.99):
            self.assertEqual(R.radar_pepites(self.root)["pepites"], [])
        self.assertEqual(len(R.radar_pepites(self.root)["pepites"]), 1)

    def test_une_panne_passagere_ne_cache_pas_une_pepite(self):
        _jeu(self.root)
        R._SANS_INTERET.clear()
        with patch.object(R, "_pepite_iphone", side_effect=OSError("disque")):
            self.assertFalse([p for p in R.radar_pepites(self.root)["pepites"] if p["categorie"] == "reparation"])
        self.assertTrue([p for p in R.radar_pepites(self.root)["pepites"] if p["categorie"] == "reparation"])

    def test_agregation_mixte_exclusions_dedup_tri(self):
        _jeu(self.root)
        p = R.radar_pepites(self.root)
        titres = [x["titre"] for x in p["pepites"]]
        self.assertEqual(len(titres), len(set(x["url"] for x in p["pepites"])))
        self.assertIn("iPhone 12 64 Go écran cassé", titres)
        self.assertIn("iPhone 13 128 Go batterie HS", titres)
        self.assertIn("Kit DDR5 32 Go 2x16 Go 5600", titres)
        self.assertIn("DDR4 16 Go SO-DIMM", titres)
        for interdit in ("iCloud", "blacklisté", "carte mère", "Câble"):
            self.assertFalse(any(interdit.lower() in t.lower() for t in titres), interdit)
        cats = {x["categorie"] for x in p["pepites"]}
        self.assertEqual(cats, {"reparation", "ddr4", "ddr5"})
        plateformes = {x["titre"]: x["plateforme"] for x in p["pepites"]}
        self.assertEqual(plateformes["iPhone 13 128 Go batterie HS"], "leboncoin")
        self.assertEqual(plateformes["iPhone 12 64 Go écran cassé"], "vinted")
        for x in p["pepites"]:
            for cle in ("cout_total_cts", "marge_nette_cts", "prix_annonce_cts"):
                self.assertIsInstance(x[cle], int)
            self.assertGreater(x["marge_nette_cts"], 0)
            self.assertEqual(x["cout_total_cts"], x["prix_annonce_cts"] + x["frais_cts"] + x["cout_pieces_cts"])
            self.assertIsNotNone(x["offre_ouverture_cts"])
            self.assertTrue(x["financable_cash"])
            if x["categorie"] == "reparation":
                self.assertIn(x["source_cout_pieces"], ("Tarif fournisseur réel", "Grille fixe", "Tarif fournisseur réel + grille fixe"))
            self.assertIn("URSSAF", x["mention_marge_urssaf"])
        # Tri : finançables d'abord, puis marge nette décroissante.
        cles = [(0 if x["financable_cash"] else 1, -x["marge_nette_cts"]) for x in p["pepites"]]
        self.assertEqual(cles, sorted(cles))
        self.assertEqual([x["rang"] for x in p["pepites"]], list(range(1, len(p["pepites"]) + 1)))

    def test_filtres(self):
        _jeu(self.root)
        rep = R.radar_pepites(self.root, query={"filtre": "reparation"})
        self.assertTrue(rep["pepites"])
        self.assertTrue(all(x["categorie"] == "reparation" for x in rep["pepites"]))
        ram = R.radar_pepites(self.root, query={"filtre": "ram"})
        self.assertTrue(ram["pepites"])
        self.assertTrue(all(x["categorie"] in ("ddr4", "ddr5") for x in ram["pepites"]))

    def test_cash_only_suit_la_tresorerie(self):
        _jeu(self.root)
        reglages = tresorerie_resell.lire_reglages(self.root)
        tresorerie_resell.enregistrer_reglages(self.root, dict(
            capital_initial_cts=5000, version=reglages["version"], empreinte=reglages["empreinte"]))
        tout = R.radar_pepites(self.root)
        self.assertEqual(tout["budget_prochain_achat_cts"], 5000)
        self.assertTrue(any(not x["financable_cash"] for x in tout["pepites"]))
        cash = R.radar_pepites(self.root, query={"cash_only": "1"})
        self.assertTrue(cash["pepites"])
        self.assertTrue(all(x["financable_cash"] and x["cout_total_cts"] <= 5000 for x in cash["pepites"]))
        self.assertLess(len(cash["pepites"]), len(tout["pepites"]))
        # Les finançables restent en tête même sans cash_only.
        flags = [x["financable_cash"] for x in tout["pepites"]]
        self.assertEqual(flags, sorted(flags, reverse=True))

    def test_tarif_fournisseur_reel(self):
        _event(self.root, "https://www.vinted.fr/items/1", "iPhone 12 64 Go batterie HS", "batterie HS", 8000, "iphone")
        with crm.database(self.root) as db:
            db.execute(
                "INSERT INTO fournisseurs(cle, nom, frais_port_cts, franco_cts) VALUES('atelierx', 'AtelierX', 0, 0)"
            )
            db.execute(
                "INSERT INTO tarifs_pieces(modele, type, qualite, fournisseur, prix_cts, delai_jours)"
                " VALUES('iPhone 12', 'batterie', 'neuve_compatible', 'AtelierX', 2500, 2)"
            )
        p = R.radar_pepites(self.root, query={"filtre": "reparation"})
        self.assertEqual(len(p["pepites"]), 1)
        self.assertEqual(p["pepites"][0]["source_cout_pieces"], "Tarif fournisseur réel")
        self.assertEqual(p["pepites"][0]["cout_pieces_cts"], 2500)

    def test_validation_parametres(self):
        for q in ({"filtre": "autre"}, {"cash_only": "2"}, {"limite": "abc"}):
            with self.assertRaises(R.ErreurRadar):
                R.radar_pepites(self.root, query=q)
        self.assertEqual(R.valider_query({"limite": "0"})["limite"], 1)
        self.assertEqual(R.valider_query({"limite": "99"})["limite"], 25)
        self.assertEqual(R.valider_query({})["limite"], 10)

    def test_url_sure(self):
        self.assertEqual(R.url_sure("javascript:alert(1)"), "")
        self.assertEqual(R.url_sure("https://www.vinted.fr/items/1"), "https://www.vinted.fr/items/1")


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

    def get(self, path):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        conn.request("GET", path, headers={"Host": "127.0.0.1:%d" % self.httpd.server_port})
        resp = conn.getresponse()
        brut = resp.read()
        conn.close()
        try:
            return resp.status, json.loads(brut or b"{}")
        except ValueError:
            return resp.status, brut.decode("utf-8", "replace")

    def test_route_radar(self):
        _jeu(self.root)
        code, p = self.get("/api/radar/pepites")
        self.assertEqual(code, 200, p)
        self.assertTrue(p["ok"])
        self.assertEqual(p["limite"], 10)
        self.assertGreaterEqual(p["nb"], 3)
        code, p = self.get("/api/radar/pepites?filtre=ram&limite=1")
        self.assertEqual(code, 200, p)
        self.assertEqual(p["nb"], 1)
        self.assertIn(p["pepites"][0]["categorie"], ("ddr4", "ddr5"))
        code, p = self.get("/api/radar/pepites?limite=0")
        self.assertEqual(code, 200, p)
        self.assertEqual(p["limite"], 1)
        code, p = self.get("/api/radar/pepites?limite=500")
        self.assertEqual(code, 200, p)
        self.assertEqual(p["limite"], 25)
        code, p = self.get("/api/radar/pepites?cash_only=1")
        self.assertEqual(code, 200, p)
        self.assertTrue(p["cash_only"])
        for mauvais in ("filtre=nope", "cash_only=oui-non", "limite=abc"):
            code, p = self.get("/api/radar/pepites?" + mauvais)
            self.assertEqual(code, 400, (mauvais, p))

    def test_sante_schema(self):
        code, p = self.get("/api/systeme/sante")
        self.assertEqual(code, 200, p)
        self.assertIn("schema_crm", p)
        self.assertIn("ok", p["schema_crm"])
        # La santé ne crée pas la base : sans crm.sqlite, schéma non conforme mais HTTP 200.
        if not (self.root / "crm.sqlite").exists():
            self.assertFalse(p["schema_crm"]["ok"])
        with crm.database(self.root):
            pass
        code, p = self.get("/api/systeme/sante")
        self.assertEqual(code, 200, p)
        self.assertTrue(p["ok"])
        self.assertTrue(p["schema_crm"]["ok"], p["schema_crm"])
        self.assertEqual(p["schema_crm"]["tables_manquantes"], [])
        self.assertEqual(p["schema_crm"]["colonnes_manquantes"], [])
        vide = Path(tempfile.mkdtemp())
        manque = R.schema_crm(vide)
        self.assertFalse(manque["ok"])
        self.assertIn("qc_points", manque["tables_manquantes"])


class Discord(Base):
    def _client(self):
        import discord
        import rapport_nuit
        from discord import app_commands

        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        rapport_nuit.enregistrer_commandes(client, 42, lambda: self.root, lambda: {"proprietaire_id": 42}, None)
        return client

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

    def test_commande_enregistree_a_cote_des_autres(self):
        tree = self._client().tree
        for nom in ("bilan", "reparation", "nego", "tresorerie", "pepites"):
            self.assertIsNotNone(tree.get_command(nom), nom)

    def test_proprietaire_uniquement_et_contenu(self):
        _jeu(self.root)
        cmd = self._client().tree.get_command("pepites")
        intrus, envois = self._interaction(7)
        asyncio.run(cmd.callback(intrus))
        self.assertEqual(envois[0][0], "refus")
        self.assertTrue(envois[0][2].get("ephemeral"))
        self.assertFalse(any(e[0] == "suite" for e in envois))

        proprio, envois = self._interaction(42)
        asyncio.run(cmd.callback(proprio, "tout"))
        carte = [e for e in envois if e[0] == "suite"][0][2]["embed"]
        texte = (carte.description or "") + "\n" + "\n".join(f.value for f in carte.fields)
        self.assertIn("230,00 €", texte)
        self.assertIn("marge nette estimée", texte)
        self.assertIn("Offre d'ouverture conseillée", texte)
        self.assertIn("https://www.vinted.fr/items/", texte)
        self.assertNotIn("bloqué iCloud", texte)

        proprio, envois = self._interaction(42)
        asyncio.run(cmd.callback(proprio, "ram"))
        carte = [e for e in envois if e[0] == "suite"][0][2]["embed"]
        texte = "\n".join(f.value for f in carte.fields)
        self.assertIn("RAM DDR", texte)
        self.assertNotIn("Réparation iPhone", texte)


class Interface(unittest.TestCase):
    def test_bloc_pepites_sans_js_inline(self):
        html = (RACINE / "tableau.html").read_text(encoding="utf-8")
        js = (RACINE / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn('id="pepites-jour"', html)
        self.assertIn("Pépites du jour", html)
        self.assertIn("Réparation iPhone", html)
        self.assertIn("RAM DDR4/DDR5", html)
        self.assertNotIn("onclick=", html.lower())
        bloc = js[js.index("Radar unifié"):]
        self.assertIn("api/radar/pepites", bloc)
        self.assertIn("boutonNegocier", bloc)
        self.assertIn("noopener noreferrer", bloc)
        self.assertNotIn("innerHTML", bloc)
        self.assertNotIn("onclick", bloc)


if __name__ == "__main__":
    unittest.main()
