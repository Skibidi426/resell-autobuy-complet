"""Simulateur de croissance composée, score d'opportunité et routes JSON."""
from __future__ import annotations

import json
import sqlite3
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace

from assistant_ram import Handler, Serveur
from searcher import config, ingest
from serveur_crm import payload_croissance, payload_opportunites, traiter_get
from simulateur_croissance import (
    classer_opportunites,
    simuler_croissance_capital,
)


VENTES_REELLES = [
    dict(
        statut="vendu",
        niche="ddr5",
        titre="DDR5 16Go A",
        prix_achat_cts=4000,
        frais_vinted_cts=200,
        cout_reparation_cts=0,
        prix_revente_reel_cts=7200,
        marge_realisee_cts=3000,
        rotation_jours=4.0,
        created_at=1_700_000_000,
        updated_at=1_700_000_000 + 4 * 86400,
    ),
    dict(
        statut="vendu",
        niche="ddr5",
        titre="DDR5 16Go B",
        prix_achat_cts=3800,
        frais_vinted_cts=200,
        cout_reparation_cts=0,
        prix_revente_reel_cts=7800,
        marge_realisee_cts=3800,
        rotation_jours=6.0,
        created_at=1_700_100_000,
        updated_at=1_700_100_000 + 6 * 86400,
    ),
    dict(
        statut="en_vente",
        niche="ddr5",
        titre="DDR5 encore en stock",
        prix_achat_cts=4000,
        prix_revente_estime_cts=7000,
    ),
]


def ventes(n=10, tous_les_jours=6):
    """``n`` ventes à 30 € de marge, gardées 5 jours, une tous les ``tous_les_jours`` jours."""
    t0, jour = 1_700_000_000, 86400
    return [
        dict(
            statut="vendu",
            niche="ddr5",
            prix_achat_cts=4000,
            prix_revente_reel_cts=7000,
            created_at=t0 + i * tous_les_jours * jour,
            vendu_at=t0 + (i * tous_les_jours + 5) * jour,
        )
        for i in range(n)
    ]


def pepite_ddr5(**kw):
    base = dict(
        titre="Barrette RAM DDR5 16 Go DIMM",
        description="Testée, aucun défaut",
        prix=32.0,
        argus=78.0,
        marge_estimee=42.0,
        score_vendeur=88,
        categorie="ddr5",
        score_affaire="EXCELLENTE",
        niche="ddr5",
        vendeur="alice_fiable",
        verdict_antipiege={"ok": True, "risque": "faible"},
    )
    base.update(kw)
    return base


def pepite_iphone(**kw):
    base = dict(
        titre="iPhone 13 128 Go",
        description="Batterie 89 %, Face ID OK, iCloud libre",
        prix=140.0,
        argus=210.0,
        marge_estimee=55.0,
        score_vendeur=82,
        categorie="iphone",
        niche="iphone",
        vendeur="bob_correct",
        verdict_antipiege="faible",
    )
    base.update(kw)
    return base


def piege_iphone(**kw):
    base = dict(
        titre="iPhone 13 128 Go",
        description="iCloud bloqué, compte Apple bloqué, paiement hors Vinted PayPal amis",
        prix=40.0,
        argus=210.0,
        marge_estimee=150.0,
        score_vendeur=12,
        categorie="risque",
        defaut="iCloud bloqué",
        niche="iphone",
        vendeur="nouveau",
        niveau_vendeur="suspect",
        verdict_antipiege={"ok": False, "risque": "eleve"},
        blocage_autocop=True,
    )
    base.update(kw)
    return base


