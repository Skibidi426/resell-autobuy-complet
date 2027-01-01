"""CRM SQLite, P&L, export CSV et API locale 127.0.0.1."""
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from assistant_ram import Handler, Serveur
import scraper_vinted
from searcher import config
import crm


class CrmSqlite(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_schema_crud_pnl_csv(self):
        deal = crm.ajouter_inventaire(
            self.root,
            dict(
                niche="ddr5",
                titre="DDR5 16Go",
                url="https://www.vinted.fr/items/1",
                vendeur="alice",
                prix_achat_cts=4000,
                frais_vinted_cts=270,
                cout_reparation_cts=0,
                prix_revente_estime_cts=5500,
                statut="achete",
            ),
        )
        self.assertEqual(deal["statut"], "achete")
        self.assertEqual(deal["cout_total_cts"], 4270)
        maj = crm.modifier_inventaire(
            self.root,
            deal["id"],
            dict(statut="vendu", prix_revente_reel_cts=6000),
        )
        self.assertEqual(maj["marge_realisee_cts"], 1730)
        liste = crm.lister_inventaire(self.root)
        comptes = crm.pnl(liste)
        self.assertEqual(comptes["pnl_realise_cts"], 1730)
        self.assertGreater(comptes["roi_pct"], 0)
        csv = crm.export_csv(self.root)
        self.assertIn("DDR5 16Go", csv)
        self.assertIn("prix_achat_cts", csv)
        crm.noter_flux(
            self.root,
            dict(titre="DDR5 16Go", prix=4000, motif="", niche="ddr5", url="u"),
        )
        self.assertTrue(crm.lister_flux(self.root, niche="ddr5"))
        crm.noter_alerte(self.root, "3DS test", type_="3ds", composant="edge")
        self.assertTrue(crm.lister_alertes(self.root))
        crm.noter_sante(self.root, "searcher", statut="ok")
        self.assertEqual(crm.lire_sante(self.root)["searcher"]["statut"], "ok")
        crm.supprimer_inventaire(self.root, deal["id"])
        self.assertEqual(crm.lister_inventaire(self.root), [])

    def test_overview_kpis(self):
        crm.ajouter_inventaire(
            self.root,
            dict(titre="Kit", prix_achat_cts=3000, prix_revente_estime_cts=4500),
        )
        vue = crm.overview(self.root, config())
        for cle in (
            "scanned",
            "deals",
            "bought",
            "investi_cts",
            "pnl_realise_cts",
            "pnl_latent_cts",
            "roi_pct",
            "sante",
            "niches",
        ):
            self.assertIn(cle, vue)
        self.assertEqual(vue["bought"], 1)
        self.assertEqual(vue["pnl_latent_cts"], 1500)

    def test_edition_persistante_apres_reouverture(self):
        deal = crm.ajouter_inventaire(
            self.root,
            dict(niche="iphone", titre="iPhone 12", prix_achat_cts=4000, notes="achat initial"),
        )
        maj = crm.modifier_inventaire(
            self.root,
            deal["id"],
            dict(
                titre="iPhone 12 128 Go",
                statut="vendu",
                prix_revente_reel_cts=5500,
                notes="vendu sur Vinted",
                plateforme_vente="vinted",
            ),
        )
        self.assertEqual(maj["statut"], "vendu")
        self.assertEqual(maj["marge_realisee_cts"], 1500)

        # Relecture sur disque par une connexion SQLite neuve, hors du contexte d'écriture.
        with closing(sqlite3.connect(self.root / "crm.sqlite")) as db:
            brut = db.execute(
                "SELECT titre, statut, prix_achat_cts, prix_revente_reel_cts, notes, "
                "plateforme_vente, vendu_at, version FROM inventaire WHERE id=?",
                (deal["id"],),
            ).fetchone()
        self.assertIsNotNone(brut)
        self.assertEqual(
            brut[:6],
            ("iPhone 12 128 Go", "vendu", 4000, 5500, "vendu sur Vinted", "vinted"),
        )
        self.assertIsNotNone(brut[6])
        self.assertEqual(brut[7], 1)

        relu = crm.lister_inventaire(self.root)
        self.assertEqual(len(relu), 1)
        self.assertEqual(relu[0]["notes"], "vendu sur Vinted")
        self.assertEqual(relu[0]["marge_realisee_cts"], 1500)

    def test_saisie_invalide_sans_perte(self):
        a = crm.ajouter_inventaire(
            self.root,
            dict(
                niche="iphone",
                titre="iPhone 13",
                statut="vendu",
                prix_achat_cts=4000,
                prix_revente_reel_cts=6000,
                notes="facture n°1",
            ),
        )
        crm.ajouter_inventaire(
            self.root,
            dict(niche="ddr5", titre="Kit DDR5", prix_achat_cts=3500, notes="stock"),
        )
        avant = crm.lister_inventaire(self.root)

        cas_invalides = (
            dict(statut=None),
            dict(statut=""),
            dict(statut="en_stock"),
            dict(niche=None),
            dict(niche=""),
            dict(niche="ddr3"),
            dict(titre=None),
            dict(titre=""),
            dict(titre="   "),
            dict(prix_achat_cts=True),
            dict(prix_achat_cts=False),
            dict(prix_achat_cts=-1),
            dict(prix_achat_cts="abc"),
            dict(prix_achat_cts="12,50"),
            dict(prix_achat_cts=12.5),
            dict(prix_achat_cts=float("inf")),
            dict(prix_achat_cts=float("nan")),
            dict(prix_achat_cts=[4000]),
            dict(prix_achat_cts=10**30),
            dict(prix_revente_reel_cts=-5),
            dict(frais_vinted_cts=True),
            # Un champ valide mélangé à un champ invalide ne doit pas être écrit non plus.
            dict(notes="ne doit pas passer", prix_achat_cts=-100),
            dict(notes="ne doit pas passer", statut=""),
            dict(),
        )
        for corps in cas_invalides:
            with self.subTest(corps=corps):
                with self.assertRaises(ValueError) as ctx:
                    crm.modifier_inventaire(self.root, a["id"], corps)
                self.assertEqual(getattr(ctx.exception, "code_http", 400), 400)
                self.assertEqual(crm.lister_inventaire(self.root), avant)

        # Un booléen identifiant vaut 1 pour int() : ne doit jamais viser le deal #1.
        for mauvais_id in (True, False, None, 0, -1, 1.5, "abc", "1.5", "", 2**63, str(2**63)):
            with self.subTest(ident=mauvais_id):
                with self.assertRaises(ValueError) as ctx:
                    crm.modifier_inventaire(self.root, mauvais_id, dict(notes="pirate"))
                self.assertEqual(getattr(ctx.exception, "code_http", 400), 400)
                with self.assertRaises(ValueError):
                    crm.supprimer_inventaire(self.root, mauvais_id)
                self.assertEqual(crm.lister_inventaire(self.root), avant)

        for appel in (
            lambda: crm.modifier_inventaire(self.root, 99999, dict(notes="x")),
            lambda: crm.supprimer_inventaire(self.root, 99999),
        ):
            with self.assertRaises(ValueError) as ctx:
                appel()
            self.assertEqual(getattr(ctx.exception, "code_http", None), 404)
        self.assertEqual(crm.lister_inventaire(self.root), avant)

    def test_conflit_version_empreinte_sans_perte(self):
        deal = crm.ajouter_inventaire(self.root, dict(titre="RAM DDR5", prix_achat_cts=3000))
        emp_initial = crm.empreinte_deal(deal)
        version_initiale = deal.get("version") or 0

        # Contrat valide : l'empreinte calculée depuis la fiche renvoyée par le CRM est acceptée.
        m1 = crm.modifier_inventaire(
            self.root,
            deal["id"],
            dict(notes="premier", version=version_initiale, empreinte=emp_initial),
        )
        self.assertEqual(m1["notes"], "premier")
        self.assertEqual(m1["version"], 1)
        emp1 = crm.empreinte_deal(m1)
        avant = crm.lister_inventaire(self.root)

        # Perdu si l'empreinte périmée n'est pas contrôlée sans version, ou si bool/float passe.
        conflits = (
            dict(notes="écrasé", version=version_initiale, empreinte=emp_initial),
            dict(notes="écrasé", empreinte=emp_initial),
            dict(notes="écrasé", version=None, empreinte=emp_initial),
        )
        for corps in conflits:
            with self.subTest(corps=corps):
                with self.assertRaises(ValueError) as ctx:
                    crm.modifier_inventaire(self.root, deal["id"], corps)
                self.assertEqual(getattr(ctx.exception, "code_http", None), 409)
                self.assertEqual(crm.lister_inventaire(self.root), avant)

        for mauvaise_version in (True, 1.5, "abc"):
            with self.subTest(version=mauvaise_version):
                with self.assertRaises(ValueError) as ctx:
                    crm.modifier_inventaire(
                        self.root, deal["id"], dict(notes="écrasé", version=mauvaise_version)
                    )
                self.assertEqual(getattr(ctx.exception, "code_http", None), 400)
                self.assertEqual(crm.lister_inventaire(self.root), avant)

        # Empreinte seule (sans version) et à jour : acceptée, puis périmée.
        m2 = crm.modifier_inventaire(
            self.root, deal["id"], dict(notes="second", empreinte=emp1)
        )
        self.assertEqual(m2["notes"], "second")
        self.assertEqual(m2["version"], 2)


class CrmHttp(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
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
        self.httpd.shutdown()
        self.httpd.server_close()

    def _req(self, method, path, body=None, origin=True):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        headers = {"Host": f"127.0.0.1:{self.httpd.server_port}"}
        payload = None
        if body is not None:
            payload = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if origin and method != "GET":
            headers["Origin"] = self.httpd.origin
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data, resp.getheader("Content-Type")

    def test_niches_disent_si_la_collecte_vinted_est_active(self):
        for source, local, attendu in (("dossier", "0", False), ("vinted", "0", True), ("vinted", "1", False)):
            with self.subTest(source=source, local=local):
                self.httpd.cfg["source_annonces"] = source
                with mock.patch.dict(os.environ, RESELL_SIMULATION_V1=local, RESELL_COLLECTE_V1="0"):
                    code, body, _ = self._req("GET", "/api/crm/niches")
                self.assertEqual(code, 200)
                niches = json.loads(body)
                self.assertEqual({n["collecte"] for n in niches}, {attendu})
                self.assertTrue(all(n["requetes"] for n in niches if n["actif"]))

    def test_routes_crm_et_legacy(self):
        code, body, _ = self._req("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn(b"Resell CRM", body)
        code, body, _ = self._req("GET", "/etat/0")
        self.assertEqual(code, 200)
        etat = json.loads(body)
        self.assertIn("alive", etat)

        code, body, _ = self._req(
            "POST",
            "/api/crm/inventaire",
            dict(titre="Deal API", prix_achat_cts=2500, prix_revente_estime_cts=4000),
        )
        self.assertEqual(code, 201)
        deal = json.loads(body)
        code, body, _ = self._req("GET", "/api/crm/inventaire")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)[0]["titre"], "Deal API")
        code, body, _ = self._req(
            "PATCH",
            f"/api/crm/inventaire/{deal['id']}",
            dict(statut="en_vente"),
        )
        self.assertEqual(json.loads(body)["statut"], "en_vente")
        code, body, _ = self._req("GET", "/api/crm/overview")
        vue = json.loads(body)
        self.assertEqual(vue["bought"], 1)
        code, body, _ = self._req("GET", "/api/crm/flux")
        self.assertEqual(code, 200)
        code, body, _ = self._req("GET", "/api/crm/niches")
        ddr5 = next(n for n in json.loads(body) if n["id"] == "ddr5")
        self.assertTrue(ddr5["actif"])
        self.assertEqual(ddr5["requetes"], scraper_vinted.recherches_par_niche(self.httpd.cfg)["ddr5"])
        code, body, _ = self._req("GET", "/api/crm/alertes")
        self.assertEqual(code, 200)
        code, body, ctype = self._req("GET", "/api/crm/export.csv")
        self.assertEqual(code, 200)
        self.assertIn("text/csv", ctype)
        self.assertIn(b"Deal API", body)
        code, body, _ = self._req("DELETE", f"/api/crm/inventaire/{deal['id']}")
        self.assertTrue(json.loads(body)["deleted"])
        code, body, _ = self._req("POST", "/stop", {})
        self.assertTrue(json.loads(body)["stop"])
        self.assertTrue((self.root / "STOP").exists())

    def test_http_stock_erreurs_et_reouverture_serveur(self):
        # Créations invalides : 400 avec message d'erreur, rien en stock.
        for corps in (
            dict(titre="", prix_achat_cts=2500),
            dict(titre="Invalide", prix_achat_cts=True),
            dict(titre="Invalide", prix_achat_cts="abc"),
            dict(titre="Invalide", statut=""),
            dict(titre="Invalide", niche=""),
        ):
            code, body, _ = self._req("POST", "/api/crm/inventaire", corps)
            self.assertEqual(code, 400, body)
            self.assertIn("error", json.loads(body))
        code, body, _ = self._req("GET", "/api/crm/inventaire")
        self.assertEqual(json.loads(body), [])

        code, body, _ = self._req(
            "POST",
            "/api/crm/inventaire",
            dict(titre="iPhone 11", niche="iphone", prix_achat_cts=2500, notes="état RAS"),
        )
        self.assertEqual(code, 201)
        deal = json.loads(body)

        # Édition valide persistée, puis fautive sans perte.
        code, body, _ = self._req(
            "PATCH",
            f"/api/crm/inventaire/{deal['id']}",
            dict(notes="écran changé", prix_achat_cts=2600),
        )
        self.assertEqual(code, 200)
        apres_maj = json.loads(body)
        self.assertEqual(apres_maj["notes"], "écran changé")

        for corps in (
            dict(notes="pirate", statut=""),
            dict(notes="pirate", prix_achat_cts=-5),
            dict(notes="pirate", niche=""),
        ):
            code, body, _ = self._req(
                "PATCH", f"/api/crm/inventaire/{deal['id']}", corps
            )
            self.assertEqual(code, 400, body)
            self.assertIn("error", json.loads(body))
            code, body, _ = self._req("GET", "/api/crm/inventaire")
            ligne = json.loads(body)[0]
            self.assertEqual(ligne["notes"], "écran changé")
            self.assertEqual(ligne["prix_achat_cts"], 2600)
            self.assertEqual(ligne["statut"], apres_maj["statut"])
            self.assertEqual(ligne["version"], apres_maj["version"])

        # Identifiants : inexistant 404, non numérique 400.
        code, body, _ = self._req("PATCH", "/api/crm/inventaire/99999", dict(notes="x"))
        self.assertEqual(code, 404, body)
        self.assertEqual(json.loads(body)["error"], "Deal introuvable")
        code, _, _ = self._req("DELETE", "/api/crm/inventaire/99999")
        self.assertEqual(code, 404)
        code, _, _ = self._req("PATCH", "/api/crm/inventaire/abc", dict(notes="x"))
        self.assertEqual(code, 400)
        code, _, _ = self._req("DELETE", "/api/crm/inventaire/abc")
        self.assertEqual(code, 400)

        # Réouverture : un nouveau serveur sur le même dossier relit l'édition sur disque.
        autre = Serveur(("127.0.0.1", 0), Handler)
        autre.origin = f"http://127.0.0.1:{autre.server_port}"
        autre.instance = "test-reouverture"
        autre.root = self.root
        autre.cfg = dict(config(), port=autre.server_port)
        autre.worker = SimpleNamespace(is_alive=lambda: True)
        fil = threading.Thread(target=autre.serve_forever, daemon=True)
        fil.start()
        try:
            conn = HTTPConnection("127.0.0.1", autre.server_port, timeout=10)
            conn.request("GET", "/api/crm/inventaire", headers={"Host": autre.origin.split("//")[1]})
            resp = conn.getresponse()
            brut = resp.read()
            conn.close()
            self.assertEqual(resp.status, 200)
            lignes = json.loads(brut)
            self.assertEqual(len(lignes), 1)
            self.assertEqual(lignes[0]["notes"], "écran changé")
            self.assertEqual(lignes[0]["prix_achat_cts"], 2600)
        finally:
            autre.shutdown()
            autre.server_close()
            fil.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
