"""Page Recherche : articles et annonces locaux, mots-clés, prix et tri."""
import json
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace as NS
from urllib.parse import urlencode

import argus_vinted
import avis_claude
import crm
import etiquettes_annonce
import recherche_crm as R
import searcher
from assistant_ram import Handler, Serveur
from searcher import config, database

RACINE = Path(__file__).resolve().parents[1]


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def stock(self, titre, **kw):
        d = dict(niche="iphone", titre=titre, prix_achat_cts=10000, frais_vinted_cts=500,
                 cout_reparation_cts=2000, prix_revente_estime_cts=22000,
                 statut="achete", created_at=100, updated_at=100)
        d.update(kw)
        with crm.database(self.root) as db:
            cur = db.execute(
                f"INSERT INTO inventaire({','.join(d)}) VALUES({','.join('?' for _ in d)})",
                tuple(d.values()),
            )
            return cur.lastrowid

    def annonce(self, url, titre, ts=200, **kw):
        d = dict(url=url, titre=titre, prix=12000, niche="iphone")
        d.update(kw)
        with database(self.root) as db:
            db.execute("INSERT INTO events(url,data,ts,ms) VALUES(?,?,?,0)",
                       (url, json.dumps(d, ensure_ascii=False), ts))

    def chercher(self, **q):
        return R.rechercher(self.root, q)

    def titres(self, **q):
        return [f["titre"] for f in self.chercher(**q)["resultats"]]

    def jeu(self):
        a = self.stock("Téléphone A", notes="Écran cassé")
        self.stock("iPhone 14", prix_achat_cts=30000, statut="vendu", prix_revente_reel_cts=28000)
        self.stock("DDR5 16 Go", niche="ddr5", prix_achat_cts=None, prix_revente_estime_cts=None)
        self.annonce(
            "https://www.vinted.fr/items/10001", "iPhone 13 128 Go",
            description="Écran cassé. Batterie à changer.", etat="Pour pièces",
            rentabilite=dict(revente=250, profit=80, pepite=True),
        )
        with crm.database(self.root) as db:
            db.execute("UPDATE inventaire SET titre='iPhone 13 stock', statut='en_reparation' WHERE id=?", (a,))
            db.execute(
                "INSERT INTO pieces_posees(deal_id,type,etat,cout_cts,note) VALUES(?,?,?,?,?)",
                (a, "batterie", "neuve_compatible", 2000, "Batterie à changer"),
            )
        return a


