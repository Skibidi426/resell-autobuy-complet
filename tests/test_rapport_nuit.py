"""Bilan nocturne, embed Discord, commande /bilan, API et manifeste PWA."""
from __future__ import annotations

import json
import sqlite3
import tempfile
import threading
import time
import unittest
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace

import discord

import rapport_nuit

from assistant_ram import Handler, Serveur
from journal_checkout import enregistrer_checkout
from rapport_nuit import (
    _prix_euros,
    enregistrer_commandes,
    formater_bilan_discord,
    generer_bilan,
    manifeste_pwa,
)
from searcher import ROOT, config, ingest
from serveur_crm import traiter_get
from watchdog_resell import noter_scan


DDR5 = dict(
    url="https://www.vinted.fr/items/1001-ddr5",
    titre="RAM DDR5 16 Go SO-DIMM",
    description="Fonctionne parfaitement",
    disponible=True,
    prix="28.00",
    vendeur="alice_fiable",
    note_vendeur=4.9,
    avis_vendeur=80,
    nb_avis=80,
    nb_ventes=120,
    anciennete_jours=800,
)

IPHONE = dict(
    url="https://www.vinted.fr/items/1002-iphone",
    titre="iPhone 13 128 Go",
    description="Écran cassé, Face ID OK, batterie 84%",
    disponible=True,
    prix="90.00",
    vendeur="bob_iphone",
    note_vendeur=4.8,
    avis_vendeur=40,
)

SUSPECT = dict(
    url="https://www.vinted.fr/items/1003-suspect",
    titre="RAM DDR5 16 Go SO-DIMM lot",
    description="RAM DDR5 16 Go, paiement hors Vinted via PayPal amis",
    disponible=True,
    prix="22.00",
    vendeur="nouveau",
    note_vendeur=2.1,
    avis_vendeur=0,
    nb_avis=0,
    nb_ventes=0,
    anciennete_jours=2,
    prix_vs_marche=0.40,
)


def _cfg(**kw):
    base = dict(
        config(),
        niches_actives=["ddr5", "iphone"],
        plafond_euros="400.00",
        plafond_livre_euros="400.00",
    )
    base.update(kw)
    return base


def _inserer_event(root, item, ts, ms=42.0):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(root / "ram.sqlite")
    try:
        db.execute(
            "CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,url TEXT,data TEXT,ts REAL,ms REAL)"
        )
        db.execute(
            "INSERT INTO events(url,data,ts,ms) VALUES(?,?,?,?)",
            (item.get("url") or "", json.dumps(item, ensure_ascii=False), float(ts), float(ms)),
        )
        db.commit()
    finally:
        db.close()


