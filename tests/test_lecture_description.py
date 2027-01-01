"""Aucune panne écrite dans une annonce ne doit passer en silence."""
from __future__ import annotations

import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(Path(__file__).resolve().parent)]

import lecture_description
from annonces_piegees import IPHONE_BONS, IPHONE_MAUVAIS, RAM_BONS, RAM_MAUVAIS
from filtre_iphone import analyser_iphone
from lecture_description import lire
from niches import analyse_iphone
from searcher import config

CADRE = {
    "iphone": (
        "iPhone 13 128 Go parfait état",
        "Bonjour, je vends mon iPhone 13 en parfait état, tout fonctionne parfaitement, batterie 90 %. {}. "
        "Envoi rapide et soigné, facture disponible. N'hésitez pas si vous avez des questions !",
    ),
    "ddr5": (
        "RAM DDR5 16 Go SO-DIMM",
        "Bonjour, je vends cette RAM DDR5 qui fonctionne parfaitement. {}. "
        "Envoi rapide et soigné, n'hésitez pas si vous avez des questions.",
    ),
}


def noyer(phrase, niche):
    titre, cadre = CADRE[niche]
    return lire(titre, cadre.format(phrase), niche)


def annonce(description, titre="iPhone 13 128 Go parfait état", prix="100"):
    return dict(url="https://www.vinted.fr/items/123456-iphone", titre=titre, description=description, prix=prix, disponible=True)


class Lecture(unittest.TestCase):
    def test_cadre_seul_est_sain(self):
        for niche in CADRE:
            r = noyer("Merci", niche)
            self.assertEqual((r["verdict"], r["a_lire"]), ("ok", []), r["resume"])

    def test_aucune_panne_cachee_ne_passe_en_silence(self):
        for niche, phrases in (("iphone", IPHONE_MAUVAIS), ("ddr5", RAM_MAUVAIS)):
            for phrase in phrases:
                with self.subTest(niche=niche, phrase=phrase):
                    r = noyer(phrase, niche)
                    self.assertTrue(r["verdict"] != "ok" or r["a_lire"], "passée en silence")

    def test_panne_seule_dans_la_description(self):
        for niche, phrases in (("iphone", IPHONE_MAUVAIS), ("ddr5", RAM_MAUVAIS)):
            for phrase in phrases:
                with self.subTest(niche=niche, phrase=phrase):
                    self.assertNotEqual(lire(CADRE[niche][0].replace(" parfait état", ""), phrase, niche)["verdict"], "ok")

    def test_bonnes_annonces_jamais_refusees(self):
        for niche, phrases in (("iphone", IPHONE_BONS), ("ddr5", RAM_BONS)):
            for phrase in phrases:
                with self.subTest(niche=niche, phrase=phrase):
                    r = noyer(phrase, niche)
                    self.assertEqual(r["verdict"], "ok", r["resume"])

    def test_negation_ne_couvre_que_son_mot(self):
        for texte in ("Jamais eu de problème écran fissuré", "Aucune rayure, mais ne charge plus", "Défaut pas gênant", "Jamais utilisé écran cassé", "Sans rayure, fissure à l'arrière"):
            with self.subTest(texte=texte):
                self.assertEqual(lire("iPhone 13", texte)["verdict"], "refus")
        for texte in ("Aucune rayure, fissure ou défaut, tout fonctionne", "Il ne chauffe pas et fonctionne parfaitement", "Rayures : aucune. Tout fonctionne"):
            with self.subTest(texte=texte):
                self.assertEqual(lire("iPhone 13", texte)["verdict"], "ok", lire("iPhone 13", texte)["resume"])

    def test_relire_la_meme_annonce_ne_recalcule_rien(self):
        # Le tableau relit 100 annonces à chaque nouveauté et abandonne après 4,5 s.
        texte = "Fonctionne parfaitement, annonce relue par le tableau"
        premier = lire("RAM DDR5 16 Go", texte, "ddr5")
        avant = lecture_description._lire.cache_info()
        self.assertEqual(lire("RAM DDR5 16 Go", texte, "DDR5 "), premier)
        apres = lecture_description._lire.cache_info()
        self.assertEqual((apres.hits, apres.misses), (avant.hits + 1, avant.misses))

    def test_modifier_un_resultat_ne_change_pas_le_suivant(self):
        texte = "Fonctionne parfaitement mais une broche est tordue"
        premier = lire("RAM DDR5 16 Go", texte, "ddr5")
        self.assertEqual(premier["verdict"], "refus")
        premier["verdict"] = "ok"
        premier["refus"].clear()
        suivant = lire("RAM DDR5 16 Go", texte, "ddr5")
        self.assertEqual(suivant["verdict"], "refus")
        self.assertTrue(suivant["refus"])

    def test_ram_non_ecc_et_lignes_techniques_ne_sont_pas_des_pannes(self):
        for texte in ("Barrette non ECC", "Idéal montage vidéo", "Kit 2x16 Go 5600 MHz CL30 Samsung"):
            with self.subTest(texte=texte):
                r = lire("RAM DDR5 32 Go SO-DIMM", texte + ". Fonctionne parfaitement.", "ddr5")
                self.assertEqual(r["verdict"], "ok", r["resume"])

    def test_sans_le_gros_filtre_les_regles_locales_suffisent(self):
        with patch.object(lecture_description, "_gros_filtre", return_value=None):
            self.assertEqual(lire("iPhone 13 parfait état", "Caméra cassée")["verdict"], "refus")

    def test_rien_n_est_ecrit_dans_sources(self):
        script = "import lecture_description as l; assert l._gros_filtre() is not None; l.lire('iPhone 13', 'ok')"
        dossier = ROOT / "sources" / "chasseur-iphone"
        avant = sorted(str(p) for p in dossier.rglob("*"))
        subprocess.run([sys.executable, "-c", script], cwd=ROOT, check=True)
        self.assertEqual(avant, sorted(str(p) for p in dossier.rglob("*")))

    def test_texte_enorme_lu_en_temps_raisonnable(self):
        lire("iPhone 13", "ok")
        for texte in ("\n" * 6000, "ne " * 2000, "sans rayure, " * 450, "a" * 6000, "vends une " * 600):
            debut = time.process_time()
            lire("iPhone 13", texte)
            self.assertLess(time.process_time() - debut, 10, repr(texte[:12]))


