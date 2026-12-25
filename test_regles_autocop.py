"""Filtre iPhone 11–15, règles Autocop, presets, CRM et commandes Discord."""
import json
import tempfile
import threading
import time
import unittest
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace

from assistant_ram import Handler, Serveur
from filtre_iphone import (
    analyser_iphone,
    cout_reparation,
    defauts_reparables,
    description_vague,
    detecter_batterie,
    detecter_modele,
    detecter_stockage,
    prix_revente,
    red_flags,
)
from searcher import config
import regles_autocop as R
from salon_autocop import (
    DELAI_RETRY_SYNC_AUTOCOP,
    DELAI_SYNC_AUTOCOP,
    EtatFormulaire,
    FormulaireAutocopView,
    ModalPrixLibre,
    ModalRegle,
    ModalSimulateur,
    PanneauAutocop,
    SalonAutocop,
    VueModeRegle,
    appliquer_selection_presets,
    enregistrer_formulaire_regle,
    planifier_sync_commandes,
    simuler,
    synchroniser_commandes_autocop,
    traiter_commande,
)
from filtre_iphone import RAPPEL_RED_FLAGS
import discord
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
import asyncio


def iphone(**kw):
    base = dict(
        titre="iPhone 13 128Go",
        description="Batterie 91%, Face ID OK, aucun défaut, écran intact, tout fonctionne",
        prix="120.00",
        disponible=True,
        vendeur="alice_fiable",
        note_vendeur=4.9,
        avis_vendeur=80,
        nb_avis=80,
        nb_ventes=120,
        anciennete_jours=800,
    )
    base.update(kw)
    return base


class FiltreModeles(unittest.TestCase):
    def test_modeles_11_15_variantes(self):
        cas = {
            "iPhone 11 64Go": "iPhone 11",
            "iPhone 11 Pro 256Go": "iPhone 11 Pro",
            "iPhone 11 Pro Max": "iPhone 11 Pro Max",
            "iPhone 12 128Go": "iPhone 12",
            "iPhone 12 mini 64Go": "iPhone 12 mini",
            "iPhone 12 Pro 128": "iPhone 12 Pro",
            "iPhone 12 Pro Max 256Go": "iPhone 12 Pro Max",
            "iPhone 13 128Go": "iPhone 13",
            "iPhone 13 mini": "iPhone 13 mini",
            "iPhone 13 Pro 256Go": "iPhone 13 Pro",
            "iPhone 13 Pro Max 512Go": "iPhone 13 Pro Max",
            "iPhone 14 128Go": "iPhone 14",
            "iPhone 14 Plus 128Go": "iPhone 14 Plus",
            "iPhone 14 Pro 256Go": "iPhone 14 Pro",
            "iPhone 14 Pro Max 1 To": "iPhone 14 Pro Max",
            "iPhone 15 128Go": "iPhone 15",
            "iPhone 15 Plus": "iPhone 15 Plus",
            "iPhone 15 Pro 256Go": "iPhone 15 Pro",
            "iPhone 15 Pro Max 512Go": "iPhone 15 Pro Max",
        }
        for titre, modele in cas.items():
            with self.subTest(titre=titre):
                self.assertEqual(detecter_modele(titre), modele)

    def test_stockage_et_batterie(self):
        self.assertEqual(detecter_stockage("iPhone 13 128 Go"), 128)
        self.assertEqual(detecter_stockage("256gb"), 256)
        self.assertEqual(detecter_stockage("512 Go"), 512)
        self.assertEqual(detecter_stockage("1 To"), 1024)
        self.assertEqual(detecter_batterie("batterie 76%"), 76)
        self.assertEqual(detecter_batterie("état batterie 89%"), 89)
        self.assertEqual(detecter_batterie("Batterie à 91 %"), 91)


class FiltreRedFlags(unittest.TestCase):
    def test_accessoires_rejetes(self):
        for titre in (
            "Coque iPhone 13",
            "Étui iPhone 12",
            "Verre trempé iPhone 14",
            "Boîte vide iPhone 13",
            "Boîte seule iPhone 15",
            "Écran seul iPhone 13",
            "Batterie seule iPhone 12",
            "Châssis seul iPhone 14",
            "Caméra seule iPhone 11",
            "Nappe iPhone 13",
        ):
            with self.subTest(titre=titre):
                self.assertIn("accessoire", red_flags(titre))

    def test_blocages_et_vol(self):
        cas = {
            "iPhone 13 iCloud bloqué": "icloud",
            "iPhone 12 verrouillage d'activation": "activation",
            "iPhone 14 compte Apple bloqué": "compte_apple",
            "iPhone 11 bloqué opérateur simlock": "simlock",
            "iPhone 15 IMEI blacklist liste noire": "blacklist",
            "iPhone 13 volé": "vole",
            "iPhone 12 trouvé dans la rue": "vole",
            "iPhone 14 code oublié": "code_oublie",
            "iPhone 15 MDM supervisé": "mdm",
        }
        for titre, flag in cas.items():
            with self.subTest(titre=titre):
                self.assertIn(flag, red_flags(titre + " 128Go"))

    def test_degats_fatals(self):
        cas = {
            "iPhone 13 carte mère HS": "carte_mere",
            "iPhone 12 bootloop": "bootloop",
            "iPhone 14 logo Apple en boucle": "bootloop",
            "iPhone 11 ne s'allume plus": "ne_demarre_plus",
            "iPhone 15 ne démarre plus": "ne_demarre_plus",
            "iPhone 13 oxydé tombé dans l'eau": "oxyde",
            "iPhone 12 dégât des eaux": "oxyde",
            "iPhone 14 court-circuit": "court_circuit",
            "iPhone 13 clone copie réplique": "clone",
            "iPhone 15 factice dummy": "clone",
        }
        for titre, flag in cas.items():
            with self.subTest(titre=titre):
                self.assertTrue(red_flags(titre + " 128Go"), titre)


