"""Boucle nuit 4 : pipeline CRM « Mes Négos », grille RAM, relances, contre-offre."""
from __future__ import annotations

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

import assistant_nego as N
import niches
import pipeline_nego as P
import rapport_nuit

RACINE = Path(__file__).resolve().parents[1]
INTERDITS = ("marge", "revente", "revendre", "resell", "urssaf", "bénéfice", "benefice", "profit", "interne", "plafond")


def _sans_fuite(test, texte):
    bas = texte.lower()
    for mot in INTERDITS:
        test.assertNotIn(mot, bas, (mot, texte))
    test.assertFalse(N.message_contient_fuite(texte), texte)


class GrilleRam(unittest.TestCase):
    def test_prix_ram_suivent_niches(self):
        cas = (("DDR5 16 Go SO-DIMM", "ddr5", 16), ("DDR5 32 Go", "ddr5", 32),
               ("DDR4 sodimm 16Go", "ddr4", 16), ("DDR4 dimm 2x16", "ddr4", 32), ("DDR4 dimm 2x8", "ddr4", 16))
        for titre, gen, go in cas:
            with self.subTest(titre=titre):
                plan = N.calculer_plan_nego(titre, prix_annonce_centimes=9000 if gen == "ddr5" else 4000)
                self.assertEqual(plan["type_annonce"], gen)
                self.assertEqual(plan["ram_go"], go)
                self.assertEqual(plan["source_revente_ram"], "niches")
                cote = niches.revente_ram_cts(gen, go)
                self.assertGreater(cote, 0)
                # Le plafond rentable découle de la cote de niches.py : on la fait varier.
                avant = plan["prix_max_rentable_centimes"]
                grille = {g: dict(v) for g, v in niches.GRILLE_REVENTE_RAM_CTS.items()}
                grille[gen][go] = cote + 2000
                with patch.object(niches, "GRILLE_REVENTE_RAM_CTS", grille):
                    apres = N.calculer_plan_nego(titre, prix_annonce_centimes=9000 if gen == "ddr5" else 4000)
                self.assertGreater(apres["prix_max_rentable_centimes"], avant)

    def test_repli_si_kit_absent_de_la_grille(self):
        grille = {g: dict(v) for g, v in niches.GRILLE_REVENTE_RAM_CTS.items()}
        del grille["ddr5"][32]
        with patch.object(niches, "GRILLE_REVENTE_RAM_CTS", grille):
            cote, source = N.revente_ram_negociation("ddr5", 32)
        self.assertEqual((cote, source), (N.REVENTE_RAM_CTS["ddr5"][32], "repli"))
        self.assertEqual(N.revente_ram_negociation("ddr4", 16), (niches.revente_ram_cts("ddr4", 16), "niches"))

    def test_grille_en_centimes_entiers(self):
        for gen, grille in niches.GRILLE_REVENTE_RAM_CTS.items():
            for go, cts in grille.items():
                self.assertIs(type(cts), int, (gen, go))


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def creer(self, titre="iPhone 13 128 Go écran cassé", prix=150, url="https://www.vinted.fr/items/424242", **kw):
        demande = dict(titre=titre, prix=prix, enregistrer=True, **kw)
        if url:
            demande["url"] = url
        N.suivi_nego(self.root, demande)
        return [x for x in P.lister_suivi(self.root)["negos"] if x["titre"] == titre][0]

    def maj(self, n, maintenant=None, **corps):
        return P.modifier_suivi(self.root, n["id"], dict(version=n["version"], empreinte=n["empreinte"], **corps), maintenant=maintenant)


