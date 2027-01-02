"""Studio Revente × ChatGPT : lecture de la réponse, file, brouillon local, routes CRM."""
from __future__ import annotations

import base64
import io
import json
import os
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import studio_chatgpt as SC
from types import SimpleNamespace as NS
from assistant_ram import Handler, Serveur
from fichiers import lire_json
from searcher import config


def _jpeg(taille=(600, 800), couleur=(120, 90, 60)):
    sortie = io.BytesIO()
    Image.new("RGB", taille, couleur).save(sortie, format="JPEG")
    return sortie.getvalue()


def _b64(octets):
    return "data:image/jpeg;base64," + base64.b64encode(octets).decode("ascii")


class FauxPilote:
    def __init__(self, reponses):
        self.reponses = list(reponses)
        self.appels = []

    def demander(self, message, photos, delai=None):
        self.appels.append((message, [Path(p).name for p in photos]))
        r = self.reponses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, {"STUDIO_CHATGPT_SANS_FIL": "1", "STUDIO_CHATGPT_SANS_NAVIGATEUR": "1"})
        env.start()
        self.addCleanup(env.stop)

    def demande(self, photos=2, **ctx):
        d = SC.creer_demande(self.root, dict(modele="iPhone 13 128 Go", etat="Bon état", defauts="écran cassé",
                                             prix_achat="120", marge_cible="40", **ctx))
        for _ in range(photos):
            SC.ajouter_photo(self.root, d["id"], _b64(_jpeg()))
        return d["id"]


class LectureReponse(unittest.TestCase):
    def test_json_dans_bloc_markdown(self):
        texte = 'Voici :\n```json\n{"titre": "iPhone 13 128 Go écran cassé", "description": "iPhone 13.\nÉcran cassé.", "prix": "149,00"}\n```'
        r = SC.analyser_reponse(texte)
        self.assertEqual(r["titre"], "iPhone 13 128 Go écran cassé")
        self.assertEqual(r["description"], "iPhone 13.\nÉcran cassé.")
        self.assertEqual(r["prix"], 149.0)
        self.assertEqual(r["manquants"], [])
        self.assertEqual(r["format"], "json")

    def test_json_avec_texte_autour_et_cles_anglaises(self):
        r = SC.analyser_reponse('Sure {"title": "DDR5 16 Go", "description": "Barrette", "price": 55} voilà')
        self.assertEqual((r["titre"], r["prix"]), ("DDR5 16 Go", 55.0))

    def test_libelles(self):
        texte = "**Titre :** iPhone 14 Pro\n**Description :** Très bon état.\nBatterie 89 %.\n**Prix conseillé :** 520 €"
        r = SC.analyser_reponse(texte)
        self.assertEqual(r["titre"], "iPhone 14 Pro")
        self.assertEqual(r["description"], "Très bon état.\nBatterie 89 %.")
        self.assertEqual(r["prix"], 520.0)
        self.assertEqual(r["format"], "libelles")

    def test_prix_illisibles_ou_absurdes(self):
        for v in ("gratuit", "", None, "-5", "0", "99999", True):
            self.assertIsNone(SC.lire_prix(v), v)
        self.assertEqual(SC.lire_prix("1 250,50 €"), 1250.5)
        self.assertEqual(SC.lire_prix("45.5"), 45.5)

    def test_reponse_vide_ou_bavarde(self):
        for texte in ("", "Je ne peux pas aider.", None):
            r = SC.analyser_reponse(texte)
            self.assertEqual(r["manquants"], ["titre", "description", "prix"])

    def test_titre_tronque_a_80(self):
        r = SC.analyser_reponse(json.dumps({"titre": "x" * 120, "description": "d", "prix": "10"}))
        self.assertEqual(len(r["titre"]), 80)

    def test_prix_manquant_signale(self):
        r = SC.analyser_reponse('{"titre": "a", "description": "b"}')
        self.assertEqual(r["manquants"], ["prix"])