class FiltreNegationsEtDefauts(unittest.TestCase):
    def test_negations_jamais_faux_positif(self):
        phrases = (
            "iPhone 13 128Go pas bloqué iCloud batterie 92% Face ID OK",
            "iPhone 13 128Go sans iCloud, iCloud débloqué, tout fonctionne",
            "iPhone 14 128Go pas fissuré, sans rayure, Face ID fonctionnel",
            "iPhone 12 128Go batterie neuve, aucun défaut, écran intact",
        )
        for texte in phrases:
            with self.subTest(texte=texte):
                self.assertEqual(red_flags(texte), [])
                self.assertEqual(defauts_reparables(texte), [])

    def test_defauts_reparables(self):
        cas = {
            "batterie 76%": "batterie_faible",
            "batterie à changer": "batterie_faible",
            "batterie service": "batterie_faible",
            "autonomie faible": "batterie_faible",
            "écran cassé": "ecran_casse",
            "vitre cassée": "ecran_casse",
            "tactile HS": "ecran_casse",
            "ligne verte": "ecran_casse",
            "tache noire": "ecran_casse",
            "pixel mort": "ecran_casse",
            "vitre arrière cassée": "dos_casse",
            "dos cassé": "dos_casse",
            "back glass fissuré": "dos_casse",
            "Face ID HS": "face_id_hs",
            "Face ID ne fonctionne plus": "face_id_hs",
            "Face ID indisponible": "face_id_hs",
            "caméra HS": "camera_hs",
            "appareil photo flou": "camera_hs",
            "lentille cassée": "camera_hs",
            "micro HS": "micro_hp_hs",
            "haut-parleur HS": "micro_hp_hs",
            "port de charge HS": "connecteur_charge",
            "ne charge plus": "connecteur_charge",
            "écran changé pièce inconnue": "ecran_non_officiel",
            "True Tone absent": "ecran_non_officiel",
            "écran LCD": "ecran_non_officiel",
            "rayures profondes": "cosmetique",
            "châssis abîmé": "cosmetique",
            "pour pièces": "pour_pieces",
            "en l'état": "pour_pieces",
            "non testé": "pour_pieces",
            "vendu HS": "pour_pieces",
        }
        for texte, defaut in cas.items():
            with self.subTest(texte=texte):
                self.assertIn(defaut, defauts_reparables("iPhone 13 128Go " + texte))

    def test_pas_fissure_ni_face_id_ok(self):
        self.assertNotIn("ecran_casse", defauts_reparables("iPhone 13 pas fissuré écran ok"))
        self.assertNotIn("face_id_hs", defauts_reparables("Face ID OK Face ID fonctionnel"))


class FiltreMargeEtVague(unittest.TestCase):
    def test_couts_reparation_et_roi(self):
        cout13, _ = cout_reparation("iPhone 13", ["ecran_casse"])
        cout14, _ = cout_reparation("iPhone 14", ["ecran_casse"])
        batt, _ = cout_reparation("iPhone 13", ["batterie_faible"])
        dos, _ = cout_reparation("iPhone 13", ["dos_casse"])
        # Grille unique couts_reparation.py : écran 13 = 72, écran 14 = 86, batterie 13 = 30, dos 13 = 36.
        self.assertEqual(cout13, 72.0)
        self.assertEqual(cout14, 86.0)
        self.assertEqual(batt, 30.0)
        self.assertEqual(dos, 36.0)
        fiche = analyser_iphone(
            "iPhone 13 128Go",
            "Écran cassé, le reste fonctionne, batterie 88%",
            prix=90,
            port=4,
            protection=1,
        )
        self.assertEqual(fiche["modele"], "iPhone 13")
        self.assertIn("ecran_casse", fiche["defauts"])
        self.assertGreater(fiche["prix_revente"], 0)
        self.assertEqual(
            fiche["marge_nette"],
            round(fiche["prix_revente"] - (90 + 4 + 1 + fiche["cout_reparation"]), 2),
        )
        self.assertGreater(prix_revente("iPhone 13", 256), prix_revente("iPhone 13", 128))

    def test_description_vague(self):
        self.assertTrue(description_vague("iPhone 13", "bon état"))
        self.assertTrue(description_vague("iPhone 13", "voir photos"))
        self.assertTrue(description_vague("iPhone 13", "RAS"))
        self.assertTrue(description_vague("iPhone 13 128Go", "ok"))
        self.assertFalse(
            description_vague(
                "iPhone 13 128Go",
                "Batterie 91%, Face ID OK, aucun défaut, écran intact, tout fonctionne",
            )
        )

    def test_score_chute_si_red_flag(self):
        propre = analyser_iphone(
            "iPhone 13 128Go",
            "Batterie 91%, Face ID OK, aucun défaut, écran intact, tout fonctionne",
            prix=120,
        )
        piege = analyser_iphone("iPhone 13 128Go", "iCloud bloqué, voir photos", prix=40)
        self.assertGreaterEqual(propre["score_confiance"], 70)
        self.assertLess(piege["score_confiance"], propre["score_confiance"])
        self.assertTrue(piege["red_flags"])