class SimulationCroissance(unittest.TestCase):
    def test_compounding_avec_reinvestissement(self):
        sim = simuler_croissance_capital(
            capital_depart=300.0,
            horizon_jours=90,
            marge_nette_moyenne_eur=28.0,
            rotation_jours=5.0,
            flips_simultanes_max=8,
            reinvestir=True,
        )
        self.assertTrue(sim["ok"])
        self.assertEqual(len(sim["courbe"]), 91)
        self.assertEqual(sim["courbe"][0]["jour"], 0)
        self.assertEqual(sim["courbe"][-1]["jour"], 90)
        for point in sim["courbe"]:
            self.assertEqual(
                set(point),
                {"jour", "capital_eur", "profit_cumule_eur", "flips_cumules", "roi_pct"},
            )
        self.assertGreater(sim["courbe"][-1]["profit_cumule_eur"], 0)
        self.assertGreater(sim["capital_final_eur"], 300.0)
        self.assertGreater(sim["multiplicateur"], 1.0)
        self.assertGreater(sim["profit_mensuel_estime_eur"], 0)
        self.assertIsInstance(sim["scenarios"], dict)
        self.assertEqual(set(sim["scenarios"]), {"prudent", "realiste", "agressif"})

    def test_sans_reinvestissement_profit_lineaire_plus_faible(self):
        avec = simuler_croissance_capital(reinvestir=True, horizon_jours=60)
        sans = simuler_croissance_capital(reinvestir=False, horizon_jours=60)
        self.assertGreater(
            avec["profit_cumule_eur"],
            sans["profit_cumule_eur"],
        )
        self.assertGreater(avec["capital_final_eur"], sans["capital_final_eur"] - 1e-6)
        self.assertAlmostEqual(
            sans["capital_final_eur"],
            300.0 + sans["profit_cumule_eur"],
            places=2,
        )
        self.assertFalse(sans["reinvestir"])

    def test_trois_scenarios_ordonnes(self):
        sim = simuler_croissance_capital(horizon_jours=45)
        prudent = sim["scenarios"]["prudent"]
        realiste = sim["scenarios"]["realiste"]
        agressif = sim["scenarios"]["agressif"]
        self.assertLessEqual(prudent["marge_nette_moyenne_eur"], realiste["marge_nette_moyenne_eur"])
        self.assertGreaterEqual(agressif["marge_nette_moyenne_eur"], realiste["marge_nette_moyenne_eur"])
        self.assertGreaterEqual(prudent["rotation_jours"], realiste["rotation_jours"])
        self.assertLessEqual(agressif["rotation_jours"], realiste["rotation_jours"])
        self.assertGreaterEqual(
            agressif["profit_cumule_eur"],
            prudent["profit_cumule_eur"],
        )
        for nom in ("prudent", "realiste", "agressif"):
            self.assertEqual(len(sim["scenarios"][nom]["courbe"]), 46)

    def test_calibration_depuis_historique_reel(self):
        historique = VENTES_REELLES * 5
        sim = simuler_croissance_capital(historique_stock=historique)
        cal = sim["calibration_reelle"]
        self.assertIsNotNone(cal)
        self.assertTrue(cal["active"])
        self.assertEqual(cal["nb_ventes"], 10)
        self.assertAlmostEqual(cal["marge_nette_moyenne_eur"], 34.0, places=2)
        self.assertAlmostEqual(cal["rotation_jours"], 5.0, places=2)
        self.assertAlmostEqual(sim["marge_nette_moyenne_eur"], 34.0, places=2)
        # Paramètre explicite conservé malgré la calibration.
        force = simuler_croissance_capital(
            marge_nette_moyenne_eur=20.0,
            rotation_jours=8.0,
            historique_stock=historique,
        )
        self.assertAlmostEqual(force["marge_nette_moyenne_eur"], 20.0, places=2)
        self.assertAlmostEqual(force["rotation_jours"], 8.0, places=2)
        self.assertIsNotNone(force["calibration_reelle"])

    def test_calibration_ignoree_sous_dix_ventes(self):
        self.assertIsNone(simuler_croissance_capital(historique_stock=ventes(9))["calibration_reelle"])
        self.assertIsNotNone(simuler_croissance_capital(historique_stock=ventes(10))["calibration_reelle"])
        # Un prix de revente saisi d'avance sur un article en vente n'est pas une vente.
        en_vente = dict(ventes(1)[0], statut="en_vente")
        self.assertIsNone(simuler_croissance_capital(historique_stock=ventes(9) + [en_vente])["calibration_reelle"])

    def test_projection_suit_le_rythme_reel(self):
        # Dix ventes en 59 jours, soit 15 en 90 jours : l'outil en annonçait 143.
        sim = simuler_croissance_capital(historique_stock=ventes(10))
        self.assertEqual(sim["flips_simultanes_max"], 1)
        self.assertLessEqual(sim["flips_cumules"], 18)
        self.assertLess(sim["multiplicateur"], 3)
        # Trois ventes par jour gardées cinq jours : quinze achats en cours.
        rapide = simuler_croissance_capital(historique_stock=ventes(90, 1 / 3))
        self.assertTrue(12 <= rapide["flips_simultanes_max"] <= 15, rapide["flips_simultanes_max"])
        # Dix ventes le même jour ne font pas dix ventes par jour.
        self.assertLessEqual(simuler_croissance_capital(historique_stock=ventes(10, 0))["flips_simultanes_max"], 2)
        self.assertEqual(simuler_croissance_capital(historique_stock=ventes(10), flips_simultanes_max=8)["flips_simultanes_max"], 8)

    def test_capital_nul_ou_negatif_borne(self):
        zero = simuler_croissance_capital(capital_depart=0.0, horizon_jours=10)
        self.assertEqual(zero["capital_depart_eur"], 0.0)
        self.assertEqual(zero["flips_cumules"], 0)
        self.assertEqual(zero["profit_cumule_eur"], 0.0)
        self.assertEqual(zero["multiplicateur"], 0.0)
        self.assertIsNone(zero["jours_pour_doubler"])
        negatif = simuler_croissance_capital(capital_depart=-50.0, horizon_jours=10)
        self.assertEqual(negatif["capital_depart_eur"], 0.0)
        self.assertEqual(negatif["profit_cumule_eur"], 0.0)
        trop = simuler_croissance_capital(
            capital_depart=9_999_999,
            horizon_jours=0,
            rotation_jours=0,
            flips_simultanes_max=0,
        )
        self.assertEqual(trop["capital_depart_eur"], 1_000_000.0)
        self.assertEqual(trop["horizon_jours"], 1)
        self.assertGreaterEqual(trop["rotation_jours"], 0.5)
        self.assertGreaterEqual(trop["flips_simultanes_max"], 1)

    def test_jours_pour_doubler_renseigne_si_atteint(self):
        sim = simuler_croissance_capital(
            capital_depart=100.0,
            horizon_jours=90,
            marge_nette_moyenne_eur=40.0,
            rotation_jours=3.0,
            reinvestir=True,
        )
        self.assertIsNotNone(sim["jours_pour_doubler"])
        self.assertGreaterEqual(sim["jours_pour_doubler"], 1)
        self.assertLessEqual(sim["jours_pour_doubler"], 90)