class Demandes(Base):
    def test_photo_nettoyee_et_limite(self):
        ident = self.demande(photos=1)
        brut = SC.image(self.root, ident, "01")
        with Image.open(io.BytesIO(brut)) as im:
            self.assertEqual(im.format, "JPEG")
            self.assertFalse(im.getexif())
        with self.assertRaises(SC.StudioErreur):
            SC.ajouter_photo(self.root, ident, _b64(b"pas une image"))
        with self.assertRaises(SC.StudioErreur):
            SC.image(self.root, ident, "../demande")

    def test_identifiant_traversal_refuse(self):
        for mauvais in ("../../x", "", "abc"):
            with self.assertRaises(SC.StudioErreur):
                SC.lire_demande(self.root, mauvais)

    def test_sans_photo_pas_de_file(self):
        d = SC.creer_demande(self.root, {})
        with self.assertRaises(SC.StudioErreur):
            SC.mettre_en_file(self.root, d["id"])

    def test_contexte_dans_le_message_et_style_couverture(self):
        ident = self.demande()
        msg = SC.construire_message(SC._fiche(self.root, ident))
        for attendu in ("iPhone 13 128 Go", "écran cassé", "120,00 €", "Prix de vente minimum pour cette marge : 160,00 €",
                        "porte crème moulurée", "monstera", "3:4", "cintre"):
            self.assertIn(attendu, msg)
        self.assertIn('"titre"', msg)

    def test_montant_invalide(self):
        with self.assertRaises(SC.StudioErreur):
            SC.creer_demande(self.root, {"prix_achat": "abc"})


class File(Base):
    REPONSE = json.dumps({"titre": "iPhone 13 128 Go · écran cassé", "description": "Écran cassé, pour pièces.", "prix": "150,00"})

    def test_succes_avec_couverture(self):
        ident = self.demande()
        SC.mettre_en_file(self.root, ident)
        pilote = FauxPilote([SC.ReponseChatGPT(self.REPONSE, [_jpeg((300, 400))])])
        self.assertEqual(SC.traiter_une(self.root, pilote), ident)
        d = SC.lire_demande(self.root, ident)
        self.assertEqual(d["etat"], "pret")
        self.assertTrue(d["couverture"])
        self.assertEqual(d["resultat"]["prix"], 150.0)
        self.assertEqual(pilote.appels[0][1], ["01.jpg", "02.jpg"])
        self.assertNotIn("reponse_brute", d)

    def test_petite_image_ignoree(self):
        ident = self.demande()
        SC.mettre_en_file(self.root, ident)
        SC.traiter_une(self.root, FauxPilote([SC.ReponseChatGPT(self.REPONSE, [_jpeg((40, 40))])]))
        d = SC.lire_demande(self.root, ident)
        self.assertFalse(d["couverture"])
        self.assertIn("couverture", d["message"])

    def test_essais_puis_erreur(self):
        ident = self.demande()
        SC.mettre_en_file(self.root, ident)
        pilote = FauxPilote([TimeoutError("réponse trop lente")] * 3)
        for _ in range(3):
            SC.traiter_une(self.root, pilote)
        d = SC.lire_demande(self.root, ident)
        self.assertEqual(d["etat"], "erreur")
        self.assertEqual(d["essais"], 3)
        self.assertIn("à la main", d["message"])

    def test_echec_puis_succes(self):
        ident = self.demande()
        SC.mettre_en_file(self.root, ident)
        pilote = FauxPilote([RuntimeError("panne"), SC.ReponseChatGPT(self.REPONSE)])
        SC.traiter_une(self.root, pilote)
        self.assertEqual(SC.lire_demande(self.root, ident)["etat"], "en_file")
        SC.traiter_une(self.root, pilote)
        self.assertEqual(SC.lire_demande(self.root, ident)["etat"], "pret")

    def test_captcha_pas_de_nouvel_essai(self):
        ident = self.demande()
        SC.mettre_en_file(self.root, ident)
        SC.traiter_une(self.root, FauxPilote([RuntimeError("ChatGPT demande une vérification. Fais-la toi-même.")]))
        d = SC.lire_demande(self.root, ident)
        self.assertEqual((d["etat"], d["essais"]), ("erreur", 1))

    def test_reponse_illisible_reessayee(self):
        ident = self.demande()
        SC.mettre_en_file(self.root, ident)
        SC.traiter_une(self.root, FauxPilote([SC.ReponseChatGPT("Désolé.")]))
        self.assertEqual(SC.lire_demande(self.root, ident)["etat"], "en_file")

    def test_ordre_de_la_file(self):
        a = self.demande()
        b = self.demande()
        SC.mettre_en_file(self.root, a)
        SC.mettre_en_file(self.root, b)
        pilote = FauxPilote([SC.ReponseChatGPT(self.REPONSE)] * 2)
        self.assertEqual(SC.traiter_une(self.root, pilote), a)
        self.assertEqual(SC.traiter_une(self.root, pilote), b)
        self.assertIsNone(SC.traiter_une(self.root, pilote))

    def test_reprise_apres_redemarrage(self):
        ident = self.demande()
        fiche = SC._fiche(self.root, ident)
        fiche["etat"] = "en_cours"
        SC._sauver(self.root, fiche)
        self.assertEqual(SC.reprendre_apres_redemarrage(self.root), 1)
        self.assertEqual(SC.lire_demande(self.root, ident)["etat"], "en_file")

    def test_liste_pendant_traitement_ne_reprend_pas(self):
        ident = self.demande()
        fiche = SC._fiche(self.root, ident)
        fiche["etat"] = "en_cours"
        SC._sauver(self.root, fiche)
        pret, fin = threading.Event(), threading.Event()

        def bloque():
            pret.set()
            fin.wait(5)

        fil = threading.Thread(target=bloque, daemon=True)
        ancien = SC._fil
        SC._fil = fil
        fil.start()
        self.assertTrue(pret.wait(2))
        try:
            self.assertEqual(SC.reprendre_apres_redemarrage(self.root), 0)
            self.assertEqual(SC.lire_demande(self.root, ident)["etat"], "en_cours")
            with self.assertRaises(SC.StudioErreur):
                SC.supprimer_demande(self.root, ident)
        finally:
            fin.set()
            fil.join(2)
            SC._fil = ancien


