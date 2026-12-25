"""Studio photo naturel, courbe de prix, SEO Vinted v2 et routes CRM associées."""
from __future__ import annotations

import io
import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace as NS

from PIL import Image
from PIL.ExifTags import Base as ExifBase

import studio_revente
from assistant_ram import Handler, Serveur
from searcher import config
from serveur_crm import resoudre_photo_brouillon, traiter_post


def _jpeg(chemin, taille=(800, 1000), couleur=(90, 110, 130), sujet=None, exif=False):
    im = Image.new("RGB", taille, couleur)
    if sujet:
        x0, y0, x1, y1, teinte = sujet
        for y in range(y0, y1):
            for x in range(x0, x1):
                im.putpixel((x, y), teinte)
    extra = {}
    if exif:
        info = Image.Exif()
        info[ExifBase.Make] = "TestCam"
        info[ExifBase.Model] = "GPS-Leak"
        info[ExifBase.Orientation] = 1
        extra["exif"] = info
    chemin = Path(chemin)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    im.save(chemin, format="JPEG", quality=90, **extra)
    return chemin


class PhotoNaturelle(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_recadre_4_5_contraste_et_exif(self):
        src = _jpeg(self.root / "in.jpg", taille=(900, 1400), exif=True)
        dest = self.root / "out.jpg"
        out = studio_revente.optimiser_photo_naturelle(src, dest)
        self.assertTrue(out["ok"])
        self.assertTrue(out["exif_nettoye"])
        self.assertEqual(out["ratio"], "4:5")
        self.assertFalse(out["publication_auto"])
        with Image.open(dest) as im:
            self.assertEqual(im.format, "JPEG")
            w, h = im.size
            self.assertAlmostEqual(w / h, 4 / 5, places=2)
            self.assertFalse(im.getexif())

    def test_carre_propre_si_photo_deja_carree(self):
        src = _jpeg(self.root / "carre.jpg", taille=(1000, 980))
        dest = self.root / "carre_out.jpg"
        out = studio_revente.optimiser_photo_naturelle(src, dest)
        self.assertEqual(out["ratio"], "1:1")
        with Image.open(dest) as im:
            self.assertEqual(im.size[0], im.size[1])

    def test_sujet_decale_reste_dans_le_cadre(self):
        # Sujet collé à gauche : un recadrage strictement centré le couperait trop.
        src = _jpeg(
            self.root / "sujet.jpg",
            taille=(1200, 900),
            couleur=(240, 240, 240),
            sujet=(20, 200, 280, 700, (20, 20, 20)),
        )
        dest = self.root / "sujet_out.jpg"
        studio_revente.optimiser_photo_naturelle(src, dest)
        with Image.open(dest) as im:
            gris = im.convert("L")
            hist = gris.histogram()
        self.assertGreater(sum(hist[:60]), 200)

    def test_source_absente(self):
        with self.assertRaises(ValueError):
            studio_revente.optimiser_photo_naturelle(self.root / "missing.jpg", self.root / "x.jpg")


class CourbePrix(unittest.TestCase):
    def test_cles_dashboard_et_ordre_des_prix(self):
        c = studio_revente.estimer_courbe_prix_revente(
            "ddr5", "DDR5 16 Go SO-DIMM", "très bon état", 40.0, 0.0
        )
        for cle in (
            "prix_vente_rapide",
            "prix_marche",
            "prix_marge_max",
            "marge_nette_rapide",
            "marge_nette_marche",
            "marge_nette_max",
            "roi_pct_marche",
        ):
            self.assertIn(cle, c)
        self.assertLess(c["prix_vente_rapide"], c["prix_marche"])
        self.assertLess(c["prix_marche"], c["prix_marge_max"])
        self.assertEqual(c["marge_nette_marche"], round(c["prix_marche"] - 40.0, 2))
        self.assertGreater(c["roi_pct_marche"], 0)
        self.assertEqual(c["delai_vente_rapide"], "24-48h")
        self.assertFalse(c["publication_auto"])

    def test_iphone_capacite_et_cout_pieces(self):
        c = studio_revente.estimer_courbe_prix_revente(
            "iphone", "iPhone 13 128 Go", "bon état", 180, 25
        )
        self.assertEqual(c["categorie"], "iphone")
        self.assertIn("iPhone 13", c["modele"])
        self.assertEqual(c["cout_total"], 205.0)
        self.assertEqual(
            c["marge_nette_max"],
            round(c["prix_marge_max"] - 205.0, 2),
        )

    def test_etat_pour_pieces_baisse_le_marche(self):
        bon = studio_revente.estimer_courbe_prix_revente("ddr5", "DDR5 32 Go DIMM", "très bon état", 50)
        hs = studio_revente.estimer_courbe_prix_revente("ddr5", "DDR5 32 Go DIMM", "pour pièces", 50)
        self.assertLess(hs["prix_marche"], bon["prix_marche"])


class SeoVinted(unittest.TestCase):
    def test_ddr5_sodimm_mots_cles_sans_spam(self):
        a = studio_revente.generer_annonce_revente(
            dict(niche="ddr5", titre="Corsair DDR5 32Go SO-DIMM", notes="Kit testé")
        )
        texte = (a["titre"] + "\n" + a["description"]).lower()
        self.assertLessEqual(len(a["titre"]), 80)
        self.assertIn("ddr5", texte)
        self.assertIn("so-dimm", texte)
        # « Kit testé » est écrit dans les notes ; « état vérifié » ne l'est pas.
        self.assertIn("article testé", texte)
        self.assertNotIn("état vérifié", texte)
        self.assertIn("#ddr5", a["description"])
        self.assertNotIn("meilleur prix garanti", texte)
        self.assertNotIn("urgent urgent", texte)
        self.assertLessEqual(a["description"].lower().count("ddr5"), 6)
        self.assertFalse(a["publication_auto"])

    def test_iphone_capacite_sans_etat_invente(self):
        a = studio_revente.generer_annonce_revente(
            dict(niche="iphone", titre="iPhone 14 256Go", notes="Batterie 89%")
        )
        blob = a["titre"] + " " + a["description"]
        self.assertIn("iPhone 14", blob)
        self.assertIn("256", blob)
        self.assertNotIn("état vérifié", blob.lower())
        self.assertNotIn("testé", blob.lower())
        self.assertIn("état de l'article", a["a_confirmer"])
        self.assertIn("Capacité", a["description"])
        self.assertNotIn("#reconditionne", a["description"])


class CheminsPhoto(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.photo = _jpeg(self.root / "brouillons_vinted" / "abc123" / "studio_01.jpg")

    def test_chemin_relatif_ok(self):
        cible = resoudre_photo_brouillon(
            self.root, {"chemin": "brouillons_vinted/abc123/studio_01.jpg"}
        )
        self.assertEqual(cible, self.photo.resolve())

    def test_id_et_fichier_ok(self):
        cible = resoudre_photo_brouillon(self.root, {"id": "abc123", "fichier": "studio_01.jpg"})
        self.assertEqual(cible, self.photo.resolve())

    def test_path_traversal_refuse(self):
        pieges = [
            {"chemin": "../config.toml"},
            {"chemin": "brouillons_vinted/../../config.toml"},
            {"chemin": "brouillons_vinted/abc123/../../../config.toml"},
            {"chemin": str(self.root / "config.toml")},
            {"id": "../abc123", "fichier": "studio_01.jpg"},
            {"id": "abc123", "fichier": "../studio_01.jpg"},
            {"chemin": "brouillons_vinted/abc123/studio_01.jpg/../../../../etc/passwd"},
        ]
        (self.root / "config.toml").write_text("dry_run = true\n", encoding="utf-8")
        for piege in pieges:
            with self.subTest(piege=piege):
                with self.assertRaises(ValueError):
                    resoudre_photo_brouillon(self.root, piege)


class RoutesStudioV2(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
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

    def _req(self, method, path, body=None):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        headers = {"Host": f"127.0.0.1:{self.httpd.server_port}"}
        payload = None
        if body is not None:
            payload = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if method != "GET":
            headers["Origin"] = self.httpd.origin
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data

    def test_courbe_prix_http(self):
        code, body = self._req(
            "POST",
            "/api/revente/courbe-prix",
            dict(categorie="ddr5", modele="DDR5 16 Go DIMM", etat="très bon état", prix_achat=38),
        )
        self.assertEqual(code, 200)
        data = json.loads(body)
        self.assertIn("prix_vente_rapide", data)
        self.assertIn("roi_pct_marche", data)
        self.assertLess(data["prix_vente_rapide"], data["prix_marge_max"])

    def test_optimiser_photo_http(self):
        _jpeg(self.root / "brouillons_vinted" / "lot1" / "studio_01.jpg", exif=True)
        code, body = self._req(
            "POST",
            "/api/revente/optimiser-photo",
            dict(chemin="brouillons_vinted/lot1/studio_01.jpg"),
        )
        self.assertEqual(code, 200)
        data = json.loads(body)
        self.assertTrue(data["ok"])
        self.assertTrue(Path(data["chemin"]).is_file())
        self.assertFalse(data["publication_auto"])
        with Image.open(data["chemin"]) as im:
            self.assertFalse(im.getexif())

    def test_optimiser_photo_traversal_http(self):
        (self.root / "secret.jpg").write_bytes(b"not-a-photo")
        code, body = self._req(
            "POST",
            "/api/revente/optimiser-photo",
            dict(chemin="../secret.jpg"),
        )
        self.assertEqual(code, 400)
        self.assertIn("error", json.loads(body))

    def test_traiter_post_inconnu(self):
        self.assertIsNone(traiter_post("/api/revente/generer", {}, self.root))

    def test_config_defauts_inchanges(self):
        cfg = config()
        self.assertTrue(cfg["dry_run"])
        self.assertEqual(cfg["source_annonces"], "dossier")
        self.assertFalse(cfg.get("autocop", False))


class RechargementReglages(unittest.TestCase):
    def test_cfg_live_reprend_mots_inclus(self):
        import searcher

        live = searcher.cfg_live({"mots_inclus": ["ancien"], "port": 1})
        self.assertIn("mots_inclus", live)


if __name__ == "__main__":
    unittest.main()
