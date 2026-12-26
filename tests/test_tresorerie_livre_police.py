"""Boucle Nuit #5 : trésorerie & runway, réglages, commande Discord /tresorerie, livre de police CSV."""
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

import crm
import tresorerie_resell as T

JOUR = 86400


def _deal(root, **kw):
    base = dict(niche="iphone", titre="iPhone 12 64 Go", url="https://www.vinted.fr/items/1", vendeur="vendeur",
                prix_achat_cts=0, frais_vinted_cts=0, cout_reparation_cts=0, statut="achete")
    base.update(kw)
    return crm.ajouter_inventaire(root, base)["id"]


def _piece(root, deal_id, cout, etat_sav=None, rembourse=None):
    with crm.database(root) as db:
        db.execute(
            "INSERT INTO pieces_posees(deal_id,type,etat,fournisseur,cout_cts,note,date,created_at,etat_sav,rembourse_cts)"
            " VALUES(?,?,?,?,?,?,?,?,?,?)",
            (deal_id, "ecran", "neuve_compatible", "Fournisseur", cout, "note privée pièce", "2026-12-01", time.time(),
             etat_sav, rembourse),
        )


def _dates(root, ident, created, vendu=None):
    with crm.database(root) as db:
        db.execute("UPDATE inventaire SET created_at=?, vendu_at=? WHERE id=?", (created, vendu, ident))


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)


