"""Onglet Réparation CRM : filtre téléphones, coûts, temps, risque, bénéfice, API."""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace

import crm
import reparation_crm
from assistant_ram import Handler, Serveur
from couts_reparation import cout_pieces
from fiscalite_resell import TAUX_COTISATIONS, enregistrer_taux_urssaf
from reparation_crm import (
    _flags_comme_filtre,
    calculer_fiche,
    collecter_opportunites,
    payload_simuler,
    vider_cache_analyse,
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
        vider_cache_analyse()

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
        vider_cache_analyse()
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


class ExactitudeEtPerformance(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        vider_cache_analyse()

    def test_flags_crm_identiques_au_filtre(self):
        from filtre_iphone import analyser_iphone

        cas = (
            ("iPhone 13 128 Go écran cassé", "Écran cassé, Face ID OK, iCloud débloqué"),
            ("iPhone 12", "voir photos"),
            ("iPhone 14 Pro", "Ne s'allume plus, pour pièces"),
            ("iPhone 13", "Très bon état, batterie 91 %, Face ID OK, iCloud débloqué, aucun défaut"),
            ("Écran iPhone 13", "écran original"),
            ("iPhone 12 bloqué iCloud", "Bloqué iCloud, écran cassé"),
        )
        for titre, desc in cas:
            with self.subTest(titre=titre, desc=desc):
                live = analyser_iphone(titre, desc, prix=120)
                flags, batterie, modele, stockage = _flags_comme_filtre(titre, desc)
                self.assertEqual(flags, live["red_flags"])
                self.assertEqual(batterie, live["batterie_pct"])
                self.assertEqual(modele, live["modele"])
                self.assertEqual(stockage, live["stockage_go"])

    def _event_avec_flags(self, root, titre, desc, prix, red_flags, url):
        item = dict(
            titre=titre,
            description=desc,
            prix=prix,
            niche="iphone",
            url=url,
            disponible=True,
        )
        if red_flags is not None:
            item["red_flags"] = list(red_flags)
        with database(root) as db:
            db.execute(
                "INSERT INTO events(url, data, ts, ms) VALUES (?,?,?,?)",
                (item["url"], json.dumps(item, ensure_ascii=False), 1.0, 12.0),
            )
        return item

    def test_drapeaux_vendeur_meme_verdict_que_sans_cache(self):
        cas = (
            (
                "iPhone 13 128 Go",
                "Très bon état, batterie 91 %, Face ID OK, iCloud débloqué, aucun défaut",
                28000,
                ["vendeur_suspect"],
            ),
            (
                "iPhone 13 128 Go écran cassé",
                "Écran cassé, Face ID OK, iCloud débloqué, fonctionne encore",
                14000,
                ["vendeur_scoring"],
            ),
            (
                "iPhone 12 bloqué iCloud",
                "Bloqué iCloud, écran cassé",
                7000,
                ["icloud", "description", "vendeur_suspect", "vendeur_scoring"],
            ),
        )
        for titre, desc, prix, flags in cas:
            with self.subTest(flags=flags, titre=titre):
                tmp_live = tempfile.TemporaryDirectory()
                self.addCleanup(tmp_live.cleanup)
                racine_live = Path(tmp_live.name)
                url = "https://www.vinted.fr/items/" + str(abs(hash(titre + flags[0])) % 10_000_000)
                self._event_avec_flags(self.root, titre, desc, prix, flags, url)
                self._event_avec_flags(racine_live, titre, desc, prix, None, url)
                vider_cache_analyse()
                rapide = collecter_opportunites(
                    self.root, cfg={"taux_urssaf": 0.0}, query={"source": "annonces"}
                )
                vider_cache_analyse()
                live = collecter_opportunites(
                    racine_live, cfg={"taux_urssaf": 0.0}, query={"source": "annonces"}
                )
                self.assertEqual(rapide["opportunites"], live["opportunites"])
                self.assertEqual(rapide["kpis"], live["kpis"])
                for fiche in rapide["opportunites"]:
                    self.assertNotIn("vendeur_suspect", fiche.get("red_flags") or [])
                    self.assertNotIn("vendeur_scoring", fiche.get("red_flags") or [])
                # isole le prochain sous-cas
                with database(self.root) as db:
                    db.execute("DELETE FROM events")
                vider_cache_analyse()

    def test_events_ingeres_memes_fiches_que_reanalyse(self):
        from niches import analyse_iphone
        from searcher import config

        cfg = dict(config(), niches_actives=["ddr5", "iphone"], dry_run=True)
        brut = dict(
            url="https://www.vinted.fr/items/4242",
            titre="iPhone 13 128 Go écran cassé",
            description="Écran cassé, Face ID OK, iCloud débloqué, fonctionne encore, batterie 86%",
            prix="140.00",
            disponible=True,
            vendeur="alice",
            note_vendeur=4.9,
            avis_vendeur=80,
        )
        ingere = analyse_iphone(brut, cfg)
        with database(self.root) as db:
            db.execute(
                "INSERT INTO events(url, data, ts, ms) VALUES (?,?,?,?)",
                (ingere["url"], json.dumps(ingere, ensure_ascii=False), 1.0, 12.0),
            )
        avec_stock = collecter_opportunites(self.root, cfg={"taux_urssaf": 0.0})

        tmp_live = tempfile.TemporaryDirectory()
        self.addCleanup(tmp_live.cleanup)
        racine_live = Path(tmp_live.name)
        sans_flags = dict(ingere)
        sans_flags.pop("red_flags", None)
        with database(racine_live) as db:
            db.execute(
                "INSERT INTO events(url, data, ts, ms) VALUES (?,?,?,?)",
                (sans_flags["url"], json.dumps(sans_flags, ensure_ascii=False), 1.0, 12.0),
            )
        vider_cache_analyse()
        live = collecter_opportunites(racine_live, cfg={"taux_urssaf": 0.0})
        self.assertEqual(avec_stock["opportunites"], live["opportunites"])
        self.assertEqual(avec_stock["kpis"], live["kpis"])

    def test_volume_realiste_repond_vite_et_peu_de_requetes(self):
        from unittest.mock import patch
        from niches import analyse_iphone
        from searcher import config
        import searcher

        cfg_bot = dict(config(), niches_actives=["ddr5", "iphone"], dry_run=True)
        desc_casse = (
            "Écran cassé, Face ID OK, iCloud débloqué, fonctionne encore, batterie 84%. "
            "Vendu avec boîte et câble. Envoi sous 24h."
        )
        desc_sain = (
            "Très bon état, batterie 91 %, Face ID OK, iCloud débloqué, aucun défaut. "
            "Tout fonctionne parfaitement."
        )
        with database(self.root) as db:
            for i in range(1, 241):
                if i % 3 == 0:
                    titre, desc, prix = f"iPhone 13 128 Go écran cassé #{i}", desc_casse, "140.00"
                elif i % 3 == 1:
                    titre, desc, prix = f"iPhone 12 64 Go #{i}", desc_sain, "180.00"
                else:
                    item = dict(
                        titre=f"DDR5 16Go #{i}",
                        description="Barrette DDR5 testée",
                        prix=4500,
                        niche="ddr5",
                        url=f"https://www.vinted.fr/items/{i}",
                    )
                    db.execute(
                        "INSERT INTO events(url, data, ts, ms) VALUES (?,?,?,?)",
                        (item["url"], json.dumps(item, ensure_ascii=False), float(i), 12.0),
                    )
                    continue
                brut = dict(
                    url=f"https://www.vinted.fr/items/{i}",
                    titre=titre,
                    description=desc,
                    prix=prix,
                    disponible=True,
                    vendeur="alice",
                    note_vendeur=4.9,
                    avis_vendeur=80,
                )
                item = analyse_iphone(brut, cfg_bot)
                db.execute(
                    "INSERT INTO events(url, data, ts, ms) VALUES (?,?,?,?)",
                    (item["url"], json.dumps(item, ensure_ascii=False), float(i), 12.0),
                )
        with crm.database(self.root) as db:
            # 100 variantes de modèle, couleur, capacité et prix, chacune
            # proposée par quatre vendeurs distincts avec des URL propres.
            couleurs = ("bleu", "rose", "vert", "minuit", "rouge")
            for i in range(1, 401):
                modele = (12, 13)[i % 2]
                stockage = (128, 256)[i // 2 % 2]
                couleur = couleurs[i // 4 % 5]
                db.execute(
                    """INSERT INTO flux_annonces(
                        niche,titre,prix_cts,go,euro_par_go,score,vendeur,decision,raison,
                        detection_ms,checkout_ms,total_ms,url,ts)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        "iphone",
                        f"iPhone {modele} {stockage} Go {couleur} écran cassé",
                        11000 + (i // 20 % 5) * 500,
                        0,
                        0,
                        "",
                        f"vendeur-{i}",
                        "deal",
                        "Écran cassé, iCloud débloqué",
                        10,
                        10,
                        20,
                        f"https://www.vinted.fr/items/{10000+i}",
                        float(i),
                    ),
                )

        compteurs = {"events": 0, "crm": 0}
        vrai_searcher = searcher.database
        vrai_crm = crm.database

        def _compte(vrai, cle):
            def _wrap(root):
                compteurs[cle] += 1
                return vrai(root)

            return _wrap

        searcher.database = _compte(vrai_searcher, "events")
        crm.database = _compte(vrai_crm, "crm")
        self.addCleanup(lambda: setattr(searcher, "database", vrai_searcher))
        self.addCleanup(lambda: setattr(crm, "database", vrai_crm))

        vider_cache_analyse()
        import time

        # Contrôler le volume avant la pagination, même en cas de réutilisation
        # d'une analyse. La collecte démarre toujours avec le cache vide.
        with patch.object(reparation_crm, "_trier", wraps=reparation_crm._trier) as tri:
            debut = time.perf_counter()
            payload = collecter_opportunites(self.root, cfg={"taux_urssaf": 0.0})
            froid = time.perf_counter() - debut
        urls = {fiche["url"] for fiche in tri.call_args.args[0]}
        self.assertTrue({f"https://www.vinted.fr/items/{10000+i}" for i in range(1, 401)} <= urls)
        self.assertTrue(payload["ok"])
        self.assertGreater(payload["nb"], 0)
        self.assertLess(froid, 4.0, f"réponse froide trop lente: {froid:.3f}s")
        self.assertLessEqual(compteurs["events"], 2)
        self.assertLessEqual(compteurs["crm"], 4)

        # Le premier appel a rempli le cache. Isoler une pause ponctuelle
        # de l'ordonnanceur sans masquer un dépassement récurrent.
        mesures = []
        for _ in range(3):
            debut = time.perf_counter()
            encore = collecter_opportunites(self.root, cfg={"taux_urssaf": 0.0})
            mesures.append(time.perf_counter() - debut)
            self.assertEqual(encore["opportunites"], payload["opportunites"])
        chaud = sorted(mesures)[1]
        self.assertLess(chaud, 1.0, f"réponse chaude trop lente: {chaud:.3f}s")
        self.assertFalse(any("DDR5" in (x.get("titre") or "") for x in payload["opportunites"]))


class ModeleJamaisDansLesNotes(unittest.TestCase):
    """Le modèle, la capacité et le tri téléphone / DDR5 viennent du titre et de la description."""

    ECHANGE = "échangé contre un iPhone 12 64 Go"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        vider_cache_analyse()
        self.addCleanup(vider_cache_analyse)

    def fiches(self):
        return collecter_opportunites(self.root, cfg={"taux_urssaf": 0.0}, query={"source": "stock"})["opportunites"]

    def test_modele(self):
        for item, attendu in (
            (dict(titre="iPhone SE", notes=self.ECHANGE), ""),
            (dict(titre="iPhone", notes="iPhone 13 128 Go"), ""),
            (dict(titre="iPhone", raison="règle iPhone 13 sous 200 €"), ""),
            (dict(titre="iPhone 11", notes=self.ECHANGE), "iPhone 11"),
            (dict(titre="iPhone", description="iPhone 13 Pro 128 Go"), "iPhone 13 Pro"),
            (dict(titre="Écran cassé", modele="iPhone 14"), "iPhone 14"),
        ):
            with self.subTest(item=item):
                self.assertEqual(reparation_crm.detecter_modele_item(dict(item, niche="iphone")), attendu)
                analyse = reparation_crm._analyse_crm(dict(item, niche="iphone"))
                if "modele" not in item:
                    self.assertEqual(analyse["modele"], attendu)

    def test_tri_telephone_ddr5(self):
        for item, telephone in (
            (dict(niche="iphone", titre="iPhone SE", notes="payé avec la vente de la DDR5"), True),
            (dict(niche="ddr5", titre="iPhone 12", notes="barrette DDR5 du même vendeur"), True),
            (dict(niche="ddr5", titre="Kit Corsair 32 Go 6000", notes="payé avec la vente iPhone 12"), False),
            (dict(niche="ddr5", titre="Kit Corsair 32 Go DDR5", notes=self.ECHANGE), False),
        ):
            with self.subTest(item=item):
                self.assertIs(reparation_crm.est_telephone(item), telephone)
                self.assertIs(reparation_crm.est_ddr5(item), not telephone)

    def test_cache_ne_melange_pas_description_et_notes(self):
        publique = dict(titre="iPhone", description="iPhone 12 64 Go", prix_euros=50)
        privee = dict(titre="iPhone", notes="iPhone 12 64 Go", prix_euros=50)
        for ordre in ((publique, privee), (privee, publique)):
            vider_cache_analyse()
            lus = {id(x): reparation_crm._analyse_crm(x) for x in ordre}
            self.assertEqual((lus[id(publique)]["modele"], lus[id(publique)]["stockage_go"]), ("iPhone 12", 64))
            self.assertEqual((lus[id(privee)]["modele"], lus[id(privee)]["stockage_go"]), ("", 0))

    def test_capacite_et_cote(self):
        for notes in ("", "acheté avec un iPhone 13 256 Go"):
            _deal(self.root, titre="iPhone 12 écran cassé", notes=notes, prix_revente_estime_cts=0, statut="en_reparation")
        fiches = self.fiches()
        self.assertEqual([(f["modele"], f["stockage_go"]) for f in fiches], [("iPhone 12", 0)] * 2)
        self.assertEqual(len({(f["prix_revente_eur"], f["cote_marche_eur"]) for f in fiches}), 1)

    def test_modele_hors_grille_absent_des_reparations_chiffrees(self):
        _deal(self.root, titre="iPhone SE écran cassé", notes=self.ECHANGE, statut="en_reparation")
        self.assertEqual(self.fiches(), [])

    def test_simulateur(self):
        base = dict(modele="iPhone 12", defauts=["ecran_casse"], prix_achat=50)
        sans, avec = payload_simuler(base), payload_simuler(dict(base, notes="échange iPhone 13 256 Go"))
        self.assertEqual(avec["prix_revente_eur"], sans["prix_revente_eur"])
        public = payload_simuler(dict(base, titre="iPhone 12 256 Go"))
        self.assertGreater(public["prix_revente_eur"], sans["prix_revente_eur"])

    def test_pannes_et_icloud_toujours_lus_dans_les_notes(self):
        _deal(self.root, titre="iPhone 13 128 Go", notes="Écran cassé, bloqué iCloud", statut="recu")
        fiche = self.fiches()[0]
        self.assertIn("ecran_casse", fiche["pannes"])
        self.assertTrue(fiche["a_eviter"])

    @unittest.skipUnless(shutil.which("node"), "node absent")
    def test_filtre_du_tableau(self):
        script = r"""
const src = require('fs').readFileSync(process.argv[1], 'utf8');
const sansAccent = s => String(s || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
eval(src.slice(src.indexOf('function detecterModeleTelephone'), src.indexOf('function queryReparation')));
const cas = JSON.parse(process.argv[2]);
console.log(JSON.stringify(cas.map(x => [detecterModeleTelephone(x), Boolean(estTelephoneAReparer(x))])));
"""
        cas = [
            dict(titre="iPhone SE écran cassé", niche="iphone", notes=self.ECHANGE),
            dict(titre="Kit 32 Go", notes="iPhone 12 écran cassé"),
            dict(titre="iPhone 12", notes="écran cassé, payé avec la ddr5"),
        ]
        js = Path(reparation_crm.__file__).with_name("static") / "app.js"
        r = subprocess.run([shutil.which("node"), "-e", script, str(js), json.dumps(cas)],
                           capture_output=True, text=True, encoding="utf-8", timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [["", True], ["", False], ["iphone 12", True]])


if __name__ == "__main__":
    unittest.main()