class MoteurRegles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_init_ddr5_seulement(self):
        regs = R.lister_regles(self.root)
        ids = {r["id"] for r in regs}
        self.assertEqual(ids, {"ddr5-16go-pepite", "ddr5-16go-autobuy", "ddr5-32go-pepite"})
        self.assertTrue(all(r["actif"] and r["mode"] == "autobuy" for r in regs))
        self.assertIn("iphone13-propre", R.PRESETS_AUTOCOP)
        self.assertTrue((self.root / "regles_autocop.json").exists())

    def test_backup_atomique(self):
        R.charger(self.root)
        R.activer_preset(self.root, "iphone13-propre", actif=False)
        self.assertTrue((self.root / "regles_autocop.json.bak").exists())

    def test_preset_1_clic_iphone(self):
        r = R.activer_preset(self.root, "iphone13-ecran", actif=True)
        self.assertEqual(r["id"], "iphone13-ecran")
        self.assertTrue(R.trouver(self.root, "iphone13-ecran")["actif"])

    def test_red_flag_jamais_autocop(self):
        R.activer_preset(self.root, "iphone13-propre", actif=True, mode="autobuy")
        dec = R.evaluer_annonce_regles(
            iphone(description="iCloud bloqué, 128Go"),
            R.lister_regles(self.root),
        )
        self.assertEqual(dec.decision, "rejet")
        self.assertTrue(dec.red_flags)

    def test_propre_peut_matcher(self):
        R.activer_preset(self.root, "iphone13-propre", actif=True, mode="autobuy")
        # Le preset propre exige 0 défaut et marge ; prix 120, revente 190.
        dec = R.evaluer_annonce_regles(iphone(prix="120"), R.lister_regles(self.root))
        self.assertIn(dec.decision, ("autobuy", "autocop", "surveillance"))
        self.assertIsNotNone(dec.regle)

    def test_downgrade_description_vague(self):
        with self.assertRaises(ValueError) as ctx:
            R.activer_preset(self.root, "iphone13-propre", actif=True, mode="autocop")
        self.assertIn("DDR5", str(ctx.exception))
        R.activer_preset(self.root, "iphone13-propre", actif=True, mode="autobuy")
        # Désactive DDR5 pour isoler la règle iPhone.
        for r in R.lister_regles(self.root):
            if r["niche"] == "ddr5":
                r["actif"] = False
                R.upsert(self.root, r)
        dec = R.evaluer_annonce_regles(
            iphone(description="bon état", prix="120"),
            R.lister_regles(self.root),
        )
        self.assertEqual(dec.decision, "autobuy")
        self.assertTrue(dec.vague)
        self.assertNotEqual(dec.decision, "autocop")

    def test_batterie_preset(self):
        R.activer_preset(self.root, "iphone13-batterie", actif=True)
        for r in R.lister_regles(self.root):
            if r["id"] != "iphone13-batterie":
                r["actif"] = False
                R.upsert(self.root, r)
        dec = R.evaluer_annonce_regles(
            iphone(
                description="Batterie 76%, le reste fonctionne parfaitement, Face ID OK, écran intact",
                prix="110",
            ),
            R.lister_regles(self.root),
        )
        self.assertIn("batterie_faible", dec.defauts)
        self.assertEqual(dec.decision, "autobuy")
        self.assertGreaterEqual(dec.cout_reparation, 25)

    def test_ecran_interdit_sur_propre(self):
        R.activer_preset(self.root, "iphone13-propre", actif=True, mode="autobuy")
        for r in R.lister_regles(self.root):
            if r["id"] != "iphone13-propre":
                r["actif"] = False
                R.upsert(self.root, r)
        dec = R.evaluer_annonce_regles(
            iphone(description="Écran cassé, batterie 90%, Face ID OK, le reste fonctionne", prix="80"),
            R.lister_regles(self.root),
        )
        self.assertEqual(dec.decision, "rejet")

    def test_ddr5_regles(self):
        dec = R.evaluer_annonce_regles(
            dict(titre="RAM DDR5 16 Go SO-DIMM", description="Fonctionne parfaitement", prix="32.00", go=16, vendeur="alice_fiable", note_vendeur=4.9, nb_avis=80, nb_ventes=120, anciennete_jours=800),
            R.lister_regles(self.root),
        )
        self.assertEqual(dec.decision, "autobuy")
        self.assertTrue(dec.regle["id"].startswith("ddr5-16go"))

    def test_ddr5_32go(self):
        dec = R.evaluer_annonce_regles(
            dict(titre="Kit DDR5 32 Go DIMM", description="2x16 Go testé", prix="48.00", go=32, vendeur="alice_fiable", note_vendeur=4.9, nb_avis=80, nb_ventes=120, anciennete_jours=800),
            R.lister_regles(self.root),
        )
        self.assertIn(dec.decision, ("autobuy", "rejet"))
        if dec.regle:
            self.assertIn("32", dec.regle["id"] + str(dec.stockage_go))

    def test_quota_et_budget_regle(self):
        regs = R.lister_regles(self.root)
        compteurs = {"jour": "x", "par_regle": {"ddr5-16go-pepite": {"achats": 2, "depense": 50.0}}}
        # Force uniquement la pépite 16 Go.
        for r in regs:
            r["actif"] = r["id"] == "ddr5-16go-pepite"
            R.upsert(self.root, r)
        dec = R.evaluer_annonce_regles(
            dict(titre="RAM DDR5 16 Go", description="Fonctionne parfaitement nickel", prix="30.00", go=16),
            R.lister_regles(self.root),
            compteurs,
        )
        self.assertEqual(dec.decision, "rejet")

    def test_crud_regle_custom(self):
        cree = R.upsert(
            self.root,
            dict(nom="Veille 14", niche="iphone", mode="surveillance", modeles=["iPhone 14"], prix_max_article=200),
        )
        self.assertTrue(cree["id"])
        R.supprimer(self.root, cree["id"])
        self.assertIsNone(R.trouver(self.root, cree["id"]))

    def test_priorite_pepite_avant_autobuy(self):
        dec = R.evaluer_annonce_regles(
            dict(titre="DDR5 16Go DIMM", description="Fonctionne parfaitement, testée", prix="30.00", go=16, vendeur="alice_fiable", note_vendeur=4.9, nb_avis=80, nb_ventes=120, anciennete_jours=800),
            R.lister_regles(self.root),
        )
        self.assertEqual(dec.regle["id"], "ddr5-16go-pepite")


