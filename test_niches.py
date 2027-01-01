"""Niches DDR5 / iPhone 11–15 : parseur, rejets durs, marge de réparation."""
import unittest

import pytest

from niches import (
    analyse_iphone,
    cout_pieces,
    lister,
    marge_nette,
    modele_iphone,
    niches_actives,
    pannes_reparables,
)
from searcher import analyse, config


def cfg(**over):
    base = dict(
        config(),
        dry_run=True,
        format_ram="any",
        plafond_euros="400.00",
        plafond_livre_euros="400.00",
        niches_actives=["ddr5"],
    )
    base.update(over)
    return base


IPHONE = dict(
    url="https://www.vinted.fr/items/88001122",
    titre="iPhone 13 128Go",
    description="Écran cassé, le reste fonctionne",
    disponible=True,
    prix="90.00",
)


class Niches(unittest.TestCase):
    def test_ddr5_defaut_inchange(self):
        self.assertEqual(niches_actives(config()), ["ddr5"])
        ram = dict(
            url="https://www.vinted.fr/items/42",
            titre="RAM DDR5 16 Go SO-DIMM",
            description="Fonctionne parfaitement",
            disponible=True,
            prix="40.00",
        )
        x = analyse(ram, cfg())
        self.assertEqual(x["motif"], "")
        self.assertEqual(x["go"], 16)
        self.assertEqual(x.get("niche"), "ddr5")
        noms = {n["id"]: n for n in lister(cfg())}
        self.assertTrue(noms["ddr5"]["actif"])
        self.assertFalse(noms["iphone"]["actif"])

    def test_modeles_iphone_11_15(self):
        for titre, modele in (
            ("iPhone 11 64Go écran cassé", "iPhone 11"),
            ("iPhone 12 mini batterie HS", "iPhone 12 mini"),
            ("iPhone 12 vitre arrière", "iPhone 12"),
            ("iPhone 13 mini écran cassé", "iPhone 13 mini"),
            ("iPhone 13 écran cassé", "iPhone 13"),
            ("iPhone 14 128Go batterie", "iPhone 14"),
            ("iPhone 15 écran cassé", "iPhone 15"),
        ):
            with self.subTest(titre=titre):
                self.assertEqual(modele_iphone(titre), modele)
        # R3 : les modèles Pro, Pro Max et Plus sont désormais reconnus.
        self.assertEqual(modele_iphone("iPhone 14 Pro écran cassé"), "iPhone 14 Pro")
        self.assertEqual(modele_iphone("iPhone 15 Plus"), "iPhone 15 Plus")
        self.assertEqual(modele_iphone("iPhone 14 Pro Max"), "iPhone 14 Pro Max")
        # Hors liste 11–15 : toujours refusé.
        self.assertIsNone(modele_iphone("iPhone 16 Pro"))

    def test_rejets_durs_icloud_imei_carte_mere(self):
        live = cfg(niches_actives=["iphone"])
        cas = [
            "iPhone 13 iCloud bloqué écran cassé",
            "iPhone 12 compte Apple bloqué écran cassé",
            "iPhone 14 MDM entreprise écran cassé",
            "iPhone 11 IMEI blacklisté écran cassé",
            "iPhone 15 carte mère HS",
            "iPhone 13 oxydé tombé dans l'eau",
        ]
        for titre in cas:
            with self.subTest(titre=titre):
                x = analyse_iphone(dict(IPHONE, titre=titre, description=titre), live)
                self.assertTrue(x["motif"], titre)

    def test_pannes_reparables_et_marge(self):
        self.assertEqual(pannes_reparables("ecran casse"), ["ecran"])
        self.assertIn("dos", pannes_reparables("vitre arriere fissuree"))
        self.assertIn("batterie", pannes_reparables("batterie a changer"))
        cout, detail = cout_pieces("iPhone 13", ["ecran"])
        self.assertGreater(cout, 0)
        self.assertEqual(detail[0][0], "ecran")
        self.assertEqual(marge_nette(190, 90, 60), 40)
        live = cfg(niches_actives=["iphone"])
        x = analyse_iphone(IPHONE, live)
        self.assertEqual(x["motif"], "")
        self.assertEqual(x["modele"], "iPhone 13")
        self.assertIn("ecran", x["pannes"])
        self.assertGreater(x["marge_cts"], 0)
        self.assertEqual(
            x["marge_cts"],
            x["revente_estimee_cts"] - (x["prix"] + x["cout_piece_cts"]),
        )

    def test_activation_iphone_dans_analyse(self):
        x = analyse(IPHONE, cfg(niches_actives=["ddr5", "iphone"]))
        self.assertEqual(x.get("niche"), "iphone")
        self.assertEqual(x["motif"], "")


def _motif_iphone(phrase):
    annonce = dict(IPHONE, description="Écran fissuré, Face ID fonctionne, batterie 90 %, " + phrase + ".")
    return analyse(annonce, cfg(niches_actives=["ddr5", "iphone"]))["motif"]


@pytest.mark.parametrize("phrase", [
    "iCloud retiré", "compte iCloud retiré", "iCloud déconnecté", "iCloud supprimé", "pas de compte iCloud",
    "sans iCloud", "non bloqué iCloud", "iCloud libre", "iCloud désactivé", "déconnecté d'iCloud",
    "libre de tout compte iCloud", "iCloud ok", "aucun blocage iCloud", "iCloud non bloqué",
    "déverrouillé iCloud & tout opérateur", "déverrouillé iCloud (compte supprimé)", "iCloud déverrouillé",
    "pas oxydé", "jamais tombé dans l'eau", "non simlocké", "pas bloqué opérateur",
])
def test_vendeur_honnete_accepte(phrase):
    assert _motif_iphone(phrase) == ""


@pytest.mark.parametrize("phrase", [
    "iCloud bloqué", "bloqué iCloud", "verrouillé iCloud", "compte iCloud oublié", "iCloud non retiré",
    "iCloud pas retiré", "impossible de retirer iCloud", "iCloud à retirer", "iCloud de l'ancien propriétaire",
    "iCloud", "iCloud retiré mais compte iCloud oublié", "iCloud libre. Bloqué iCloud",
    "iCloud retiré. Voir iCloud", "iCloud sera retiré après l'achat", "pas encore déconnecté d'iCloud",
    "je vais retirer iCloud", "iCloud retiré ?", "iCloud peut être retiré", "iCloud retiré sauf localiser",
    "pas déverrouillé iCloud", "iCloud non déverrouillé", "iCloud déverrouillé par bypass", "iCloud à déverrouiller",
    "oxydé", "tombé dans l'eau", "ne marche pas oxydé",
    "simlocké", "bloqué opérateur",
])
def test_blocage_toujours_refuse(phrase):
    assert _motif_iphone(phrase) != ""


if __name__ == "__main__":
    unittest.main()
