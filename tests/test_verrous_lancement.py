"""Verrous de lancement : DDR5 autocop, photos C7, simulation multicompte."""
from __future__ import annotations

import asyncio
import io
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import AsyncMock, patch

from PIL import Image, ImageDraw

import pilote as P
import publication_multicompte as PMC
import regles_autocop as R
from achat import Achat, motif_verrou_autocop_ddr5
from searcher import analyse, attacher_photos, config, ingest
from vinted_searcher import extraire_catalogue, extraire_photos_html, fiche_vers_json, lire_fiche_html
from vision_antipiege import analyser_photos_iphone, telecharger_photo_url


VENDEUR_OK = dict(
    vendeur="alice_fiable",
    note_vendeur=4.9,
    avis_vendeur=80,
    nb_avis=80,
    nb_ventes=120,
    anciennete_jours=800,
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


class VerrouAutocopDdr5(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = dict(
            config(),
            dry_run=True,
            autocop=True,
            niches_actives=["ddr5", "iphone"],
            plafond_euros="50.00",
            plafond_livre_euros="50.00",
        )

    def _ddr5(self, **kw):
        base = dict(
            url="https://www.vinted.fr/items/4242",
            titre="RAM DDR5 16 Go SO-DIMM",
            description="Fonctionne parfaitement",
            disponible=True,
            prix=4000,
            motif="",
            format="SO-DIMM",
            go=16,
            niche="ddr5",
            ts=time.time(),
            id=1,
            **VENDEUR_OK,
        )
        base.update(kw)
        return base

    def _iphone(self, **kw):
        base = dict(
            url="https://www.vinted.fr/items/88001122",
            titre="iPhone 13 128Go",
            description="Batterie 91%, Face ID OK, aucun défaut, écran intact, tout fonctionne",
            disponible=True,
            prix=12000,
            motif="",
            niche="iphone",
            ts=time.time(),
            id=2,
            **VENDEUR_OK,
        )
        base.update(kw)
        return base

    def test_activation_iphone_autocop_refusee(self):
        R.charger(self.root)
        with self.assertRaises(ValueError) as ctx:
            R.activer_preset(self.root, "iphone13-propre", actif=True, mode="autocop")
        motif = str(ctx.exception)
        self.assertIn("DDR5", motif)
        self.assertIn("AUTOBUY", motif)
        self.assertIsNone(R.trouver(self.root, "iphone13-propre"))

    def test_activation_iphone_autobuy_reste_possible(self):
        r = R.activer_preset(self.root, "iphone13-propre", actif=True, mode="autobuy")
        self.assertEqual(r["mode"], "autobuy")
        self.assertTrue(r["actif"])

    def test_preset_iphone_sans_mode_reste_autobuy(self):
        r = R.activer_preset(self.root, "iphone13-propre", actif=True)
        self.assertEqual(r["niche"], "iphone")
        self.assertEqual(r["mode"], "autobuy")

    async def test_regle_iphone_autocop_refusee_avant_payer(self):
        engine = Achat(self.root, dict(self.cfg, dry_run=False, autorisation_plateforme=True), None)
        engine.execute = AsyncMock(return_value="Paiement demandé")
        etat = dict(arme=True, confirme=True, budget_euros=200.0, plafond_euros="50.00", regles=[])
        P.sauvegarder(self.root, etat)
        programmable = dict(
            R.PRESETS_AUTOCOP["iphone13-propre"],
            programmable=True,
            actif=True,
            mode="autocop",
        )
        res = await engine.executer_autocop(
            self._iphone(), regle=programmable, etat=etat, panneaux=object()
        )
        self.assertIsInstance(res, str)
        self.assertIn("DDR5", res)
        self.assertIn("AUTOBUY", res)
        self.assertIn("Aucun clic Payer", res)
        engine.execute.assert_not_called()

    async def test_ddr5_moins_de_50_acceptee(self):
        ingest(
            self.root,
            dict(
                url="https://www.vinted.fr/items/4242",
                titre="RAM DDR5 16 Go SO-DIMM",
                description="Fonctionne parfaitement",
                disponible=True,
                prix="40.00",
                **VENDEUR_OK,
            ),
            self.cfg,
        )
        from discord_achat import fresh

        x = fresh(self.root, 0)[0]
        engine = Achat(self.root, dict(self.cfg, dry_run=True), None)
        engine.execute = AsyncMock(return_value="Simulation uniquement. Aucun accès à Vinted ni achat.")
        etat = dict(
            arme=True,
            confirme=True,
            budget_euros=50.0,
            plafond_euros="50.00",
            regles=[P.analyser_reference("ddr5 ram 16go en dessous de 50€")],
        )
        P.sauvegarder(self.root, etat)
        res = await engine.executer_autocop(
            x, regle=etat["regles"][0], etat=etat, panneaux=object()
        )
        self.assertTrue(res)
        self.assertIn("Simulation", res)
        engine.execute.assert_awaited()

    def test_motif_iphone_explicite(self):
        motif = motif_verrou_autocop_ddr5(self._iphone(), dict(niche="iphone", mode="autocop"))
        self.assertIn("Aucun clic Payer", motif)
        self.assertEqual(motif_verrou_autocop_ddr5(self._ddr5()), "")


class PhotosAntiPiegeC7(unittest.TestCase):
    def test_catalogue_et_fiche_attachent_les_urls(self):
        catalogue = """
        <html><body>
        <a href="/items/42424242-ram-ddr5">
          <img data-testid="product-item-id-42424242--image--img"
               src="https://images1.vinted.net/t/ram.jpg"
               alt="RAM DDR5 16 Go, marque: Crucial, état: Bon état, 40.00 €, 42.70 €" />
        </a>
        </body></html>
        """
        items = extraire_catalogue(catalogue)
        ddr5 = next(x for x in items if x["id"] == 42424242)
        self.assertIn("https://images1.vinted.net/t/ram.jpg", ddr5.get("photos") or [])

        fiche_html = """
        <html><body>
        <h1>iPhone 13 128Go</h1>
        <img src="https://images1.vinted.net/t/iphone-face.jpg" />
        <script type="application/ld+json">
        {"@type":"Product","name":"iPhone 13 128Go","description":"Ecran intact",
         "image":["https://images1.vinted.net/t/iphone-face.jpg"],
         "offers":{"availability":"https://schema.org/InStock","priceCurrency":"EUR","price":"120.00"}}
        </script>
        </body></html>
        """
        photos = extraire_photos_html(fiche_html)
        self.assertIn("https://images1.vinted.net/t/iphone-face.jpg", photos)
        fiche = lire_fiche_html(fiche_html)
        payload = fiche_vers_json("https://www.vinted.fr/items/88001122", fiche)
        self.assertEqual(payload["photos"], payload["photo_urls"])
        self.assertIn("https://images1.vinted.net/t/iphone-face.jpg", payload["photos"])

    def test_searcher_conserve_photos_dans_la_fiche(self):
        source = dict(
            url="https://www.vinted.fr/items/42",
            titre="RAM DDR5 16 Go SO-DIMM",
            description="Fonctionne parfaitement",
            disponible=True,
            prix="40.00",
            photos=["https://images1.vinted.net/t/ram.jpg"],
            photo_urls=["https://images1.vinted.net/t/ram.jpg"],
        )
        x = analyse(source, dict(config(), dry_run=True, format_ram="any"))
        self.assertEqual(x["photos"], ["https://images1.vinted.net/t/ram.jpg"])
        self.assertEqual(x["photo_urls"], ["https://images1.vinted.net/t/ram.jpg"])
        item = {}
        attacher_photos(item, source)
        self.assertTrue(item["photo_urls"])

    def test_url_valide_telechargee_en_octets(self):
        octets = _png_bytes(ecran_normal())
        with patch("vision_antipiege.urllib.request.build_opener") as build:
            opener = build.return_value
            opener.open.return_value = _FausseReponse(octets)
            data = telecharger_photo_url("https://images1.vinted.net/iphone.png")
            self.assertEqual(data, octets)
            verdict = analyser_photos_iphone(
                ["https://images1.vinted.net/iphone.png"],
                cfg={"ia_active": False},
            )
        self.assertEqual(verdict["risque"], "faible")
        self.assertTrue(verdict["ok"])
        self.assertNotIn("photo_illisible", verdict["signaux"])
        opener.open.assert_called()
        timeout = opener.open.call_args.kwargs.get("timeout") or opener.open.call_args[1].get("timeout")
        self.assertLessEqual(float(timeout), 2.0)

    def test_url_image_piege(self):
        octets = _png_bytes(ecran_bande_verte())
        with patch("vision_antipiege.urllib.request.build_opener") as build:
            opener = build.return_value
            opener.open.return_value = _FausseReponse(octets)
            verdict = analyser_photos_iphone(
                ["https://images1.vinted.net/piege.png"],
                cfg={"ia_active": False},
            )
        self.assertEqual(verdict["risque"], "eleve")
        self.assertFalse(verdict["ok"])
        self.assertTrue(any("bande_vert" in s for s in verdict["signaux"]))

    def test_timeout_reseau_sans_crash(self):
        with patch("vision_antipiege.urllib.request.build_opener") as build:
            opener = build.return_value
            opener.open.side_effect = TimeoutError("timed out")
            verdict = analyser_photos_iphone(
                ["https://images1.vinted.net/lent.png"],
                cfg={"ia_active": False},
            )
        self.assertIn("photo_illisible", verdict["signaux"])
        self.assertEqual(verdict["risque"], "moyen")

        with patch("vision_antipiege.urllib.request.build_opener") as build:
            opener = build.return_value
            opener.open.side_effect = urllib.error.URLError("reseau")
            verdict = analyser_photos_iphone(
                ["https://images1.vinted.net/coupe.png"],
                cfg={"ia_active": False},
            )
        self.assertIn("photo_illisible", verdict["signaux"])

    def test_fichier_local_inchange(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        chemin = Path(tmp.name) / "iphone.png"
        ecran_bande_verte().save(chemin)
        with patch("vision_antipiege.urllib.request.build_opener") as build:
            verdict = analyser_photos_iphone(str(chemin), cfg={"ia_active": False})
            build.assert_not_called()
        self.assertEqual(verdict["risque"], "eleve")

    def test_timeout_photo_ne_bloque_pas_ddr5(self):
        engine = Achat(Path(tempfile.mkdtemp()), dict(config(), vision_antipiege=True), None)
        engine.mode_auto = True
        ddr5 = dict(
            niche="ddr5",
            photos=["https://images1.vinted.net/t/ram.jpg"],
            photo_urls=["https://images1.vinted.net/t/ram.jpg"],
        )
        with patch("vision_antipiege.telecharger_photo_url", side_effect=TimeoutError("lent")):
            ok, motif = __import__("asyncio").run(engine.verifier_vision_iphone(ddr5))
        self.assertTrue(ok)
        self.assertEqual(motif, "")


class VerrouMulticompteSimulation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.t0 = 1_700_000_000.0

    def test_publication_reelle_reste_en_simulation(self):
        self.assertFalse(PMC.publication_reelle_autorisee())
        PMC.enregistrer_compte(self.root, dict(alias="ram-lock", niche="ddr5"))
        PMC.planifier_publication(
            self.root,
            dict(titre="DDR5 32 Go", article_id="lock-1", prix=80, niche="ddr5"),
            maintenant=self.t0,
        )
        sortie = PMC.executer_file_publication(self.root, dry_run=False, maintenant=self.t0)
        self.assertTrue(sortie["dry_run"])
        self.assertTrue(sortie["verrou_simulation"])
        self.assertFalse(sortie["poste"])
        self.assertFalse(sortie["publication_auto"])
        self.assertIn("simulation", (sortie.get("motif") or "").lower())
        self.assertEqual(sortie["traitees"][0]["statut"], "simulee")
        self.assertFalse(sortie["traitees"][0]["poste"])
        journal = (self.root / "journal_publications.jsonl").read_text(encoding="utf-8")
        self.assertIn("simulee", journal)
        self.assertNotIn('"poste": true', journal.lower())
        self.assertNotIn("a_publier_manuellement", journal)


class PauseUrgenceEtanche(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = dict(
            config(),
            dry_run=False,
            autorisation_plateforme=True,
            autocop=True,
            plafond_euros="50.00",
            plafond_livre_euros="50.00",
            point_relais=["Intermarché Le Val d'Hazey — 19 rue Charles de Gaulle"],
        )

    async def _checkout_autocop(self, avant_payer=None):
        from test_moteur_core import FakePage

        class Panneaux:
            def valide(self):
                return True

        item = dict(
            url="https://www.vinted.fr/items/4501",
            titre="RAM DDR5 16 Go SO-DIMM",
            description="Fonctionne parfaitement",
            disponible=True,
            prix="45.00",
            **VENDEUR_OK,
        )
        ingest(self.root, item, self.cfg)
        from discord_achat import fresh

        x = fresh(self.root, 0)[0]
        fiche = dict(
            titre=item["titre"],
            description=item["description"],
            prix="45.00",
            affiche="45.00",
            protege="49.00",
            etat="Bon état",
            connecte=True,
        )
        page = FakePage({"fiche": fiche, "total": 4900})
        engine = Achat(self.root, self.cfg, page)
        engine.notifier = AsyncMock()
        engine.panneaux = Panneaux()
        engine.mode_auto = True
        engine.regle_auto = P.analyser_reference("ddr5 ram 16go en dessous de 50€")
        P.sauvegarder(
            self.root,
            dict(arme=True, confirme=True, budget_euros=50.0, regles=[engine.regle_auto]),
        )
        R.charger(self.root)
        orig_sleep = asyncio.sleep

        async def fast_sleep(_delay):
            await orig_sleep(0)

        async def pause_puis_bascule(etape):
            if etape == "payer" and avant_payer:
                avant_payer()
            await orig_sleep(0)

        asyncio.sleep = fast_sleep
        try:
            with patch("securite_vinted.pause_humaine", pause_puis_bascule), patch(
                "securite_vinted.autoriser_checkout_reel", return_value={"ok": True}
            ):
                resultat = await engine.execute(x)
        finally:
            asyncio.sleep = orig_sleep
        return page, resultat

    async def test_pause_urgence_pendant_checkout_bloque_payer(self):
        page, resultat = await self._checkout_autocop(
            avant_payer=lambda: R.pause_urgence(self.root, True)
        )
        self.assertEqual(page.pay_calls, 0)
        self.assertNotIn("Paiement demandé", resultat)
        self.assertIn("Pause d'urgence", resultat)
        self.assertIn("Aucun clic Payer", resultat)

    async def test_regles_corrompues_bloquent_autocop(self):
        ingest(
            self.root,
            dict(
                url="https://www.vinted.fr/items/4242",
                titre="RAM DDR5 16 Go SO-DIMM",
                description="Fonctionne parfaitement",
                disponible=True,
                prix="40.00",
                **VENDEUR_OK,
            ),
            dict(self.cfg, dry_run=True),
        )
        from discord_achat import fresh

        x = fresh(self.root, 0)[0]
        (self.root / "regles_autocop.json").write_text("{ceci n'est pas du json", encoding="utf-8")
        bloque, motif = R.lire_pause_urgence_securite(self.root)
        self.assertTrue(bloque)
        self.assertIn("corrompu", motif)
        self.assertIn("fail-closed", motif)
        etat = R.charger(self.root, amorcer=False)
        self.assertTrue(etat.get("corrompu"))
        self.assertTrue(etat.get("pause_urgence"))
        self.assertEqual(
            (self.root / "regles_autocop.json").read_text(encoding="utf-8"),
            "{ceci n'est pas du json",
        )

        engine = Achat(self.root, dict(self.cfg, dry_run=True), None)
        engine.execute = AsyncMock(return_value="Simulation uniquement. Aucun accès à Vinted ni achat.")
        etat_pilote = dict(
            arme=True,
            confirme=True,
            budget_euros=50.0,
            plafond_euros="50.00",
            regles=[P.analyser_reference("ddr5 ram 16go en dessous de 50€")],
        )
        P.sauvegarder(self.root, etat_pilote)
        res = await engine.executer_autocop(
            x, regle=etat_pilote["regles"][0], etat=etat_pilote, panneaux=object()
        )
        self.assertIsInstance(res, str)
        self.assertIn("corrompu", res)
        self.assertIn("fail-closed", res)
        engine.execute.assert_not_called()

    def test_fichier_absent_n_active_pas_la_pause(self):
        self.assertFalse((self.root / "regles_autocop.json").exists())
        bloque, motif = R.lire_pause_urgence_securite(self.root)
        self.assertFalse(bloque)
        self.assertEqual(motif, "")
        etat = R.charger(self.root)
        self.assertFalse(etat.get("pause_urgence"))
        self.assertFalse(etat.get("corrompu"))


if __name__ == "__main__":
    unittest.main()
