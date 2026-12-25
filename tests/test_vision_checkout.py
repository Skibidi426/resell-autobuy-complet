"""Anti-piège photo iPhone, fusion texte+photo, journal checkout et API."""
from __future__ import annotations

import io
import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace

from PIL import Image, ImageDraw

from assistant_ram import Handler, Serveur
from journal_checkout import enregistrer_checkout, lister_checkouts, stats_latence
from searcher import config
from serveur_crm import traiter_get
from vision_antipiege import analyser_photos_iphone, fusionner_verdict_iphone


def _png_bytes(im):
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def ecran_normal(w=120, h=240):
    im = Image.new("RGB", (w, h), (18, 28, 48))
    draw = ImageDraw.Draw(im)
    for y in range(h):
        t = y / max(h - 1, 1)
        draw.line([(0, y), (w, y)], fill=(20 + int(30 * t), 40 + int(20 * t), 70 + int(40 * t)))
    draw.rectangle((18, 36, w - 18, 70), fill=(230, 232, 236))
    draw.rectangle((18, 86, w - 18, 200), fill=(245, 246, 248))
    return im


def ecran_bande_verte(w=120, h=240):
    im = ecran_normal(w, h)
    draw = ImageDraw.Draw(im)
    x = w // 2
    draw.rectangle((x, 0, x + 2, h - 1), fill=(0, 255, 40))
    return im


def ecran_bande_rose_horizontale(w=120, h=240):
    im = ecran_normal(w, h)
    draw = ImageDraw.Draw(im)
    y = h // 3
    draw.rectangle((0, y, w - 1, y + 2), fill=(255, 40, 170))
    return im


def ecran_bande_violette(w=120, h=240):
    im = ecran_normal(w, h)
    draw = ImageDraw.Draw(im)
    x = w // 3
    draw.rectangle((x, 0, x + 2, h - 1), fill=(170, 20, 230))
    return im


def ecran_noir(w=120, h=240):
    return Image.new("RGB", (w, h), (2, 2, 3))