class DansLeBot(unittest.TestCase):
    CFG = dict(config(), dry_run=True, format_ram="any", plafond_euros="400.00", plafond_livre_euros="400.00", niches_actives=["ddr5", "iphone"])

    def test_parfait_etat_avec_camera_cassee_est_ecarte(self):
        for panne in ("la caméra arrière ne marche plus", "Face ID hs", "le micro ne marche plus", "il a pris l'eau", "écran cassé et bouton volume bloqué"):
            with self.subTest(panne=panne):
                x = analyse_iphone(annonce(f"Téléphone en parfait état, tout fonctionne, batterie 90 %, mais {panne}."), self.CFG)
                self.assertTrue(x["motif"], x)
                self.assertNotEqual(x["motif"], "Prix hors budget")

    def test_iphone_sain_passe(self):
        x = analyse_iphone(annonce("Tout fonctionne parfaitement, aucun défaut, batterie 90 %."), self.CFG)
        self.assertEqual((x["motif"], x["profil_iphone"], x["lecture"]["verdict"]), ("", "propre", "ok"))

    def test_sans_preuve_de_fonctionnement_est_ecarte(self):
        x = analyse_iphone(annonce("Très joli téléphone, couleur bleue.", titre="iPhone 13 128 Go"), self.CFG)
        self.assertIn("Description à vérifier", x["motif"])

    def test_ecran_casse_reste_reparable_et_chiffre(self):
        x = analyse_iphone(annonce("La dalle est morte, le reste fonctionne parfaitement, batterie 90 %.", titre="iPhone 13 128 Go", prix="60"), self.CFG)
        self.assertEqual((x["motif"], x["profil_iphone"]), ("", "reparable"))
        self.assertIn("ecran_casse", x["defauts_detectes"])
        self.assertGreater(x["cout_piece_cts"], 0)

    def test_phrase_inconnue_est_montree(self):
        x = analyse_iphone(annonce("Tout fonctionne parfaitement, batterie 90 %. Roulé dessus par une voiture."), self.CFG)
        self.assertTrue(x["motif"] or "voiture" in x["raison_downgrade"], x)

    def test_filtre_en_panne_ecarte_l_annonce(self):
        with patch("filtre_iphone.analyser_iphone", side_effect=RuntimeError("panne")):
            x = analyse_iphone(annonce("Tout fonctionne parfaitement, aucun défaut."), self.CFG)
        self.assertIn("illisible", x["motif"])

    def test_defaut_accepte_par_une_regle_reste_visible(self):
        regle = dict(actif=True, niche="iphone", exiger_zero_defaut=False, defauts_autorises=["camera_hs"])
        with patch("niches._regles_iphone_actives", return_value=[regle]):
            x = analyse_iphone(annonce("Caméra arrière HS, tout le reste fonctionne parfaitement, batterie 90 %.", titre="iPhone 13 128 Go", prix="60"), self.CFG)
        self.assertEqual((x["motif"], x["profil_iphone"]), ("", "reparable"))
        self.assertIn("camera_hs", x["defauts_detectes"])

    def test_analyse_n_enleve_aucun_ancien_blocage(self):
        self.assertIn("icloud", analyser_iphone("iPhone 13 128Go", "iCloud bloqué, voir photos", prix=40)["red_flags"])