class CommandesDiscord(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        R.charger(self.root)

    def test_lister_preset_prix_mode(self):
        texte, _ = traiter_commande(self.root, "autocop lister")
        self.assertIn("ddr5-16go", texte)
        texte, _ = traiter_commande(self.root, "autocop preset iphone13-ecran")
        self.assertIn("iphone13-ecran", texte)
        texte, _ = traiter_commande(self.root, "autocop prix iphone13-ecran 85 99")
        self.assertIn("mis à jour", texte)
        self.assertEqual(R.trouver(self.root, "iphone13-ecran")["prix_max_article"], 85)
        texte, _ = traiter_commande(self.root, "autocop mode ddr5-16go-autobuy surveillance")
        self.assertIn("surveillance", texte)
        traiter_commande(self.root, "autocop desactiver ddr5-32go-pepite")
        self.assertFalse(R.trouver(self.root, "ddr5-32go-pepite")["actif"])
        traiter_commande(self.root, "autocop activer ddr5-32go-pepite")
        self.assertTrue(R.trouver(self.root, "ddr5-32go-pepite")["actif"])
        traiter_commande(self.root, "autocop ajouter Veille perso")
        self.assertTrue(any(r["nom"] == "Veille perso" for r in R.lister_regles(self.root)))

    def test_simuler_embed(self):
        R.activer_preset(self.root, "iphone13-ecran", actif=True)
        texte, embed = simuler(
            self.root,
            "80",
            "iPhone 13 128Go",
            "Écran cassé, batterie 90%, Face ID OK, le reste fonctionne correctement",
        )
        self.assertIn("Verdict", texte)
        self.assertTrue(embed.title.startswith("Simulateur"))
        texte, _ = traiter_commande(
            self.root,
            "autocop simuler 80 iPhone 13 128Go | Écran cassé batterie 90% Face ID OK fonctionne",
        )
        self.assertIn("Verdict", texte)

    def test_supprimer(self):
        traiter_commande(self.root, "autocop preset iphone14-batterie")
        texte, _ = traiter_commande(self.root, "autocop supprimer iphone14-batterie")
        self.assertIn("supprimée", texte)
        self.assertIsNone(R.trouver(self.root, "iphone14-batterie"))


class ApiCrmAutocop(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.httpd = Serveur(("127.0.0.1", 0), Handler)
        self.httpd.origin = f"http://127.0.0.1:{self.httpd.server_port}"
        self.httpd.instance = "test"
        self.httpd.root = self.root
        self.httpd.cfg = dict(config(), port=self.httpd.server_port)
        self.httpd.worker = SimpleNamespace(is_alive=lambda: True)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)

    def _stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def _req(self, method, path, body=None):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        headers = {"Host": f"127.0.0.1:{self.httpd.server_port}"}
        payload = None
        if body is not None:
            payload = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if method != "GET":
            headers["Origin"] = self.httpd.origin
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data

    def test_routes_legacy_inchangees(self):
        code, body = self._req("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn(b"R\xc3\xa8gles Autocop", body)
        self.assertNotIn(b"<a ", body.split(b"tab-export")[0])
        code, body = self._req("GET", "/etat/0")
        self.assertEqual(code, 200)
        self.assertIn("alive", json.loads(body))

    def test_api_regles_presets_simuler(self):
        code, body = self._req("GET", "/api/autocop/regles")
        self.assertEqual(code, 200)
        snap = json.loads(body)
        self.assertTrue(snap["regles"])
        self.assertTrue(any(p["id"] == "iphone13-propre" for p in snap["presets"]))
        self.assertIn("stats", snap)
        code, body = self._req("POST", "/api/autocop/presets/iphone13-ecran", {"actif": True})
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["id"], "iphone13-ecran")
        code, body = self._req(
            "POST",
            "/api/autocop/regles",
            dict(id="custom-1", nom="Custom", niche="custom", mode="surveillance", actif=True),
        )
        self.assertEqual(code, 201)
        code, body = self._req(
            "POST",
            "/api/autocop/simuler",
            dict(
                prix="80",
                titre="iPhone 13 128Go",
                description="Écran cassé, batterie 90%, Face ID OK, tout le reste fonctionne bien",
                avis_vendeur=20,
                note_vendeur=4.9,
            ),
        )
        self.assertEqual(code, 200)
        sim = json.loads(body)
        self.assertIn(sim["decision"], ("autobuy", "autocop", "surveillance", "rejet"))
        self.assertIn("score_confiance", sim)
        code, body = self._req("DELETE", "/api/autocop/regles/custom-1")
        self.assertTrue(json.loads(body)["deleted"])
        code, body = self._req("GET", "/api/crm/overview")
        self.assertEqual(code, 200)
        code, body = self._req("POST", "/stop", {})
        self.assertTrue(json.loads(body)["stop"])

    def test_simuler_red_flag_api(self):
        code, body = self._req(
            "POST",
            "/api/autocop/simuler",
            dict(prix="40", titre="iPhone 13 128Go", description="iCloud bloqué, ne s'allume plus"),
        )
        sim = json.loads(body)
        self.assertEqual(sim["decision"], "rejet")
        self.assertTrue(sim["red_flags"])


class PresetsEtPause(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_tous_les_presets_catalogue(self):
        attendus = {
            "iphone13-propre",
            "iphone13-batterie",
            "iphone13-ecran",
            "iphone13-mini-propre",
            "iphone14-propre",
            "iphone14-batterie",
            "iphone14-ecran",
            "iphone12-reparer",
            "iphone15-reparer",
            "ddr5-16go-pepite",
            "ddr5-16go-autobuy",
            "ddr5-32go-pepite",
        }
        self.assertEqual(set(R.PRESETS_AUTOCOP), attendus)

    def test_presets_iphone_inactifs_par_defaut(self):
        ids = {r["id"] for r in R.lister_regles(self.root)}
        self.assertNotIn("iphone13-propre", ids)
        self.assertNotIn("iphone14-propre", ids)

    def test_pause_urgence(self):
        self.assertFalse(R.charger(self.root).get("pause_urgence"))
        R.pause_urgence(self.root, True)
        self.assertTrue(R.charger(self.root)["pause_urgence"])
        item = R.enrichir_annonce(self.root, dict(titre="DDR5 16Go", description="ok", prix=3000))
        self.assertEqual(item.get("decision_regle"), "surveillance")

    def test_iphone12_reparer_preset(self):
        R.activer_preset(self.root, "iphone12-reparer", actif=True)
        for r in R.lister_regles(self.root):
            if r["id"] != "iphone12-reparer":
                r["actif"] = False
                R.upsert(self.root, r)
        dec = R.evaluer_annonce_regles(
            dict(
                titre="iPhone 12 64Go",
                description="Écran cassé, batterie 85%, Face ID OK, le téléphone s'allume et fonctionne",
                prix="55",
                vendeur="alice_fiable",
                note_vendeur=4.9,
                nb_avis=80,
                nb_ventes=120,
                anciennete_jours=800,
            ),
            R.lister_regles(self.root),
        )
        # Écran iPhone 12 = 64 € (grille unique) : à 55 € la marge passe sous le minimum, donc rejet.
        self.assertEqual(dec.decision, "rejet")
        self.assertIn("ecran_casse", dec.defauts)
        # Le preset accepte toujours un iPhone 12 à réparer quand le prix laisse la marge.
        dec_ok = R.evaluer_annonce_regles(
            dict(
                titre="iPhone 12 64Go",
                description="Écran cassé, batterie 85%, Face ID OK, le téléphone s'allume et fonctionne",
                prix="45",
                vendeur="alice_fiable",
                note_vendeur=4.9,
                nb_avis=80,
                nb_ventes=120,
                anciennete_jours=800,
            ),
            R.lister_regles(self.root),
        )
        self.assertEqual(dec_ok.decision, "autobuy")
        self.assertIn("ecran_casse", dec_ok.defauts)

    def test_iphone15_reparer_preset(self):
        R.activer_preset(self.root, "iphone15-reparer", actif=True)
        r = R.trouver(self.root, "iphone15-reparer")
        self.assertEqual(r["mode"], "autobuy")
        self.assertIn("iPhone 15", r["modeles"])

    def test_iphone13_mini_et_14_plus(self):
        self.assertEqual(detecter_modele("iPhone 13 mini 128Go"), "iPhone 13 mini")
        self.assertEqual(detecter_modele("iPhone 14 Plus 256Go"), "iPhone 14 Plus")
        self.assertEqual(detecter_stockage("iPhone 14 Plus 256Go"), 256)

    def test_decision_complete_champs(self):
        dec = R.evaluer_annonce_regles(
            dict(titre="DDR5 16 Go", description="Fonctionne parfaitement testée vendeur", prix="31", go=16),
            R.lister_regles(self.root),
        )
        d = dec.to_dict()
        for cle in (
            "decision",
            "regle",
            "defauts",
            "red_flags",
            "score_confiance",
            "cout_reparation",
            "marge_nette",
            "roi_pct",
            "raison_downgrade",
            "explications",
        ):
            self.assertIn(cle, d)

    def test_snapshot_stats(self):
        snap = R.snapshot(self.root)
        self.assertIn("presets", snap)
        self.assertIn("stats", snap)
        R.noter_achat_regle(self.root, "ddr5-16go-pepite", 30)
        self.assertEqual(R.stats_jour(self.root)["par_regle"]["ddr5-16go-pepite"]["achats"], 1)

    def test_mode_inconnu_refuse(self):
        with self.assertRaises(ValueError):
            R.valider_regle(dict(nom="x", mode="pirate"))

    def test_prix_trop_haut_ddr5(self):
        dec = R.evaluer_annonce_regles(
            dict(titre="DDR5 16 Go", description="Fonctionne parfaitement", prix="90", go=16),
            R.lister_regles(self.root),
        )
        self.assertEqual(dec.decision, "rejet")


def _interaction(uid=1):
    reponse = NS(
        defer=AsyncMock(),
        send_message=AsyncMock(),
        send_modal=AsyncMock(),
        edit_message=AsyncMock(),
    )
    reponse.is_done = lambda: False
    return NS(
        user=NS(id=uid),
        data={},
        response=reponse,
        followup=NS(send=AsyncMock()),
        guild=NS(id=1),
    )


class FormulairesDiscord(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        R.charger(self.root)
        self.salon = SalonAutocop(self.root, 1, {}, None, lambda *_: True)

    def test_select_multi_presets(self):
        vue = PanneauAutocop(self.salon)
        selects = [c for c in vue.children if isinstance(c, discord.ui.Select)]
        self.assertGreaterEqual(len(selects), 1)
        presets = next(s for s in selects if s.custom_id == "autocop:presets")
        self.assertEqual(presets.placeholder, "Presets 1-clic (iPhone 11–15 / RAM DDR5)")
        self.assertGreaterEqual(presets.max_values, 2)
        self.assertEqual(presets.min_values, 0)
        self.assertGreaterEqual(len(presets.options), 12)
        ids = {o.value for o in presets.options}
        self.assertIn("iphone13-propre", ids)
        self.assertIn("ddr5-16go-pepite", ids)

    def test_boutons_ouvrent_modales(self):
        vue = PanneauAutocop(self.salon)
        labels = [c.label for c in vue.children if isinstance(c, discord.ui.Button)]
        self.assertIn("Configurer une règle", labels)
        self.assertIn("Tester une annonce (Simulateur)", labels)
        self.assertIn("Voir mes règles", labels)
        self.assertIn("Pause d'urgence Autocop", labels)
        self.assertIn("Créer / éditer une règle (Formulaire)", labels)
        i = _interaction()
        bouton_guide = next(c for c in vue.children if getattr(c, "custom_id", "") == "autocop:form-guide")
        asyncio.run(bouton_guide.callback(i))
        i.response.send_message.assert_awaited()
        vue_form = i.response.send_message.call_args.kwargs.get("view")
        self.assertIsInstance(vue_form, FormulaireAutocopView)
        i_regle = _interaction()
        bouton_regle = next(c for c in vue.children if getattr(c, "custom_id", "") == "autocop:form-regle")
        asyncio.run(bouton_regle.callback(i_regle))
        i_regle.response.send_modal.assert_awaited()
        modal = i_regle.response.send_modal.call_args.args[0]
        self.assertIsInstance(modal, ModalRegle)
        i2 = _interaction()
        bouton_sim = next(c for c in vue.children if getattr(c, "custom_id", "") == "autocop:form-sim")
        asyncio.run(bouton_sim.callback(i2))
        self.assertIsInstance(i2.response.send_modal.call_args.args[0], ModalSimulateur)

    def test_modal_regle_champs(self):
        modal = ModalRegle(self.salon, mode="surveillance")
        champs = [modal.identite, modal.modeles, modal.prix, modal.defauts, modal.marge]
        labels = [c.label for c in champs]
        self.assertIn("Nom ou identifiant", labels)
        self.assertIn("Modèles (virgules)", labels)
        self.assertIn("Prix max article / livré", labels)
        self.assertIn("Défauts autorisés", labels)
        self.assertIn("Marge min (€)", labels)
        self.assertLessEqual(len(modal.title), 45)
        self.assertTrue(all(len(c.label) <= 45 for c in champs))

    def test_modal_simulateur_champs(self):
        modal = ModalSimulateur(self.salon)
        labels = [modal.titre_annonce.label, modal.description.label, modal.prix.label]
        self.assertEqual(labels, ["Titre", "Description", "Prix (€)"])
        self.assertEqual(modal.title, "Tester une annonce")

    def test_selection_multiple_active_et_desactive(self):
        appliquer_selection_presets(self.root, ["iphone13-ecran", "iphone14-batterie", "ddr5-16go-autobuy"])
        self.assertTrue(R.trouver(self.root, "iphone13-ecran")["actif"])
        self.assertTrue(R.trouver(self.root, "iphone14-batterie")["actif"])
        self.assertFalse(R.trouver(self.root, "ddr5-16go-pepite")["actif"])
        appliquer_selection_presets(self.root, ["ddr5-16go-pepite"])
        self.assertTrue(R.trouver(self.root, "ddr5-16go-pepite")["actif"])
        self.assertFalse(R.trouver(self.root, "iphone13-ecran")["actif"])

    def test_formulaire_cree_puis_edite(self):
        cree = enregistrer_formulaire_regle(
            self.root,
            "iPhone 13 écran",
            "iPhone 13",
            "90 / 105",
            "ecran_casse, cosmetique",
            "25",
            mode="autobuy",
        )
        self.assertEqual(cree["prix_max_article"], 90)
        self.assertEqual(cree["prix_max_livre"], 105)
        self.assertIn("ecran_casse", cree["defauts_autorises"])
        self.assertEqual(cree["marge_min_euros"], 25)
        edit = enregistrer_formulaire_regle(
            self.root,
            cree["id"],
            "iPhone 13",
            "80 / 95",
            "ecran_casse",
            "30",
            mode="surveillance",
        )
        self.assertEqual(edit["prix_max_article"], 80)
        self.assertEqual(edit["mode"], "surveillance")

    def test_modal_regle_submit(self):
        modal = ModalRegle(self.salon, mode="autobuy")
        modal.identite._value = "Veille 14"
        modal.modeles._value = "iPhone 14"
        modal.prix._value = "150 / 165"
        modal.defauts._value = "batterie_faible"
        modal.marge._value = "20"
        i = _interaction()
        asyncio.run(modal.on_submit(i))
        i.response.send_message.assert_awaited()
        args, kwargs = i.response.send_message.call_args
        self.assertIn("enregistrée", args[0] if args else kwargs.get("content", ""))
        self.assertIsInstance(kwargs.get("view"), VueModeRegle)
        self.assertTrue(any(r["nom"] == "Veille 14" for r in R.lister_regles(self.root)))

    def test_modal_simulateur_submit_embed(self):
        R.activer_preset(self.root, "iphone13-ecran", actif=True)
        modal = ModalSimulateur(self.salon)
        modal.titre_annonce._value = "iPhone 13 128Go"
        modal.description._value = "Écran cassé, batterie 90%, Face ID OK, le reste fonctionne correctement"
        modal.prix._value = "80"
        i = _interaction()
        asyncio.run(modal.on_submit(i))
        kwargs = i.response.send_message.call_args.kwargs
        self.assertIn("Verdict", i.response.send_message.call_args.args[0])
        embed = kwargs.get("embed")
        self.assertIsNotNone(embed)
        self.assertTrue(embed.title.startswith("Simulateur"))
        noms = [f.name for f in embed.fields]
        self.assertIn("Score anti-arnaque", noms)
        self.assertIn("Marge nette", noms)
        self.assertIn("Red flags", noms)

    def test_intrus_refuse_formulaire(self):
        vue = PanneauAutocop(self.salon)
        i = _interaction(uid=99)
        bouton = next(c for c in vue.children if getattr(c, "custom_id", "") == "autocop:form-regle")
        asyncio.run(bouton.callback(i))
        i.response.send_modal.assert_not_called()
        i.response.send_message.assert_awaited()


class PrixMaxConseille(unittest.TestCase):
    def test_iphone13_batterie_exemple(self):
        calc = R.calculer_prix_max_conseille("iphone", ["iPhone 13"], ["batterie_faible"])
        # 310 − 30 (batterie iPhone 13) − 95 = 185.
        self.assertEqual(calc["prix_max"], 185.0)
        self.assertEqual(calc["revente"], 310.0)
        self.assertEqual(calc["cout_reparation"], 30.0)
        self.assertEqual(calc["marge_cible"], 95.0)
        self.assertIn("iPhone 13 (batterie à changer)", calc["explication"])
        self.assertIn("revente ~310 €", calc["explication"])
        self.assertIn("pièce ~30 €", calc["explication"])
        self.assertIn("marge cible 95 €", calc["explication"])
        self.assertIn("prix max conseillé : 185 €", calc["explication"])
        self.assertEqual(calc["prix_max_agressif"], 157.25)

    def test_ddr5_16go_38(self):
        calc = R.calculer_prix_max_conseille("ddr5", ["DDR5 16 Go"], [])
        self.assertEqual(calc["prix_max"], 38.0)
        self.assertIn("38 €", calc["explication"])

    def test_plusieurs_modeles_prend_le_plus_prudent(self):
        calc = R.calculer_prix_max_conseille(
            "iphone", ["iPhone 13", "iPhone 11"], ["batterie_faible"]
        )
        seul11 = R.calculer_prix_max_conseille("iphone", ["iPhone 11"], ["batterie_faible"])
        self.assertEqual(calc["prix_max"], seul11["prix_max"])
        self.assertLess(calc["prix_max"], 190.0)

    def test_les_deux_niches(self):
        calc = R.calculer_prix_max_conseille(
            "les-deux", ["iPhone 13", "16"], ["batterie_faible"]
        )
        self.assertIn("iphone", calc["par_niche"])
        self.assertIn("ddr5", calc["par_niche"])
        self.assertEqual(calc["par_niche"]["iphone"]["prix_max"], 185.0)
        self.assertEqual(calc["par_niche"]["ddr5"]["prix_max"], 38.0)
        self.assertEqual(calc["prix_max"], 38.0)

    def test_zero_defaut_sans_piece(self):
        calc = R.calculer_prix_max_conseille("iphone", ["iPhone 13"], ["zero"])
        self.assertEqual(calc["cout_reparation"], 0.0)
        self.assertEqual(calc["prix_max"], 215.0)
        self.assertTrue(calc["zero_defaut"])


class FormulaireGuide(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        R.charger(self.root)
        self.salon = SalonAutocop(self.root, 1, {}, None, lambda *_: True)

    def _vue(self):
        return FormulaireAutocopView(self.salon, EtatFormulaire())

    def test_etape1_select_produit(self):
        vue = self._vue()
        selects = [c for c in vue.children if isinstance(c, discord.ui.Select)]
        self.assertEqual(len(selects), 1)
        self.assertEqual(selects[0].placeholder, "Étape 1 — Produit")
        labels = {o.label for o in selects[0].options}
        self.assertEqual(labels, {"iPhone", "RAM DDR5", "Les deux (iPhone + RAM)"})
        self.assertIn("Étape 1/5", vue.embed().title)

    def test_etape2_iphone_modeles_et_stockage(self):
        vue = self._vue()
        vue.appliquer_produit("iphone")
        vue = FormulaireAutocopView(self.salon, vue.etat)
        select = next(c for c in vue.children if isinstance(c, discord.ui.Select))
        labels = [o.label for o in select.options]
        for attendu in (
            "iPhone 11",
            "iPhone 11 Pro/Max",
            "iPhone 12 mini",
            "iPhone 13 Pro/Max",
            "iPhone 14 Plus",
            "iPhone 15 Pro/Max",
            "64 Go min",
            "128 Go min",
            "256 Go min",
        ):
            self.assertIn(attendu, labels)
        self.assertGreaterEqual(select.max_values, 2)
        self.assertLessEqual(len(select.options), 25)

    def test_etape2_ram_et_les_deux(self):
        vue = self._vue()
        vue.appliquer_produit("ddr5")
        vue = FormulaireAutocopView(self.salon, vue.etat)
        labels = [o.label for o in next(c for c in vue.children if isinstance(c, discord.ui.Select)).options]
        self.assertEqual(labels, ["DDR5 16 Go", "DDR5 32 Go", "DIMM", "SO-DIMM"])
        vue2 = self._vue()
        vue2.appliquer_produit("les-deux")
        vue2 = FormulaireAutocopView(self.salon, vue2.etat)
        labels2 = [o.label for o in next(c for c in vue2.children if isinstance(c, discord.ui.Select)).options]
        self.assertIn("iPhone 13", labels2)
        self.assertIn("DDR5 16 Go", labels2)
        self.assertLessEqual(len(labels2), 25)

    def test_etape3_defauts_et_rappel_red_flags(self):
        vue = self._vue()
        vue.appliquer_produit("iphone")
        vue.appliquer_modeles(["iphone-13", "stock-128"])
        self.assertEqual(vue.etat.etape, 3)
        vue = FormulaireAutocopView(self.salon, vue.etat)
        labels = [o.label for o in next(c for c in vue.children if isinstance(c, discord.ui.Select)).options]
        self.assertIn("0 défaut (Propre + garde-fou anti-vague)", labels)
        self.assertIn("Batterie à changer (< 80% / service)", labels)
        self.assertIn("Écran cassé / fissuré", labels)
        self.assertIn("Vitre arrière cassée", labels)
        self.assertIn("Caméra / micro / connecteur", labels)
        self.assertIn("Cosmétique / rayures", labels)
        self.assertIn(RAPPEL_RED_FLAGS, vue.embed().description)
        self.assertIn("iCloud", vue.embed().description)
        self.assertIn("simlock", vue.embed().description)

    def test_ram_saute_etape_defauts(self):
        vue = self._vue()
        vue.appliquer_produit("ddr5")
        vue.appliquer_modeles(["ddr5-16", "sodimm"])
        self.assertEqual(vue.etat.etape, 4)
        self.assertEqual(vue.etat.capacites_ram, ["16"])
        self.assertEqual(vue.etat.formats_ram, ["SO-DIMM"])

    def test_etape4_boutons_prix(self):
        vue = self._vue()
        vue.appliquer_produit("iphone")
        vue.appliquer_modeles(["iphone-13"])
        vue.appliquer_defauts(["batterie_faible"])
        vue = FormulaireAutocopView(self.salon, vue.etat)
        labels = [c.label for c in vue.children if isinstance(c, discord.ui.Button)]
        self.assertTrue(any(l.startswith("✅ Utiliser le prix max conseillé") for l in labels))
        self.assertTrue(any("185" in l for l in labels))
        self.assertTrue(any(l.startswith("⚡ Mode agressif") for l in labels))
        self.assertIn("✏️ Choisir mon propre prix max", labels)
        self.assertIn("revente ~310 €", vue.embed().description)
        i = _interaction()
        bouton = next(c for c in vue.children if getattr(c, "label", "") == "✏️ Choisir mon propre prix max")
        asyncio.run(bouton.callback(i))
        self.assertIsInstance(i.response.send_modal.call_args.args[0], ModalPrixLibre)

    def test_flux_iphone_prix_conseille_persiste(self):
        vue = self._vue()
        vue.appliquer_produit("iphone")
        vue.appliquer_modeles(["iphone-13", "stock-128"])
        vue.appliquer_defauts(["batterie_faible"])
        vue.appliquer_prix_conseille()
        vue.appliquer_mode("autobuy")
        recap = FormulaireAutocopView(self.salon, vue.etat).embed()
        noms = [f.name for f in recap.fields]
        for champ in ("Produit", "Modèles", "Défauts autorisés", "Prix max choisi", "Marge nette estimée", "Mode"):
            self.assertIn(champ, noms)
        crees = vue.enregistrer()
        self.assertEqual(crees[0]["id"], "guide-iphone")
        sauve = R.trouver(self.root, "guide-iphone")
        self.assertEqual(sauve["prix_max_article"], 185.0)
        self.assertEqual(sauve["modeles"], ["iPhone 13"])
        self.assertEqual(sauve["stockage_min_go"], 128)
        self.assertIn("batterie_faible", sauve["defauts_autorises"])
        self.assertTrue(sauve["actif"])
        brut = json.loads((self.root / "regles_autocop.json").read_text(encoding="utf-8"))
        self.assertTrue(any(r["id"] == "guide-iphone" for r in brut["regles"]))
        snap = R.snapshot(self.root)
        self.assertTrue(any(r["id"] == "guide-iphone" for r in snap["regles"]))

    def test_flux_ram_seule(self):
        vue = self._vue()
        vue.appliquer_produit("ddr5")
        vue.appliquer_modeles(["ddr5-16", "dimm"])
        vue.appliquer_prix_conseille()
        vue.appliquer_mode("surveillance")
        vue.enregistrer()
        sauve = R.trouver(self.root, "guide-ddr5")
        self.assertEqual(sauve["prix_max_article"], 38.0)
        self.assertEqual(sauve["modeles"], ["16"])
        self.assertEqual(sauve["formats"], ["DIMM"])
        self.assertEqual(sauve["mode"], "surveillance")
        self.assertIsNone(R.trouver(self.root, "guide-iphone"))

    def test_flux_les_deux(self):
        vue = self._vue()
        vue.appliquer_produit("les-deux")
        vue.appliquer_modeles(["iphone-13", "iphone-14", "ddr5-16", "ddr5-32", "sodimm"])
        vue.appliquer_defauts(["zero"])
        vue.appliquer_prix_conseille()
        vue.appliquer_mode("autobuy")
        crees = vue.enregistrer()
        ids = {r["id"] for r in crees}
        self.assertEqual(ids, {"guide-iphone", "guide-ddr5"})
        iphone = R.trouver(self.root, "guide-iphone")
        ddr = R.trouver(self.root, "guide-ddr5")
        self.assertTrue(iphone["exiger_zero_defaut"])
        self.assertEqual(iphone["prix_max_article"], 215.0)
        self.assertEqual(ddr["prix_max_article"], 38.0)
        self.assertEqual(set(ddr["modeles"]), {"16", "32"})
        self.assertIn("iPhone 14", iphone["modeles"])

    def test_flux_prix_libre_modal(self):
        vue = self._vue()
        vue.appliquer_produit("iphone")
        vue.appliquer_modeles(["iphone-13"])
        vue.appliquer_defauts(["ecran_casse"])
        modal = ModalPrixLibre(self.salon, vue)
        labels = [modal.article.label, modal.livre.label, modal.marge.label, modal.budget.label]
        self.assertEqual(
            labels,
            ["Prix max article (€)", "Prix max livré (€)", "Marge min (€)", "Budget jour (€)"],
        )
        self.assertLessEqual(len(modal.title), 45)
        vue.appliquer_prix_libre("120", "135", "40", "180")
        vue.appliquer_mode("autobuy")
        vue.enregistrer()
        sauve = R.trouver(self.root, "guide-iphone")
        self.assertEqual(sauve["prix_max_article"], 120.0)
        self.assertEqual(sauve["prix_max_livre"], 135.0)
        self.assertEqual(sauve["marge_min_euros"], 40.0)
        self.assertEqual(sauve["budget_jour_regle"], 180.0)
        self.assertIn("ecran_casse", sauve["defauts_autorises"])

    def test_mode_agressif(self):
        vue = self._vue()
        vue.appliquer_produit("iphone")
        vue.appliquer_modeles(["iphone-13"])
        vue.appliquer_defauts(["batterie_faible"])
        vue.appliquer_prix_agressif()
        # Mode agressif : 85 % de 185 = 157,25.
        self.assertEqual(vue.etat.prix_choisi, 157.25)
        vue.enregistrer()
        self.assertEqual(R.trouver(self.root, "guide-iphone")["prix_max_article"], 157.25)

    def test_mise_a_jour_formulaire(self):
        vue = self._vue()
        vue.appliquer_produit("iphone")
        vue.appliquer_modeles(["iphone-13"])
        vue.appliquer_defauts(["batterie_faible"])
        vue.appliquer_prix_conseille()
        vue.enregistrer()
        vue2 = self._vue()
        vue2.appliquer_produit("iphone")
        vue2.appliquer_modeles(["iphone-14"])
        vue2.appliquer_defauts(["zero"])
        vue2.appliquer_prix_conseille()
        vue2.enregistrer()
        sauve = R.trouver(self.root, "guide-iphone")
        self.assertEqual(sauve["modeles"], ["iPhone 14"])
        self.assertTrue(sauve["exiger_zero_defaut"])
        self.assertEqual(len([r for r in R.lister_regles(self.root) if r["id"] == "guide-iphone"]), 1)

    def test_boutons_enregistrer_presents(self):
        vue = self._vue()
        vue.appliquer_produit("iphone")
        vue.appliquer_modeles(["iphone-13"])
        vue.appliquer_defauts(["zero"])
        vue.appliquer_prix_conseille()
        vue = FormulaireAutocopView(self.salon, vue.etat)
        labels = [c.label for c in vue.children if isinstance(c, discord.ui.Button)]
        self.assertIn("Enregistrer & Activer", labels)
        self.assertIn("Enregistrer la règle", labels)
        select = next(c for c in vue.children if isinstance(c, discord.ui.Select))
        self.assertEqual({o.label for o in select.options}, {"Autobuy", "Autocop", "Surveillance"})


class SyncCommandesAutocop(unittest.IsolatedAsyncioTestCase):
    def test_delais_sync(self):
        self.assertEqual(DELAI_SYNC_AUTOCOP, 45)
        self.assertEqual(DELAI_RETRY_SYNC_AUTOCOP, 5)

    async def test_sync_retry_apres_timeout(self):
        appels = {"n": 0}

        async def sync(**_kw):
            appels["n"] += 1
            if appels["n"] == 1:
                raise TimeoutError
            return []

        tree = NS(sync=sync)
        ok = await synchroniser_commandes_autocop(tree, guild=NS(id=1), delai=1, retry=0)
        self.assertTrue(ok)
        self.assertEqual(appels["n"], 2)

    async def test_planifier_ne_bloque_pas(self):
        commence = asyncio.Event()
        fini = asyncio.Event()

        async def sync(**_kw):
            commence.set()
            await asyncio.sleep(0.4)
            fini.set()
            return []

        tree = NS(sync=sync)
        salon = NS(tache_sync=None)
        t0 = time.perf_counter()
        tache = planifier_sync_commandes(tree, NS(id=1), salon)
        elapsed = time.perf_counter() - t0
        self.assertLess(elapsed, 0.2)
        self.assertIs(salon.tache_sync, tache)
        self.assertFalse(tache.done())
        await asyncio.wait_for(commence.wait(), 1)
        self.assertFalse(fini.is_set())
        await asyncio.wait_for(tache, 2)
        self.assertTrue(fini.is_set())

    async def test_installer_ne_attend_pas_la_sync(self):
        import salon_autocop as SA

        lent = asyncio.Event()

        async def sync_lente(tree, guild, delai=45, retry=5):
            await lent.wait()
            return True

        guild = NS(
            id=1,
            text_channels=[],
            me=NS(guild_permissions=NS(manage_channels=False), id=1),
            owner_id=1,
        )
        client = discord.Client(intents=discord.Intents.none())
        salon = None
        with tempfile.TemporaryDirectory() as tmp:
            original = SA.synchroniser_commandes_autocop
            SA.synchroniser_commandes_autocop = sync_lente
            try:
                t0 = time.perf_counter()
                salon = await SA.installer(client, tmp, 1, {}, lambda *_: True, guild)
                elapsed = time.perf_counter() - t0
            finally:
                SA.synchroniser_commandes_autocop = original
                lent.set()
                if getattr(salon, "tache_sync", None):
                    salon.tache_sync.cancel()
                    try:
                        await salon.tache_sync
                    except (asyncio.CancelledError, Exception):
                        pass
        self.assertLess(elapsed, 0.5)
        self.assertIsNotNone(salon)

    async def test_sync_unifiee_revente_serveur_sans_blocage(self):
        from pathlib import Path as P

        source = P(__file__).resolve().parents[0].joinpath("discord_achat.py").read_text(encoding="utf-8")
        self.assertNotIn("wait_for(tree.sync", source)
        self.assertIn("planifier_sync_commandes", source)
        self.assertIn("enregistrer_revente", source)
        self.assertIn("enregistrer_serveur", source)
        commence = asyncio.Event()

        async def sync(**_kw):
            commence.set()
            await asyncio.sleep(0.3)
            return []

        tree = NS(sync=sync)
        t0 = time.perf_counter()
        tache = planifier_sync_commandes(tree, NS(id=1))
        self.assertLess(time.perf_counter() - t0, 0.2)
        await asyncio.wait_for(commence.wait(), 1)
        self.assertFalse(tache.done())
        await asyncio.wait_for(tache, 2)

    def test_salon_reglages_sync_arriere_plan(self):
        from pathlib import Path as P

        racine = P(__file__).resolve().parents[0]
        reglages_src = racine.joinpath("salon_reglages.py").read_text(encoding="utf-8")
        panneaux_src = racine.joinpath("service_panneaux.py").read_text(encoding="utf-8")
        self.assertNotIn("wait_for(tree.sync", reglages_src)
        self.assertIn("planifier_sync_commandes", panneaux_src)


class ConfigDefaut(unittest.TestCase):
    def test_config_securisee(self):
        cfg = config()
        self.assertTrue(cfg["dry_run"])
        self.assertEqual(cfg["source_annonces"], "dossier")
        self.assertFalse(cfg.get("autocop"))
        self.assertEqual(cfg.get("niches_actives"), ["ddr5"])


if __name__ == "__main__":
    unittest.main()
