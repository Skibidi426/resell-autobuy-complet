
import sqlite3
import threading
import time

import crm


def test_ouverture_crm_attend_un_verrou(tmp_path):
    with crm.database(tmp_path) as db:
        mode = db.execute("PRAGMA journal_mode").fetchone()[0]
    assert mode.lower() == "delete"
    verrou = sqlite3.connect(tmp_path / "crm.sqlite", timeout=1)
    verrou.execute("BEGIN EXCLUSIVE")
    erreurs = []

    def ouvrir():
        try:
            with crm.database(tmp_path) as db:
                db.execute("SELECT 1").fetchone()
        except Exception as exc:
            erreurs.append(exc)

    t = threading.Thread(target=ouvrir)
    t.start()
    time.sleep(0.6)
    verrou.rollback()
    verrou.close()
    t.join(20)
    assert not erreurs