def _telephone(titre, description):
    return analyse_iphone(annonce(description, titre=titre, prix="60"), DansLeBot.CFG)


@pytest.mark.parametrize("description", (
    "Carte mère OK.", "Carte mère en bon état.", "La carte mère fonctionne.", "Carte mère fonctionnelle.",
    "Pas de problème de carte mère.", "Écran cassé, carte mère OK.", "Carte mère très bon état.",
    "Écran cassé mais carte mère 100% fonctionnelle.",
))
def test_carte_mere_saine_d_un_telephone_complet(description):
    x = _telephone("iPhone 13 128Go écran HS", description)
    assert (x["motif"], x["profil_iphone"]) == ("", "reparable")


@pytest.mark.parametrize("titre, description", [("iPhone 13 128Go écran HS", d) for d in (
    "Vends carte mère iPhone 13.", "Carte mère seule.", "Carte mère HS.", "Carte mère à réparer.", "Problème carte mère.",
    "Carte mère OK, vendue seule.", "Carte mère fonctionnelle. Problème carte mère.", "Carte mère OK. Vendue sans écran.",
    "Carte mère fonctionnelle mais redémarre tout seul.", "Carte mère OK mais problème réseau.",
)] + [("iPhone 13 128Go", "Carte mère fonctionnelle."), ("Carte mère iPhone 13", "Carte mère OK, écran non fourni.")])
def test_carte_mere_seule_ou_abimee_reste_refusee(titre, description):
    assert _telephone(titre, description)["motif"]


@pytest.mark.parametrize("titre, modele", (
    ("Apple 13 128go écran HS", "iPhone 13"), ("Téléphone Apple 13 Pro", "iPhone 13 Pro"), ("Apple 14 128go écran HS", "iPhone 14"),
))
def test_apple_suivi_du_numero_est_un_iphone(titre, modele):
    x = _telephone(titre, "Écran cassé, le reste fonctionne.")
    assert (x["motif"], x["modele"], x["niche"]) == ("", modele, "iphone")


@pytest.mark.parametrize("titre", (
    "Apple 12 mini écran cassé", "Apple 13 pouces", "Apple 13.3 écran HS", "Apple 13-inch", "Apple Watch 12",
    "MacBook Apple 13", "Apple iPad 11", "iPad Apple 11", "Apple TV 13",
))
def test_apple_autre_appareil_reste_refuse(titre):
    assert _telephone(titre, "Écran cassé, le reste fonctionne.")["motif"]


if __name__ == "__main__":
    unittest.main()
