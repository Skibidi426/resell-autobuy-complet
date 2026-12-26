"""Boucle Nuit #9 : guides de réparation, temps estimé et rentabilité horaire (€/h)."""
from __future__ import annotations

import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

import atelier_crm as A
import crm
import diagnostic_reparation as D
import guides_reparation as G
import radar_pepites as R
import recap_reparation as RR
import reparation_crm

RACINE = Path(__file__).resolve().parents[1]


class Guides(unittest.TestCase):
    def test_ouverture_mutualisee(self):
        ecran = G.estimer_intervention(["ecran"])["temps_estime_min"]
        batterie = G.estimer_intervention(["batterie"])["temps_estime_min"]
        ensemble = G.estimer_intervention(["ecran", "batterie"])["temps_estime_min"]
        self.assertEqual(ecran, 15 + 15)
        self.assertEqual(batterie, 15 + 10)
        self.assertEqual(ensemble, 15 + 15 + 10)
        self.assertLess(ensemble, ecran + batterie)
        # Doublon : compté une seule fois.
        self.assertEqual(G.estimer_intervention(["ecran", "ecran_casse"])["temps_estime_min"], ecran)

    def test_temps_bareme(self):
        attendus = {"connecteur_charge": 45, "camera_arriere": 15, "vitre_arriere": 75, "chassis": 110}
        for code, minutes in attendus.items():
            with self.subTest(code=code):
                self.assertEqual(G.estimer_intervention([code])["temps_estime_min"], 15 + minutes)
        for code in G.INTERVENTIONS:
            self.assertGreater(G.estimer_intervention([code])["temps_estime_min"], 0)
        vide = G.estimer_intervention([])
        self.assertEqual(vide["temps_estime_min"], 0)
        self.assertEqual(vide["rentabilite_horaire_cts"], 0)
        self.assertGreater(G.estimer_intervention(["panne inconnue"])["temps_estime_min"], 0)

    def test_rentabilite_horaire_centimes(self):
        est = G.estimer_intervention(["ecran", "batterie"], 6000)
        self.assertEqual(est["temps_estime_min"], 40)
        self.assertEqual(est["rentabilite_horaire_cts"], round(6000 * 60 / 40))
        self.assertEqual(est["rentabilite_horaire_cts"], 9000)
        self.assertIsInstance(est["rentabilite_horaire_cts"], int)
        self.assertEqual(G.estimer_intervention(["batterie"], -500)["rentabilite_horaire_cts"], 0)
        self.assertEqual(G.estimer_intervention(["batterie"], None)["rentabilite_horaire_cts"], 0)
        self.assertEqual(G.pastille(est), "~40 min · 90 €/h · Moyen")
        self.assertEqual(est["resume_court"], "~40 min · Moyen")

    def test_difficulte_max(self):
        self.assertEqual(G.estimer_intervention(["batterie"])["difficulte"], "facile")
        self.assertEqual(G.estimer_intervention(["batterie", "vitre_arriere"])["difficulte"], "avance")
        self.assertEqual(G.estimer_intervention(["batterie_faible", "dos_casse"])["difficulte"], "avance")
        self.assertEqual(G.estimer_intervention(["batterie", "ecran"])["difficulte"], "moyen")

    def test_outils_dedupliques_et_vigilances(self):
        est = G.estimer_intervention(["ecran", "batterie", "vitre_arriere"])
        self.assertEqual(len(est["outils"]), len(set(est["outils"])))
        self.assertIn("Tournevis Pentalobe P2", est["outils"])
        self.assertIn("Pistolet air chaud", est["outils"])
        self.assertEqual(est["outils"], est["guide"]["outils"])
        self.assertEqual(len(est["vigilances"]), len(set(est["vigilances"])))
        self.assertIn("Toujours débrancher la batterie avant toute autre nappe", est["vigilances"])
        self.assertLessEqual(len(est["vigilances"]), 6)


