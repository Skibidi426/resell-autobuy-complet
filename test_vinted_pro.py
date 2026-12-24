"""Searcher Vinted pro : catalogue moderne, vendeur, refus, IPC, seuils, isolation."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from achat import eligible_autocop_seuil, seuil_autocop_centimes
from searcher import analyse, config, mot_exclu_present
from vinted_searcher import (
    EXTRAIRE_CATALOGUE,
    alerter_blocage,
    definir_alerte,
    extraire_catalogue,
    extraire_vendeur_html,
    intervalle_effectif,
    lire_alertes_ipc,
    page_bloquee,
    profil_navigateur,
    titre_catalogue,
    titre_depuis_slug,
    verifier_isolation_profils,
)


MODERNE_TITLE = """
<html><body>
<div data-testid="grid-item" class="feed-grid__item">
  <div class="new-item-box__container" data-testid="product-item-id-555001">
    <img alt="" data-testid="product-item-id-555001--image--img"/>
    <a href="/items/555001-corsair-vengeance-ddr5-16go"
       title="Corsair Vengeance 16Go DDR5, marque: Corsair, état: Très bon état, 39,00 €"
       aria-label="Corsair Vengeance 16Go DDR5, marque: Corsair, état: Très bon état, 39,00 €"></a>
    <p data-testid="product-item-id-555001--description-title">Corsair</p>
    <span data-testid="product-item-id-555001--price-text">39,00 €</span>
    <button aria-label="42,70 €, frais Vinted inclus">42,70 €</button>
  </div>
</div>
</body></html>
"""

MODERNE_PRIX_SEPARES = """
<html><body>
<article class="feed-grid__item" data-testid="grid-item">
  <div class="new-item-box">
    <a href="/items/555002-kingston-fury-ddr5" aria-label="Kingston Fury DDR5 16Go, brand: Kingston, condition: Very good, €45.00, €48.15"></a>
    <h3>Kingston Fury DDR5 16Go</h3>
    <div data-testid="product-item-id-555002--price-text">45,00 €</div>
    <div data-testid="product-item-id-555002--breakdown">48,15 € incl.</div>
  </div>
</article>
</body></html>
"""

SLUG_SEUL = """
<html><body>
<div class="new-item-box">
  <a href="/items/555003-corsair-vengeance-ddr5-16go"></a>
</div>
</body></html>
"""

JSON_HYDRATE = """
<html><body>
<script id="__NEXT_DATA__" type="application/json">
{"props":{"pageProps":{"items":[{"id":555004,"productItem":{"id":555004,"title":"RAM DDR5 32Go","url":"/items/555004-ram-ddr5-32go","price":{"amount":"70.00"}}}]}}}
</script>
</body></html>
"""

FICHE_VENDEUR = """
<html><body>
<h1>RAM DDR5 16 Go</h1>
<script type="application/ld+json">
{"@type":"Product","name":"RAM DDR5 16 Go","description":"Fonctionne parfaitement",
 "offers":{"availability":"https://schema.org/InStock","priceCurrency":"EUR","price":"40.00"}}
</script>
<script>{"user":{"login":"alice_ram","feedback_count":42,"feedback_reputation":0.96}}</script>
<a href="/member/99-alice_ram">alice_ram</a>
</body></html>
"""

PAGE_NORMALE_CF = """
<html><head><title>Articles | Vinted</title>
<script src="/cdn-cgi/challenge-platform/scripts/jsd/main.js"></script>
</head><body>
<a href="/items/42424242-ram-ddr5">
  <img data-testid="product-item-id-42424242--image--img"
       alt="RAM DDR5 16 Go, marque: Crucial, état: Bon état, 40.00 €, 42.70 €" />