class BilanGeneration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = _cfg()
        self.maintenant = time.time()

    def test_bilan_vide_sans_fichiers(self):
        bilan = generer_bilan(heures=12, root=self.root, cfg=self.cfg, maintenant=self.maintenant)
        self.assertTrue(bilan["ok"])
        self.assertEqual(bilan["annonces"]["total"], 0)
        self.assertEqual(bilan["meilleures_affaires"], [])
        self.assertEqual(bilan["achats"]["reels"], 0)
        self.assertEqual(bilan["achats"]["simules"], 0)
        self.assertTrue(bilan["dry_run"])
        self.assertEqual(bilan["source_annonces"], "dossier")
        self.assertFalse(bilan["autocop"])
        json.dumps(bilan)

    def test_pas_de_meilleure_affaire_sans_cote_ni_a_perte(self):
        base = dict(vendeur="paul", niche="iphone", avis_vendeur=50, note_vendeur=4.9)
        top = rapport_nuit._top_affaires([
            dict(base, titre="cote inconnue", prix="300"),
            dict(base, titre="à perte", prix="300", prix_revente="250"),
            dict(base, titre="bonne", prix="150", prix_revente="250"),
        ])
        # Precision : un titre sans modele iPhone n'est pas une affaire confirmee.
        self.assertEqual([x["titre"] for x in top], [])

    def test_scans_ddr5_iphone_vitesse_et_top(self):
        ingest(self.root, DDR5, self.cfg)
        ingest(self.root, IPHONE, self.cfg)
        ingest(self.root, dict(DDR5, url="https://www.vinted.fr/items/1004", prix="24.00"), self.cfg)
        bilan = generer_bilan(heures=12, root=self.root, cfg=self.cfg)
        self.assertGreaterEqual(bilan["annonces"]["total"], 3)
        self.assertGreaterEqual(bilan["annonces"]["ddr5"], 2)
        self.assertGreaterEqual(bilan["annonces"]["iphone"], 1)
        self.assertGreaterEqual(bilan["vitesse_moyenne_detection_ms"], 0.0)
        self.assertLessEqual(len(bilan["meilleures_affaires"]), 5)
        self.assertTrue(bilan["meilleures_affaires"])
        premiere = bilan["meilleures_affaires"][0]
        for cle in ("titre", "prix_euros", "argus_euros", "marge_estimee", "niche"):
            self.assertIn(cle, premiere)
        self.assertIn("ram.sqlite", bilan["sources_lues"])

    def test_fenetre_heures_et_depuis(self):
        vieux = dict(
            titre="RAM DDR5 16 Go ancienne",
            url="https://www.vinted.fr/items/old",
            prix=2000,
            niche="ddr5",
            go=16,
            motif="",
        )
        recent = dict(
            titre="RAM DDR5 32 Go recente",
            url="https://www.vinted.fr/items/new",
            prix=4000,
            niche="ddr5",
            go=32,
            motif="",
        )
        _inserer_event(self.root, vieux, self.maintenant - 40 * 3600, ms=80)
        _inserer_event(self.root, recent, self.maintenant - 2 * 3600, ms=30)
        court = generer_bilan(heures=12, root=self.root, cfg=self.cfg, maintenant=self.maintenant)
        self.assertEqual(court["annonces"]["total"], 1)
        self.assertEqual(court["annonces"]["ddr5"], 1)
        self.assertAlmostEqual(court["vitesse_moyenne_detection_ms"], 30.0, places=1)
        large = generer_bilan(heures=48, root=self.root, cfg=self.cfg, maintenant=self.maintenant)
        self.assertEqual(large["annonces"]["total"], 2)
        depuis = generer_bilan(
            depuis=self.maintenant - 10 * 3600,
            root=self.root,
            cfg=self.cfg,
            maintenant=self.maintenant,
        )
        self.assertEqual(depuis["annonces"]["total"], 1)

    def test_annonces_db_lue_si_presente(self):
        item = dict(
            titre="iPhone 13 128 Go ecran casse",
            description="Ecran casse, batterie 90%",
            url="https://www.vinted.fr/items/db",
            prix=8000,
            niche="iphone",
            modele="iPhone 13",
            revente_estimee_cts=22000,
            marge_cts=9000,
            motif="",
        )
        db = sqlite3.connect(self.root / "annonces.db")
        db.execute(
            "CREATE TABLE events(id INTEGER PRIMARY KEY,url TEXT,data TEXT,ts REAL,ms REAL)"
        )
        db.execute(
            "INSERT INTO events(url,data,ts,ms) VALUES(?,?,?,?)",
            (item["url"], json.dumps(item), self.maintenant, 55.0),
        )
        db.commit()
        db.close()
        bilan = generer_bilan(heures=12, root=self.root, cfg=self.cfg, maintenant=self.maintenant)
        self.assertEqual(bilan["annonces"]["iphone"], 1)
        self.assertIn("annonces.db", bilan["sources_lues"])
        self.assertTrue(bilan["meilleures_affaires"])
        self.assertGreater(bilan["meilleures_affaires"][0]["argus_euros"], 0)

    def test_blocages_antipiege_et_vendeur(self):
        ingest(self.root, SUSPECT, self.cfg)
        piege = dict(
            titre="iPhone 13 iCloud bloqué",
            url="https://www.vinted.fr/items/piege",
            prix=7000,
            niche="iphone",
            motif="Red flag iPhone : icloud",
            red_flags=["icloud"],
        )
        _inserer_event(self.root, piege, time.time(), ms=20)
        bilan = generer_bilan(heures=12, root=self.root, cfg=self.cfg)
        self.assertGreaterEqual(bilan["bloquees"]["score_vendeur"], 1)
        self.assertGreaterEqual(bilan["bloquees"]["anti_piege"], 1)
        self.assertGreaterEqual(bilan["bloquees"]["total"], 2)
        titres = [a["titre"] for a in bilan["meilleures_affaires"]]
        self.assertNotIn("iPhone 13 iCloud bloqué", titres)

    def test_achats_reels_et_simules_et_sante(self):
        maintenant = time.time()
        enregistrer_checkout(
            annonce_id="1",
            titre="DDR5",
            prix=2800,
            niche="ddr5",
            detection_ms=40,
            checkout_ms=300,
            statut="simulation",
            horodatage=maintenant,
            root=self.root,
        )
        enregistrer_checkout(
            annonce_id="2",
            titre="iPhone",
            prix=9000,
            niche="iphone",
            statut="paye",
            horodatage=maintenant,
            root=self.root,
        )
        enregistrer_checkout(
            annonce_id="3",
            titre="vieux",
            statut="simulation",
            horodatage=maintenant - 40 * 3600,
            root=self.root,
        )
        noter_scan(self.root, self.cfg, latence_ms=120)
        (self.root / "regles_autocop.json").write_text(
            json.dumps(
                dict(
                    pause_urgence=False,
                    initialise=True,
                    regles=[dict(id="ddr5-16", nom="DDR5 16", actif=True, niche="ddr5")],
                )
            ),
            encoding="utf-8",
        )
        bilan = generer_bilan(
            heures=12, root=self.root, cfg=self.cfg, maintenant=maintenant
        )
        self.assertEqual(bilan["achats"]["simules"], 1)
        self.assertEqual(bilan["achats"]["reels"], 1)
        self.assertEqual(bilan["achats"]["total"], 2)
        self.assertIn(bilan["watchdog"]["statut"], ("ok", "attention", "inconnu"))
        self.assertGreaterEqual(bilan["watchdog"]["scans"], 1)
        self.assertIn(bilan["sante_session"]["etat"], ("profil_present", "absent", "inconnu"))
        self.assertEqual(bilan["regles_autocop"]["actives"], 1)
        brut = json.dumps(bilan).lower()
        for interdit in ("cookie", "token", "password", "secret", "authorization"):
            self.assertNotIn(interdit, brut)

    def test_heures_invalides_retombent_sur_defaut_borne(self):
        bilan = generer_bilan(heures="abc", root=self.root, cfg=self.cfg)
        self.assertEqual(bilan["heures"], 12.0)
        trop = generer_bilan(heures=999, root=self.root, cfg=self.cfg)
        self.assertEqual(trop["heures"], 168.0)

    def test_prix_iphone_euros_non_divises_par_cent(self):
        self.assertEqual(_prix_euros(249.0), 249.0)
        self.assertEqual(_prix_euros(320), 320.0)
        self.assertEqual(_prix_euros("320"), 320.0)
        self.assertEqual(_prix_euros("280 €"), 280.0)
        item = dict(
            titre="iPhone 13 128 Go ecran casse",
            description="Ecran casse, batterie 90%",
            url="https://www.vinted.fr/items/iphone-249",
            prix=80.0,
            niche="iphone",
            modele="iPhone 14 Pro",
            revente_estimee_cts=52000,
            motif="",
        )
        _inserer_event(self.root, item, self.maintenant, ms=18)
        bilan = generer_bilan(heures=12, root=self.root, cfg=self.cfg, maintenant=self.maintenant)
        self.assertTrue(bilan["meilleures_affaires"])
        self.assertEqual(bilan["meilleures_affaires"][0]["prix_euros"], 80.0)
        item_str = dict(item, url="https://www.vinted.fr/items/iphone-320", prix="80", titre="iPhone 13 128 Go ecran casse bis")
        _inserer_event(self.root, item_str, self.maintenant, ms=16)
        bilan2 = generer_bilan(heures=12, root=self.root, cfg=self.cfg, maintenant=self.maintenant)
        prix = {a["titre"]: a["prix_euros"] for a in bilan2["meilleures_affaires"]}
        self.assertEqual(prix.get("iPhone 13 128 Go ecran casse bis"), 80.0)