class VisionAntiPiege(unittest.TestCase):
    def test_ecran_normal_risque_faible(self):
        verdict = analyser_photos_iphone(_png_bytes(ecran_normal()), cfg={"ia_active": False})
        self.assertEqual(verdict["risque"], "faible")
        self.assertTrue(verdict["ok"])
        self.assertGreaterEqual(verdict["confiance"], 0.5)
        self.assertIsInstance(verdict["signaux"], list)

    def test_bande_verte_oled(self):
        verdict = analyser_photos_iphone(_png_bytes(ecran_bande_verte()), cfg={"ia_active": False})
        self.assertEqual(verdict["risque"], "eleve")
        self.assertFalse(verdict["ok"])
        self.assertTrue(any("bande_vert" in s for s in verdict["signaux"]))

    def test_bande_rose_horizontale(self):
        verdict = analyser_photos_iphone(ecran_bande_rose_horizontale(), cfg={"ia_active": False})
        self.assertEqual(verdict["risque"], "eleve")
        self.assertTrue(any("bande_rose" in s for s in verdict["signaux"]))

    def test_bande_violette(self):
        verdict = analyser_photos_iphone(ecran_bande_violette(), cfg={"ia_active": False})
        self.assertEqual(verdict["risque"], "eleve")
        self.assertTrue(any("bande_violet" in s for s in verdict["signaux"]))

    def test_ecran_noir_suspect(self):
        verdict = analyser_photos_iphone(_png_bytes(ecran_noir()), cfg={"ia_active": False})
        self.assertEqual(verdict["risque"], "eleve")
        self.assertFalse(verdict["ok"])
        self.assertIn("ecran_noir_eteint", verdict["signaux"])

    def test_plusieurs_photos_garde_le_pire(self):
        verdict = analyser_photos_iphone(
            [_png_bytes(ecran_normal()), _png_bytes(ecran_bande_verte())],
            cfg={"ia_active": False},
        )
        self.assertEqual(verdict["risque"], "eleve")
        self.assertFalse(verdict["ok"])

    def test_fichier_sur_disque(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        chemin = Path(tmp.name) / "iphone.png"
        ecran_bande_verte().save(chemin)
        verdict = analyser_photos_iphone(str(chemin), cfg={"ia_active": False})
        self.assertEqual(verdict["risque"], "eleve")

    def test_ia_inactive_n_appelle_pas_le_reseau(self):
        verdict = analyser_photos_iphone(_png_bytes(ecran_normal()), cfg={"ia_active": False})
        self.assertNotIn("ia_hook_inactif", verdict["signaux"])
        self.assertEqual(verdict["risque"], "faible")

    def test_ia_active_hook_optionnel_ne_blanchit_pas(self):
        verdict = analyser_photos_iphone(_png_bytes(ecran_bande_verte()), cfg={"ia_active": True})
        self.assertEqual(verdict["risque"], "eleve")
        self.assertFalse(verdict["ok"])


class FusionVerdict(unittest.TestCase):
    def test_photo_elevee_bloque_autocop_meme_si_texte_ok(self):
        photo = analyser_photos_iphone(_png_bytes(ecran_bande_verte()), cfg={"ia_active": False})
        fusion = fusionner_verdict_iphone(
            dict(ok=True, risque="faible", signaux=[], confiance=0.9, red_flags=[]),
            photo,
        )
        self.assertEqual(fusion["risque"], "eleve")
        self.assertFalse(fusion["ok"])
        self.assertFalse(fusion["autocop"])
        self.assertTrue(fusion["blocage_autocop"])
        self.assertEqual(fusion["action"], "validation_manuelle")

    def test_texte_red_flag_reste_bloque(self):
        photo = analyser_photos_iphone(_png_bytes(ecran_normal()), cfg={"ia_active": False})
        fusion = fusionner_verdict_iphone(
            dict(red_flags=["icloud"], defauts=[], score_confiance=20),
            photo,
        )
        self.assertEqual(fusion["risque"], "eleve")
        self.assertFalse(fusion["autocop"])
        self.assertTrue(fusion["blocage_autocop"])

    def test_texte_et_photo_sains_autorisent(self):
        photo = analyser_photos_iphone(_png_bytes(ecran_normal()), cfg={"ia_active": False})
        fusion = fusionner_verdict_iphone(
            dict(ok=True, risque="faible", signaux=[], confiance=0.88),
            photo,
        )
        self.assertEqual(fusion["risque"], "faible")
        self.assertTrue(fusion["ok"])
        self.assertTrue(fusion["autocop"])
        self.assertFalse(fusion["blocage_autocop"])

    def test_ecran_noir_jamais_en_autocop(self):
        photo = analyser_photos_iphone(_png_bytes(ecran_noir()), cfg={"ia_active": False})
        fusion = fusionner_verdict_iphone({"decision": "ok"}, photo)
        self.assertFalse(fusion["autocop"])
        self.assertEqual(fusion["action"], "validation_manuelle")


class JournalCheckout(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_enregistrer_lister_stats_et_captures(self):
        avant = _png_bytes(ecran_normal())
        apres = _png_bytes(ecran_normal())
        ligne = enregistrer_checkout(
            annonce_id="12345",
            titre="iPhone 13 128Go",
            prix=18000,
            niche="iphone",
            detection_ms=120.4,
            checkout_ms=640.2,
            statut="simulation",
            capture_avant=avant,
            capture_apres=apres,
            root=self.root,
        )
        self.assertEqual(ligne["annonce_id"], "12345")
        self.assertEqual(ligne["niche"], "iphone")
        self.assertTrue(Path(ligne["capture_avant"]).is_file())
        self.assertTrue(Path(ligne["capture_apres"]).is_file())
        self.assertTrue((self.root / "captures_achats").is_dir())
        journal = self.root / "journal_checkouts.jsonl"
        self.assertTrue(journal.is_file())
        enregistrer_checkout(
            annonce_id="99",
            titre="DDR5 16Go",
            prix=4000,
            niche="ddr5",
            detection_ms=80,
            checkout_ms=1500,
            statut="abort",
            root=self.root,
        )
        rows = lister_checkouts(limite=50, root=self.root)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["annonce_id"], "99")
        stats = stats_latence(root=self.root)
        self.assertEqual(stats["n"], 2)
        self.assertEqual(stats["sous_seconde"], 1)
        self.assertGreater(stats["checkout_ms"]["moyenne"], 0)
        self.assertAlmostEqual(stats["taux_sous_seconde"], 0.5)

    def test_limite_et_journal_vide(self):
        self.assertEqual(lister_checkouts(root=self.root), [])
        stats = stats_latence(root=self.root)
        self.assertEqual(stats["n"], 0)
        for i in range(5):
            enregistrer_checkout(annonce_id=str(i), titre="x", checkout_ms=10, root=self.root)
        self.assertEqual(len(lister_checkouts(limite=3, root=self.root)), 3)


class ApiCheckouts(unittest.TestCase):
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

    def _req(self, method, path):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        headers = {"Host": f"127.0.0.1:{self.httpd.server_port}"}
        conn.request(method, path, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data, resp.getheader("Content-Type")

    def test_payload_serveur_crm(self):
        enregistrer_checkout(
            annonce_id="42",
            titre="iPhone 12",
            prix=12000,
            niche="iphone",
            detection_ms=90,
            checkout_ms=410,
            statut="simulation",
            root=self.root,
        )
        payload, code = traiter_get("/api/checkouts/historique", self.root, config())
        self.assertEqual(code, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["checkouts"][0]["annonce_id"], "42")
        self.assertEqual(payload["stats"]["n"], 1)
        inconnu = traiter_get("/api/crm/overview", self.root, config())
        self.assertIsNone(inconnu)

    def test_route_http_historique_et_routes_existantes(self):
        enregistrer_checkout(
            annonce_id="7",
            titre="iPhone 14",
            prix=20000,
            niche="iphone",
            detection_ms=70,
            checkout_ms=300,
            statut="simulation",
            capture_avant=_png_bytes(ecran_normal()),
            root=self.root,
        )
        code, body, ctype = self._req("GET", "/api/checkouts/historique")
        self.assertEqual(code, 200)
        self.assertIn("application/json", ctype)
        data = json.loads(body)
        self.assertTrue(data["ok"])
        self.assertEqual(data["checkouts"][0]["titre"], "iPhone 14")
        self.assertIn("stats", data)
        self.assertTrue(data["dry_run"])
        self.assertEqual(data["source_annonces"], "dossier")
        self.assertFalse(data["autocop"])

        code, body, _ = self._req("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn(b"Resell CRM", body)
        code, body, _ = self._req("GET", "/etat/0")
        self.assertEqual(code, 200)
        self.assertIn("alive", json.loads(body))
        code, body, _ = self._req("GET", "/api/crm/overview")
        self.assertEqual(code, 200)
        code, body, _ = self._req("GET", "/api/autocop/regles")
        self.assertEqual(code, 200)
        code, body, _ = self._req("GET", "/api/ia/statut")
        self.assertEqual(code, 200)
        code, body, _ = self._req("GET", "/api/systeme/sante")
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(body)["ok"])
        code, body, _ = self._req("GET", "/api/systeme/vendeurs")
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(body)["ok"])
        code, _, _ = self._req("GET", "/api/checkouts/inconnu")
        self.assertEqual(code, 404)


if __name__ == "__main__":
    unittest.main()
