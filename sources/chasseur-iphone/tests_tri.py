"""Tests du tri « fonce » : les annonces floues trouvées par ChatGPT le 23/12, et les bonnes qu'il ne faut pas perdre."""
import types
import unittest

import autobuy
import tri


def ev(titre, famille="iphone", prix=100.0, revente=300.0, etat="Très bon état", reparations=(), description="", **specs):
    e = types.SimpleNamespace(titre=titre, prix=prix, total=prix * 1.05 + 0.7, revente=revente, etat=etat, reparations=list(reparations), frais_port=5.0, exclue="",
                              source_revente="appris sur 40 annonces", fiche=types.SimpleNamespace(description=description), trop_beau=False)
    if famille == "pc":
        e.specs = types.SimpleNamespace(**{"cpu": "i5-8250U", "serie": "", "gpu": "", "douteuse": False, **specs})
    if famille == "ram":
        e.ram = object()
    return e


class Tri(unittest.TestCase):
    def test_les_pourries(self):
        for titre, f in (("je cherche iphone 14 pro 15 est 16", "iphone"), ("Boite vide MacBook pro 16 pouces 2019", "pc"), ("chasii compler iphone 12", "iphone"),
                         ("Bloc complet écran dalle macbook pro", "pc"), ("Écran complet ordinateur ASUS R510J", "pc"), ("PC Gaming nuevo (No Vinted)", "pc"),
                         ("IPhone 12 mini 128gb peças ou reparação", "iphone"), ("Acer Aspire 5 A515-54 para peças, não liga", "pc"), ("iphone 14 pro Beschadigd", "iphone"),
                         ("iPhone 13 leggi descrizione", "iphone"), ("Pacco", "pc"), ("iPhone", "iphone"), ("16gb ram", "ram")):
            self.assertTrue(tri.trop_flou(ev(titre, f)), titre)

    def test_les_bonnes(self):
        for titre, f in (("Timetec 32GB (2×16GB) DDR4 3200MHz Laptop RAM Kit", "ram"), ("iPhone 12 128 GB Azul , incluye funda jetch", "iphone"), ("iPhone 13 Pro 128 Go avec sa boîte", "iphone"),
                         ("iPhone 13 funzionante", "iphone"), ("Kit Ram DDR5 32Go 2x16", "ram")):
            self.assertEqual(tri.trop_flou(ev(titre, f)), "", titre)

    def test_controles_qui_ne_sont_pas_dans_le_titre(self):
        self.assertEqual(tri.trop_flou(ev("Dell Latitude 5420 i5-1145G7 16 Go écran tactile", "pc", prix=150.0)), "")
        self.assertIn("Satisfaisant", tri.trop_flou(ev("iPhone 13", etat="Satisfaisant")))
        self.assertEqual(tri.trop_flou(ev("iPhone 13 dos cassé", etat="Satisfaisant", reparations=[("Dos", 40.0)])), "")   # le défaut est expliqué et compté
        self.assertIn("carte graphique", tri.trop_flou(ev("Acer predator helios 300", "pc", serie="predator")))
        self.assertIn("processeur", tri.trop_flou(ev("HP 255 G7", "pc", cpu="")))
        self.assertIn("trop bas", tri.trop_flou(ev("Dell Vostro 3888 i5 10th Gen", "pc", prix=35.0, revente=202.0)))
        self.assertEqual(tri.trop_flou(ev("16gb ram", "ram", description="Kit Crucial DDR4 2x8 Go 2666 MHz pour PC fixe, testé")), "")   # la description dit ce qui manque

    def test_son_iphone_15_pro_a_250(self):
        """Dos fissuré, 250 € : pas un ×2, mais 57 € de gain au prix de revente prudent mesuré ce jour-là (380 €)."""
        import types as t
        base = t.SimpleNamespace(get=lambda c: {"plafond_achat": 40.0}[c])
        v = autobuy.verdict(base, ev("iPhone 15 Pro dos fissuré", prix=250.0, revente=380.0, reparations=[("Dos", 55.0)]))
        self.assertIn("BONNE AFFAIRE", v)
        self.assertIn("plafond de 40", v)


if __name__ == "__main__":
    unittest.main(verbosity=1)