class Calcul(Base):
    def _scenario(self):
        maintenant = time.time()
        atelier = _deal(self.root, titre="iPhone 12 écran cassé", prix_achat_cts=8000, frais_vinted_cts=500,
                        statut="en_reparation")
        _piece(self.root, atelier, 2000, etat_sav="rma_envoye")
        with crm.database(self.root) as db:
            db.execute("UPDATE inventaire SET cout_reparation_cts=2000 WHERE id=?", (atelier,))
        _deal(self.root, titre="iPhone 13 128 Go", prix_achat_cts=10000, cout_reparation_cts=1500, statut="en_vente")
        _deal(self.root, niche="ddr5", titre="Kit DDR5 32 Go", prix_achat_cts=4000, statut="recu")
        vendu = _deal(self.root, titre="iPhone 11 64 Go", prix_achat_cts=6000, cout_reparation_cts=1000,
                      prix_revente_reel_cts=15000, statut="vendu")
        _dates(self.root, vendu, maintenant - 10 * JOUR, maintenant - 4 * JOUR)
        _deal(self.root, titre="iPhone annulé", prix_achat_cts=9999, statut="annule")
        return atelier

    def test_rotation_carnet_rembourse_et_vente_sans_prix(self):
        ident = _deal(self.root, titre="iPhone 12", prix_achat_cts=8000, cout_reparation_cts=3500)
        _piece(self.root, ident, 2000, etat_sav="rembourse", rembourse=500)
        _deal(self.root, niche="ddr4", titre="DDR4", statut="vendu", prix_achat_cts=1000)
        r = T.resume_rotation(self.root)
        t = r["tresorerie"]
        self.assertEqual({x["niche"]: x["stock"] for x in r["bilan"]}, {"iphone": 9500, "ddr4": 1000})
        self.assertEqual(t["nb_vendus_sans_prix"], 1)
        self.assertEqual(t["immobilise_total_cts"], 10500)
        self.assertEqual(t["cash_disponible_cts"], 12500)
        self.assertEqual(r["argus"], [])

    def test_cash_libre_et_immobilise_exacts(self):
        self._scenario()
        r = T.resume_tresorerie(self.root, cfg={})
        self.assertEqual(r["capital_initial_cts"], 23000)
        self.assertEqual(r["objectif_cts"], 100000)
        self.assertEqual(r["immobilise_atelier_cts"], 10500)
        self.assertEqual(r["immobilise_en_vente_cts"], 11500)
        self.assertEqual(r["immobilise_ram_cts"], 4000)
        self.assertEqual(r["sav_en_attente_cts"], 2000)
        self.assertEqual(r["immobilise_total_cts"], 26000)
        self.assertEqual(r["ventes_nettes_cts"], 8000)
        self.assertEqual(r["cash_disponible_cts"], 5000)
        self.assertEqual(r["budget_prochain_achat_cts"], 5000)
        self.assertEqual(r["valeur_totale_cts"], 31000)
        for cle, v in r.items():
            if cle.endswith("_cts") and v is not None:
                self.assertIsInstance(v, int, cle)
        self.assertIn("0 %", r["mention_marge_urssaf"])
        self.assertEqual(r["libelles"]["cash_disponible"], "50,00 €")

    def test_remboursement_sav_recu_diminue_le_cout(self):
        atelier = self._scenario()
        with crm.database(self.root) as db:
            db.execute("UPDATE pieces_posees SET etat_sav='remboursee', rembourse_cts=2000 WHERE deal_id=?", (atelier,))
            db.execute("UPDATE inventaire SET cout_reparation_cts=0 WHERE id=?", (atelier,))
        r = T.resume_tresorerie(self.root, cfg={})
        self.assertEqual(r["immobilise_atelier_cts"], 8500)
        self.assertEqual(r["sav_en_attente_cts"], 0)
        self.assertEqual(r["cash_disponible_cts"], 7000)

    def test_projection_ventes_reelles(self):
        self._scenario()
        r = T.resume_tresorerie(self.root, cfg={})
        self.assertEqual(r["nb_ventes_reelles"], 1)
        self.assertEqual(r["source_projection"], "ventes_reelles")
        self.assertEqual(r["marge_moyenne_reelle_cts"], 8000)
        self.assertAlmostEqual(r["delai_moyen_jours"], 6.0, places=1)
        self.assertEqual(r["mention_source_projection"], "basé sur 1 vente réelle")
        # reste 100000 - 31000 = 69000 ; 69000 / 8000 = 8,6 -> 9 cycles
        self.assertEqual(r["cycles_restants_estimes"], 9)
        self.assertEqual(r["progression_pct"], 31.0)

    def test_projection_sans_vente(self):
        _deal(self.root, titre="iPhone 12 écran cassé", prix_achat_cts=5000, statut="recu")
        r = T.resume_tresorerie(self.root, cfg={})
        self.assertEqual(r["nb_ventes_reelles"], 0)
        self.assertEqual(r["source_projection"], "estimation_initiale")
        self.assertIn("aucune vente réelle encore enregistrée", r["mention_source_projection"])
        self.assertEqual(r["marge_cycle_utilisee_cts"], 5500)
        self.assertIsNone(r["marge_moyenne_reelle_cts"])
        self.assertEqual(r["cash_disponible_cts"], 18000)
        # valeur 23000, reste 77000 / 5500 = 14
        self.assertEqual(r["cycles_restants_estimes"], 14)

    def test_cash_negatif_non_masque_et_reserve(self):
        _deal(self.root, titre="iPhone 12", prix_achat_cts=30000, statut="recu")
        r = T.resume_tresorerie(self.root, cfg={})
        self.assertEqual(r["cash_disponible_cts"], -7000)
        self.assertTrue(r["cash_negatif"])
        self.assertEqual(r["budget_prochain_achat_cts"], 0)
        self.assertEqual(r["progression_pct"], 23.0)
        reg = T.lire_reglages(self.root)
        T.enregistrer_reglages(self.root, dict(reserve_securite_cts=1000, version=reg["version"], empreinte=reg["empreinte"]))
        _deal(self.root, niche="ddr4", titre="DDR4 16 Go", prix_achat_cts=0, statut="recu")
        r = T.resume_tresorerie(self.root, cfg={})
        self.assertEqual(r["budget_prochain_achat_cts"], 0)

    def test_base_absente_toleree(self):
        r = T.resume_tresorerie(self.root, cfg={})
        self.assertEqual(r["cash_disponible_cts"], 23000)
        self.assertEqual(r["source_reglages"], "defaut")

    def test_table_reglages_absente_toleree(self):
        with crm.database(self.root) as db:
            db.execute("DROP TABLE IF EXISTS tresorerie_reglages")
        self.assertEqual(T.lire_reglages(self.root)["capital_initial_cts"], 23000)
        reg = T.lire_reglages(self.root)
        out = T.enregistrer_reglages(self.root, dict(capital_initial_cts=25000, version=0, empreinte=reg["empreinte"]))
        self.assertEqual(out["reglages"]["capital_initial_cts"], 25000)