class ClassementOpportunites(unittest.TestCase):
    def test_grosse_marge_ronde_reste_en_euros(self):
        base = dict(niche="iphone", prix="300", vendeur="paul")
        res = classer_opportunites([dict(base, titre="a", marge_nette=60.0), dict(base, titre="b", marge_nette=250.0)])
        self.assertEqual([(x["titre"], x["marge_estimee_eur"]) for x in res["opportunites"]], [("b", 250.0), ("a", 60.0)])

    def test_annonces_a_perte_en_dernier_et_a_eviter(self):
        def annonce(titre, prix):
            return dict(titre=titre, niche="iphone", prix=prix, prix_revente="200", vendeur="paul")

        res = classer_opportunites([annonce("a -150", "350"), annonce("b -100", "300"), annonce("c +60", "140")])
        self.assertEqual([x["titre"] for x in res["opportunites"]], ["c +60", "b -100", "a -150"])
        self.assertEqual([x["verdict"] for x in res["opportunites"][1:]], ["eviter", "eviter"])
        self.assertNotEqual(res["opportunites"][0]["verdict"], "eviter")

    def test_pepite_ddr5_devant_piege_iphone(self):
        res = classer_opportunites(
            [piege_iphone(), pepite_ddr5(), pepite_iphone()],
            limite=25,
        )
        self.assertEqual(res["total_analysees"], 3)
        scores = [x["score_opportunite"] for x in res["opportunites"]]
        self.assertEqual(scores, sorted(scores, reverse=True))
        premier = res["opportunites"][0]
        self.assertGreaterEqual(premier["score_opportunite"], 60)
        self.assertIn(premier["verdict"], ("pepite", "interessant"))
        piege = next(x for x in res["opportunites"] if "iCloud" in (x.get("titre") or "") or x["facteurs"]["risque_piege"] >= 75)
        # Le piège iCloud / vendeur suspect doit être évité.
        pieges = [x for x in res["opportunites"] if x["facteurs"]["risque_piege"] >= 75]
        self.assertTrue(pieges)
        self.assertEqual(pieges[0]["verdict"], "eviter")
        self.assertLess(pieges[0]["score_opportunite"], premier["score_opportunite"])
        self.assertGreaterEqual(res["nb_pepites"], 0)
        self.assertGreaterEqual(res["marge_potentielle_totale_eur"], 0)
        for item in res["opportunites"]:
            self.assertGreaterEqual(item["score_opportunite"], 0)
            self.assertLessEqual(item["score_opportunite"], 100)
            self.assertEqual(
                set(item["facteurs"]),
                {"marge", "confiance_vendeur", "rapidite_revente", "risque_piege"},
            )
            self.assertIn(item["verdict"], ("pepite", "interessant", "a_verifier", "eviter"))

    def test_vendeur_suspect_ddr5_evite(self):
        suspect = pepite_ddr5(
            score_vendeur=14,
            niveau_vendeur="suspect",
            description="RAM DDR5, paiement hors Vinted via PayPal amis",
            verdict_antipiege={"ok": False, "risque": "eleve"},
        )
        res = classer_opportunites([suspect, pepite_ddr5(titre="DDR5 saine")])
        saine = next(x for x in res["opportunites"] if x["titre"] == "DDR5 saine")
        mauvaise = next(x for x in res["opportunites"] if x["titre"] != "DDR5 saine")
        self.assertGreater(saine["score_opportunite"], mauvaise["score_opportunite"])
        self.assertEqual(mauvaise["verdict"], "eviter")

    def test_tri_decroissant_et_limite(self):
        annonces = [
            pepite_ddr5(titre="A", marge_estimee=10, score_vendeur=50),
            pepite_ddr5(titre="B", marge_estimee=55, score_vendeur=90),
            pepite_iphone(titre="C", marge_estimee=20, score_vendeur=60),
            piege_iphone(titre="D piege"),
        ]
        res = classer_opportunites(annonces, limite=2)
        self.assertEqual(len(res["opportunites"]), 2)
        self.assertEqual(res["total_analysees"], 4)
        self.assertGreaterEqual(
            res["opportunites"][0]["score_opportunite"],
            res["opportunites"][1]["score_opportunite"],
        )

    def test_champs_manquants_sans_planter(self):
        res = classer_opportunites(
            [
                {},
                {"titre": "DDR5 16Go"},
                {"prix": "pas-un-prix", "score_vendeur": "n/a"},
                None,
                "texte",
                pepite_ddr5(),
            ]
        )
        self.assertEqual(res["total_analysees"], 4)
        self.assertEqual(len(res["opportunites"]), 4)
        for item in res["opportunites"]:
            self.assertIn("score_opportunite", item)
            self.assertIn("verdict", item)
            self.assertIn("facteurs", item)

    def test_prix_centimes_searcher(self):
        res = classer_opportunites(
            [
                dict(
                    titre="RAM DDR5 16 Go SO-DIMM",
                    prix=3200,
                    argus=70.0,
                    score_vendeur=80,
                    categorie="ddr5",
                    score_affaire="BONNE",
                )
            ]
        )
        self.assertEqual(res["opportunites"][0]["prix_eur"], 32.0)
        self.assertGreater(res["opportunites"][0]["marge_estimee_eur"], 0)