class Recherche(Base):
    def test_base_vide_ne_cree_rien(self):
        r = self.chercher(q="iphone")
        self.assertEqual(r["total"], 0)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_mots_combines_sans_accents_ni_casse(self):
        self.jeu()
        attendus = {"iPhone 13 stock", "iPhone 13 128 Go"}
        for q in (
            "iPhone 13 + écran cassé + batterie à changer",
            "IPHONE 13 ECRAN CASSE BATTERIE A CHANGER",
            "iphone, 13, ecran, batterie",
        ):
            self.assertEqual(set(self.titres(q=q)), attendus, q)
        self.assertEqual(self.titres(q='iphone "batterie à changer" vendu'), [])
        self.assertEqual(self.titres(q="iphone 13 introuvable"), [])

    def test_etat_statut_categorie_et_modele(self):
        self.jeu()
        self.assertEqual(self.titres(q="pour pieces"), ["iPhone 13 128 Go"])
        self.assertEqual(self.titres(q="en reparation"), ["iPhone 13 stock"])
        with crm.database(self.root) as db:
            db.execute("UPDATE inventaire SET cout_reparation_cts=0 WHERE titre IN ('DDR5 16 Go','iPhone 14')")
        self.assertEqual(self.titres(source="atelier"), ["iPhone 13 stock"])
        self.assertEqual(len(self.titres(source="stock")), 3)
        self.assertEqual(self.titres(source="pepites"), ["iPhone 13 128 Go"])
        self.annonce("https://www.vinted.fr/items/10002", "Téléphone", modele="iPhone 130")
        self.assertNotIn("Téléphone", self.titres(q="13"))

    def test_prix_filtres_et_marges(self):
        self.jeu()
        rows = {f["titre"]: f for f in self.chercher()["resultats"]}
        a = rows["iPhone 13 stock"]
        self.assertEqual((a["prix_achat_cts"], a["prix_vente_cts"], a["marge_cts"]), (10000, 22000, 9500))
        b = rows["iPhone 14"]
        self.assertEqual((b["prix_vente_cts"], b["marge_cts"], b["type_vente"]), (28000, -4500, "réel"))
        c = rows["iPhone 13 128 Go"]
        self.assertEqual((c["prix_achat_cts"], c["prix_vente_cts"], c["marge_cts"]), (12000, 25000, 8000))
        self.assertEqual(set(self.titres(min="100", max="120")), {"iPhone 13 stock", "iPhone 13 128 Go"})
        self.assertEqual(self.titres(sur="vente", min="260"), ["iPhone 14"])
        self.assertEqual(self.titres(sur="marge", max="-1"), ["iPhone 14"])
        self.assertEqual(self.titres(sur="achat", min="119,50", max="120,50"), ["iPhone 13 128 Go"])

    def test_tri_prix_valeurs_absentes_a_la_fin(self):
        self.jeu()
        self.assertEqual(self.titres(tri="achat_asc"), ["iPhone 13 stock", "iPhone 13 128 Go", "iPhone 14", "DDR5 16 Go"])
        self.assertEqual(self.titres(tri="achat_desc"), ["iPhone 14", "iPhone 13 128 Go", "iPhone 13 stock", "DDR5 16 Go"])
        self.assertEqual(self.titres(tri="vente_desc")[:3], ["iPhone 14", "iPhone 13 128 Go", "iPhone 13 stock"])
        self.assertEqual(self.titres(tri="marge_asc")[0], "iPhone 14")

    def test_derniere_version_flux_et_donnees_complementaires(self):
        url = "https://www.vinted.fr/items/10001"
        self.annonce(url, "iPhone 13", ts=100, prix=15000, description="Ancienne couleur rouge")
        self.annonce(url, "iPhone 13", ts=200, prix=11000, description="Bon écran")
        with crm.database(self.root) as db:
            db.execute("INSERT INTO flux_annonces(titre,prix_cts,url,decision,ts) VALUES(?,?,?,?,?)",
                       ("iPhone 13", 11000, url, "alerte", 150))
            db.execute("INSERT INTO flux_annonces(titre,prix_cts,url,decision,ts) VALUES(?,?,?,?,?)",
                       ("DDR4 seule", 2000, "", "rejete", 150))
        r = self.chercher(source="annonce")["resultats"]
        self.assertEqual(len(r), 2)
        a = next(f for f in r if f["titre"] == "iPhone 13")
        self.assertEqual(a["prix_achat_cts"], 11000)
        self.assertEqual(a["statut"], "Alerte")
        self.assertEqual(self.titres(q="rouge"), [])

    def test_autres_bases_diagnostics_et_brouillons(self):
        self.stock("iPhone 11 lié", url="https://www.leboncoin.fr/ad/telephonie/12345")
        with searcher.database(self.root) as db:
            from import_lbc import _table
            _table(db)
            db.execute(
                "INSERT INTO inbox_lbc(id,prix_centimes,rang,url,disponible,donnees,maj_ts) VALUES(?,?,?,?,?,?,?)",
                ("12345", 9000, 1, "https://www.leboncoin.fr/ad/telephonie/12345", 1,
                 json.dumps(dict(title="iPhone 11 lié", description="Vitre arrière fissurée")), 100),
            )
        avis_claude.proposer(self.root, dict(
            url="https://www.vinted.fr/items/54321", titre="iPhone 15 pépite test",
            prix=20000, description="Très bon état"))
        with closing(sqlite3.connect(self.root / "annonces.db")) as db, db:
            db.execute("CREATE TABLE events(id INTEGER PRIMARY KEY,url TEXT,data TEXT,ts REAL,ms REAL)")
            db.execute("INSERT INTO events VALUES(1,?,?,100,0)",
                       ("https://www.vinted.fr/items/77777", json.dumps(dict(titre="Ancienne annonce", prix=100))))
        dossier = self.root / "simulation"
        dossier.mkdir(exist_ok=True)
        with closing(sqlite3.connect(dossier / "argus_vinted.db")) as db, db:
            db.execute(argus_vinted.SCHEMA)
            db.execute("INSERT INTO annonces(modele,prix_cts,url,ts) VALUES('iPhone 12 Argus',7000,'https://www.vinted.fr/items/88888',100)")
        (dossier / "diagnostics_iphone.json").write_text(json.dumps(dict(diagnostics=[
            dict(id="d1", modele="iPhone 13 diagnostic", notes="Face ID HS", batterie_pct=70,
                 identifiant="IDENTIFIANT-PRIVE", points={})
        ])), encoding="utf-8")
        brouillon = self.root / "brouillons_vinted" / "b1"
        brouillon.mkdir(parents=True)
        (brouillon / "annonce.json").write_text(json.dumps(dict(
            titre="Brouillon DDR5", description="RAM testée", prix_conseille=65.5, marge=20)), encoding="utf-8")

        self.assertEqual(len(self.titres(q="vitre arriere fissuree")), 2)
        self.assertEqual(self.titres(source="pepites"), ["iPhone 15 pépite test"])
        self.assertEqual(self.titres(q="ancienne annonce"), ["Ancienne annonce"])
        self.assertEqual(self.titres(q="iphone 12"), ["iPhone 12 Argus"])
        self.assertEqual(self.titres(q="face id hs batterie à changer"), ["iPhone 13 diagnostic"])
        d = self.chercher(source="brouillon")["resultats"][0]
        self.assertEqual((d["prix_vente_cts"], d["marge_cts"]), (6550, 2000))
        self.assertEqual(self.titres(q="IDENTIFIANT-PRIVE"), [])

    def test_pagination_recherche_tout_historique(self):
        with crm.database(self.root) as db:
            db.executemany("INSERT INTO inventaire(titre,prix_achat_cts,created_at) VALUES(?,?,?)",
                           [(f"Article {i}", i * 100, i + 1) for i in range(650)])
        self.assertEqual(self.titres(q='"Article 0"'), ["Article 0"])
        r = self.chercher(par_page="50", page="13", tri="achat_asc")
        self.assertEqual((r["total"], r["pages"], len(r["resultats"])), (650, 13, 50))
        self.assertEqual(self.chercher(par_page="50", page="999")["page"], 13)

    def test_lecture_seule_et_donnees_invalides(self):
        self.stock("Lien", url="javascript:alert(1)", imei="IMEI-PRIVE")
        with database(self.root) as db:
            db.execute("INSERT INTO events(url,data,ts,ms) VALUES('x','pas du json',1,0)")
        avant = {p.name: p.read_bytes() for p in self.root.iterdir() if p.is_file()}
        r = self.chercher()
        self.assertEqual(r["resultats"][0]["url"], "")
        self.assertNotIn("IMEI-PRIVE", json.dumps(r))
        self.assertEqual(self.titres(q="IMEI-PRIVE"), [])
        apres = {p.name: p.read_bytes() for p in self.root.iterdir() if p.is_file()}
        self.assertEqual(avant, apres)
        (self.root / "annonces.db").write_bytes(b"base abimee")
        r = self.chercher()
        self.assertEqual(r["total"], 1)
        self.assertTrue(r["avertissements"])

    def test_parametres_invalides(self):
        for q in (
            dict(min="abc"), dict(min="nan"), dict(max="inf"), dict(min="-1"),
            dict(min="200", max="100"), dict(tri="titre"), dict(source="x"),
            dict(sur="x"), dict(page="0"), dict(par_page="1000"), dict(q="a" * 501),
        ):
            with self.subTest(q=q), self.assertRaises(R.ErreurRecherche):
                self.chercher(**q)

    def test_navigation_presente(self):
        html = (RACINE / "tableau.html").read_text(encoding="utf-8")
        js = (RACINE / "static/app.js").read_text(encoding="utf-8")
        self.assertIn('data-view="recherche"', html)
        self.assertIn('id="view-recherche"', html)
        self.assertIn("recherche: loadRecherche", js)
        self.assertIn("api/recherche?", js)