class Diagnostic(unittest.TestCase):
    def test_diagnostic_enrichi(self):
        d = D.diagnostiquer_annonce_iphone("iPhone 12 64 Go écran cassé", "écran cassé, batterie HS", 8000)
        self.assertTrue(d["pannes"])
        self.assertGreater(d["temps_estime_min"], 0)
        self.assertIn(d["difficulte"], ("facile", "moyen", "avance"))
        self.assertIsInstance(d["rentabilite_horaire_cts"], int)
        self.assertEqual(set(d["guide"]), {"outils", "vigilances", "resume_court"})
        attendu = G.estimer_intervention(d["pannes"], d["marge_nette_estimee_cts"])
        self.assertEqual(d["temps_estime_min"], attendu["temps_estime_min"])
        self.assertEqual(d["rentabilite_horaire_cts"], attendu["rentabilite_horaire_cts"])
        # Champs historiques toujours présents.
        for cle in ("marge_nette_estimee_cts", "est_pepite_reparation", "cout_total_estime_cts", "score_confiance"):
            self.assertIn(cle, d)

    def test_attacher_diagnostic(self):
        a = D.attacher_diagnostic_reparation({"titre": "iPhone 13 batterie HS", "prix": 15000, "url": "https://www.vinted.fr/items/1"})
        self.assertIn("guide", a)
        self.assertGreater(a["temps_estime_min"], 0)


def _event(root, url, titre, description="", prix=0, niche=""):
    from searcher import database

    item = dict(url=url, titre=titre, description=description, prix=prix, disponible=True, niche=niche)
    with database(root) as db:
        db.execute("INSERT INTO events(url, data, ts, ms) VALUES(?,?,?,?)", (url, json.dumps(item), time.time(), 0))


