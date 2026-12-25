"""Scoring vendeur, planning adaptatif, watchdog et routes système."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace

from assistant_ram import Handler, Serveur
from horaires_scan import (
    bornes_intervalle,
    heure_locale,
    intervalle_scan,
    plage_horaire,
    planning_actif,
)
from score_vendeur import (
    attacher_evaluation,
    autorise_achat_auto,
    evaluer_vendeur,
    stats_vendeurs,
)
from searcher import analyse, config, ingest
from serveur_crm import payload_sante, payload_vendeurs, traiter_get
from watchdog_resell import (
    delai_redemarrage,
    demarrer,
    noter_alerte,
    noter_detection,
    noter_erreur,
    noter_redemarrage,
    noter_scan,
    snapshot,
)
import pilote
import regles_autocop as R
from vinted_searcher import intervalle_effectif


ITEM = dict(
    url="https://www.vinted.fr/items/42",
    titre="RAM DDR5 16 Go SO-DIMM",
    description="Fonctionne parfaitement",
    disponible=True,
    prix="40.00",
)


def vendeur_fiable(**kw):
    base = dict(
        ITEM,
        vendeur="alice_fiable",
        note_vendeur=4.9,
        nb_avis=80,
        avis_vendeur=80,
        nb_ventes=120,
        anciennete_jours=800,
        prix_vs_marche=0.95,
    )
    base.update(kw)
    return base


def vendeur_suspect(**kw):
    base = dict(
        ITEM,
        vendeur="nouveau",
        note_vendeur=2.1,
        nb_avis=0,
        nb_ventes=0,
        anciennete_jours=2,
        prix_vs_marche=0.40,
        description="RAM DDR5 16 Go SO-DIMM, paiement hors Vinted via PayPal amis",
    )
    base.update(kw)
    return base


class ScoreVendeur(unittest.TestCase):
    def test_score_borne_et_niveaux(self):
        fiable = evaluer_vendeur(vendeur_fiable())
        self.assertGreaterEqual(fiable["score"], 75)
        self.assertLessEqual(fiable["score"], 100)
        self.assertEqual(fiable["niveau"], "fiable")
        self.assertFalse(fiable["bloquer_autocop"])

        correct = evaluer_vendeur(
            dict(note_vendeur=4.4, nb_avis=12, nb_ventes=8, anciennete_jours=120)
        )
        self.assertEqual(correct["niveau"], "correct")
        self.assertGreaterEqual(correct["score"], 55)
        self.assertLess(correct["score"], 75)

        inconnu = evaluer_vendeur(dict(titre="DDR5", description="ok"))
        self.assertEqual(inconnu["niveau"], "prudent")
        self.assertGreaterEqual(inconnu["score"], 35)
        self.assertFalse(inconnu["bloquer_autocop"])
        self.assertTrue(inconnu["confirmation_manuelle"])

        suspect = evaluer_vendeur(vendeur_suspect())
        self.assertEqual(suspect["niveau"], "suspect")
        self.assertLess(suspect["score"], 35)
        self.assertTrue(suspect["bloquer_autocop"])
        self.assertTrue(suspect["paiement_hors_vinted"])
        self.assertIn("paiement hors Vinted", suspect["motif"])

    def test_paiement_hors_vinted_bloque_meme_bon_vendeur(self):
        ev = evaluer_vendeur(
            vendeur_fiable(description="DDR5 nickel, contact WhatsApp et PayPal amis")
        )
        self.assertTrue(ev["paiement_hors_vinted"])
        self.assertTrue(ev["bloquer_autocop"])
        self.assertEqual(ev["niveau"], "suspect")
        self.assertLessEqual(ev["score"], 18)

    def test_whatsapp_seul_baisse_sans_forcer_hors_vinted(self):
        ev = evaluer_vendeur(vendeur_fiable(description="DDR5, écris-moi sur WhatsApp"))
        self.assertTrue(ev["contact_hors_vinted"])
        self.assertFalse(ev["paiement_hors_vinted"])

    def test_prix_vs_marche_pourcentage(self):
        ratio = evaluer_vendeur(dict(prix_vs_marche=0.5, note_vendeur=4.9, nb_avis=40))
        pct = evaluer_vendeur(dict(prix_vs_marche=50, note_vendeur=4.9, nb_avis=40))
        self.assertEqual(ratio["score"], pct["score"])

    def test_stats_agregees(self):
        stats = stats_vendeurs([vendeur_fiable(), vendeur_suspect(), ITEM])
        self.assertEqual(stats["total"], 3)
        self.assertGreaterEqual(stats["par_niveau"]["fiable"], 1)
        self.assertGreaterEqual(stats["par_niveau"]["suspect"], 1)
        self.assertGreaterEqual(stats["bloques_autocop"], 1)


class IntegrationAlerteAutocop(unittest.TestCase):
    def test_annonce_sans_meta_reste_retrocompatible(self):
        item = analyse(ITEM, config())
        self.assertEqual(item["motif"], "")
        self.assertIn("score_vendeur", item)
        self.assertTrue(item.get("blocage_autocop"))
        self.assertFalse(autorise_achat_auto(item))
        self.assertTrue(item.get("confirmation_manuelle_vendeur"))

    def test_filtres_vendeur_historiques_restent_permissifs(self):
        item = analyse(
            dict(ITEM, vendeur="alice", avis_vendeur=1, note_vendeur=3.0),
            config(),
        )
        self.assertEqual(item["motif"], "")
        self.assertTrue(item["blocage_autocop"])
        self.assertIn("suspect", item["motif_vendeur"].lower())

    def test_analyse_bloque_et_signale_motif(self):
        item = analyse(vendeur_suspect(), config())
        # « paiement hors Vinted » est désormais un refus de lecture_description.
        self.assertTrue(item["motif"])
        self.assertIn("Panne ou piège lu dans la description", item["motif"])
        self.assertTrue(item["blocage_autocop"])
        self.assertEqual(item["niveau_vendeur"], "suspect")
        self.assertIn("suspect", item["motif_vendeur"].lower())
        self.assertFalse(autorise_achat_auto(item))

    def test_attacher_optionnel_sur_fiche_minimale(self):
        fiche = dict(titre="x", description="y")
        attacher_evaluation(fiche)
        self.assertIn(fiche["niveau_vendeur"], ("fiable", "correct", "prudent", "suspect"))

    def test_pilote_refuse_compte_suspect(self):
        regle = pilote.analyser_reference("ddr5 ram 16go en dessous de 70€")
        ok = dict(
            titre="Barrette RAM DDR5 16 Go",
            description="testée",
            go=16,
            format="DIMM",
            prix=4000,
        )
        ok.update(
            vendeur="alice_fiable",
            note_vendeur=4.9,
            nb_avis=80,
            avis_vendeur=80,
            nb_ventes=120,
            anciennete_jours=800,
        )
        self.assertTrue(pilote.correspond(ok, regle, 10000))
        ko = dict(ok, **{k: vendeur_suspect()[k] for k in (
            "note_vendeur", "nb_avis", "nb_ventes", "anciennete_jours",
            "prix_vs_marche", "description",
        )})
        self.assertFalse(pilote.correspond(ko, regle, 10000))

    def test_regles_autocop_rejettent_vendeur_suspect(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        R.charger(root)
        dec = R.evaluer_annonce_regles(
            dict(
                titre="Kit RAM DDR5 16 Go DIMM",
                description="paiement hors Vinted, PayPal amis",
                prix="30.00",
                note_vendeur=4.9,
                avis_vendeur=40,
            ),
            R.lister_regles(root),
        )
        self.assertEqual(dec.decision, "rejet")
        self.assertTrue(any("paiement hors Vinted" in e for e in dec.explications))

    def test_ingest_persiste_score(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.assertTrue(ingest(root, vendeur_fiable(), config()))
        from searcher import database

        with database(root) as db:
            data = json.loads(db.execute("SELECT data FROM events").fetchone()[0])
        self.assertGreaterEqual(data["score_vendeur"], 75)
        self.assertEqual(data["niveau_vendeur"], "fiable")


class HorairesScan(unittest.TestCase):
    def test_plages_paris(self):
        self.assertEqual(plage_horaire(8.0), "chaud")
        self.assertEqual(plage_horaire(10.5), "normal")
        self.assertEqual(plage_horaire(13.0), "chaud")
        self.assertEqual(plage_horaire(16.0), "normal")
        self.assertEqual(plage_horaire(19.0), "chaud")
        self.assertEqual(plage_horaire(23.0), "nuit")
        self.assertEqual(plage_horaire(3.0), "nuit")
        self.assertEqual(plage_horaire(7.0), "chaud")
        self.assertEqual(plage_horaire(9.0), "normal")
        self.assertEqual(plage_horaire(18.0), "chaud")

    def test_intervalles_sans_jitter(self):
        chaud = intervalle_scan(8.0, jitter=False)
        normal = intervalle_scan(10.0, jitter=False)
        nuit = intervalle_scan(2.0, jitter=False)
        self.assertGreaterEqual(chaud, 8.0)
        self.assertLessEqual(chaud, 12.0)
        self.assertGreaterEqual(normal, 15.0)
        self.assertLessEqual(normal, 22.0)
        self.assertGreaterEqual(nuit, 35.0)
        self.assertLessEqual(nuit, 50.0)
        self.assertLess(chaud, normal)
        self.assertLess(normal, nuit)

    def test_jitter_reste_dans_les_bornes(self):
        class Rng:
            def uniform(self, a, b):
                return b

        for heure in (8.0, 10.0, 2.0, 20.0):
            nom, mini, maxi = bornes_intervalle(heure)
            val = intervalle_scan(heure, jitter=True, rng=Rng())
            self.assertGreaterEqual(val, mini)
            self.assertLessEqual(val, maxi)
            self.assertEqual(nom, plage_horaire(heure))

    def test_heure_struct_et_float(self):
        class T:
            tm_hour = 18
            tm_min = 30

        self.assertAlmostEqual(heure_locale(T()), 18.5)
        self.assertEqual(plage_horaire(T()), "chaud")

    def test_config_scan_adaptatif_defaut(self):
        cfg = config()
        self.assertTrue(cfg["scan_adaptatif"])
        self.assertTrue(cfg["dry_run"])
        self.assertEqual(cfg["source_annonces"], "dossier")
        self.assertFalse(cfg["autocop"])
        plan = planning_actif(cfg, maintenant=8.0, jitter=False)
        self.assertTrue(plan["scan_adaptatif"])
        self.assertEqual(plan["plage"], "chaud")
        self.assertEqual(plan["fuseau"], "Europe/Paris")

    def test_intervalle_effectif_scan_adaptatif(self):
        cfg = dict(config(), scan_adaptatif=True)
        chaud = intervalle_effectif(cfg, maintenant=8.0, jitter=False)
        nuit = intervalle_effectif(cfg, maintenant=1.0, jitter=False)
        self.assertGreaterEqual(chaud, 8.0)
        self.assertLessEqual(chaud, 12.0)
        self.assertGreaterEqual(nuit, 35.0)
        fixe = intervalle_effectif(
            dict(cfg, scan_adaptatif=False, cadence_adaptative=False, intervalle_recherche_s=25),
            maintenant=8.0,
            jitter=False,
        )
        self.assertEqual(fixe, 25)


class WatchdogEtApi(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = dict(config(), dry_run=True)

    def test_sante_persistee_et_backoff(self):
        demarrer(self.root, self.cfg)
        noter_scan(self.root, self.cfg, latence_ms=42.5)
        noter_detection(self.root, self.cfg, latence_ms=18.0)
        noter_erreur(self.root, self.cfg, detail="timeout")
        noter_alerte(self.root, self.cfg, type_="captcha", detail="page de vérification")
        noter_alerte(self.root, self.cfg, type_="3ds", detail="validation bancaire")
        noter_alerte(self.root, self.cfg, type_="expiration_session", detail="session expirée")
        etat = noter_redemarrage(self.root, self.cfg, tentatives=3)
        fichier = self.root / "sante_systeme.json"
        self.assertTrue(fichier.exists())
        brut = json.loads(fichier.read_text(encoding="utf-8"))
        self.assertNotIn("token", json.dumps(brut).lower())
        self.assertNotIn("cookie", json.dumps(brut).lower())
        live = snapshot(self.root, self.cfg)
        self.assertGreaterEqual(live["uptime_s"], 0)
        self.assertIsNotNone(live["dernier_scan_edge_recherche"])
        self.assertGreater(live["latence_moyenne_detection_ms"], 0)
        self.assertEqual(live["alertes"]["captcha"], 1)
        self.assertEqual(live["alertes"]["3ds"], 1)
        self.assertEqual(live["alertes"]["expiration_session"], 1)
        self.assertGreaterEqual(live["erreurs_consecutives"], 1)
        self.assertEqual(delai_redemarrage(0), 2.0)
        self.assertEqual(delai_redemarrage(1), 4.0)
        self.assertEqual(delai_redemarrage(3), 16.0)
        self.assertEqual(delai_redemarrage(20), 300.0)
        self.assertEqual(etat["watchdog"]["dernier_backoff_s"], 16.0)
        session = live["session_checkout_perso"]
        self.assertIn(session["etat"], ("profil_present", "absent", "inconnu"))
        self.assertNotIn("cookie", json.dumps(session).lower())
        self.assertNotIn("token", json.dumps(session).lower())

    def test_payloads_systeme(self):
        ingest(self.root, vendeur_fiable(), self.cfg)
        ingest(
            self.root,
            dict(vendeur_suspect(), url="https://www.vinted.fr/items/43"),
            self.cfg,
        )
        sante = payload_sante(self.root, self.cfg)
        self.assertTrue(sante["ok"])
        self.assertIn("horaire_adaptatif", sante)
        self.assertIn("watchdog", sante)
        self.assertTrue(sante["horaire_adaptatif"]["scan_adaptatif"])
        vendeurs = payload_vendeurs(self.root, self.cfg)
        self.assertGreaterEqual(vendeurs["total"], 2)
        self.assertGreaterEqual(vendeurs["bloques_autocop"], 1)
        self.assertIsNone(traiter_get("/api/crm/overview", self.root, self.cfg))
        payload, code = traiter_get("/api/systeme/sante", self.root, self.cfg)
        self.assertEqual(code, 200)
        self.assertTrue(payload["ok"])
        _, code404 = traiter_get("/api/systeme/inconnu", self.root, self.cfg)
        self.assertEqual(code404, 404)


class RoutesHttpSysteme(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        ingest(self.root, vendeur_fiable(), config())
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

    def _get(self, path):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        conn.request("GET", path, headers={"Host": f"127.0.0.1:{self.httpd.server_port}"})
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data

    def test_routes_sante_et_vendeurs(self):
        code, body = self._get("/api/systeme/sante")
        self.assertEqual(code, 200)
        sante = json.loads(body)
        self.assertTrue(sante["ok"])
        self.assertIn("uptime_s", sante)
        self.assertIn("horaire_adaptatif", sante)
        self.assertIn("watchdog", sante)
        self.assertIn("session_checkout_perso", sante)
        self.assertTrue(sante["dry_run"])
        code, body = self._get("/api/systeme/vendeurs")
        self.assertEqual(code, 200)
        vendeurs = json.loads(body)
        self.assertGreaterEqual(vendeurs["total"], 1)
        self.assertIn("par_niveau", vendeurs)
        code, body = self._get("/")
        self.assertEqual(code, 200)
        self.assertIn(b"Resell CRM", body)


if __name__ == "__main__":
    unittest.main()
