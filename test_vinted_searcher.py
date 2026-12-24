"""Producteur Vinted hors ligne : parsing HTML, contrat JSON, dossier local."""
import json
import tempfile
import unittest
from pathlib import Path

from searcher import analyse, config, ingest, scan
from vinted_searcher import (
    BlocageVinted,
    ecrire_annonce,
    extraire_catalogue,
    fiche_vers_json,
    lire_fiche_html,
    page_bloquee,
    url_recherche,
)

CATALOGUE = """
<html><body>
<a href="/items/42424242-ram-ddr5">
  <img data-testid="product-item-id-42424242--image--img"
       alt="RAM DDR5 16 Go, marque: Crucial, état: Bon état, 40.00 €, 42.70 €" />
</a>
<a href="/items/43434343-ddr4">
  <img data-testid="product-item-id-43434343--image--img"
       alt="Barrette DDR4 16 Go DIMM, état: Bon état, 20.00 €" />
</a>
</body></html>
"""

FICHE = """
<html><body>
<h1>RAM DDR5 16 Go</h1>
<script type="application/ld+json">
{"@type":"Product","name":"RAM DDR5 16 Go","description":"Fonctionne parfaitement",
 "offers":{"availability":"https://schema.org/InStock","priceCurrency":"EUR","price":"40.00"}}
</script>
</body></html>
"""

CAPTCHA = """
<html><body>
<iframe src="https://geo.captcha-delivery.com/captcha/"></iframe>
<title>Just a moment</title>
</body></html>
"""


class VintedSearcher(unittest.TestCase):
    def test_extraire_catalogue(self):
        items = extraire_catalogue(CATALOGUE)
        ids = {x["id"] for x in items}
        self.assertIn(42424242, ids)
        ddr5 = next(x for x in items if x["id"] == 42424242)
        self.assertEqual(ddr5["url"], "https://www.vinted.fr/items/42424242")
        self.assertIn("DDR5", ddr5["titre"])
        self.assertEqual(ddr5["prix"], "40.00")

    def test_fiche_et_contrat_json(self):
        fiche = lire_fiche_html(FICHE)
        payload = fiche_vers_json("https://www.vinted.fr/items/42424242-ram", fiche)
        self.assertEqual(
            set(payload),
            {"url", "titre", "description", "disponible", "prix"},
        )
        self.assertEqual(payload["url"], "https://www.vinted.fr/items/42424242")
        self.assertEqual(payload["prix"], "40.00")
        self.assertTrue(payload["disponible"])
        x = analyse(payload, dict(config(), dry_run=True, format_ram="any"))
        self.assertEqual(x["motif"], "")
        self.assertEqual(x["go"], 16)

    def test_captcha_sans_contournement(self):
        self.assertTrue(page_bloquee(CAPTCHA))
        self.assertTrue(page_bloquee("<html></html>", 403))
        self.assertTrue(page_bloquee("<html></html>", 429))
        with self.assertRaises(BlocageVinted):
            extraire_catalogue(CAPTCHA)
        with self.assertRaises(BlocageVinted):
            lire_fiche_html(CAPTCHA)

    def test_depot_puis_scan_local(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            payload = fiche_vers_json(
                "https://www.vinted.fr/items/42424242",
                lire_fiche_html(FICHE),
            )
            ecrire_annonce(root, payload)
            scan(root, dict(config(), dry_run=True))
            traites = list((root / "entree").glob("*.traite"))
            self.assertEqual(len(traites), 1)
            data = json.loads(traites[0].read_text(encoding="utf-8"))
            self.assertEqual(data["url"], payload["url"])

    def test_mode_dossier_json_inchange(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            inbox = root / "entree"
            inbox.mkdir()
            local = {
                "url": "https://www.vinted.fr/items/42",
                "titre": "RAM DDR5 16 Go SO-DIMM",
                "description": "Fonctionne parfaitement",
                "disponible": True,
                "prix": "40.00",
            }
            (inbox / "local.json").write_text(json.dumps(local), encoding="utf-8")
            scan(root, dict(config(), dry_run=True, source_annonces="dossier"))
            self.assertTrue((inbox / "local.traite").exists())
            self.assertTrue(ingest(root, local, dict(config(), dry_run=True)) is False)

    def test_url_recherche_plafond_article(self):
        url = url_recherche(config())
        self.assertIn("https://www.vinted.fr/catalog?", url)
        self.assertIn("order=newest_first", url)
        self.assertIn("ddr5", url.lower())


if __name__ == "__main__":
    unittest.main(verbosity=2)