class Reglages(Base):
    def test_ecriture_version_et_conflit(self):
        reg = T.lire_reglages(self.root)
        self.assertEqual(reg["version"], 0)
        out = T.enregistrer_reglages(self.root, dict(capital_initial_cts=20000, objectif_cts=150000,
                                                    version=0, empreinte=reg["empreinte"]))["reglages"]
        self.assertEqual(out["version"], 1)
        self.assertEqual(out["objectif_cts"], 150000)
        with self.assertRaises(ValueError) as ctx:
            T.enregistrer_reglages(self.root, dict(capital_initial_cts=1, version=0, empreinte=reg["empreinte"]))
        self.assertEqual(getattr(ctx.exception, "code_http", None), 409)
        with crm.database(self.root) as db:
            ligne = db.execute("SELECT version, capital_initial_cts FROM tresorerie_reglages").fetchone()
        self.assertEqual(tuple(ligne), (1, 20000))

    def test_validation_stricte(self):
        reg = T.lire_reglages(self.root)
        for mauvais in (
            dict(capital_initial_cts=-1), dict(capital_initial_cts=True), dict(capital_initial_cts=12.5),
            dict(capital_initial_cts="23000"), dict(objectif_cts=0), dict(reserve_securite_cts=-5),
            dict(capital_initial_cts=10**12), {},
        ):
            with self.subTest(mauvais=mauvais), self.assertRaises(ValueError):
                T.enregistrer_reglages(self.root, dict(mauvais, version=0, empreinte=reg["empreinte"]))
        with self.assertRaises(ValueError):
            T.enregistrer_reglages(self.root, dict(capital_initial_cts=1))
        self.assertEqual(T.lire_reglages(self.root)["version"], 0)


