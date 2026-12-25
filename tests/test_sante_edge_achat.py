
"""Santé système : edge_achat et les autres composants ne sont jamais « inconnu »."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import crm
from achat import Achat
from serveur_crm import traiter_get

COMPOSANTS = ("searcher", "edge_recherche", "edge_achat", "discord")


class SanteEdgeAchatTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.local = Path(self.tmp.name) / "localapp"
        self.local.mkdir()
        self.env = patch.dict(os.environ, {"LOCALAPPDATA": str(self.local)})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def _profil(self, verrou=False):
        profil = self.local / "Resell-Autobuy" / "Edge"
        profil.mkdir(parents=True, exist_ok=True)
        if verrou:
            (profil / "lockfile").write_text("", encoding="utf-8")
        return profil

    def _overview(self):
        return crm.overview(self.root, {"dry_run": True})["sante"]

    def _systeme(self):
        payload, code = traiter_get("/api/systeme/sante", self.root, {"dry_run": True})
        self.assertEqual(code, 200)
        return payload["composants"]

    def test_edge_achat_absent_et_profil_absent_donne_ko(self):
        with patch.object(crm, "_edge_achat_ouvert", return_value=False):
            sante = self._overview()
        self.assertEqual(sante["edge_achat"]["statut"], "ko")
        self.assertIn("profil", sante["edge_achat"]["detail"])

    def test_edge_achat_absent_mais_profil_pret_donne_ok(self):
        self._profil()
        with patch.object(crm, "_edge_achat_ouvert", return_value=False), \
                patch.object(crm, "_edge_executable_present", return_value=True):
            sante = self._overview()
            systeme = self._systeme()
        self.assertEqual(sante["edge_achat"]["statut"], "ok")
        self.assertEqual(sante["edge_achat"]["detail"], "profil prêt")
        self.assertEqual(systeme["edge_achat"]["statut"], "ok")

    def test_edge_achat_navigateur_ouvert_donne_ok(self):
        self._profil(verrou=True)
        with patch.object(crm, "_edge_achat_ouvert", return_value=True):
            self.assertEqual(self._systeme()["edge_achat"]["statut"], "ok")
            self.assertEqual(self._overview()["edge_achat"]["detail"], "navigateur ouvert")

    def test_edge_achat_enregistre_inconnu_ne_ressort_jamais_inconnu(self):
        crm.noter_sante(self.root, "edge_achat", statut="inconnu", detail="?")
        with patch.object(crm, "_edge_achat_ouvert", return_value=False):
            for sante in (self._overview(), self._systeme()):
                self.assertIn(sante["edge_achat"]["statut"], ("ok", "ko"))

    def test_edge_achat_ko_enregistre_reste_ko_meme_si_profil_present(self):
        self._profil()
        crm.noter_sante(self.root, "edge_achat", statut="ko", detail="navigateur fermé")
        with patch.object(crm, "_edge_executable_present", return_value=True):
            self.assertEqual(self._overview()["edge_achat"]["statut"], "ko")

    def test_edge_achat_ok_enregistre_reste_ok(self):
        crm.noter_sante(self.root, "edge_achat", statut="ok", detail="prêt")
        self.assertEqual(self._systeme()["edge_achat"]["statut"], "ok")

    def test_edge_achat_sans_signal_et_navigateur_ferme_donne_ko(self):
        self._profil()
        crm.noter_sante(self.root, "edge_achat", statut="ok", detail="prêt")
        with crm.database(self.root) as db:
            db.execute("UPDATE sante SET heartbeat=? WHERE composant='edge_achat'", (time.time() - 600,))
        with patch.object(crm, "_edge_achat_ouvert", return_value=False), \
                patch.object(crm, "_edge_executable_present", return_value=True):
            self.assertEqual(self._overview()["edge_achat"]["statut"], "ko")

    def test_aucun_composant_inconnu_dans_overview_et_systeme(self):
        crm.noter_sante(self.root, "discord", statut="inconnu")
        crm.noter_sante(self.root, "searcher", statut="ok", detail="ingest")
        with patch.object(crm, "_edge_achat_ouvert", return_value=False):
            for sante in (self._overview(), self._systeme()):
                for nom in COMPOSANTS:
                    self.assertIn(nom, sante)
                    self.assertNotEqual(sante[nom]["statut"], "inconnu")
                    self.assertTrue(sante[nom]["statut"])
                self.assertEqual(sante["discord"]["statut"], "ko")
                self.assertEqual(sante["edge_recherche"]["statut"], "ko")
                self.assertEqual(sante["searcher"]["statut"], "ok")

    def test_autres_composants_sans_signal_donnent_ko(self):
        crm.noter_sante(self.root, "searcher", statut="ok")
        with crm.database(self.root) as db:
            db.execute("UPDATE sante SET heartbeat=? WHERE composant='searcher'", (time.time() - 600,))
        self.assertEqual(self._overview()["searcher"]["statut"], "ko")

    def test_achat_note_ok_quand_pret_et_ko_sur_erreur(self):
        moteur = Achat(self.root, {"dry_run": True}, None)
        moteur.noter_sante_edge("ok", "prêt")
        self.assertEqual(crm.lire_sante(self.root)["edge_achat"]["statut"], "ok")
        moteur.noter_sante_edge("ko", "ouverture Edge impossible : RuntimeError")
        lu = crm.lire_sante(self.root)["edge_achat"]
        self.assertEqual(lu["statut"], "ko")
        self.assertIn("ouverture", lu["detail"])

    def test_edge_achat_vivant_suit_les_pages(self):
        moteur = Achat(self.root, {"dry_run": True}, None)
        self.assertFalse(moteur.edge_achat_vivant())

        class Page:
            def __init__(self, fermee):
                self.fermee = fermee

            def is_closed(self):
                return self.fermee

        class Ctx:
            def __init__(self, pages):
                self.pages = pages

        moteur.pw_context = Ctx([Page(False)])
        self.assertTrue(moteur.edge_achat_vivant())
        moteur.pw_context = Ctx([Page(True)])
        self.assertFalse(moteur.edge_achat_vivant())

    def test_demarrage_discord_note_edge_achat_des_l_ouverture(self):
        source = (Path(__file__).resolve().parents[1] / "discord_achat.py").read_text(encoding="utf-8")
        self.assertIn('engine.noter_sante_edge("ok", "prêt")', source)
        self.assertIn("engine.noter_sante_edge(\"ko\", f\"ouverture Edge impossible", source)
        self.assertIn('engine.noter_sante_edge("ko", "navigateur fermé")', source)

    def test_interface_n_affiche_jamais_inconnu_pour_la_sante(self):
        js = (Path(__file__).resolve().parents[1] / "static" / "app.js").read_text(encoding="utf-8")
        self.assertNotIn("statut: 'inconnu'", js)
        self.assertIn("function etatConnu(", js)


if __name__ == "__main__":
    unittest.main()