class Relances(Base):
    def test_relance_apres_24h_et_message_sans_fuite(self):
        n = self.creer()
        self.assertEqual(n["statut_suivi"], "a_envoyer")
        t0 = time.time()
        n = self.maj(n, statut="envoyee", maintenant=t0)["nego"]
        self.assertFalse(P.lister_suivi(self.root, maintenant=t0 + 23 * 3600)["negos"][0]["relance_conseillee"])
        tard = P.lister_suivi(self.root, maintenant=t0 + 25 * 3600)
        self.assertTrue(tard["negos"][0]["relance_conseillee"])
        self.assertEqual(tard["compteurs"]["a_relancer"], 1)
        _sans_fuite(self, tard["negos"][0]["message_relance"])
        n = tard["negos"][0]
        n = self.maj(n, statut="contre_offre", maintenant=t0)["nego"]
        tard = P.lister_suivi(self.root, maintenant=t0 + 26 * 3600)
        self.assertTrue(tard["negos"][0]["relance_conseillee"])
        _sans_fuite(self, tard["negos"][0]["message_relance"])

    def test_a_envoyer_jamais_a_relancer(self):
        self.creer()
        tard = P.lister_suivi(self.root, maintenant=time.time() + 10 * 86400)
        self.assertFalse(tard["negos"][0]["relance_conseillee"])

    def test_tri_priorite(self):
        a = self.creer("iPhone 12 écran cassé", 120, "https://www.vinted.fr/items/1")
        b = self.creer("iPhone 13 128 Go écran cassé", 150, "https://www.vinted.fr/items/2")
        c = self.creer("DDR5 32 Go", 80, "https://www.vinted.fr/items/3")
        t0 = time.time()
        self.maj(a, statut="acceptee")
        self.maj(b, statut="envoyee", maintenant=t0 - 30 * 3600)
        ordre = [x["id"] for x in P.lister_suivi(self.root, maintenant=t0)["negos"]]
        self.assertEqual(ordre, [b["id"], c["id"], a["id"]])
        cpt = P.lister_suivi(self.root)["compteurs"]
        self.assertEqual((cpt["a_relancer"], cpt["actives"], cpt["acceptees"]), (1, 2, 1))


class StatutsEtConflits(Base):
    def test_conflit_version_409(self):
        n = self.creer()
        self.maj(n, statut="envoyee")
        with self.assertRaises(P.ConflitNego) as ctx:
            self.maj(n, statut="refusee")
        self.assertEqual(ctx.exception.code_http, 409)
        with self.assertRaises(P.ConflitNego):
            P.modifier_suivi(self.root, n["id"], dict(version=2, empreinte="0" * 64, statut="refusee"))
        self.assertEqual(P.lister_suivi(self.root)["negos"][0]["statut_suivi"], "envoyee")

    def test_statuts_archives_suppression(self):
        n = self.creer()
        for statut in ("envoyee", "contre_offre", "refusee", "expiree", "a_envoyer"):
            n = self.maj(n, statut=statut)["nego"]
            self.assertEqual(n["statut_suivi"], statut)
        with self.assertRaises(N.ErreurNego):
            self.maj(n, statut="payee")
        n = self.maj(n, archiver=True)["nego"]
        self.assertEqual(P.lister_suivi(self.root)["negos"], [])
        self.assertEqual(len(P.lister_suivi(self.root, inclure_archivees=True)["negos"]), 1)
        r = self.maj(n, supprimer=True)
        self.assertTrue(r["supprime"])
        self.assertEqual(P.lister_suivi(self.root, inclure_archivees=True)["negos"], [])

    def test_ecriture_begin_immediate(self):
        n = self.creer()
        vus = []
        vrai = sqlite3.connect

        def espion(*a, **k):
            conn = vrai(*a, **k)
            conn.set_trace_callback(lambda sql: vus.append(sql))
            return conn

        with patch.object(P.sqlite3, "connect", espion):
            self.maj(n, statut="envoyee")
        self.assertTrue(any("BEGIN IMMEDIATE" in s for s in vus))


class ContreOffre(unittest.TestCase):
    def setUp(self):
        self.plan = N.calculer_plan_nego("iPhone 13 128 Go écran cassé", "Vitre fissurée, Face ID OK", prix_annonce_centimes=15000, budget_max_centimes=40000)
        self.assertTrue(self.plan["faisable"])
        self.plafond = self.plan["prix_max_rentable_centimes"]

    def test_accepter(self):
        for prix in (self.plafond - 1000, self.plafond):
            v = P.evaluer_contre_offre(self.plan, prix)
            self.assertEqual(v["verdict"], "accepter")
            self.assertIsInstance(v["marge_nette_au_prix_vendeur_centimes"], int)
            _sans_fuite(self, v["message"])
        v = P.evaluer_contre_offre(self.plan, self.plafond)
        self.assertEqual(v["marge_nette_au_prix_vendeur_centimes"], self.plan["marge_plafond_centimes"])

    def test_contre_proposer_plafonne(self):
        v = P.evaluer_contre_offre(self.plan, self.plafond + 100)
        self.assertEqual(v["verdict"], "contre_proposer")
        self.assertEqual(v["contre_proposition_centimes"], self.plafond)
        self.assertLessEqual(v["contre_proposition_centimes"], self.plafond)
        _sans_fuite(self, v["message"])

    def test_abandonner(self):
        v = P.evaluer_contre_offre(self.plan, self.plafond * 2)
        self.assertEqual(v["verdict"], "abandonner")
        self.assertIsNone(v["contre_proposition_centimes"])
        _sans_fuite(self, v["message"])
        refus = N.calculer_plan_nego("iPhone 12 icloud bloqué", prix_annonce_centimes=6000)
        self.assertEqual(P.evaluer_contre_offre(refus, 5000)["verdict"], "abandonner")

    def test_payload_calculer_avec_contre_offre(self):
        p = P.verdict_depuis_payload({"titre": "iPhone 13 128 Go écran cassé", "prix": 150, "contre_offre_vendeur_euros": "100"})
        self.assertEqual(p["verdict_contre_offre"]["contre_offre_vendeur_centimes"], 10000)
        with self.assertRaises(N.ErreurNego):
            P.verdict_depuis_payload({"titre": "iPhone 13", "prix": 150, "contre_offre_vendeur_centimes": "100"})