class EmbedEtCommande(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = _cfg()

    def test_embed_discord_propre(self):
        ingest(self.root, DDR5, self.cfg)
        bilan = generer_bilan(heures=12, root=self.root, cfg=self.cfg)
        carte = formater_bilan_discord(bilan)
        self.assertIsInstance(carte, discord.Embed)
        self.assertIn("Bilan nocturne", carte.title)
        noms = [f.name for f in carte.fields]
        for attendu in (
            "Annonces scannées",
            "Vitesse moyenne",
            "Blocages",
            "Achats",
            "Watchdog",
            "Santé session",
            "Top 5 meilleures affaires",
        ):
            self.assertIn(attendu, noms)
        self.assertIn("Simulation", carte.description)

    def test_commande_bilan_enregistree(self):
        client = discord.Client(intents=discord.Intents(guilds=True))
        tree = enregistrer_commandes(client, 1, self.root, lambda: self.cfg)
        cmd = tree.get_command("bilan")
        self.assertIsNotNone(cmd)
        self.assertEqual(cmd.name, "bilan")
        params = {p.name: p for p in cmd.parameters}
        self.assertIn("heures", params)
        self.assertEqual(params["heures"].default, 12)
        encore = enregistrer_commandes(client, 1, self.root, lambda: self.cfg)
        self.assertIs(encore.get_command("bilan"), cmd)


class RoutesBilanPwa(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        ingest(self.root, DDR5, _cfg())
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

    def _get(self, path, host=None):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        headers = {"Host": host or f"127.0.0.1:{self.httpd.server_port}"}
        conn.request("GET", path, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        ctype = resp.getheader("Content-Type")
        conn.close()
        return resp.status, data, ctype

    def test_payload_et_route_bilan(self):
        payload, code = traiter_get("/api/rapport/bilan", self.root, config(), heures=24)
        self.assertEqual(code, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["heures"], 24.0)
        inconnu, code404 = traiter_get("/api/rapport/inconnu", self.root, config())
        self.assertEqual(code404, 404)
        self.assertEqual(inconnu, {})
        code, body, ctype = self._get("/api/rapport/bilan?heures=24")
        self.assertEqual(code, 200)
        self.assertIn("application/json", ctype)
        data = json.loads(body)
        self.assertTrue(data["ok"])
        self.assertEqual(data["heures"], 24.0)
        self.assertGreaterEqual(data["annonces"]["total"], 1)
        self.assertTrue(data["dry_run"])
        self.assertEqual(data["source_annonces"], "dossier")
        self.assertFalse(data["autocop"])

    def test_manifeste_pwa(self):
        manifeste = manifeste_pwa()
        self.assertEqual(manifeste["name"], "Resell Studio")
        self.assertEqual(manifeste["theme_color"], "#0A2540")
        self.assertEqual(manifeste["background_color"], "#F6F9FC")
        payload, code = traiter_get("/manifest.json", self.root, config())
        self.assertEqual(code, 200)
        self.assertEqual(payload["short_name"], "Resell Studio")
        code, body, ctype = self._get("/manifest.json")
        self.assertEqual(code, 200)
        self.assertIn("application/manifest+json", ctype)
        data = json.loads(body)
        self.assertEqual(data["name"], "Resell Studio")
        self.assertEqual(data["display"], "standalone")
        self.assertEqual(data["start_url"], "/")
        code, _, _ = self._get("/manifest.json", host="evil.example")
        self.assertEqual(code, 403)

    def test_routes_existantes_inchangees(self):
        code, body, _ = self._get("/")
        self.assertEqual(code, 200)
        self.assertIn(b"Resell CRM", body)
        code, body, _ = self._get("/api/systeme/sante")
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(body)["ok"])
        code, body, _ = self._get("/api/checkouts/historique")
        self.assertEqual(code, 200)
        code, _, _ = self._get("/api/rapport/inconnu")
        self.assertEqual(code, 404)


class GardeFous(unittest.TestCase):
    def test_config_defauts_inchanges(self):
        texte = (ROOT / "config.toml").read_text(encoding="utf-8")
        self.assertIn("dry_run = true", texte)
        self.assertIn('source_annonces = "dossier"', texte)
        self.assertIn("autocop = false", texte)
        cfg = config()
        self.assertTrue(cfg["dry_run"])
        self.assertEqual(cfg["source_annonces"], "dossier")
        self.assertFalse(cfg["autocop"])

    def test_tableau_html_non_modifie_par_ce_module(self):
        html = (ROOT / "tableau.html").read_text(encoding="utf-8")
        self.assertIn("Resell CRM", html)


if __name__ == "__main__":
    unittest.main()
