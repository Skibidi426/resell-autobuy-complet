"""Boucle nuit 11 : suivi d'expédition des ventes, cash en transit Vinted/Leboncoin."""
from __future__ import annotations

import asyncio
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace as NS

import crm
import point_matin
import recap_reparation
import suivi_ventes
import tresorerie_resell
from assistant_ram import Handler, Serveur
from searcher import config

JOUR = 86400


class BaseDb(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.maintenant = time.time()

    def vente(self, titre="iPhone 12", prix=15000, vendu_il_y_a=0, statut="vendu", **extra):
        with crm.database(self.root) as db:
            db.execute("BEGIN IMMEDIATE")
            cur = db.execute(
                "INSERT INTO inventaire(niche, titre, statut, prix_achat_cts, prix_revente_reel_cts, created_at, updated_at, vendu_at, version)"
                " VALUES ('iphone', ?, ?, 8000, ?, ?, ?, ?, 0)",
                (titre, statut, prix, self.maintenant - 10 * JOUR, self.maintenant - vendu_il_y_a * JOUR,
                 self.maintenant - vendu_il_y_a * JOUR if statut == "vendu" else None),
            )
            ident = cur.lastrowid
            for cle, valeur in extra.items():
                db.execute(f"UPDATE inventaire SET {cle}=? WHERE id=?", (valeur, ident))
        return ident

    def ligne(self, ident):
        with crm.database(self.root) as db:
            return dict(db.execute("SELECT * FROM inventaire WHERE id=?", (ident,)).fetchone())

    def maj(self, ident, statut, **kw):
        with crm.database(self.root) as db:
            return suivi_ventes.maj_expedition(db, ident, statut, maintenant=self.maintenant, **kw)

    def suivi(self):
        with crm.database(self.root) as db:
            return suivi_ventes.lister_ventes_suivi(db, self.maintenant)


class Migration(BaseDb):
    def test_colonnes_ajoutees_sans_toucher_aux_ventes(self):
        db = sqlite3.connect(self.root / "crm.sqlite")
        db.execute(
            "CREATE TABLE inventaire(id INTEGER PRIMARY KEY, niche TEXT, titre TEXT, url TEXT, vendeur TEXT,"
            " prix_achat_cts INTEGER, frais_vinted_cts INTEGER, cout_reparation_cts INTEGER,"
            " prix_revente_estime_cts INTEGER, prix_revente_reel_cts INTEGER, statut TEXT, notes TEXT,"
            " created_at REAL, updated_at REAL)"
        )
        db.execute("INSERT INTO inventaire(niche, titre, statut, prix_revente_reel_cts) VALUES ('iphone', 'Ancien', 'vendu', 12000)")
        db.commit()
        db.close()
        with crm.database(self.root) as db:
            colonnes = {r[1] for r in db.execute("PRAGMA table_info(inventaire)")}
            for nom in suivi_ventes.COLONNES_SUIVI:
                self.assertIn(nom, colonnes)
            ligne = db.execute("SELECT titre, statut_expedition FROM inventaire").fetchone()
            self.assertEqual(tuple(ligne), ("Ancien", None))
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        with crm.database(self.root) as db:  # deuxième ouverture : rien ne casse
            self.assertEqual(db.execute("SELECT COUNT(*) FROM inventaire").fetchone()[0], 1)


class RetrocompatEtTransit(BaseDb):
    def test_vente_historique_reste_cash_libre(self):
        self.vente(prix=15000)
        r = tresorerie_resell.resume_tresorerie(self.root, maintenant=self.maintenant)
        self.assertEqual(r["cash_en_transit_cts"], 0)
        self.assertEqual(r["nb_ventes_en_transit"], 0)
        attendu = r["capital_initial_cts"] + r["ventes_nettes_cts"] - r["depenses_stock_non_vendu_cts"]
        self.assertEqual(r["cash_disponible_cts"], attendu)

    def test_vide_et_encaisse_comptent_comme_encaisse(self):
        a = self.vente(prix=10000, statut_expedition="")
        b = self.vente(prix=11000, statut_expedition="encaisse")
        r = tresorerie_resell.resume_tresorerie(self.root, maintenant=self.maintenant)
        self.assertEqual(r["cash_en_transit_cts"], 0)
        self.assertEqual(self.suivi()["ventes"], [])
        self.assertTrue(a and b)

    def test_transit_deduit_puis_rendu_a_encaisse(self):
        ident = self.vente(prix=15000)
        avant = tresorerie_resell.resume_tresorerie(self.root, maintenant=self.maintenant)
        for statut in ("a_expedier", "en_transit", "livre"):
            self.maj(ident, statut)
            r = tresorerie_resell.resume_tresorerie(self.root, maintenant=self.maintenant)
            self.assertEqual(r["cash_en_transit_cts"], 15000, statut)
            self.assertEqual(r["nb_ventes_en_transit"], 1, statut)
            self.assertEqual(r["cash_disponible_cts"], avant["cash_disponible_cts"] - 15000, statut)
            self.assertEqual(r["valeur_totale_cts"], avant["valeur_totale_cts"], statut)
            self.assertEqual(r["libelles"]["cash_en_transit"], tresorerie_resell.euros_cts(15000))
        self.maj(ident, "encaisse")
        apres = tresorerie_resell.resume_tresorerie(self.root, maintenant=self.maintenant)
        self.assertEqual(apres["cash_en_transit_cts"], 0)
        self.assertEqual(apres["cash_disponible_cts"], avant["cash_disponible_cts"])

    def test_article_non_vendu_jamais_en_transit(self):
        self.vente(statut="en_vente", statut_expedition="en_transit")
        r = tresorerie_resell.resume_tresorerie(self.root, maintenant=self.maintenant)
        self.assertEqual(r["cash_en_transit_cts"], 0)


class MiseAJour(BaseDb):
    def test_dates_selon_etape_et_numero(self):
        ident = self.vente()
        r = self.maj(ident, "en_transit", numero_suivi="6A12345678901")
        v = r["vente"]
        self.assertEqual(v["statut_expedition"], "en_transit")
        self.assertTrue(v["expedie_le"])
        self.assertEqual(v["livre_le"], "")
        self.assertEqual(v["numero_suivi"], "6A12345678901")
        self.assertEqual(v["version"], 1)
        v = self.maj(ident, "livre")["vente"]
        self.assertTrue(v["livre_le"])
        self.assertEqual(v["numero_suivi"], "6A12345678901")
        v = self.maj(ident, "encaisse")["vente"]
        self.assertTrue(v["encaisse_le"])
        self.assertEqual(v["version"], 3)

    def test_conflits_version_et_empreinte(self):
        ident = self.vente()
        ligne = self.ligne(ident)
        bonne = crm.empreinte_deal(ligne)
        with self.assertRaises(ValueError) as cm:
            self.maj(ident, "en_transit", version=5, empreinte=bonne)
        self.assertEqual(cm.exception.code_http, 409)
        with self.assertRaises(ValueError) as cm:
            self.maj(ident, "en_transit", version=0, empreinte="0" * 64)
        self.assertEqual(cm.exception.code_http, 409)
        r = self.maj(ident, "en_transit", version=0, empreinte=bonne)
        self.assertTrue(r["ok"])
        with self.assertRaises(ValueError) as cm:  # ancienne version rejouée
            self.maj(ident, "livre", version=0, empreinte=bonne)
        self.assertEqual(cm.exception.code_http, 409)

    def test_refus(self):
        ident = self.vente()
        with self.assertRaises(ValueError) as cm:
            self.maj(ident, "perdu")
        self.assertEqual(cm.exception.code_http, 400)
        with self.assertRaises(ValueError) as cm:
            self.maj(9999, "livre")
        self.assertEqual(cm.exception.code_http, 404)
        stock = self.vente(statut="en_vente")
        with self.assertRaises(ValueError) as cm:
            self.maj(stock, "livre")
        self.assertEqual(cm.exception.code_http, 400)
        with self.assertRaises(ValueError) as cm:
            self.maj(ident, "livre", numero_suivi="x" * 65)
        self.assertEqual(cm.exception.code_http, 400)
        self.assertIsNone(self.ligne(ident)["statut_expedition"])


class Alertes(BaseDb):
    def test_a_expedier_plus_de_deux_jours(self):
        recent = self.vente(titre="Récent", vendu_il_y_a=1)
        vieux = self.vente(titre="Vieux", vendu_il_y_a=3)
        self.maj(recent, "a_expedier")
        self.maj(vieux, "a_expedier")
        s = self.suivi()
        self.assertEqual([a["item_id"] for a in s["alertes"]], [vieux])
        self.assertEqual(s["alertes"][0]["type"], "a_expedier_urgent")
        self.assertEqual(s["nb_a_expedier"], 2)
        self.assertEqual(s["montant_en_transit_cts"], 30000)

    def test_livre_non_encaisse_plus_de_trois_jours(self):
        ident = self.vente(titre="Livré")
        with crm.database(self.root) as db:
            suivi_ventes.maj_expedition(db, ident, "livre", maintenant=self.maintenant - 4 * JOUR)
        s = self.suivi()
        self.assertEqual([a["type"] for a in s["alertes"]], ["encaissement_en_attente"])
        self.assertEqual(s["nb_livres"], 1)
        with crm.database(self.root) as db:
            suivi_ventes.maj_expedition(db, ident, "livre", maintenant=self.maintenant - 2 * JOUR)
        # livre_le déjà posé il y a 4 jours : toujours en attente
        self.assertEqual(self.suivi()["nb_alertes"], 1)
        self.maj(ident, "encaisse")
        self.assertEqual(self.suivi()["alertes"], [])

    def test_livre_recent_sans_alerte(self):
        ident = self.vente()
        self.maj(ident, "livre")
        self.assertEqual(self.suivi()["alertes"], [])


class Http(BaseDb):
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

    def req(self, method, path, body=None):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        headers = {"Host": "127.0.0.1:%d" % self.httpd.server_port}
        data = None
        if method != "GET":
            headers["Origin"] = self.httpd.origin
            headers["Content-Type"] = "application/json"
            data = json.dumps(body if body is not None else {}).encode("utf-8")
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        brut = resp.read()
        conn.close()
        try:
            return resp.status, json.loads(brut or b"{}")
        except ValueError:
            return resp.status, brut.decode("utf-8", "replace")

    def test_get_et_patch(self):
        ident = self.vente(prix=14000)
        code, rep = self.req("GET", "/api/ventes/suivi")
        self.assertEqual(code, 200)
        self.assertEqual(rep["ventes"], [])
        self.assertEqual([v["id"] for v in rep["ventes_a_suivre"]], [ident])
        v = rep["ventes_a_suivre"][0]
        code, rep = self.req("PATCH", f"/api/ventes/{ident}/expedition",
                             {"statut": "a_expedier", "version": v["version"], "empreinte": v["empreinte"]})
        self.assertEqual(code, 200, rep)
        self.assertEqual(rep["vente"]["statut_expedition"], "a_expedier")
        code, rep = self.req("GET", "/api/ventes/suivi")
        self.assertEqual(code, 200)
        self.assertEqual(rep["montant_en_transit_cts"], 14000)
        self.assertEqual(rep["nb_a_expedier"], 1)
        code, treso = self.req("GET", "/api/tresorerie/resume")
        self.assertEqual(code, 200)
        self.assertEqual(treso["cash_en_transit_cts"], 14000)
        code, rotation = self.req("GET", "/api/crm/rotation")
        self.assertEqual(code, 200)
        for cle, montant in rotation["tresorerie"].items():
            self.assertEqual(montant, treso[cle], cle)
        self.assertEqual(rotation["bilan"][0]["ventes"], 1)
        self.assertEqual(rotation["bilan"][0]["prix"], 14000)
        # conflit : version périmée
        code, rep = self.req("PATCH", f"/api/ventes/{ident}/expedition",
                             {"statut": "livre", "version": v["version"], "empreinte": v["empreinte"]})
        self.assertEqual(code, 409, rep)
        actuel = self.req("GET", "/api/ventes/suivi")[1]["ventes"][0]
        code, rep = self.req("PATCH", f"/api/ventes/{ident}/expedition",
                             {"statut": "en_transit", "numero_suivi": "XY123", "version": actuel["version"], "empreinte": actuel["empreinte"]})
        self.assertEqual(code, 200, rep)
        self.assertEqual(rep["vente"]["numero_suivi"], "XY123")

    def test_erreurs_http(self):
        ident = self.vente()
        self.assertEqual(self.req("PATCH", f"/api/ventes/{ident}/expedition", {"statut": "envole"})[0], 400)
        self.assertEqual(self.req("PATCH", f"/api/ventes/{ident}/expedition", {})[0], 400)
        self.assertEqual(self.req("PATCH", "/api/ventes/424242/expedition", {"statut": "livre"})[0], 404)
        self.assertEqual(self.req("PATCH", "/api/ventes/abc/expedition", {"statut": "livre"})[0], 404)
        self.assertEqual(self.req("GET", "/api/ventes/autre")[0], 404)
        stock = self.vente(statut="recu")
        self.assertEqual(self.req("PATCH", f"/api/ventes/{stock}/expedition", {"statut": "livre"})[0], 400)


class Discord(BaseDb):
    def test_tresorerie_affiche_en_transit(self):
        ident = self.vente(prix=15000)
        noms = [f.name for f in tresorerie_resell.embed_tresorerie(tresorerie_resell.resume_tresorerie(self.root)).fields]
        self.assertNotIn("En transit", noms)
        self.maj(ident, "en_transit")
        carte = tresorerie_resell.embed_tresorerie(tresorerie_resell.resume_tresorerie(self.root))
        champs = {f.name: f.value for f in carte.fields}
        self.assertIn("En transit", champs)
        self.assertIn("150", champs["En transit"])

    def _point(self):
        envois = []

        async def envoyer(atelier):
            envois.append(atelier)

        import datetime as dt
        matin = dt.datetime.fromtimestamp(self.maintenant).replace(hour=8, minute=45, second=0, microsecond=0)
        statut = asyncio.run(point_matin.verifier(self.root, {}, matin.timestamp(), envoyer))
        return statut, envois

    def test_point_matin_silencieux_sans_alerte(self):
        self.vente()
        statut, envois = self._point()
        self.assertEqual(statut, "calme")
        self.assertEqual(envois, [])

    def test_point_matin_signale_les_colis(self):
        vieux = self.vente(titre="Colis oublié", vendu_il_y_a=4)
        self.maj(vieux, "a_expedier")
        statut, envois = self._point()
        self.assertEqual(statut, "envoye")
        self.assertEqual(len(envois), 1)
        self.assertEqual([a["type"] for a in envois[0]["alertes_ventes"]], ["a_expedier_urgent"])
        carte = recap_reparation.embed_point_matin(envois[0])
        texte = " ".join(f.value for f in carte.fields)
        self.assertIn("à expédier depuis plus de 2 jours", texte)
        self.assertIn("Colis oublié", texte)


if __name__ == "__main__":
    unittest.main()