class Brouillon(Base):
    def pret(self):
        ident = self.demande()
        SC.enregistrer_resultat(self.root, ident, {"reponse_collee": "Titre : iPhone 13\nDescription : Écran cassé.\nPrix : 150 €"})
        return ident

    def test_reponse_collee_puis_brouillon_local(self):
        ident = self.pret()
        SC.ajouter_couverture(self.root, ident, _b64(_jpeg((300, 400))))
        SC.enregistrer_resultat(self.root, ident, {"titre": "iPhone 13 128 Go écran HS", "prix": "145,00"})
        with patch("brouillon_vinted.lancer", side_effect=AssertionError("Vinted ne doit pas être ouvert")):
            out = SC.creer_brouillon_local(self.root, ident)
        bid = out["brouillon"]["id"]
        garde = lire_json(self.root / "brouillons_vinted" / bid / "annonce.json")
        self.assertEqual(garde["titre"], "iPhone 13 128 Go écran HS")
        self.assertEqual(garde["description"], "Écran cassé.")
        self.assertEqual(garde["prix_conseille"], 145.0)
        self.assertFalse(garde["publication_auto"])
        self.assertFalse(garde["publie"])
        self.assertEqual(len(garde["photos"]), 3)  # couverture + 2 photos
        self.assertEqual(SC.lire_demande(self.root, ident)["etat"], "brouillon")

    def test_relecture_locale_puis_invalidation(self):
        ident = self.pret()
        with self.assertRaises(SC.StudioErreur):
            SC.valider_relecture(self.root, ident, "absent")
        with patch("brouillon_vinted.lancer", side_effect=AssertionError("Vinted ne doit pas être ouvert")):
            out = SC.creer_brouillon_local(self.root, ident)
        bid = out["brouillon"]["id"]
        self.assertFalse(SC.lire_demande(self.root, ident)["relu"])
        relu = SC.valider_relecture(self.root, ident, bid)
        self.assertTrue(relu["relu"])
        self.assertFalse(relu["publication_auto"])
        garde = lire_json(self.root / "brouillons_vinted" / bid / "annonce.json")
        self.assertTrue(garde["relu_proprietaire"])
        self.assertFalse(garde["publie"])
        self.assertFalse(garde["publication_auto"])
        SC.enregistrer_resultat(self.root, ident, {"prix": "140"})
        apres = SC.lire_demande(self.root, ident)
        self.assertFalse(apres["relu"])
        garde = lire_json(self.root / "brouillons_vinted" / bid / "annonce.json")
        self.assertFalse(garde["relu_proprietaire"])
        self.assertEqual(garde["prix_conseille"], 140.0)
        self.assertFalse(garde["publie"])

    def test_validation_refusee_si_brouillon_absent_ou_change(self):
        ident = self.pret()
        out = SC.creer_brouillon_local(self.root, ident)
        bid = out["brouillon"]["id"]
        (self.root / "brouillons_vinted" / bid / "annonce.json").unlink()
        with self.assertRaises(SC.StudioErreur) as absent:
            SC.valider_relecture(self.root, ident, bid)
        self.assertIn("introuvable", str(absent.exception))
        self.assertFalse(SC.lire_demande(self.root, ident)["relu"])

        ident = self.pret()
        premier = SC.creer_brouillon_local(self.root, ident)["brouillon"]["id"]
        second = SC.creer_brouillon_local(self.root, ident)["brouillon"]["id"]
        self.assertNotEqual(premier, second)
        with self.assertRaises(SC.StudioErreur) as change:
            SC.valider_relecture(self.root, ident, premier)
        self.assertIn("changé", str(change.exception))
        self.assertFalse(SC.lire_demande(self.root, ident)["relu"])
        self.assertTrue(SC.valider_relecture(self.root, ident, second)["relu"])

    def test_couverture_modifiee_exige_un_nouveau_brouillon(self):
        ident = self.pret()
        SC.ajouter_couverture(self.root, ident, _b64(_jpeg((300, 400), (10, 20, 30))))
        bid = SC.creer_brouillon_local(self.root, ident)["brouillon"]["id"]
        SC.valider_relecture(self.root, ident, bid)
        SC.ajouter_couverture(self.root, ident, _b64(_jpeg((300, 400), (200, 180, 40))))
        fiche = SC.lire_demande(self.root, ident)
        self.assertTrue(fiche["brouillon_perime"])
        self.assertFalse(fiche["relu"])
        with self.assertRaises(SC.StudioErreur) as perime:
            SC.valider_relecture(self.root, ident, bid)
        self.assertIn("photos", str(perime.exception).lower())
        nouveau = SC.creer_brouillon_local(self.root, ident)["brouillon"]["id"]
        self.assertNotEqual(nouveau, bid)
        self.assertFalse(SC.lire_demande(self.root, ident)["brouillon_perime"])
        self.assertTrue(SC.valider_relecture(self.root, ident, nouveau)["relu"])

    def test_photo_ajoutee_exige_un_nouveau_brouillon(self):
        ident = self.pret()
        bid = SC.creer_brouillon_local(self.root, ident)["brouillon"]["id"]
        SC.valider_relecture(self.root, ident, bid)
        SC.ajouter_photo(self.root, ident, _b64(_jpeg((320, 400), (80, 40, 20))))
        fiche = SC.lire_demande(self.root, ident)
        self.assertTrue(fiche["brouillon_perime"])
        self.assertFalse(fiche["relu"])
        with self.assertRaises(SC.StudioErreur):
            SC.valider_relecture(self.root, ident, bid)
        nouveau = SC.creer_brouillon_local(self.root, ident)["brouillon"]["id"]
        garde = lire_json(self.root / "brouillons_vinted" / nouveau / "annonce.json")
        self.assertEqual(len(garde["photos"]), 3)  # 2 photos d'origine + la photo ajoutée
        self.assertTrue(SC.valider_relecture(self.root, ident, nouveau)["relu"])

    def test_brouillon_refuse_sans_prix(self):
        ident = self.demande()
        SC.enregistrer_resultat(self.root, ident, {"titre": "a", "description": "b"})
        with self.assertRaises(SC.StudioErreur):
            SC.creer_brouillon_local(self.root, ident)

    def test_report_vinted_ferme_par_defaut(self):
        self.assertFalse(SC.etat_report_vinted(self.root, {"dry_run": True})["autorise"])
        self.assertFalse(SC.etat_report_vinted(self.root, {"dry_run": False})["autorise"])
        (self.root / "studio_chatgpt_reglages.json").write_text('{"report_vinted": true}', encoding="utf-8")
        self.assertFalse(SC.etat_report_vinted(self.root, {"dry_run": True})["autorise"])
        self.assertTrue(SC.etat_report_vinted(self.root, {"dry_run": False})["autorise"])

    def test_modification_pendant_traitement_refusee(self):
        ident = self.demande()
        SC.mettre_en_file(self.root, ident)
        with self.assertRaises(SC.StudioErreur):
            SC.enregistrer_resultat(self.root, ident, {"titre": "x"})