class Conversion(Base):
    def test_conversion_sans_doublon(self):
        import crm

        n = self.creer()
        with self.assertRaises(N.ErreurNego):
            P.convertir_en_stock(self.root, n["id"], {})
        n = self.maj(n, contre_offre_vendeur_euros="120")["nego"]
        n = self.maj(n, statut="acceptee")["nego"]
        c1 = P.convertir_en_stock(self.root, n["id"], {})
        c2 = P.convertir_en_stock(self.root, n["id"], {})
        self.assertFalse(c1["deja_converti"])
        self.assertTrue(c2["deja_converti"])
        self.assertEqual(c1["stock_id"], c2["stock_id"])
        stock = crm.lister_inventaire(self.root)
        self.assertEqual(len(stock), 1)
        self.assertEqual(stock[0]["prix_achat_cts"], 12000)
        self.assertEqual(stock[0]["niche"], "iphone")
        fiche = P.lister_suivi(self.root)["negos"][0]
        self.assertTrue(fiche["converti"])

    def test_doublon_par_url_existante(self):
        import crm

        crm.ajouter_inventaire(self.root, dict(niche="ddr5", titre="DDR5 déjà là", url="https://www.vinted.fr/items/77", prix_achat_cts=5000))
        n = self.creer("DDR5 32 Go", 80, "https://www.vinted.fr/items/77")
        n = self.maj(n, statut="acceptee")["nego"]
        c = P.convertir_en_stock(self.root, n["id"], {})
        self.assertTrue(c["deja_converti"])
        self.assertEqual(len(crm.lister_inventaire(self.root)), 1)


class Bilan(Base):
    def test_bilan_sans_base(self):
        bilan = rapport_nuit.generer_bilan(heures=12, root=self.root, cfg={"dry_run": True})
        self.assertEqual(bilan["negos"]["actives"], 0)
        self.assertFalse((self.root / N.SUIVI_FICHIER).exists())
        noms = [f.name for f in rapport_nuit.formater_bilan_discord(bilan).fields]
        self.assertIn("🤝 Mes négos", noms)

    def test_bilan_avec_negos(self):
        n = self.creer()
        self.maj(n, statut="envoyee", maintenant=time.time() - 30 * 3600)
        bilan = rapport_nuit.generer_bilan(heures=12, root=self.root, cfg={"dry_run": True})
        self.assertEqual((bilan["negos"]["actives"], bilan["negos"]["a_relancer"]), (1, 1))
        self.assertEqual(bilan["negos"]["meilleure"]["titre"], "iPhone 13 128 Go écran cassé")
        champ = next(f for f in rapport_nuit.formater_bilan_discord(bilan).fields if f.name == "🤝 Mes négos")
        self.assertIn("À relancer", champ.value)
        self.assertIn("Meilleure en cours", champ.value)

    def test_base_corrompue_toleree(self):
        (self.root / N.SUIVI_FICHIER).write_bytes(b"pas une base")
        bilan = rapport_nuit.generer_bilan(heures=12, root=self.root, cfg={"dry_run": True})
        self.assertFalse(bilan["negos"]["disponible"])


