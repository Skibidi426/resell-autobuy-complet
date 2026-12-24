"""Parseur DDR5 : titres sans DIMM/SO-DIMM, rejets stricts, format_ram."""
import unittest

from searcher import analyse, config, format_accepte, inferer_format, clean

ITEM = dict(
    url="https://www.vinted.fr/items/123456789-test",
    titre="DDR5 16Go DIMM",
    description="Kit testé et fonctionnel",
    disponible=True,
    prix="44",
)


def cfg(**over):
    base = dict(
        config(),
        dry_run=True,
        formats=["DIMM", "SO-DIMM"],
        capacites=[16, 32],
        plafond_euros="50",
        plafond_livre_euros="50",
        format_ram="any",
    )
    base.update(over)
    return base


class ParserDDR5(unittest.TestCase):
    def test_16go_sans_dimm_accepte(self):
        for titre in (
            "DDR5 16Go",
            "Barrette RAM DDR5 16 Go",
            "Mémoire DDR5 16GB Crucial",
            "RAM DDR5 16Go 5600MHz",
        ):
            with self.subTest(titre=titre):
                x = analyse(dict(ITEM, titre=titre), cfg())
                self.assertEqual(x["motif"], "", titre)
                self.assertEqual(x["go"], 16)
                self.assertTrue(format_accepte(x["format"], cfg()))

    def test_16go_avec_dimm_ou_sodimm(self):
        dimm = analyse(dict(ITEM, titre="DDR5 16Go DIMM"), cfg())
        so = analyse(dict(ITEM, titre="DDR5 16Go SO-DIMM"), cfg())
        self.assertEqual((dimm["motif"], dimm["format"], dimm["go"]), ("", "DIMM", 16))
        self.assertEqual((so["motif"], so["format"], so["go"]), ("", "SO-DIMM", 16))

    def test_inference_portable_et_gamer(self):
        portable = analyse(dict(ITEM, titre="DDR5 16Go PC portable"), cfg())
        self.assertEqual(portable["motif"], "")
        self.assertEqual(portable["format"], "SO-DIMM")
        gamer = analyse(dict(ITEM, titre="Corsair Vengeance DDR5 16Go"), cfg())
        self.assertEqual(gamer["motif"], "")
        self.assertEqual(gamer["format"], "DIMM")

    def test_format_ram_strict(self):
        inconnu = dict(ITEM, titre="DDR5 16Go")
        self.assertTrue(analyse(inconnu, cfg(format_ram="dimm"))["motif"])
        self.assertTrue(analyse(inconnu, cfg(format_ram="sodimm"))["motif"])
        self.assertEqual(analyse(dict(ITEM, titre="DDR5 16Go DIMM"), cfg(format_ram="dimm"))["motif"], "")
        self.assertTrue(analyse(dict(ITEM, titre="DDR5 16Go SO-DIMM"), cfg(format_ram="dimm"))["motif"])
        self.assertEqual(
            analyse(dict(ITEM, titre="DDR5 16Go SO-DIMM"), cfg(format_ram="sodimm"))["motif"],
            "",
        )

    def test_rejets_stricts(self):
        cas = [
            dict(titre="DDR4 16Go"),
            dict(titre="DDR4 16Go DIMM"),
            dict(titre="DDR3 16Go"),
            dict(titre="GDDR5 16Go"),
            dict(titre="DDR5 16Go ECC"),
            dict(titre="DDR5 16Go RDIMM"),
            dict(titre="DDR5 16Go", description="HS"),
            dict(titre="DDR5 16Go pour pièces"),
            dict(titre="DDR5 16Go", description="boîte vide"),
            dict(titre="PC complet DDR5 16Go"),
            dict(titre="DDR5 16Go + SSD 1To"),
            dict(titre="DDR5 16Go DIMM SO-DIMM"),
        ]
        for extra in cas:
            with self.subTest(extra=extra):
                self.assertTrue(analyse(dict(ITEM, **extra), cfg())["motif"])

    def test_inferer_format_ambigu(self):
        self.assertIsNone(inferer_format(clean("DDR5 16Go DIMM SO-DIMM")))
        self.assertEqual(inferer_format(clean("DDR5 16Go")), "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
