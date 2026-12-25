"""Correctifs post-fusion PR #47 : photos C7, SSRF, règle iPhone, .bak."""
from __future__ import annotations

import asyncio
import io
import json
import shutil
import subprocess
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

import regles_autocop as R
from achat import Achat
from salon_autocop import traiter_commande
from searcher import config, extraire_photos_annonce
from vinted_searcher import (
    EXTRAIRE_CATALOGUE,
    LIRE_FICHE,
    extraire_photos_html,
    fiche_vers_json,
    lire_fiche_html,
)
from vision_antipiege import (
    _USER_AGENT_PHOTO,
    _RedirectAllowlistVinted,
    analyser_photos_iphone,
    est_photo_produit_vinted,
    filtrer_sources_photos,
    telecharger_photo_url,
    url_photo_autorisee,
)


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
    ImageDraw.Draw(im).rectangle((w // 2, 0, w // 2 + 2, h - 1), fill=(0, 255, 40))
    return im


class _FausseReponse:
    def __init__(self, data, url="https://images1.vinted.net/iphone.png"):
        self._data = data
        self._url = url

    def read(self, n=-1):
        if n is None or n < 0:
            return self._data
        return self._data[:n]

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class PhotosC7FiltrageEtAutobuy(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = dict(config(), vision_antipiege=True, dry_run=True)

    def test_filtre_logos_avatars_svg_et_data_uri(self):
        html = """
        <html><body>
        <h1>iPhone 13 128Go</h1>
        <img src="https://images1.vinted.net/t/iphone-face.jpg" />
        <img src="https://www.vinted.fr/assets/logo.png" />
        <img src="https://images1.vinted.net/avatar/vendeur.jpg" />
        <img src="https://marketplace-web-assets.vinted.com/icon.svg" />
        <img src="data:image/png;base64,aaaa" />
        <img src="https://cdn.example/photo.jpg" />
        <script type="application/ld+json">
        {"@type":"Product","name":"iPhone 13 128Go","description":"Ecran intact",
         "image":["https://images1.vinted.net/t/iphone-face.jpg",
                  "https://www.vinted.fr/logo.svg"],
         "offers":{"availability":"https://schema.org/InStock","priceCurrency":"EUR","price":"120.00"}}
        </script>
        </body></html>
        """
        photos = extraire_photos_html(html)
        self.assertEqual(photos, ["https://images1.vinted.net/t/iphone-face.jpg"])
        fiche = lire_fiche_html(html)
        payload = fiche_vers_json("https://www.vinted.fr/items/88001122", fiche)
        self.assertEqual(payload["photos"], ["https://images1.vinted.net/t/iphone-face.jpg"])
        self.assertFalse(est_photo_produit_vinted("https://images1.vinted.net/logo.png"))
        self.assertFalse(est_photo_produit_vinted("https://images1.vinted.net/avatar/x.jpg"))
        self.assertTrue(est_photo_produit_vinted("https://images1.vinted.net/t/iphone-face.jpg"))
        filtrees = extraire_photos_annonce(
            dict(
                photos=[
                    "https://images1.vinted.net/t/iphone-face.jpg",
                    "https://www.vinted.fr/assets/sprite.png",
                    "data:image/gif;base64,xx",
                ]
            )
        )
        self.assertEqual(filtrees, ["https://images1.vinted.net/t/iphone-face.jpg"])
        self.assertEqual(
            filtrer_sources_photos(
                [
                    "https://images1.vinted.net/t/ok.jpg",
                    "https://127.0.0.1/secret.jpg",
                    _png_bytes(ecran_normal()),
                ]
            )[0],
            "https://images1.vinted.net/t/ok.jpg",
        )

    async def test_telechargement_ne_bloque_pas_la_boucle(self):
        ticks = []

        def lent(*_a, **_k):
            time.sleep(0.35)
            raise TimeoutError("lent")

        engine = Achat(self.root, self.cfg, None)
        engine.mode_auto = False
        x = dict(niche="iphone", photos=["https://images1.vinted.net/t/lent.jpg"])

        async def ticker():
            await asyncio.sleep(0.05)
            ticks.append(time.monotonic())

        with patch("vision_antipiege.telecharger_photo_url", side_effect=lent):
            t0 = time.monotonic()
            resultats = await asyncio.gather(
                engine.verifier_vision_iphone(x),
                ticker(),
            )
        ok, motif = resultats[0]
        self.assertTrue(ticks, "la boucle asyncio doit avancer pendant le téléchargement")
        self.assertLess(ticks[0] - t0, 0.25)
        self.assertTrue(ok)
        self.assertEqual(motif, "")

    async def test_autobuy_manuel_non_bloque_si_photo_illisible(self):
        engine = Achat(self.root, self.cfg, None)
        engine.mode_auto = False
        x = dict(
            niche="iphone",
            photos=[
                "https://www.vinted.fr/assets/logo.svg",
                "https://images1.vinted.net/t/coupe.jpg",
            ],
        )
        with patch(
            "vision_antipiege.telecharger_photo_url",
            side_effect=urllib.error.URLError("reseau"),
        ):
            ok, motif = await engine.verifier_vision_iphone(x)
        self.assertTrue(ok)
        self.assertEqual(motif, "")
        self.assertNotIn("Piège", motif)

        piege = dict(niche="iphone", photos=[_png_bytes(ecran_bande_verte())])
        ok, motif = await engine.verifier_vision_iphone(piege)
        self.assertFalse(ok)
        self.assertIn("Piège photo détecté", motif)

        sain = dict(niche="iphone", photos=[_png_bytes(ecran_normal())])
        ok, motif = await engine.verifier_vision_iphone(sain)
        self.assertTrue(ok)

    async def test_mode_auto_fail_closed_si_photo_illisible_ou_filtree(self):
        engine = Achat(self.root, self.cfg, None)
        engine.mode_auto = True
        illisible = dict(niche="iphone", photos=["https://images1.vinted.net/t/coupe.jpg"])
        with patch(
            "vision_antipiege.telecharger_photo_url",
            side_effect=urllib.error.URLError("reseau"),
        ):
            ok, motif = await engine.verifier_vision_iphone(illisible)
        self.assertFalse(ok)
        self.assertTrue(motif)

        filtrees = dict(
            niche="iphone",
            photos=[
                "https://www.vinted.fr/assets/logo.svg",
                "https://127.0.0.1/secret.jpg",
            ],
        )
        ok, motif = await engine.verifier_vision_iphone(filtrees)
        self.assertFalse(ok)
        self.assertIn("filtrage", motif)

        engine.mode_auto = False
        with patch(
            "vision_antipiege.telecharger_photo_url",
            side_effect=urllib.error.URLError("reseau"),
        ):
            ok, motif = await engine.verifier_vision_iphone(illisible)
        self.assertTrue(ok)
        ok, motif = await engine.verifier_vision_iphone(filtrees)
        self.assertTrue(ok)

        piege = dict(niche="iphone", photos=[_png_bytes(ecran_bande_verte())])
        engine.mode_auto = True
        ok, motif = await engine.verifier_vision_iphone(piege)
        self.assertFalse(ok)
        self.assertIn("Piège photo détecté", motif)


class RegexJsVintedSearcher(unittest.TestCase):
    def test_chaines_js_sans_double_echappement(self):
        self.assertIn("/^https:\\/\\//i", EXTRAIRE_CATALOGUE)
        self.assertIn("/^https:\\/\\//i", LIRE_FICHE)
        self.assertNotIn("/^https:\\\\/\\\\//i", EXTRAIRE_CATALOGUE)
        self.assertNotIn("/^https:\\\\/\\\\//i", LIRE_FICHE)
        self.assertIn("\\.svg", EXTRAIRE_CATALOGUE)
        self.assertIn("/\\.svg(?:\\?|$)/", LIRE_FICHE)
        self.assertNotIn("/\\\\.svg", EXTRAIRE_CATALOGUE)
        self.assertNotIn("/\\\\.svg", LIRE_FICHE)

    def test_scripts_js_compilent_et_excluent_svg(self):
        node = shutil.which("node")
        self.assertTrue(node, "node est requis pour valider les regex JS")
        script = r"""
const extraire = %s;
const lire = %s;
new Function('return (' + extraire + ')')();
new Function('return (' + lire + ')')();
const httpsCatalogue = /^https:\/\//i;
const svgCatalogue = /logo|avatar|sprite|icon|favicon|\.svg/i;
const svgFiche = /\.svg(?:\?|$)/;
const httpsFiche = /^https:\/\//i;
if (!httpsCatalogue.test('https://images1.vinted.net/t/x.jpg')) process.exit(2);
if (!httpsFiche.test('https://images1.vinted.net/t/x.jpg')) process.exit(3);
if (!svgCatalogue.test('https://images1.vinted.net/t/logo.svg')) process.exit(4);
if (!svgFiche.test('https://images1.vinted.net/t/photo.svg')) process.exit(5);
if (!svgFiche.test('https://images1.vinted.net/t/photo.svg?w=100')) process.exit(6);
if (svgFiche.test('https://images1.vinted.net/t/photo.jpg')) process.exit(7);
if (svgFiche.test('https://images1.vinted.net/t/photo\\svg')) process.exit(8);
""" % (json.dumps(EXTRAIRE_CATALOGUE), json.dumps(LIRE_FICHE))
        proc = subprocess.run(
            [node, "-e", script],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)


class SsrfEtUserAgentPhotos(unittest.TestCase):
    def test_allowlist_https_vinted_uniquement(self):
        self.assertTrue(url_photo_autorisee("https://images1.vinted.net/t/iphone.jpg"))
        self.assertTrue(url_photo_autorisee("https://images2.vinted.net/t/iphone.jpg"))
        self.assertTrue(url_photo_autorisee("https://www.vinted.fr/images/x.jpg"))
        refuses = [
            "http://images1.vinted.net/t/iphone.jpg",
            "https://127.0.0.1/t/iphone.jpg",
            "https://localhost/t/iphone.jpg",
            "https://192.168.1.10/photo.jpg",
            "https://10.0.0.5/photo.jpg",
            "https://169.254.1.1/photo.jpg",
            "https://[::1]/photo.jpg",
            "https://example.com/photo.jpg",
            "https://vinted.net.evil.example/photo.jpg",
            "file:///etc/passwd",
            "data:image/png;base64,aaa",
        ]
        for url in refuses:
            self.assertFalse(url_photo_autorisee(url), url)
            with self.assertRaises(ValueError):
                telecharger_photo_url(url)

    def test_redirection_hors_allowlist_refusee(self):
        handler = _RedirectAllowlistVinted()
        with self.assertRaises(urllib.error.URLError):
            handler.redirect_request(
                None, None, 302, "Found", {}, "https://127.0.0.1/steal"
            )
        with self.assertRaises(urllib.error.URLError):
            handler.redirect_request(
                None, None, 302, "Found", {}, "http://images1.vinted.net/t/x.jpg"
            )

    def test_user_agent_navigateur_et_pas_outil(self):
        self.assertIn("Mozilla/5.0", _USER_AGENT_PHOTO)
        self.assertIn("Edg/", _USER_AGENT_PHOTO)
        self.assertNotIn("Resell-Autobuy-vision", _USER_AGENT_PHOTO)
        octets = _png_bytes(ecran_normal())
        with patch("vision_antipiege.urllib.request.build_opener") as build:
            opener = build.return_value
            opener.open.return_value = _FausseReponse(octets)
            telecharger_photo_url("https://images1.vinted.net/iphone.png")
            requete = opener.open.call_args[0][0]
        ua = requete.get_header("User-agent")
        self.assertEqual(ua, _USER_AGENT_PHOTO)
        self.assertNotIn("Resell-Autobuy-vision", ua or "")
        self.assertIn("Mozilla/5.0", ua or "")


class DesactivationRegleIphoneAutocop(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def _injecter_legacy(self, actif=True):
        R.charger(self.root)
        chemin = self.root / "regles_autocop.json"
        etat = json.loads(chemin.read_text(encoding="utf-8"))
        etat["regles"].append(
            dict(
                R.PRESETS_AUTOCOP["iphone13-propre"],
                id="legacy-iphone-autocop",
                nom="Legacy iPhone autocop",
                niche="iphone",
                mode="autocop",
                actif=actif,
            )
        )
        chemin.write_text(json.dumps(etat, ensure_ascii=False, indent=1), encoding="utf-8")

    def test_creation_et_activation_iphone_autocop_toujours_refusees(self):
        R.charger(self.root)
        with self.assertRaises(ValueError) as ctx:
            R.upsert(
                self.root,
                dict(
                    id="nouveau-iphone-autocop",
                    nom="Nouveau",
                    niche="iphone",
                    mode="autocop",
                    actif=True,
                    prix_max_article=120,
                    prix_max_livre=130,
                ),
            )
        self.assertIn("DDR5", str(ctx.exception))
        self._injecter_legacy(actif=False)
        with self.assertRaises(ValueError):
            R.upsert(
                self.root,
                dict(
                    R.trouver(self.root, "legacy-iphone-autocop"),
                    actif=True,
                    mode="autocop",
                ),
            )
        self.assertFalse(R.trouver(self.root, "legacy-iphone-autocop")["actif"])

    def test_desactiver_legacy_iphone_autocop(self):
        self._injecter_legacy(actif=True)
        self.assertTrue(R.trouver(self.root, "legacy-iphone-autocop")["actif"])
        texte, _ = traiter_commande(self.root, "autocop desactiver legacy-iphone-autocop")
        self.assertIn("désactivée", texte)
        relicat = R.trouver(self.root, "legacy-iphone-autocop")
        self.assertIsNotNone(relicat)
        self.assertFalse(relicat["actif"])
        self.assertEqual(relicat["mode"], "autocop")
        self.assertEqual(relicat["niche"], "iphone")

        relicat["actif"] = False
        sauvee = R.upsert(self.root, relicat)
        self.assertFalse(sauvee["actif"])


class RecuperationBakReglesAutocop(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def _ecrire_bak_valide(self):
        R.charger(self.root)
        R.activer_preset(self.root, "ddr5-16go-pepite", actif=True)
        principal = self.root / "regles_autocop.json"
        bak = self.root / "regles_autocop.json.bak"
        bak.write_text(principal.read_text(encoding="utf-8"), encoding="utf-8")
        return json.loads(bak.read_text(encoding="utf-8"))

    def test_corruption_restaure_bak_sans_l_ecraser(self):
        bak_avant = self._ecrire_bak_valide()
        ids_bak = {r["id"] for r in bak_avant.get("regles") or []}
        self.assertTrue(ids_bak)
        (self.root / "regles_autocop.json").write_text("{ceci n'est pas du json", encoding="utf-8")

        bloque, motif = R.lire_pause_urgence_securite(self.root)
        self.assertTrue(bloque)
        self.assertIn("corrompu", motif)

        etat = R.charger(self.root, amorcer=False)
        self.assertTrue(etat.get("pause_urgence"))
        self.assertTrue(etat.get("corrompu"))
        self.assertTrue(etat.get("restaure_bak"))
        ids = {r["id"] for r in etat.get("regles") or []}
        self.assertEqual(ids, ids_bak)
        bak_apres = json.loads((self.root / "regles_autocop.json.bak").read_text(encoding="utf-8"))
        self.assertEqual({r["id"] for r in bak_apres.get("regles") or []}, ids_bak)
        self.assertNotEqual(
            (self.root / "regles_autocop.json.bak").read_text(encoding="utf-8"),
            "{ceci n'est pas du json",
        )
        principal = json.loads((self.root / "regles_autocop.json").read_text(encoding="utf-8"))
        self.assertTrue(principal.get("pause_urgence"))
        self.assertEqual({r["id"] for r in principal.get("regles") or []}, ids_bak)

        self.assertFalse(R.pause_urgence(self.root, False))
        apres = json.loads((self.root / "regles_autocop.json").read_text(encoding="utf-8"))
        self.assertFalse(apres.get("pause_urgence"))
        self.assertEqual({r["id"] for r in apres.get("regles") or []}, ids_bak)
        bak_final = json.loads((self.root / "regles_autocop.json.bak").read_text(encoding="utf-8"))
        self.assertEqual({r["id"] for r in bak_final.get("regles") or []}, ids_bak)
        self.assertNotIn("ceci n'est pas du json", (self.root / "regles_autocop.json.bak").read_text(encoding="utf-8"))

    def test_corruption_sans_bak_reste_fail_closed_sans_ecraser(self):
        R.charger(self.root)
        bak = self.root / "regles_autocop.json.bak"
        if bak.exists():
            bak.unlink()
        corrompu = "{ceci n'est pas du json"
        (self.root / "regles_autocop.json").write_text(corrompu, encoding="utf-8")
        etat = R.charger(self.root, amorcer=False)
        self.assertTrue(etat.get("corrompu"))
        self.assertTrue(etat.get("pause_urgence"))
        self.assertEqual(etat.get("regles") or [], [])
        self.assertEqual((self.root / "regles_autocop.json").read_text(encoding="utf-8"), corrompu)
        self.assertFalse(bak.exists())

        self.assertTrue(R.pause_urgence(self.root, False))
        self.assertEqual((self.root / "regles_autocop.json").read_text(encoding="utf-8"), corrompu)
        self.assertFalse(bak.exists())
        bloque, motif = R.lire_pause_urgence_securite(self.root)
        self.assertTrue(bloque)
        self.assertIn("fail-closed", motif)

    def test_bak_corrompu_aussi_ne_clobber_pas(self):
        R.charger(self.root)
        bak = self.root / "regles_autocop.json.bak"
        bak.write_text("{bak hs", encoding="utf-8")
        corrompu = "{principal hs"
        (self.root / "regles_autocop.json").write_text(corrompu, encoding="utf-8")
        etat = R.charger(self.root, amorcer=False)
        self.assertTrue(etat.get("pause_urgence"))
        self.assertEqual((self.root / "regles_autocop.json").read_text(encoding="utf-8"), corrompu)
        self.assertEqual(bak.read_text(encoding="utf-8"), "{bak hs")
        R.pause_urgence(self.root, False)
        self.assertEqual((self.root / "regles_autocop.json").read_text(encoding="utf-8"), corrompu)
        self.assertEqual(bak.read_text(encoding="utf-8"), "{bak hs")


if __name__ == "__main__":
    unittest.main()
