"""Onglet Réparation CRM : filtre téléphones, coûts, temps, risque, bénéfice, API."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace

import crm
from assistant_ram import Handler, Serveur
from couts_reparation import cout_pieces
from fiscalite_resell import TAUX_COTISATIONS, enregistrer_taux_urssaf
from reparation_crm import (
    calculer_fiche,
    collecter_opportunites,
    payload_simuler,
)
from searcher import database
from serveur_crm import traiter_get, traiter_post
from stock_pieces import enregistrer_mouvement


def _event(root, titre, prix_cts, description="", niche="iphone", **extra):
    item = dict(
        titre=titre,
        description=description,
        prix=int(prix_cts),
        niche=niche,
        url=extra.pop("url", "https://www.vinted.fr/items/" + str(abs(hash(titre)) % 10_000_000)),
        disponible=True,
        **extra,
    )
    with database(root) as db:
        db.execute(
            "INSERT INTO events(url, data, ts, ms) VALUES (?,?,?,?)",
            (item["url"], json.dumps(item, ensure_ascii=False), 1.0, 12.0),
        )
    return item


def _deal(root, **kwargs):
    data = dict(
        niche="iphone",
        titre="iPhone 13 128 Go",
        prix_achat_cts=12000,
        frais_vinted_cts=670,
        cout_reparation_cts=0,
        prix_revente_estime_cts=31000,
        statut="recu",
        notes="",
    )
    data.update(kwargs)
    return crm.ajouter_inventaire(root, data)


class CalculsReparation(unittest.TestCase):
    def test_cout_temps_benefice_urssaf_zero(self):
        fiche = calculer_fiche(
            modele="iPhone 13",
            pannes=["ecran_casse"],
            prix_achat=120,
            prix_revente=310,
            frais_annexes=10,
            texte="iPhone 13 écran cassé iCloud débloqué",
            flags=[],
            taux_urssaf=0.0,
        )
        pieces = cout_pieces("iPhone 13", ["ecran_casse"])
        self.assertEqual(fiche["cout_pieces_eur"], pieces)
        self.assertEqual(fiche["cout_total_eur"], round(120 + pieces + 10, 2))
        self.assertEqual(fiche["temps_minutes"], 15 + 35)
        self.assertEqual(fiche["urssaf_eur"], 0.0)
        self.assertEqual(
            fiche["benefice_net_eur"],
            round(310 - 120 - pieces - 10 - 0.0, 2),
        )
        self.assertGreater(fiche["euro_par_heure"], 0)
        self.assertEqual(fiche["taux_urssaf"], 0.0)
        self.assertIn(fiche["niveau_risque"], ("faible", "moyen", "eleve"))

    def test_urssaf_non_nul_reduit_le_benefice(self):
        zero = calculer_fiche(
            modele="iPhone 13",
            pannes=["batterie_faible"],
            prix_achat=100,
            prix_revente=300,
            frais_annexes=0,
            texte="batterie faible iCloud débloqué",
            flags=[],
            taux_urssaf=0.0,
        )
        taxé = calculer_fiche(
            modele="iPhone 13",
            pannes=["batterie_faible"],
            prix_achat=100,
            prix_revente=300,
            frais_annexes=0,
            texte="batterie faible iCloud débloqué",
            flags=[],
            taux_urssaf=TAUX_COTISATIONS,
        )
        self.assertEqual(zero["urssaf_eur"], 0.0)
        self.assertAlmostEqual(taxé["urssaf_eur"], round(300 * TAUX_COTISATIONS, 2), places=2)
        self.assertLess(taxé["benefice_net_eur"], zero["benefice_net_eur"])
        self.assertAlmostEqual(
            zero["benefice_net_eur"] - taxé["benefice_net_eur"],
            taxé["urssaf_eur"],
            places=2,
        )

    def test_risque_faible_moyen_eleve(self):
        faible = calculer_fiche(
            modele="iPhone 13",
            pannes=["batterie_faible"],
            prix_achat=80,
            prix_revente=310,
            frais_annexes=0,
            texte="iPhone 13 batterie faible iCloud débloqué Face ID OK",
            flags=[],
            taux_urssaf=0.0,
            stock_index={("iPhone 13", "batterie"): 2},
        )
        self.assertEqual(faible["niveau_risque"], "faible")
        self.assertEqual(faible["niveau_risque_libelle"], "Faible")

        moyen = calculer_fiche(
            modele="iPhone 13",
            pannes=["ecran_casse", "face_id_hs"],
            prix_achat=140,
            prix_revente=310,
            frais_annexes=0,
            texte="iPhone 13 écran cassé Face ID HS",
            flags=[],
            taux_urssaf=0.0,
        )
        self.assertIn(moyen["niveau_risque"], ("moyen", "eleve"))
        self.assertTrue(any("Face ID" in f for f in moyen["facteurs_risque"]))
        self.assertTrue(any("iCloud" in f for f in moyen["facteurs_risque"]))

        icloud = calculer_fiche(
            modele="iPhone 12",
            pannes=["ecran_casse"],
            prix_achat=90,
            prix_revente=220,
            frais_annexes=0,
            texte="iPhone 12 écran cassé bloqué iCloud",
            flags=["icloud"],
            taux_urssaf=0.0,
        )
        self.assertEqual(icloud["niveau_risque"], "eleve")
        self.assertEqual(icloud["niveau_risque_libelle"], "Élevé")
        self.assertTrue(icloud["a_eviter"])
        self.assertTrue(any("iCloud" in f for f in icloud["facteurs_risque"]))

        carte = calculer_fiche(
            modele="iPhone 12",
            pannes=["pour_pieces"],
            prix_achat=40,
            prix_revente=220,
            frais_annexes=0,
            texte="iPhone 12 carte mère HS oxydé",
            flags=["carte_mere", "oxyde"],
            taux_urssaf=0.0,
        )
        self.assertEqual(carte["niveau_risque"], "eleve")
        self.assertTrue(any("carte mère" in f for f in carte["facteurs_risque"]))

        cumul = calculer_fiche(
            modele="iPhone 13",
            pannes=["ecran_casse", "batterie_faible", "dos_casse"],
            prix_achat=110,
            prix_revente=310,
            frais_annexes=0,
            texte="iPhone 13 écran cassé batterie faible dos cassé iCloud débloqué",
            flags=[],
            taux_urssaf=0.0,
        )
        self.assertTrue(any("3 pannes" in f for f in cumul["facteurs_risque"]))
        self.assertGreaterEqual(cumul["score_risque"], 20)

        perte = calculer_fiche(
            modele="iPhone 15 Pro Max",
            pannes=["ecran_casse", "dos_casse", "camera_hs"],
            prix_achat=700,
            prix_revente=740,
            frais_annexes=20,
            texte="iPhone 15 Pro Max écran cassé iCloud débloqué",
            flags=[],
            taux_urssaf=0.0,
        )
        self.assertLessEqual(perte["benefice_net_eur"], 0)
        self.assertEqual(perte["niveau_risque"], "eleve")
        self.assertTrue(perte["a_eviter"])

    def test_pieces_stock_ou_a_commander(self):
        stock = calculer_fiche(
            modele="iPhone 13",
            pannes=["batterie_faible"],
            prix_achat=90,
            prix_revente=310,
            frais_annexes=0,
            texte="batterie faible iCloud débloqué",
            flags=[],
            stock_index={("iPhone 13", "batterie"): 1},
        )
        self.assertTrue(stock["pieces_en_stock"])
        self.assertEqual(stock["pieces"][0]["disponibilite"], "en_stock")
        vide = calculer_fiche(
            modele="iPhone 13",
            pannes=["batterie_faible"],
            prix_achat=90,
            prix_revente=310,
            frais_annexes=0,
            texte="batterie faible iCloud débloqué",
            flags=[],
            stock_index={},
        )
        self.assertFalse(vide["pieces_en_stock"])
        self.assertEqual(vide["pieces"][0]["disponibilite"], "a_commander")
        self.assertTrue(any("rupture" in f for f in vide["facteurs_risque"]))

    def test_icloud_inconnu_nest_pas_bloque(self):
        fiche = calculer_fiche(
            modele="iPhone 12 Pro",
            pannes=["face_id_hs"],
            prix_achat=150,
            prix_revente=270,
            frais_annexes=8,
            texte="iPhone 12 Pro Face ID HS, iCloud inconnu",
            flags=["icloud"],
            taux_urssaf=0.0,
        )
        self.assertEqual(fiche["icloud"], "inconnu")
        self.assertTrue(any("inconnu" in f.lower() for f in fiche["facteurs_risque"]))
        self.assertFalse(any("bloqué" in f.lower() for f in fiche["facteurs_risque"]))


class FiltrageOpportunites(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_base_vide_sans_erreur(self):
        payload = collecter_opportunites(self.root, cfg={"taux_urssaf": 0.0})
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["nb"], 0)
        self.assertEqual(payload["opportunites"], [])
        self.assertEqual(payload["kpis"]["nb_telephones"], 0)
        self.assertEqual(payload["kpis"]["budget_total_eur"], 0)
        self.assertEqual(payload["taux_urssaf"], 0.0)

    def test_filtre_strict_exclut_ddr5_et_telephones_sains(self):
        _event(
            self.root,
            "DDR5 16Go 6000MHz",
            4500,
            "Barrette DDR5 très bon état",
            niche="ddr5",
        )
        _event(
            self.root,
            "iPhone 13 128 Go",
            28000,
            "Très bon état, batterie 91 %, Face ID OK, iCloud débloqué, aucun défaut",
        )
        _event(
            self.root,
            "iPhone 13 128 Go écran cassé",
            14000,
            "Écran cassé, Face ID OK, iCloud débloqué, fonctionne encore",
        )
        _deal(
            self.root,
            niche="ddr5",
            titre="DDR5 32Go kit",
            prix_achat_cts=8000,
            notes="RAS",
        )
        _deal(
            self.root,
            titre="iPhone 14 128 Go sain",
            notes="Très bon état, batterie 88 %, iCloud débloqué, aucun défaut",
            statut="en_vente",
        )
        _deal(
            self.root,
            titre="iPhone 12 64 Go batterie HS",
            notes="Batterie à changer, iCloud débloqué",
            statut="en_reparation",
            cout_reparation_cts=2800,
        )
        _deal(
            self.root,
            titre="iPhone 11 écran cassé déjà vendu",
            notes="Écran cassé réparé puis vendu",
            statut="vendu",
            prix_revente_reel_cts=18000,
        )
        payload = collecter_opportunites(self.root, cfg={"taux_urssaf": 0.0})
        titres = [x["titre"] for x in payload["opportunites"]]
        self.assertTrue(any("écran cassé" in t for t in titres))
        self.assertTrue(any("batterie HS" in t for t in titres))
        self.assertFalse(any("DDR5" in t for t in titres))
        self.assertFalse(any("sain" in t.lower() or "Très bon état" in t for t in titres))
        self.assertFalse(any("déjà vendu" in t for t in titres))
        for fiche in payload["opportunites"]:
            self.assertEqual(fiche["modele"].startswith("iPhone"), True)
            self.assertTrue(fiche["pannes"] or fiche["a_eviter"] or fiche["statut"] == "en_reparation")

        hist = collecter_opportunites(
            self.root, cfg={"taux_urssaf": 0.0}, query={"historique": "1"}
        )
        self.assertTrue(any("déjà vendu" in x["titre"] for x in hist["opportunites"]))

    def test_filtres_source_risque_tri(self):
        _event(
            self.root,
            "iPhone 13 128 Go écran cassé",
            13000,
            "Écran cassé, iCloud débloqué",
        )
        _deal(
            self.root,
            titre="iPhone 12 bloqué iCloud",
            notes="Bloqué iCloud, écran cassé",
            statut="en_reparation",
            prix_achat_cts=7000,
        )
        stock = collecter_opportunites(
            self.root, query={"source": "stock"}, cfg={"taux_urssaf": 0.0}
        )
        self.assertTrue(stock["opportunites"])
        self.assertTrue(all(x["source"] == "stock" for x in stock["opportunites"]))
        annonces = collecter_opportunites(
            self.root, query={"source": "annonces"}, cfg={"taux_urssaf": 0.0}
        )
        self.assertTrue(all(x["source"] == "annonces" for x in annonces["opportunites"]))
        faible = collecter_opportunites(
            self.root, query={"risque_max": "faible"}, cfg={"taux_urssaf": 0.0}
        )
        self.assertTrue(all(x["niveau_risque"] == "faible" for x in faible["opportunites"]))
        tri = collecter_opportunites(
            self.root, query={"tri": "risque"}, cfg={"taux_urssaf": 0.0}
        )
        scores = [x["score_risque"] for x in tri["opportunites"]]
        self.assertEqual(scores, sorted(scores))

    def test_stock_pieces_pris_en_compte(self):
        enregistrer_mouvement(
            dict(
                type="entree",
                modele="iPhone 13",
                piece="ecran_oled",
                quantite=1,
                prix_unitaire=70,
            ),
            root=self.root,
        )
        _deal(
            self.root,
            titre="iPhone 13 écran cassé atelier",
            notes="Écran cassé, iCloud débloqué",
            statut="en_reparation",
        )
        payload = collecter_opportunites(
            self.root, query={"source": "stock"}, cfg={"taux_urssaf": 0.0}
        )
        fiche = next(x for x in payload["opportunites"] if "atelier" in x["titre"])
        ecran = next(p for p in fiche["pieces"] if p["panne"] == "ecran_casse")
        self.assertEqual(ecran["disponibilite"], "en_stock")


class ValidationEtApi(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.httpd = Serveur(("127.0.0.1", 0), Handler)
        self.httpd.origin = f"http://127.0.0.1:{self.httpd.server_port}"
        self.httpd.instance = "test"
        self.httpd.root = self.root
        self.httpd.cfg = dict(port=self.httpd.server_port, taux_urssaf=0.0)
        self.httpd.worker = SimpleNamespace(is_alive=lambda: True)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self._stop)

    def _stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def _req(self, methode, chemin, corps=None):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        headers = {"Host": f"127.0.0.1:{self.httpd.server_port}"}
        body = None
        if corps is not None:
            body = json.dumps(corps).encode()
            headers.update(
                {"Content-Type": "application/json", "Origin": self.httpd.origin}
            )
        conn.request(methode, chemin, body=body, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data

    def test_get_base_vide_200(self):
        payload, code = traiter_get(
            "/api/reparations/opportunites", self.root, cfg={"taux_urssaf": 0.0}
        )
        self.assertEqual(code, 200)
        self.assertEqual(payload["nb"], 0)
        status, body = self._req("GET", "/api/reparations/opportunites")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertTrue(data["ok"])
        self.assertEqual(data["opportunites"], [])
        self.assertEqual(data["taux_urssaf"], 0.0)

    def test_get_filtres_invalides_400(self):
        for query in (
            {"source": "lune"},
            {"risque_max": "extreme"},
            {"tri": "couleur"},
            {"benefice_net_min": "abc"},
            {"temps_max": "-3"},
            {"limite": "0"},
            {"modele": "Nokia 3310"},
        ):
            with self.subTest(query=query):
                with self.assertRaises(ValueError):
                    collecter_opportunites(self.root, query=query)
        status, body = self._req("GET", "/api/reparations/opportunites?source=lune")
        self.assertEqual(status, 400)
        self.assertIn("error", json.loads(body))
        status, _ = self._req("GET", "/api/reparations/inconnue")
        self.assertEqual(status, 404)

    def test_post_simuler_et_validation(self):
        ok = payload_simuler(
            dict(
                modele="iPhone 13",
                prix_achat=120,
                defauts=["ecran_casse"],
                prix_revente_estime=310,
            ),
            root=self.root,
            cfg={"taux_urssaf": 0.0},
        )
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["temps_minutes"], 50)
        self.assertEqual(ok["taux_urssaf"], 0.0)
        status, body = self._req(
            "POST",
            "/api/reparations/simuler",
            {
                "modele": "iPhone 13",
                "prix_achat": 120,
                "defauts": ["ecran_casse"],
                "prix_revente_estime": 310,
            },
        )
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertIn("benefice_net_eur", data)
        self.assertIn("score_risque", data)
        self.assertIn("euro_par_heure", data)

        for corps in (
            {},
            {"modele": "iPhone 13"},
            {"prix_achat": 10, "defauts": []},
            {"modele": "Nokia 3310", "prix_achat": 10, "defauts": []},
            {"modele": "iPhone 13", "prix_achat": -4, "defauts": []},
            {"modele": "iPhone 13", "prix_achat": 10, "defauts": 12},
            {"modele": "iPhone 13", "prix_achat": 10, "defauts": ["moteur"]},
            {"modele": "iPhone 13", "prix_achat": 10, "taux_urssaf": "abc"},
        ):
            with self.subTest(corps=corps):
                with self.assertRaises(ValueError):
                    payload_simuler(corps, root=self.root, cfg={"taux_urssaf": 0.0})
                status, raw = self._req("POST", "/api/reparations/simuler", corps)
                self.assertEqual(status, 400, raw)

        payload, code = traiter_post(
            "/api/reparations/simuler",
            {
                "modele": "iPhone 12",
                "prix_achat": 80,
                "defauts": ["batterie_faible"],
            },
            self.root,
            cfg={"taux_urssaf": 0.0},
        )
        self.assertEqual(code, 200)
        self.assertEqual(payload["modele"], "iPhone 12")

    def test_taux_urssaf_configure_dans_api(self):
        enregistrer_taux_urssaf({"taux_urssaf": TAUX_COTISATIONS}, root=self.root)
        status, body = self._req(
            "POST",
            "/api/reparations/simuler",
            {
                "modele": "iPhone 13",
                "prix_achat": 100,
                "defauts": ["batterie_faible"],
                "prix_revente_estime": 300,
            },
        )
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertAlmostEqual(data["taux_urssaf"], TAUX_COTISATIONS, places=6)
        self.assertGreater(data["urssaf_eur"], 0)

    def test_utf8_et_kpis(self):
        _deal(
            self.root,
            titre="iPhone 13 écran cassé",
            notes="Vitre fissurée, iCloud débloqué",
            statut="en_reparation",
        )
        status, body = self._req("GET", "/api/reparations/opportunites?source=stock")
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertGreaterEqual(data["kpis"]["nb_telephones"], 1)
        self.assertTrue(body.decode("utf-8"))
        self.assertTrue(any("écran" in (x.get("titre") or "") for x in data["opportunites"]))
        self.assertIn("Écran cassé", data["opportunites"][0]["pannes_libelles"])


if __name__ == "__main__":
    unittest.main()