class Api(Base):
    def setUp(self):
        super().setUp()
        from assistant_ram import Handler, Serveur
        from searcher import config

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

    def _req(self, methode, chemin, corps=None, **modifs):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        headers = {"Host": f"127.0.0.1:{self.httpd.server_port}"}
        data = None
        if methode == "POST":
            headers.update({"Origin": self.httpd.origin, "Content-Type": "application/json"})
            data = json.dumps(corps if corps is not None else {}).encode("utf-8")
        for cle, valeur in modifs.items():
            nom = cle.replace("_", "-").title()
            if valeur is None:
                headers.pop(nom, None)
            else:
                headers[nom] = valeur
        conn.request(methode, chemin, body=data, headers=headers)
        rep = conn.getresponse()
        brut = rep.read()
        entetes = dict(rep.getheaders())
        conn.close()
        return rep.status, brut, entetes

    def test_resume(self):
        code, brut, _ = self._req("GET", "/api/tresorerie/resume")
        self.assertEqual(code, 200)
        p = json.loads(brut)
        self.assertTrue(p["ok"])
        self.assertEqual(p["capital_initial_cts"], 23000)
        self.assertIn("libelles", p)
        self.assertEqual(p["version"], 0)

    def test_reglages_validation_conflit_securite(self):
        _, brut, _ = self._req("GET", "/api/tresorerie/resume")
        p = json.loads(brut)
        corps = dict(capital_initial_cts=21000, objectif_cts=120000, version=p["version"], empreinte=p["empreinte"])
        code, brut, _ = self._req("POST", "/api/tresorerie/reglages", corps)
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(brut)["reglages"]["version"], 1)
        code, _, _ = self._req("POST", "/api/tresorerie/reglages", corps)
        self.assertEqual(code, 409)
        actuel = T.lire_reglages(self.root)
        corps = dict(version=actuel["version"], empreinte=actuel["empreinte"])
        for mauvais in (dict(corps, capital_initial_cts=-1), dict(corps, objectif_cts="x"),
                        dict(corps, reserve_securite_cts=1.5), dict(capital_initial_cts=1)):
            with self.subTest(mauvais=mauvais):
                code, _, _ = self._req("POST", "/api/tresorerie/reglages", mauvais)
                self.assertEqual(code, 400)
        for modifs in ({"Origin": None}, {"Origin": "http://evil.example"}, {"Host": "evil.example:1234"},
                       {"Content_Type": "text/plain"}):
            with self.subTest(modifs=modifs):
                code, _, _ = self._req("POST", "/api/tresorerie/reglages", dict(corps, version=1), **modifs)
                self.assertEqual(code, 403)
        self.assertEqual(T.lire_reglages(self.root)["capital_initial_cts"], 21000)

    def test_livre_police_csv(self):
        _deal(self.root, titre="=CMD|'/c calc'!A1", vendeur="+1+1", prix_achat_cts=8000, statut="recu",
              notes="NOTE PRIVEE INTERNE xyz")
        _deal(self.root, titre="@SUM(A1:A9)", vendeur="-2+3", niche="ddr5", prix_achat_cts=4050,
              prix_revente_reel_cts=6000, statut="vendu", notes="autre note secrète")
        _piece(self.root, 1, 1550)
        code, brut, entetes = self._req("GET", "/api/compta/livre-police.csv")
        self.assertEqual(code, 200)
        self.assertTrue(brut.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(entetes.get("Content-Type"), "text/csv; charset=utf-8")
        disp = entetes.get("Content-Disposition", "")
        self.assertRegex(disp, r'^attachment; filename="livre-police-indicatif-\d{4}-\d{2}-\d{2}\.csv"$')
        texte = brut.decode("utf-8-sig")
        lignes = texte.split("\r\n")
        self.assertEqual(lignes[0].split(";"), list(T.COLONNES_LIVRE))
        self.assertIn(";'=CMD|'/c calc'!A1;", texte)
        self.assertIn(";'+1+1;", texte)
        self.assertIn(";'@SUM(A1:A9);", texte)
        self.assertIn(";'-2+3;", texte)
        self.assertNotIn("NOTE PRIVEE", texte)
        self.assertNotIn("secrète", texte)
        self.assertNotIn("note privée pièce", texte)
        self.assertIn(";80,00;15,50;", texte)
        self.assertIn("Vendu", texte)
        self.assertIn("script-src 'self'", entetes.get("Content-Security-Policy", ""))

    def test_cellules_tabulation_retour(self):
        for v in ("\tx", "\rx", "=1", "+1", "-1", "@x", " =1"):
            self.assertTrue(T.cellule_sure(v).startswith("'"), repr(v))
        self.assertEqual(T.cellule_sure("iPhone"), "iPhone")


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

    def test_commandes_enregistrees(self):
        tree = self._client().tree
        for nom in ("bilan", "reparation", "nego", "tresorerie"):
            self.assertIsNotNone(tree.get_command(nom), nom)

    def test_proprietaire_uniquement_et_contenu(self):
        cmd = self._client().tree.get_command("tresorerie")
        intrus, envois = self._interaction(7)
        asyncio.run(cmd.callback(intrus))
        self.assertEqual(envois[0][0], "refus")
        self.assertTrue(envois[0][2].get("ephemeral"))
        self.assertFalse(any(e[0] == "suite" for e in envois))

        _deal(self.root, titre="iPhone 12 écran cassé", prix_achat_cts=5000, statut="en_reparation")
        proprio, envois = self._interaction(42)
        asyncio.run(cmd.callback(proprio))
        carte = [e for e in envois if e[0] == "suite"][0][2]["embed"]
        champs = {f.name: f.value for f in carte.fields}
        self.assertIn("Cash libre", champs)
        self.assertEqual(champs["Cash libre"], "180,00 €")
        self.assertEqual(champs["Budget max prochain achat"], "180,00 €")
        self.assertIn("Atelier 50,00 €", champs["Capital immobilisé"])
        self.assertIn("SAV en attente", champs["Capital immobilisé"])
        self.assertIn("aucune vente réelle encore enregistrée", champs["Progression vers l'objectif"])
        self.assertIn("0 %", champs["Ventes nettes"])


class Interface(unittest.TestCase):
    def test_bloc_et_bouton_sans_js_inline(self):
        racine = Path(__file__).resolve().parents[1]
        html = (racine / "tableau.html").read_text(encoding="utf-8")
        js = (racine / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("Trésorerie &amp; Prochain achat", html)
        self.assertIn("Exporter Livre de police (CSV)", html)
        self.assertIn("vérifier le format réglementaire exact auprès de la préfecture / d'un comptable", html)
        self.assertNotIn("onclick=", html.lower())
        self.assertIn("api/tresorerie/resume", js)
        self.assertIn("api/tresorerie/reglages", js)
        self.assertNotIn("innerHTML", js[js.index("Trésorerie & runway"):js.index("async function loadExport()")])


if __name__ == "__main__":
    unittest.main()
