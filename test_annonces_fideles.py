"""L'annonce de revente ne dit que ce que le propriétaire a écrit, et garde ses vraies photos."""
import io
import tempfile
import unittest
from pathlib import Path

import crm
import studio_revente as S
import style_discord
from test_revente_style_ia import RoutesReventeIA


def annonce(titre, niche="ddr5", **kw):
    return S.generer_annonce_revente(dict(titre=titre, niche=niche, **kw))


def photo_tournee():
    """Photo couchée avec l'orientation 6 des téléphones : bleu doit finir en haut."""
    from PIL import Image

    im = Image.new("RGB", (400, 300), (255, 0, 0))
    im.paste((0, 0, 255), (0, 0, 200, 300))
    exif = Image.Exif()
    exif[0x0112] = 6
    sortie = io.BytesIO()
    im.save(sortie, "JPEG", exif=exif)
    return sortie.getvalue()


def couleurs(octets):
    from PIL import Image

    im = Image.open(io.BytesIO(octets))
    w, h = im.size
    return im, im.getpixel((w // 2, h // 5)), im.getpixel((w // 2, 4 * h // 5))


class TexteFidele(unittest.TestCase):
    def test_rien_d_invente_sans_information(self):
        a = annonce("Crucial DDR5")
        texte = (a["titre"] + "\n" + a["description"]).lower()
        for promesse in ("testé", "très bon état", "état vérifié", "16 go", "dimm", "reconditionne"):
            self.assertNotIn(promesse, texte)
        self.assertIn("État : à préciser", a["description"])
        reste = " ".join(a["a_confirmer"])
        for manque in ("état", "test", "capacité", "format"):
            self.assertIn(manque, reste)

    def test_ce_qui_est_ecrit_est_repris(self):
        a = annonce("DDR5 32 Go SO-DIMM", etat="Très bon état", notes="Kit testé et fonctionnel")
        self.assertEqual(a["titre"], "RAM DDR5 32 Go SO-DIMM · Très bon état · testée · envoi rapide")
        self.assertIn("Article testé avant l'envoi.", a["description"])
        self.assertEqual(a["a_confirmer"], [])

    def test_teste_ou_pas(self):
        for dit in ("Testé", "kit testé et fonctionnel", "fonctionne parfaitement"):
            self.assertTrue(S.est_teste(dit), dit)
        for dit in ("", "non testé", "Pas pu être testé", "jamais testé", "à tester", "ne fonctionne pas",
                    "ne fonctionne plus", "vendu sans test", "fonctionne mal"):
            self.assertFalse(S.est_teste(dit), dit)

    def test_piece_changee_seulement_si_ecrite(self):
        cas = {
            "Batterie neuve": ["batterie changée"],
            "écran remplacé et batterie a été changée": ["batterie changée", "écran changé"],
            "Batterie 74% à changer": [],
            "prévoir une batterie neuve": [],
            "pas de batterie neuve": [],
            "écran d'origine, dos cassé": [],
        }
        for notes, attendu in cas.items():
            self.assertEqual(S._piece_changee(notes), attendu, notes)

    def test_defaut_reste_visible_et_a_confirmer(self):
        longue = "Vendu avec sa boîte. " * 40 + "Face ID HS."
        a = annonce("iPhone 13 128Go", "iphone", notes=longue, cout_reparation_cts=6000)
        self.assertIn("Face ID HS", a["description"])
        self.assertNotIn("Pièce changée", a["description"])
        reste = " ".join(a["a_confirmer"])
        self.assertIn("défaut signalé", reste)
        self.assertIn("réparation faite", reste)
        self.assertNotIn("défaut signalé", " ".join(annonce("DDR5 16 Go DIMM", notes="aucun défaut")["a_confirmer"]))

    def test_piece_changee_demande_l_origine(self):
        a = annonce("iPhone 12 64Go", "iphone", notes="Batterie neuve", cout_reparation_cts=2000)
        self.assertIn("Pièce changée : batterie changée", a["description"])
        self.assertIn("pièce changée : d'origine ou compatible", a["a_confirmer"])

    def test_capacites_et_kits(self):
        for titre, go in (("DDR5 2x16 Go", 32), ("DDR5 2 x 16 Go", 32), ("DDR5 32 Go (2x16)", 32),
                          ("kit 2x8 DDR5", 16), ("DDR5 64Go", 64), ("DDR5 2x32Go", 64), ("DDR5 CL36", None)):
            self.assertEqual(S._detecter_ddr5(titre)[0], go, titre)
        self.assertEqual(annonce("RAM DDR5", go="16")["prix_conseille"], annonce("DDR5 16 Go")["prix_conseille"])
        self.assertGreater(annonce("DDR5 64 Go DIMM")["prix_conseille"], annonce("DDR5 32 Go DIMM")["prix_conseille"])

    def test_prix_marge_et_perte(self):
        self.assertEqual(annonce("iPhone 15 Pro Max 256Go", "iphone", prix_conseille=1000.0)["prix_conseille"], 1000.0)
        self.assertGreater(annonce("DDR5 16 Go", prix_conseille="abc")["prix_conseille"], 0)
        gain = annonce("DDR5 16 Go", prix_achat_cts=3000, frais_vinted_cts=300, prix_revente_estime_cts=5500)
        self.assertEqual(gain["marge"], 22.0)
        self.assertNotIn("alerte", gain)
        perte = annonce("DDR5 16 Go", prix_achat_cts=6000, prix_revente_estime_cts=5500)
        self.assertIn("tu perds 5.00 €", perte["alerte"])
        self.assertNotIn("marge", annonce("DDR5 16 Go"))

    def test_carte_discord_sans_marge_inventee(self):
        carte = style_discord.embed_succes_revente(annonce("DDR5 16 Go"))
        self.assertNotIn("MARGE", carte.description)
        self.assertIn("À confirmer avant de publier", carte.description)
        carte = style_discord.embed_succes_revente(annonce("DDR5 16 Go", prix_achat_cts=9000, prix_revente_estime_cts=5500))
        self.assertIn("MARGE -35 €", carte.description)
        self.assertIn("tu perds", carte.description)


class PhotosEtBrouillon(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_photo_de_telephone_a_l_endroit_sans_exif(self):
        out = S.preparer_photo_studio(photo_tournee())
        im, haut, bas = couleurs(out["octets"])
        self.assertGreater(haut[2], 200)
        self.assertLess(haut[0], 60)
        self.assertGreater(bas[0], 200)
        self.assertFalse(im.getexif())

    def test_photo_illisible_expliquee(self):
        with self.assertRaisesRegex(ValueError, "HEIC"):
            S.preparer_photo_studio(b"pas une image")

    def test_photos_ajoutees_au_brouillon(self):
        b = S.creer_brouillon_vinted(self.root, dict(titre="DDR5 16 Go DIMM"))
        for n in (1, 2):
            self.assertEqual(S.ajouter_photo(self.root, b["id"], photo_tournee())["photos"], n)
        dossier = self.root / "brouillons_vinted" / b["id"]
        self.assertEqual([p["fichier"] for p in S.lire_brouillon(self.root, b["id"])["photos"]],
                         ["studio_01.jpg", "studio_02.jpg"])
        self.assertTrue((dossier / "studio_02.jpg").is_file())
        self.assertIn("studio_02.jpg", (dossier / "apercu.html").read_text(encoding="utf-8"))
        with self.assertRaises(ValueError):
            S.ajouter_photo(self.root, b["id"], b"pas une image")
        self.assertEqual(len(S.lire_brouillon(self.root, b["id"])["photos"]), 2)
        with self.assertRaises(ValueError):
            S.ajouter_photo(self.root, "../ailleurs", photo_tournee())

    def test_apercu_neutralise_le_html(self):
        b = S.creer_brouillon_vinted(self.root, dict(titre="iPhone 13", niche="iphone",
                                                     modele="<b>x</b>", notes="<img src=x onerror=alert(1)>"))
        page = (self.root / "brouillons_vinted" / b["id"] / "apercu.html").read_text(encoding="utf-8")
        self.assertNotIn("<img src=x", page)
        self.assertNotIn("<b>x</b>", page)
        self.assertIn('charset="utf-8"', page)


class RoutesPhoto(unittest.TestCase):
    """Le serveur local de test_revente_style_ia, avec les photos jointes au brouillon."""

    setUp, _stop, _req = RoutesReventeIA.setUp, RoutesReventeIA._stop, RoutesReventeIA._req

    def test_photo_jointe_au_brouillon_http(self):
        import base64
        import json

        code, corps = self._req("POST", "/api/revente/generer", dict(titre="DDR5 16 Go", etat="Bon état", sauver=True))
        self.assertEqual(code, 201)
        brouillon = json.loads(corps)
        self.assertIn("État : Bon état", brouillon["description"])
        photo = base64.b64encode(photo_tournee()).decode()
        code, corps = self._req("POST", "/api/revente/photo", dict(photo=photo, brouillon=brouillon["id"]))
        self.assertEqual(code, 200)
        reponse = json.loads(corps)
        self.assertEqual(reponse["photos"], 1)
        self.assertNotIn("chemin", reponse)
        liste = json.loads(self._req("GET", "/api/revente/brouillons")[1])
        self.assertEqual(len(liste[0]["photos"]), 1)

    def test_un_chemin_du_disque_n_est_pas_une_photo(self):
        secret = self.root / "secret.txt"
        secret.write_text("prive", encoding="utf-8")
        code, _ = self._req("POST", "/api/revente/generer", dict(titre="DDR5", sauver=True, photos=[str(secret)]))
        self.assertGreaterEqual(code, 400)
        self.assertEqual(list(self.root.glob("brouillons_vinted/*")), [])

    def test_prix_de_l_inventaire_et_perte(self):
        import json

        deal = crm.ajouter_inventaire(self.root, dict(niche="ddr5", titre="DDR5 16 Go DIMM", prix_achat_cts=7000,
                                                      prix_revente_estime_cts=5500))
        code, corps = self._req("POST", "/api/revente/generer", dict(inventaire_id=deal["id"]))
        self.assertEqual(code, 200)
        self.assertIn("tu perds", json.loads(corps)["alerte"])

    def test_edge_photos_jointes_depuis_le_tableau(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            edge = p.chromium.launch(channel="msedge", headless=True)
            try:
                page = edge.new_page()
                page.goto(self.httpd.origin)
                page.click('[data-tab="revente"]')
                page.fill("#rv-titre", "iPhone 13 128Go")
                page.select_option("#rv-niche", "iphone")
                page.select_option("#rv-etat", "Bon état")
                page.fill("#rv-notes", "Testé et fonctionnel, rayure sur le côté")
                page.set_input_files("#rv-photo", [
                    dict(name="face.jpg", mimeType="image/jpeg", buffer=photo_tournee()),
                    dict(name="dos.jpg", mimeType="image/jpeg", buffer=photo_tournee()),
                    dict(name="ratee.jpg", mimeType="image/jpeg", buffer=b"pas une image"),
                ])
                page.click("#rv-sauver")
                page.locator("#rv-meta").get_by_text("enregistré", exact=False).wait_for()
                meta = page.inner_text("#rv-meta")
                self.assertIn("2 photo(s)", meta)
                self.assertIn("Photo refusée : ratee.jpg", meta)
                self.assertIn("défaut signalé", meta)
                self.assertEqual(page.input_value("#rv-out-titre"),
                                 "iPhone 13 128 Go · Bon état · testé · envoi rapide")
                carte = page.locator("#brouillons article")
                # Le tableau rafraîchit la liste après l'enregistrement : le badge photo peut arriver ensuite.
                carte.get_by_text("2 photo(s)").wait_for()
                self.assertIn("2 photo(s)", carte.inner_text())
            finally:
                edge.close()


del RoutesReventeIA  # déjà jouée dans son propre fichier


if __name__ == "__main__":
    unittest.main()
