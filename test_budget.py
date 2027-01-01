r"""Tests budget/migration/orders sur base TEMPORAIRE (aucune base existante touched).

V1  Migration additive idempotente : anciennes lignes préservées
V2 (depense) ligne auto sans total => None (blocage prudent)
V3  dépense = somme des totaux de tous les achats réels du jour
V4  budget_autocop_disponible : min(budget − dépense, plafond)
V5  checkout : refus si total > restant (mock totalstable) — logique bornée testée via executer_autocop
V6  ordre auto enregistré avec total réel + auto=1
"""
import asyncio, sys, tempfile
from pathlib import Path
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import unittest
from searcher import config
import achat as A
import pilote as P

NOW = 1758000000.0  # arbitraire ; les tests utilisent time.localtime courant pour les ts


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def moteur(self):
        return A.Achat(self.root, config(), None)


class Tests(Base):
    def test_V1_migration_preserve(self):
        eng = self.moteur()
        with A.database(self.root) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS orders(url TEXT PRIMARY KEY, version INTEGER, ts REAL)"
            )
            db.execute("INSERT INTO orders VALUES('https://www.vinted.fr/items/1',1,100.0)")
        eng.depense_journaliere()  # déclenche la migration
        with A.database(self.root) as db:
            row = db.execute("SELECT url,version,ts,total_centimes,auto FROM orders").fetchone()
        self.assertEqual(row[0], "https://www.vinted.fr/items/1")
        self.assertIsNone(row[3])  # total inconnu
        self.assertIsNone(row[4])

    def test_V2_depense_inconnue_bloque(self):
        eng = self.moteur()
        with A.database(self.root) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS orders(url TEXT PRIMARY KEY, version INTEGER, ts REAL, total_centimes INTEGER, auto INTEGER)"
            )
            db.execute(
                "INSERT INTO orders(url,version,ts,total_centimes,auto) VALUES('u',1,?,NULL,1)",
                (__import__("time").time(),),
            )
        self.assertIsNone(eng.depense_journaliere())
        self.assertIsNone(eng.budget_autocop_disponible())

    def test_V3_somme_achats_reels_du_jour(self):
        eng = self.moteur()
        t = __import__("time").time()
        with A.database(self.root) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS orders(url TEXT PRIMARY KEY, version INTEGER, ts REAL, total_centimes INTEGER, auto INTEGER)"
            )
            db.execute("INSERT INTO orders(url,version,ts,total_centimes,auto) VALUES('a',1,?,?,1)", (t, 2000))
            db.execute("INSERT INTO orders(url,version,ts,total_centimes,auto) VALUES('b',1,?,?,1)", (t, 1000))
            db.execute("INSERT INTO orders(url,version,ts,total_centimes,auto) VALUES('c',1,?,?,0)", (t, 5000))
        self.assertEqual(eng.depense_journaliere(), 8000)

    def test_V4_budget_restant(self):
        eng = self.moteur()
        t = __import__("time").time()
        with A.database(self.root) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS orders(url TEXT PRIMARY KEY, version INTEGER, ts REAL, total_centimes INTEGER, auto INTEGER)"
            )
            db.execute("INSERT INTO orders(url,version,ts,total_centimes,auto) VALUES('a',1,?,?,1)", (t, 1200))
        P.sauvegarder(self.root, {"arme": True, "confirme": True, "budget_euros": 15.0, "regles": []})
        # min(15 €, 50 €) − 12 € = 3 €
        self.assertEqual(eng.budget_autocop_disponible(), 300)

    def test_V4b_plafond_par_commande_auto(self):
        """etat['plafond_euros'] (par commande) prévaut sur config.toml pour l'autocop."""
        eng = self.moteur()
        # sans plafond pilote : fallback config 50 €
        P.sauvegarder(self.root, {"arme": True, "confirme": True, "budget_euros": 300.0, "regles": []})
        self.assertEqual(eng.budget_autocop_disponible(), 5000)
        # avec plafond pilote 200 € : min(200 €, 300 €) = 200 €
        P.sauvegarder(self.root, {"arme": True, "confirme": True, "budget_euros": 300.0, "plafond_euros": "200.00", "regles": []})
        self.assertEqual(eng.budget_autocop_disponible(), 20000)
        # avec plafond pilote + dépense du jour : min(plafond, budget − dépense)
        t = __import__("time").time()
        with A.database(self.root) as db:
            db.execute("INSERT INTO orders(url,version,ts,total_centimes,auto) VALUES('a',1,?,?,1)", (t, 15000))
        # min(20000, 30000 − 15000) = 15000
        self.assertEqual(eng.budget_autocop_disponible(), 15000)

    def test_V6_ordre_auto_avec_total(self):
        eng = self.moteur()
        item = dict(
            url="https://www.vinted.fr/items/99",
            id=7,
        )
        with A.database(self.root) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, url TEXT, data TEXT, ts REAL, ms REAL)"
            )
            db.execute(
                "INSERT INTO events(id,url,data,ts,ms) VALUES(7,?,?,?,1)",
                (item["url"], '{"motif":""}', 1.0),
            )
        self.assertFalse(A.latest(self.root, item, reserve=True, total_centimes=1043, auto=True))
        P.sauvegarder(self.root, dict(arme=True, confirme=True, budget_euros=50, regles=[]))
        ok = A.latest(self.root, item, reserve=True, total_centimes=1043, auto=True)
        self.assertTrue(ok)
        with A.database(self.root) as db:
            row = db.execute("SELECT total_centimes,auto FROM orders WHERE url=?", (item["url"],)).fetchone()
        self.assertEqual(row, (1043, 1))
        # doublon bloqué
        self.assertFalse(A.latest(self.root, item, reserve=True, total_centimes=1043, auto=True))


if __name__ == "__main__":
    unittest.main(verbosity=2)