class Radar(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        _event(self.root, "https://www.vinted.fr/items/1", "iPhone 12 64 Go écran cassé", "écran cassé, fonctionne, iCloud déconnecté", 8000, "iphone")
        _event(self.root, "https://www.leboncoin.fr/ad/telephonie/2", "iPhone 13 128 Go batterie HS", "batterie HS 71%, iCloud ok", 15000, "iphone")
        _event(self.root, "https://www.vinted.fr/items/9", "iPhone 12 vitre arrière cassée", "vitre arrière cassée, fonctionne", 7000, "iphone")
        _event(self.root, "https://www.vinted.fr/items/6", "Kit DDR5 32 Go 2x16 Go 5600", "kit DDR5 2x16 Go", 4000, "ddr5")

    def test_enrichissement_radar(self):
        p = R.radar_pepites(self.root)
        reparations = [x for x in p["pepites"] if x["categorie"] == "reparation"]
        self.assertTrue(reparations)
        for x in reparations:
            self.assertGreater(x["temps_estime_min"], 0)
            self.assertIsInstance(x["rentabilite_horaire_cts"], int)
            self.assertIn("guide", x)
            self.assertTrue(x["pastille_temps"].startswith("~"))
            attendu = G.estimer_intervention(x["pannes"], x["marge_nette_cts"])
            self.assertEqual(x["rentabilite_horaire_cts"], attendu["rentabilite_horaire_cts"])
        for x in p["pepites"]:
            if x["categorie"] != "reparation":
                self.assertNotIn("temps_estime_min", x)

    def test_tri_horaire(self):
        p = R.radar_pepites(self.root, query={"tri": "horaire"})
        self.assertEqual(p["tri"], "horaire")
        cles = [(-int(x.get("rentabilite_horaire_cts") or 0), -x["marge_nette_cts"]) for x in p["pepites"]]
        self.assertEqual(cles, sorted(cles))
        self.assertEqual([x["rang"] for x in p["pepites"]], list(range(1, len(p["pepites"]) + 1)))

    def test_tri_score_et_defaut(self):
        s = R.radar_pepites(self.root, query={"tri": "score"})
        cles = [(0 if x["financable_cash"] else 1, -x["score_action"]) for x in s["pepites"]]
        self.assertEqual(cles, sorted(cles))
        defaut = R.radar_pepites(self.root)
        self.assertEqual(defaut["tri"], "marge")
        cles = [(0 if x["financable_cash"] else 1, -x["marge_nette_cts"]) for x in defaut["pepites"]]
        self.assertEqual(cles, sorted(cles))
        with self.assertRaises(R.ErreurRadar):
            R.radar_pepites(self.root, query={"tri": "nimporte"})

    def test_discord_pepites(self):
        p = R.radar_pepites(self.root)
        carte = R.embed_pepites(p)
        texte = "\n".join(f.value for f in carte.fields)
        rep = next(x for x in p["pepites"] if x["categorie"] == "reparation")
        self.assertIn(f"~{rep['temps_estime_min']} min", texte)
        self.assertIn("€/h", texte)


class ReparationCrm(unittest.TestCase):
    def test_opportunites_enrichies_et_tri_score(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _event(root, "https://www.vinted.fr/items/1", "iPhone 12 64 Go écran cassé", "écran cassé, fonctionne", 8000, "iphone")
            p = reparation_crm.collecter_opportunites(root)
            self.assertTrue(p["opportunites"])
            for f in p["opportunites"]:
                self.assertIn("temps_estime_min", f)
                self.assertIn("rentabilite_horaire_cts", f)
                self.assertIn("guide", f)
                self.assertIn("temps_minutes", f)
            s = reparation_crm.collecter_opportunites(root, query={"tri": "score"})
            self.assertEqual(s["tri"], "score")


class Atelier(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def tel(self, ident):
        return next(t for t in A.payload_atelier(self.root)["telephones"] if t["id"] == ident)

    def test_guide_fiche_atelier_sans_fuite_annonce(self):
        ident = crm.ajouter_inventaire(self.root, dict(
            niche="iphone", titre="iPhone 12 128 Go écran cassé", statut="recu", prix_achat_cts=8000,
            frais_vinted_cts=470, cout_reparation_cts=6400, prix_revente_estime_cts=20000, notes="note privée"))["id"]
        t = self.tel(ident)
        self.assertIn("guide", t)
        self.assertEqual(t["guide"]["source"], "pannes")
        self.assertEqual(t["temps_estime_min"], 30)
        self.assertTrue(t["guide"]["outils"])
        self.assertTrue(t["guide"]["vigilances"])
        corps = dict(id=ident, version=t["version"], empreinte=t["empreinte"], type="batterie", etat="neuve_compatible", cout_cts=1500)
        A.ajouter_piece(self.root, corps)
        t = self.tel(ident)
        self.assertEqual(t["guide"]["source"], "pieces")
        self.assertEqual(t["temps_estime_min"], 25)
        for etape in ("en_reparation", "teste"):
            t = self.tel(ident)
            A.changer_etape(self.root, dict(id=ident, version=t["version"], empreinte=t["empreinte"], etape=etape))
        annonce = json.dumps(A.annonce(self.root, str(ident)), ensure_ascii=False)
        for interdit in ("guide", "Pentalobe", "vigilance", "pastille_temps", "rentabilite_horaire", "Spatule"):
            self.assertNotIn(interdit, annonce)


class Discord(unittest.TestCase):
    def test_reparation_affiche_temps_et_horaire(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _event(root, "https://www.vinted.fr/items/900001", "iPhone 13 128 Go écran cassé",
                   "Vitre avant fissurée, Face ID OK, batterie 88%, débloqué tout opérateur, sans iCloud.", 11000, "iphone")
            pepites = RR.pepites_reparation_recentes(root)
            self.assertEqual(len(pepites), 1)
            self.assertGreater(pepites[0]["temps_estime_min"], 0)
            texte = RR.texte_pepites(pepites)
            self.assertIn(f"~{pepites[0]['temps_estime_min']} min", texte)
            self.assertIn("€/h", texte)
            self.assertIn("marge nette estimée", texte)


class Ui(unittest.TestCase):
    def test_ui_pastille_tri_guide_sans_inline(self):
        js = (RACINE / "static" / "app.js").read_text(encoding="utf-8")
        html = (RACINE / "tableau.html").read_text(encoding="utf-8")
        self.assertIn("badgePastilleTemps", js)
        self.assertIn("dessinerGuideAtelier", js)
        self.assertIn("Guide rapide & outils", js)
        self.assertIn('id="pepites-tri"', html)
        self.assertIn('id="at-guide"', html)
        self.assertNotIn("onclick=", html.lower())
        self.assertNotIn("onclick=", js.lower())


if __name__ == "__main__":
    unittest.main()
