"""Ouverture concurrente de ram.sqlite : migration latences idempotente."""
import tempfile
import threading
import unittest
from pathlib import Path

from searcher import database


class DatabaseConcurrente(unittest.TestCase):
    def test_migration_latences_concurrente(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        erreurs = []
        pret = threading.Barrier(12)

        def ouvrir():
            try:
                pret.wait()
                with database(root) as db:
                    db.execute(
                        "SELECT niche, statut, raison FROM latences LIMIT 1"
                    ).fetchall()
            except Exception as exc:
                erreurs.append(exc)

        fils = [threading.Thread(target=ouvrir) for _ in range(12)]
        for fil in fils:
            fil.start()
        for fil in fils:
            fil.join()
        self.assertEqual(erreurs, [])
        with database(root) as db:
            cols = {r[1] for r in db.execute("PRAGMA table_info(latences)")}
        self.assertTrue({"niche", "statut", "raison"} <= cols)


if __name__ == "__main__":
    unittest.main()