class Api(unittest.TestCase):
    def setUp(self):
        from assistant_ram import Handler, Serveur
        from searcher import config

        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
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

    def req(self, methode, chemin, corps=None, **modifs):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        headers = {"Host": f"127.0.0.1:{self.httpd.server_port}"}
        data = None
        if methode != "GET":
            headers["Origin"] = self.httpd.origin
            headers["Content-Type"] = "application/json"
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
        conn.close()
        try:
            return rep.status, json.loads(brut or b"{}")
        except ValueError:
            return rep.status, {}

    def test_parcours_http(self):
        code, _ = self.req("POST", "/api/nego/suivi", {"titre": "iPhone 13 128 Go écran cassé", "prix": 150,
                                                        "url": "https://www.vinted.fr/items/99", "enregistrer": True})
        self.assertEqual(code, 200)
        code, p = self.req("GET", "/api/nego/suivi")
        self.assertEqual(code, 200)
        n = p["negos"][0]
        self.assertEqual(p["compteurs"]["actives"], 1)
        code, p = self.req("PATCH", f"/api/nego/suivi/{n['id']}", {"version": n["version"], "empreinte": n["empreinte"], "statut": "envoyee"})
        self.assertEqual(code, 200, p)
        code, p = self.req("PATCH", f"/api/nego/suivi/{n['id']}", {"version": n["version"], "empreinte": n["empreinte"], "statut": "refusee"})
        self.assertEqual(code, 409)
        code, p = self.req("PATCH", f"/api/nego/suivi/{n['id']}", {"version": 2, "empreinte": "x", "contre_offre_vendeur_euros": "abc"})
        self.assertEqual(code, 409)
        code, p = self.req("POST", "/api/nego/calculer", {"titre": "DDR5 32 Go", "prix": 80, "contre_offre_vendeur_euros": "60"})
        self.assertEqual(code, 200)
        self.assertIn(p["verdict_contre_offre"]["verdict"], ("accepter", "contre_proposer", "abandonner"))
        code, _ = self.req("PATCH", "/api/nego/suivi/999", {"version": 1, "empreinte": "x", "statut": "envoyee"})
        self.assertEqual(code, 404)
        code, _ = self.req("POST", f"/api/nego/suivi/{n['id']}/convertir", {})
        self.assertEqual(code, 400)

    def test_securite_http(self):
        self.req("POST", "/api/nego/suivi", {"titre": "DDR5 32 Go", "prix": 80, "enregistrer": True})
        n = self.req("GET", "/api/nego/suivi")[1]["negos"][0]
        corps = {"version": n["version"], "empreinte": n["empreinte"], "statut": "envoyee"}
        for methode, chemin in (("PATCH", f"/api/nego/suivi/{n['id']}"), ("POST", f"/api/nego/suivi/{n['id']}/convertir")):
            for modifs in ({"Origin": None}, {"Origin": "http://evil.example"}, {"Host": "evil.example:1234"}, {"Content_Type": "text/plain"}):
                with self.subTest(methode=methode, modifs=modifs):
                    code, _ = self.req(methode, chemin, corps, **modifs)
                    self.assertEqual(code, 403)
        code, _ = self.req("GET", "/api/nego/suivi", Host="evil.example:1")
        self.assertEqual(code, 403)
        self.assertEqual(self.req("GET", "/api/nego/suivi")[1]["negos"][0]["statut_suivi"], "a_envoyer")
        code, _ = self.req("DELETE", f"/api/nego/suivi/{n['id']}")
        self.assertEqual(code, 405)


class Interface(unittest.TestCase):
    def test_panneau_negos_echappe(self):
        js = (RACINE / "static" / "app.js").read_text(encoding="utf-8")
        html = (RACINE / "tableau.html").read_text(encoding="utf-8")
        self.assertIn('id="view-negos"', html)
        self.assertIn('data-view="negos"', html)
        self.assertIn("negos: () => Promise.all([loadNegos()", js)
        bloc = js.split("Mes Négos (Boucle nuit 4)")[1].split("initAlertesFlux();")[0]
        for interdit in ("innerHTML", "onclick", "insertAdjacentHTML", "outerHTML"):
            self.assertNotIn(interdit, bloc)
        for attendu in ("Relance conseillée", "Copier relance", "'Copié'", "Contre-offre vendeur (€)", "Ajouter au stock", "'PATCH'"):
            self.assertIn(attendu, bloc)
        self.assertNotIn("onclick=", html)


if __name__ == "__main__":
    unittest.main()