class Etiquettes(Base):
    def setUp(self):
        super().setUp()
        for n, (titre, texte) in enumerate((
            ("iPhone 13 128 Go", "écran cassé, batterie 75%"), ("iPhone 13 Pro 256 Go", "écran cassé, batterie 90%"),
            ("iPhone 12 64 Go", "écran nickel, batterie 90%"), ("Barrette DDR5 16 Go", "écran cassé"),
        )):
            self.annonce(f"https://www.vinted.fr/items/2000{n}", titre, ts=100 - n, description=texte,
                         niche="iphone" if "iPhone" in titre else "ddr5")
        etiquettes_annonce.relancer(self.root)

    def test_puces_combinables(self):
        self.assertEqual(self.titres(etiquettes="ecran:casse"), ["iPhone 13 128 Go", "iPhone 13 Pro 256 Go"])
        self.assertEqual(self.titres(etiquettes="ecran:casse,batterie:a_changer"), ["iPhone 13 128 Go"])
        # Deux valeurs d'une même étiquette : l'une ou l'autre.
        self.assertEqual(len(self.titres(etiquettes="ecran:casse,ecran:parfait")), 3)
        self.assertEqual(self.titres(etiquettes="modele:iPhone 13 Pro,stockage:256 Go"), ["iPhone 13 Pro 256 Go"])
        self.assertEqual(self.titres(etiquettes="ecran:casse", q="pro", max="200"), ["iPhone 13 Pro 256 Go"])
        for mauvaise in ("ecran", "ecran:neuf", "couleur:bleu"):
            with self.assertRaises(R.ErreurRecherche):
                self.chercher(etiquettes=mauvaise)

    def test_etiquettes_affichees_et_nombres(self):
        r = self.chercher(q="iphone 13 128")
        vues = {e["etiquette"]: e for e in r["resultats"][0]["etiquettes"]}
        self.assertEqual((vues["batterie"]["libelle"], vues["batterie"]["extrait"]), ("Batterie à changer", "batterie 75%"))
        nombres = {(c["etiquette"], c["valeur"]): c["nombre"] for c in r["choix_etiquettes"]}
        self.assertEqual(nombres["ecran", "casse"], 2)
        self.assertEqual(nombres["modele", "iPhone 12"], 1)
        self.assertEqual(nombres["face_id", "hs"], 0)

    def test_lecture_gardee_en_memoire_puis_relue(self):
        lectures, vraie = [], R.charger
        R._CACHE.clear()
        self.addCleanup(setattr, R, "charger", vraie)
        R.charger = lambda root: lectures.append(1) or vraie(root)
        for _ in range(3):
            self.assertEqual(R.rechercher(self.root, dict(etiquettes="ecran:casse"), cache_s=20)["total"], 2)
        self.assertEqual(len(lectures), 1)
        # De nouvelles étiquettes se voient tout de suite.
        self.annonce("https://www.vinted.fr/items/20009", "iPhone 11", ts=400, description="écran cassé")
        etiquettes_annonce.relancer(self.root, tout=False)
        self.assertEqual(R.rechercher(self.root, dict(etiquettes="ecran:casse"), cache_s=20)["total"], 3)
        self.assertEqual(len(lectures), 2)

    def test_stock_lu_sans_attendre(self):
        self.stock("iPhone 14", notes="Face ID HS")
        self.assertEqual(self.titres(etiquettes="face_id:hs", source="stock"), ["iPhone 14"])

    def test_seules_les_fiches_nouvelles_ou_changees_sont_relues(self):
        self.assertEqual(etiquettes_annonce.relancer(self.root, tout=False), (0, 0))
        self.annonce("https://www.vinted.fr/items/20000", "iPhone 13 128 Go", ts=300, description="écran nickel, tout refait, batterie 95%")
        self.assertEqual(etiquettes_annonce.relancer(self.root, tout=False), (1, 1))
        self.assertEqual(self.titres(etiquettes="ecran:casse"), ["iPhone 13 Pro 256 Go"])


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
        with etiquettes_annonce._EN_COURS:  # la lecture en arrière-plan a fini d'écrire
            pass

    def get(self, **q):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        conn.request("GET", "/api/recherche?" + urlencode(q),
                     headers={"Host": "127.0.0.1:%d" % self.httpd.server_port})
        resp = conn.getresponse()
        brut = resp.read()
        conn.close()
        return resp.status, json.loads(brut or b"{}")

    def test_route(self):
        self.jeu()
        code, p = self.get(q="iphone 13 + ecran casse", min="50", max="150", tri="achat_desc")
        self.assertEqual(code, 200)
        self.assertEqual([f["titre"] for f in p["resultats"]], ["iPhone 13 128 Go", "iPhone 13 stock"])
        code, p = self.get(min="200", max="100")
        self.assertEqual(code, 400)
        self.assertIn("minimum", p["error"])

    def test_route_etiquette_en_arriere_plan(self):
        self.annonce("https://www.vinted.fr/items/30000", "iPhone 13", description="écran cassé")
        self.assertTrue(self.get()[1]["etiquettes_en_cours"])
        with etiquettes_annonce._EN_COURS:
            pass
        code, p = self.get(etiquettes="ecran:casse")
        self.assertEqual((code, p["total"], p["etiquettes_en_cours"]), (200, 1, False))
