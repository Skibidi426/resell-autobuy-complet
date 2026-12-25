"""journal_checkout branché en lecture seule dans le CRM, le bilan et les sauvegardes."""
from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

import lecture_checkouts
from backup_crm import creer_snapshot, payload_backups
from journal_checkout import JOURNAL_NOM, enregistrer_checkout, lister_checkouts, stats_latence
from rapport_nuit import formater_bilan_discord, generer_bilan
from searcher import config
from serveur_crm import traiter_get


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "simulation"
        self.cfg = dict(config(), dry_run=True)

    def _contenu(self):
        return sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("*"))

    def _remplir(self, n=3, maintenant=None):
        maintenant = maintenant or time.time()
        for i in range(n):
            enregistrer_checkout(
                annonce_id=f"a{i}",
                titre=f"RAM DDR5 {i}",
                prix=30 + i,
                detection_ms=100 + i,
                checkout_ms=800 + 200 * i,
                statut="simulation",
                horodatage=maintenant - 60 * (n - i),
                root=self.root,
            )


class LectureSeule(Base):
    def test_racine_absente_rien_n_est_cree(self):
        self.assertEqual(lecture_checkouts.lire_checkouts(self.root), [])
        self.assertEqual(lecture_checkouts.lister(self.root), [])
        self.assertEqual(lecture_checkouts.stats(self.root)["n"], 0)
        self.assertFalse(lecture_checkouts.resume_journal(self.root)["present"])
        self.assertFalse(self.root.exists())

    def test_memes_resultats_que_journal_checkout(self):
        self._remplir(4)
        self.assertEqual(lecture_checkouts.lister(self.root, limite=3), lister_checkouts(3, root=self.root))
        self.assertEqual(lecture_checkouts.stats(self.root), stats_latence(root=self.root))

    def test_ligne_en_cours_d_ecriture_et_ligne_illisible_ignorees(self):
        self._remplir(2)
        journal = self.root / JOURNAL_NOM
        avant = journal.read_bytes()
        with journal.open("ab") as fh:
            fh.write(b"pas du json\n")
            fh.write(b'{"annonce_id": "tronq')
        rows = lecture_checkouts.lire_checkouts(self.root)
        self.assertEqual([r["annonce_id"] for r in rows], ["a0", "a1"])
        resume = lecture_checkouts.resume_journal(self.root)
        self.assertEqual(resume["lignes"], 2)
        self.assertEqual(resume["taille"], len(avant) + len(b"pas du json\n"))
        # La source n'est jamais réécrite.
        self.assertTrue(journal.read_bytes().endswith(b'"tronq'))


class CrmHistorique(Base):
    def test_historique_sans_journal_ne_cree_rien(self):
        payload, code = traiter_get("/api/checkouts/historique", self.root, self.cfg)
        self.assertEqual(code, 200)
        self.assertTrue(payload["lecture_seule"])
        self.assertEqual(payload["checkouts"], [])
        self.assertFalse(payload["journal"]["present"])
        self.assertFalse(self.root.exists())

    def test_historique_lit_le_journal_sans_le_modifier(self):
        self._remplir(3)
        journal = self.root / JOURNAL_NOM
        empreinte = journal.read_bytes()
        contenu = self._contenu()
        payload, code = traiter_get("/api/checkouts/historique?limite=2", self.root, self.cfg, limite=2)
        self.assertEqual(code, 200)
        self.assertEqual([r["annonce_id"] for r in payload["checkouts"]], ["a2", "a1"])
        self.assertEqual(payload["stats"]["n"], 3)
        self.assertEqual(payload["journal"]["lignes"], 3)
        self.assertEqual(journal.read_bytes(), empreinte)
        self.assertEqual(self._contenu(), contenu)
        json.dumps(payload)


class BilanNuit(Base):
    def test_bilan_reprend_la_latence_de_la_fenetre(self):
        maintenant = time.time()
        self._remplir(3, maintenant=maintenant)
        enregistrer_checkout(
            annonce_id="vieux", checkout_ms=9000, statut="simulation",
            horodatage=maintenant - 3 * 86400, root=self.root,
        )
        empreinte = (self.root / JOURNAL_NOM).read_bytes()
        bilan = generer_bilan(heures=12, root=self.root, cfg=self.cfg, maintenant=maintenant)
        achats = bilan["achats"]
        self.assertEqual(achats["total"], 3)
        self.assertEqual(achats["simules"], 3)
        self.assertEqual(achats["checkout_ms_p50"], 1000.0)
        self.assertEqual(achats["sous_seconde"], 1)
        self.assertEqual(achats["dernier_statut"], "simulation")
        self.assertEqual((self.root / JOURNAL_NOM).read_bytes(), empreinte)
        champ = next(f for f in formater_bilan_discord(bilan).fields if f.name == "Achats")
        self.assertIn("Checkout p50 · 1000 ms", champ.value)

    def test_bilan_sans_journal_ne_cree_pas_le_journal(self):
        self.root.mkdir(parents=True)
        bilan = generer_bilan(heures=12, root=self.root, cfg=self.cfg)
        self.assertFalse(bilan["achats"]["journal_present"])
        self.assertFalse((self.root / JOURNAL_NOM).exists())
        self.assertFalse((self.root / "captures_achats").exists())


class Sauvegardes(Base):
    def test_snapshot_garde_les_lignes_completes_sans_toucher_la_source(self):
        self._remplir(2)
        journal = self.root / JOURNAL_NOM
        with journal.open("ab") as fh:
            fh.write(b'{"annonce_id": "en-cours')
        source = journal.read_bytes()
        snap = creer_snapshot(self.root, dest=self.root.parent / "sauvegardes")
        self.assertTrue(snap["integrite"]["ok"])
        copie = (Path(snap["dossier"]) / JOURNAL_NOM).read_bytes()
        self.assertTrue(copie.endswith(b"\n"))
        self.assertEqual(len(copie.splitlines()), 2)
        self.assertEqual(journal.read_bytes(), source)

    def test_payload_backups_expose_l_etat_du_journal(self):
        self._remplir(2)
        payload = payload_backups(self.root, self.cfg, dest=self.root.parent / "sauvegardes")
        self.assertTrue(payload["journal_checkouts"]["present"])
        self.assertEqual(payload["journal_checkouts"]["lignes"], 2)
        self.assertEqual(len(payload["journal_checkouts"]["sha256"]), 64)


if __name__ == "__main__":
    unittest.main()