class RoutesHttpCroissance(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.httpd = Serveur(("127.0.0.1", 0), Handler)
        self.httpd.origin = f"http://127.0.0.1:{self.httpd.server_port}"
        self.httpd.instance = "test"
        self.httpd.root = self.root
        self.httpd.cfg = dict(config(), port=self.httpd.server_port)
        self.httpd.worker = SimpleNamespace(is_alive=lambda: True)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)

    def _stop(self):
        try:
            self.httpd.shutdown()
        finally:
            self.httpd.server_close()
            self.thread.join(timeout=5)

    def _get(self, path):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=15)
        try:
            conn.request(
                "GET", path, headers={"Host": f"127.0.0.1:{self.httpd.server_port}"}
            )
            resp = conn.getresponse()
            data = resp.read()
            return resp.status, data, resp.getheader("Content-Type")
        finally:
            conn.close()

    def test_simulation_sans_base_http_200(self):
        code, body, ctype = self._get("/api/croissance/simulation")
        self.assertEqual(code, 200)
        self.assertIn("application/json", ctype)
        data = json.loads(body)
        self.assertTrue(data["ok"])
        self.assertFalse(data["projection_disponible"])
        self.assertEqual((data["courbe"], data["scenarios"]), ([], {}))
        self.assertIsNone(data["capital_final_eur"])
        self.assertIn("profit_mensuel_estime_eur", data)
        self.assertIn("multiplicateur", data)
        self.assertIn("jours_pour_doubler", data)
        self.assertTrue(data["dry_run"])
        self.assertEqual(data["source_annonces"], "dossier")
        self.assertFalse(data["autocop"])

    def test_simulation_query_params_bornes(self):
        code, body, _ = self._get(
            "/api/croissance/simulation?capital=-10&horizon=9999&marge=28&rotation=5&reinvestir=false"
        )
        self.assertEqual(code, 200)
        data = json.loads(body)
        self.assertEqual(data["capital_depart_eur"], 0.0)
        self.assertEqual(data["horizon_jours"], 365)
        self.assertFalse(data["reinvestir"])

    def test_classement_sans_base_http_200(self):
        code, body, ctype = self._get("/api/opportunites/classement")
        self.assertEqual(code, 200)
        self.assertIn("application/json", ctype)
        data = json.loads(body)
        self.assertTrue(data["ok"])
        self.assertEqual(data["opportunites"], [])
        self.assertEqual(data["total_analysees"], 0)
        self.assertEqual(data["nb_pepites"], 0)
        self.assertEqual(data["marge_potentielle_totale_eur"], 0.0)

    def test_classement_depuis_ram_sqlite(self):
        ingest(
            self.root,
            dict(
                url="https://www.vinted.fr/items/42",
                titre="RAM DDR5 16 Go SO-DIMM",
                description="Fonctionne parfaitement",
                disponible=True,
                prix="32.00",
                note_vendeur=4.9,
                avis_vendeur=40,
            ),
            config(),
        )
        code, body, _ = self._get("/api/opportunites/classement?limite=5")
        self.assertEqual(code, 200)
        data = json.loads(body)
        self.assertGreaterEqual(data["total_analysees"], 1)
        self.assertGreaterEqual(len(data["opportunites"]), 1)
        self.assertIn("score_opportunite", data["opportunites"][0])

    def test_classement_annonces_db_vide_ou_absente(self):
        db = self.root / "annonces.db"
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE annonces(id INTEGER PRIMARY KEY, data TEXT)")
        conn.commit()
        conn.close()
        code, body, _ = self._get("/api/opportunites/classement")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["total_analysees"], 0)

    def test_payloads_serveur_crm_et_routes_existantes(self):
        sim = payload_croissance(self.root, config(), {})
        self.assertTrue(sim["ok"])
        classement = payload_opportunites(self.root, config(), {"limite": 10})
        self.assertTrue(classement["ok"])
        payload, code = traiter_get("/api/croissance/simulation", self.root, config())
        self.assertEqual(code, 200)
        self.assertTrue(payload["ok"])
        payload, code = traiter_get("/api/opportunites/classement", self.root, config())
        self.assertEqual(code, 200)
        _, code404 = traiter_get("/api/croissance/inconnu", self.root, config())
        self.assertEqual(code404, 404)
        self.assertIsNone(traiter_get("/api/crm/overview", self.root, config()))
        code, body, _ = self._get("/api/crm/overview")
        self.assertEqual(code, 200)
        code, body, _ = self._get("/api/systeme/sante")
        self.assertEqual(code, 200)
        code, body, _ = self._get("/")
        self.assertEqual(code, 200)
        self.assertIn(b"Resell CRM", body)

    def test_simulation_lit_stock_json(self):
        def simulation(articles, params=""):
            (self.root / "stock.json").write_text(json.dumps({"articles": articles}), encoding="utf-8")
            code, body, _ = self._get("/api/croissance/simulation" + params)
            self.assertEqual(code, 200)
            return json.loads(body)

        data = simulation(ventes(10))
        self.assertEqual(data["source_stock"], "stock.json")
        self.assertTrue(data["projection_disponible"])
        self.assertEqual(data["calibration_reelle"]["nb_ventes"], 10)
        data = simulation(VENTES_REELLES)
        self.assertFalse(data["projection_disponible"])
        self.assertEqual((data["nb_ventes_reelles"], data["ventes_min_projection"]), (2, 10))
        self.assertEqual(data["courbe"], [])
        # Une hypothèse complète reste calculable, et elle est signalée comme telle.
        self.assertFalse(simulation(VENTES_REELLES, "?marge=20")["projection_disponible"])
        self.assertFalse(simulation(VENTES_REELLES, "?marge=x&rotation=y")["projection_disponible"])
        data = simulation(VENTES_REELLES, "?marge=20&rotation=6")
        self.assertTrue(data["projection_disponible"] and data["hypothese"])
        self.assertEqual(len(data["courbe"]), 91)


if __name__ == "__main__":
    unittest.main()