class RoutesCRM(Base):
    def setUp(self):
        super().setUp()
        self.s = Serveur(("127.0.0.1", 0), Handler)
        self.s.root = self.root
        self.s.cfg = dict(config(), port=self.s.server_port)
        self.s.worker = NS(is_alive=lambda: True)
        self.s.instance = "test"
        self.s.origin = f"http://127.0.0.1:{self.s.server_port}"
        self.addCleanup(self.s.server_close)
        threading.Thread(target=self.s.serve_forever, daemon=True).start()
        self.addCleanup(self.s.shutdown)
        self.origin = self.s.origin

    def appel(self, methode, chemin, data=None, origine=True):
        c = HTTPConnection("127.0.0.1", self.s.server_port, timeout=20)
        entetes = {}
        corps = None
        if methode != "GET":
            entetes["Content-Type"] = "application/json"
            if origine:
                entetes["Origin"] = self.origin
            corps = json.dumps(data if data is not None else {})
        c.request(methode, chemin, body=corps, headers=entetes)
        r = c.getresponse()
        brut = r.read()
        c.close()
        return r.status, json.loads(brut or b"{}")

    def test_parcours_complet(self):
        code, d = self.appel("POST", "/api/revente/studio-chatgpt/demandes", {"modele": "iPhone 13", "prix_achat": "100"})
        self.assertEqual(code, 201)
        code, d = self.appel("POST", "/api/revente/studio-chatgpt/photo", {"demande": d["id"], "photo": _b64(_jpeg())})
        self.assertEqual(code, 200)
        self.assertEqual(d["photos"], ["01"])
        code, d = self.appel("POST", f"/api/revente/studio-chatgpt/demandes/{d['id']}/lancer")
        self.assertEqual((code, d["etat"]), (202, "en_file"))
        SC.traiter_une(self.root, FauxPilote([SC.ReponseChatGPT('{"titre": "iPhone 13", "description": "Bon état", "prix": "180"}', [_jpeg((300, 400))])]))
        code, d = self.appel("GET", f"/api/revente/studio-chatgpt/demandes/{d['id']}")
        self.assertEqual(d["etat"], "pret")
        code, img = self.appel("GET", f"/api/revente/studio-chatgpt/demandes/{d['id']}/image/couverture")
        self.assertTrue(img["apercu"].startswith("data:image/jpeg;base64,"))
        code, d = self.appel("POST", f"/api/revente/studio-chatgpt/demandes/{d['id']}/resultat", {"prix": "175"})
        self.assertEqual(d["resultat"]["prix"], 175.0)
        code, out = self.appel("POST", f"/api/revente/studio-chatgpt/demandes/{d['id']}/brouillon")
        self.assertEqual(code, 201)
        self.assertFalse(out["vinted"]["autorise"])
        code, relu = self.appel("POST", f"/api/revente/studio-chatgpt/demandes/{d['id']}/valider", {"brouillon_id": out["brouillon"]["id"]})
        self.assertEqual(code, 200)
        self.assertTrue(relu["demande"]["relu"])
        self.assertFalse(relu["publication_auto"])
        self.assertFalse(relu["vinted"]["autorise"])
        code, liste = self.appel("GET", "/api/revente/studio-chatgpt/demandes")
        self.assertEqual(len(liste["demandes"]), 1)
        code, _ = self.appel("DELETE", f"/api/revente/studio-chatgpt/demandes/{d['id']}")
        self.assertEqual(code, 200)

    def test_file_vide_puis_nouvelle_demande_relance_le_fil(self):
        pilote = FauxPilote([SC.ReponseChatGPT('{"titre": "iPhone 13", "description": "Bon état", "prix": "180"}')])
        ancien = SC._pilote_factory
        ancien_dormir = SC._dormir
        SC._pilote_factory = lambda: pilote
        SC._dormir = lambda _s: None
        try:
            self.assertTrue(SC.demarrer_travailleur(self.root))
            fil = SC._fil
            self.assertIsNotNone(fil)
            fil.join(3)
            self.assertFalse(fil.is_alive())
            self.assertIsNone(SC._fil)
            ident = self.demande()
            SC.mettre_en_file(self.root, ident)
            self.assertIsNotNone(SC._fil)
            for _ in range(50):
                if SC.lire_demande(self.root, ident)["etat"] == "pret":
                    break
                threading.Event().wait(0.1)
            self.assertEqual(SC.lire_demande(self.root, ident)["etat"], "pret")
            self.assertEqual(len(pilote.appels), 1)
        finally:
            SC._pilote_factory = ancien
            SC._dormir = ancien_dormir
            fil = SC._fil
            if fil is not None:
                fil.join(3)

    def test_pilote_bloque_un_seul_traitement(self):
        ident = self.demande()
        entre, bloque = threading.Event(), threading.Event()

        class PiloteBloque:
            def __init__(self):
                self.appels = 0

            def demander(self, message, photos, delai=None):
                self.appels += 1
                entre.set()
                bloque.wait(5)
                return SC.ReponseChatGPT('{"titre": "iPhone 13", "description": "Bon état", "prix": "180"}')

        pilote = PiloteBloque()
        ancien = SC._pilote_factory
        ancien_dormir = SC._dormir
        SC._pilote_factory = lambda: pilote
        SC._dormir = lambda _s: None
        SC.mettre_en_file(self.root, ident)
        try:
            self.assertTrue(SC.demarrer_travailleur(self.root))
            self.assertTrue(entre.wait(3))
            code, liste = self.appel("GET", "/api/revente/studio-chatgpt/demandes")
            self.assertEqual(code, 200)
            self.assertEqual(liste["demandes"][0]["etat"], "en_cours")
            code, _ = self.appel("DELETE", f"/api/revente/studio-chatgpt/demandes/{ident}")
            self.assertEqual(code, 400)
            bloque.set()
            for _ in range(50):
                if SC.lire_demande(self.root, ident)["etat"] == "pret":
                    break
                threading.Event().wait(0.1)
            self.assertEqual(SC.lire_demande(self.root, ident)["etat"], "pret")
            self.assertEqual(pilote.appels, 1)
        finally:
            bloque.set()
            SC._pilote_factory = ancien
            SC._dormir = ancien_dormir
            fil = SC._fil
            if fil is not None:
                fil.join(3)

    def test_liste_pendant_traitement_garde_en_cours(self):
        ident = self.demande()
        fiche = SC._fiche(self.root, ident)
        fiche["etat"] = "en_cours"
        SC._sauver(self.root, fiche)
        pret, fin = threading.Event(), threading.Event()

        def bloque():
            pret.set()
            fin.wait(5)

        fil = threading.Thread(target=bloque, daemon=True)
        ancien = SC._fil
        SC._fil = fil
        fil.start()
        self.assertTrue(pret.wait(2))
        try:
            code, liste = self.appel("GET", "/api/revente/studio-chatgpt/demandes")
            self.assertEqual(code, 200)
            self.assertEqual(liste["demandes"][0]["etat"], "en_cours")
            code, _ = self.appel("DELETE", f"/api/revente/studio-chatgpt/demandes/{ident}")
            self.assertEqual(code, 400)
        finally:
            fin.set()
            fil.join(2)
            SC._fil = ancien

    def test_origine_etrangere_refusee(self):
        code, _ = self.appel("POST", "/api/revente/studio-chatgpt/demandes", {}, origine=False)
        self.assertEqual(code, 403)

    def test_inconnu_404(self):
        code, _ = self.appel("GET", "/api/revente/studio-chatgpt/demandes/20270101-deadbeef")
        self.assertEqual(code, 400)
        code, _ = self.appel("GET", "/api/revente/studio-chatgpt/nimporte")
        self.assertEqual(code, 404)

    def test_page_contient_la_carte(self):
        racine = Path(__file__).resolve().parent.parent
        page = (racine / "tableau.html").read_text(encoding="utf-8")
        self.assertIn('id="sc-carte"', page)
        self.assertIn('id="sc-comparaison"', page)
        self.assertIn('id="sc-valider"', page)
        self.assertIn("/static/studio_chatgpt.js", page)
        js = (racine / "static" / "studio_chatgpt.js").read_text(encoding="utf-8")
        self.assertNotIn("innerHTML", js)
        self.assertIn("/valider", js)
        self.assertIn("brouillon_id", js)
        css = (racine / "static" / "stripe.css").read_text(encoding="utf-8")
        self.assertIn(".sc-comparaison { grid-template-columns: 1fr; }", css)


if __name__ == "__main__":
    unittest.main()