</a>
</body></html>
"""

CHALLENGE = """
<html><head><title>Just a moment</title></head>
<body>
<div id="challenge-form"></div>
<script src="/cdn-cgi/challenge-platform/h/g/orchestrate/chl_page/v1"></script>
</body></html>
"""


class CatalogueModerne(unittest.TestCase):
    def test_title_attr_marque_etat_prix(self):
        items = extraire_catalogue(MODERNE_TITLE)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], 555001)
        self.assertEqual(items[0]["titre"], "Corsair Vengeance 16Go DDR5")
        self.assertEqual(items[0]["prix"], "39.00")
        self.assertEqual(items[0]["url"], "https://www.vinted.fr/items/555001")

    def test_grid_item_prix_et_protection_separes(self):
        items = extraire_catalogue(MODERNE_PRIX_SEPARES)
        self.assertEqual(items[0]["titre"], "Kingston Fury DDR5 16Go")
        self.assertEqual(items[0]["prix"], "45.00")

    def test_slug_url_fallback(self):
        items = extraire_catalogue(SLUG_SEUL)
        self.assertEqual(items[0]["id"], 555003)
        self.assertIn("corsair vengeance ddr5 16go", items[0]["titre"].lower())
        self.assertEqual(
            titre_depuis_slug("/items/12345-corsair-vengeance-ddr5-16go"),
            "corsair vengeance ddr5 16go",
        )

    def test_json_hydrate_fallback(self):
        items = extraire_catalogue(JSON_HYDRATE)
        cible = next(x for x in items if x["id"] == 555004)
        self.assertEqual(cible["titre"], "RAM DDR5 32Go")
        self.assertEqual(cible["prix"], "70.00")

    def test_js_extracteur_couvre_cartes_modernes(self):
        for needle in (
            "grid-item",
            "feed-grid__item",
            "new-item-box",
            "price-text",
            "description-title",
            "__NEXT_DATA__",
            "marque|brand",
        ):
            self.assertIn(needle, EXTRAIRE_CATALOGUE)

    def test_titre_catalogue_coupe_metadonnees(self):
        self.assertEqual(
            titre_catalogue(
                "Corsair Vengeance 16Go DDR5, marque: Corsair, état: Très bon état, 39,00 €"
            ),
            "Corsair Vengeance 16Go DDR5",
        )


class VendeurEtRefus(unittest.TestCase):
    def test_extraction_vendeur_fiche(self):
        meta = extraire_vendeur_html(FICHE_VENDEUR)
        self.assertEqual(meta.get("vendeur"), "alice_ram")
        self.assertEqual(meta.get("avis_vendeur"), 42)
        self.assertAlmostEqual(float(meta.get("note_vendeur")), 4.8)
        from vinted_searcher import lire_fiche_html, fiche_vers_json

        fiche = lire_fiche_html(FICHE_VENDEUR)
        payload = fiche_vers_json("https://www.vinted.fr/items/42424242", fiche)
        self.assertEqual(payload["vendeur"], "alice_ram")
        self.assertEqual(payload["avis_vendeur"], 42)
        cfg = dict(config(), avis_vendeur_min=50, format_ram="any")
        x = analyse(dict(payload, disponible=True), cfg)
        self.assertEqual(x["motif"], "Vendeur insuffisant")

    def test_re_refus_ignore_script_cloudflare_benin(self):
        self.assertFalse(page_bloquee(PAGE_NORMALE_CF))
        items = extraire_catalogue(PAGE_NORMALE_CF)
        self.assertEqual(items[0]["prix"], "40.00")
        self.assertTrue(page_bloquee(CHALLENGE))
        self.assertTrue(page_bloquee("<html></html>", 403))
        self.assertTrue(page_bloquee("<html></html>", 429))

    def test_backoff_configurable(self):
        from vinted_searcher import backoff_base, delai_backoff

        self.assertEqual(backoff_base({}), 30)
        self.assertEqual(backoff_base({"backoff_base_s": 300}), 300)
        self.assertEqual(delai_backoff(1, base=300, jitter=False), 300)


class MotsEtAlertes(unittest.TestCase):
    def test_mots_exclus_frontiere_port_portable(self):
        self.assertFalse(mot_exclu_present("port", "pc portable ddr5 16go"))
        self.assertTrue(mot_exclu_present("port", "frais de port inclus"))
        self.assertTrue(mot_exclu_present("pour pieces", "ddr5 16go pour pieces"))
        self.assertTrue(mot_exclu_present("boite vide", "ddr5 boite vide"))
        cfg = dict(config(), mots_exclus=["port"], format_ram="any")
        portable = dict(
            url="https://www.vinted.fr/items/42",
            titre="RAM DDR5 16 Go PC portable",
            description="Fonctionne parfaitement",
            disponible=True,
            prix="40.00",
        )
        self.assertEqual(analyse(portable, cfg)["motif"], "")
        self.assertEqual(
            analyse(dict(portable, titre="RAM DDR5 16 Go DIMM port"), cfg)["motif"],
            "Mot exclu",
        )

    def test_alerte_ipc_sans_callback(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            definir_alerte(None, root=root)
            try:
                self.assertTrue(alerter_blocage("URGENT · Vinted bloqué (HTTP 429)", root=root))
                lus = lire_alertes_ipc(root, vus=set())
                self.assertEqual(len(lus), 1)
                self.assertIn("429", lus[0]["texte"])
                encore = lire_alertes_ipc(root, vus={lus[0]["id"]})
                self.assertEqual(encore, [])
            finally:
                definir_alerte(None)


class SeuilsCadenceIsolation(unittest.TestCase):
    def test_seuil_autocop_desactive_par_defaut(self):
        cfg = config()
        self.assertEqual(cfg["seuil_autocop_euros"], "0.00")
        self.assertEqual(seuil_autocop_centimes(cfg), 0)
        self.assertTrue(eligible_autocop_seuil({"prix": 4900}, cfg))
        strict = dict(cfg, seuil_autocop_euros="35.00", autocop=True)
        self.assertTrue(eligible_autocop_seuil({"prix": 3500}, strict))
        self.assertFalse(eligible_autocop_seuil({"prix": 3501}, strict))

    def test_isolation_deux_profils_edge(self):
        import edge_projet

        self.assertTrue(verifier_isolation_profils())
        self.assertNotEqual(profil_navigateur().name, "Edge")
        self.assertIn("Recherche", str(profil_navigateur()))
        self.assertNotEqual(str(profil_navigateur()), str(edge_projet.PROFIL))

    def test_cadence_adaptative(self):
        base = dict(
            config(),
            intervalle_recherche_s=25,
            cadence_adaptative=False,
            scan_adaptatif=False,
        )
        self.assertEqual(intervalle_effectif(base, maintenant=13.0, jitter=False), 25)
        adapt = dict(base, cadence_adaptative=True)
        pointe = intervalle_effectif(adapt, maintenant=13.0, jitter=False)
        nuit = intervalle_effectif(adapt, maintenant=3.0, jitter=False)
        self.assertLess(pointe, 25)
        self.assertGreaterEqual(pointe, 5)
        self.assertGreater(nuit, 25)
        self.assertLessEqual(nuit, 600)

    def test_prefiltre_junk_catalogue(self):
        from vinted_searcher import catalogue_junk

        self.assertTrue(catalogue_junk("Barrette DDR4 16Go"))
        self.assertTrue(catalogue_junk("DDR5 16Go pour pièces"))
        self.assertTrue(catalogue_junk("boite vide DDR5"))
        self.assertFalse(catalogue_junk("RAM DDR5 16 Go SO-DIMM"))


if __name__ == "__main__":
    unittest.main()
