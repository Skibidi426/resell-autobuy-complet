"""Tests de la lecture des pages Vinted : distinguer un vrai refus, une panne du serveur et une page vide."""
import unittest

import vinted

NORMALE = "<html><head><title>Barrettes RAM | Vinted</title></head>" + '"web_datadome_script":true,"captcha_message":"..."' + "x" * 400_000
ANNONCE = '<a href="/items/42-ram"></a><img data-testid="product-item-id-42--image--img" src="u" alt="RAM 8 Go, marque: Crucial, état: Très bon état, 20.00 €, 21.70 €">'
PANNE = NORMALE + 'self.__next_f.push([1,"26:E{\\"digest\\":\\"1678313387\\"}\\n"])'  # page réelle du 23/12 à 4 h 04
REFUS = '<html><head><title>vinted.fr</title></head><script src="https://geo.captcha-delivery.com/captcha/?initialCid=1"></script></html>'


class Pages(unittest.TestCase):
    def setUp(self):
        vinted._erreurs, self.vrai = 0, vinted.garder_blocage
        vinted._vides.clear()
        vinted.garder_blocage = lambda p: None

    def tearDown(self):
        vinted.garder_blocage = self.vrai
        vinted._erreurs = 0

    def test_page_normale(self):
        a = vinted.lire_recherche(NORMALE + ANNONCE)
        self.assertEqual((a[0].id, a[0].prix, a[0].marque), (42, 20.0, "Crucial"))

    def test_aucun_resultat_n_est_pas_un_refus(self):
        self.assertEqual(vinted.lire_recherche(NORMALE), [])  # « datadome » est écrit dans toutes les pages du site

    def test_panne_du_serveur(self):
        """Le 23/12, une seule page en erreur coûtait une heure de surveillance de la RAM."""
        self.assertEqual(vinted.lire_recherche(PANNE), [])
        self.assertEqual(vinted.lire_recherche(PANNE), [])
        with self.assertRaises(vinted.BlocageVinted):  # trois de suite : dans le doute, pause
            vinted.lire_recherche(PANNE)
        vinted.lire_recherche(PANNE)
        vinted.lire_recherche(NORMALE + ANNONCE)      # une page correcte remet le compteur à zéro
        self.assertEqual(vinted._erreurs, 0)

    def test_vrai_refus(self):
        with self.assertRaises(vinted.BlocageVinted):
            vinted.lire_recherche(REFUS)
        with self.assertRaises(vinted.BlocageVinted):
            vinted.lire_fiche(REFUS)
        for sans_titre in ('<html><script src="https://ct.captcha-delivery.com/c.js"></script></html>', "<html><head><title>www.vinted.fr</title></head><body>Please enable JS</body></html>", ""):
            with self.assertRaises(vinted.BlocageVinted):
                vinted.lire_recherche(sans_titre)

    def test_une_seule_categorie_aveugle(self):
        """La RAM vide pendant que les iPhone marchent : ça doit se voir quand même."""
        iphone = NORMALE.replace("Barrettes RAM", "iPhone") + ANNONCE
        for _ in range(vinted.VIDES_MAX):
            vinted.lire_recherche(NORMALE)
            vinted.lire_recherche(iphone)
        self.assertEqual(vinted.recherches_vides(), vinted.VIDES_MAX)
        vinted.lire_recherche(NORMALE + ANNONCE)
        self.assertEqual(vinted.recherches_vides(), 0)

    def test_fiche_en_panne_pas_vendue(self):
        with self.assertRaises(vinted.PageEnErreur):
            vinted.lire_fiche(PANNE)
        self.assertIsNone(vinted.lire_fiche(NORMALE))


if __name__ == "__main__":
    unittest.main()
