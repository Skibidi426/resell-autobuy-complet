"""PC lent ou base occupée : le tableau et les bases SQLite doivent tenir.

Hors ligne : serveur local sur un port libre, dossiers temporaires.
"""
import socket
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import assistant_ram
import crm
from assistant_ram import Handler, Serveur
from fichiers import preparer_schema
from searcher import config, ingest

ANNONCE = dict(
    url="https://www.vinted.fr/items/123456789", titre="RAM DDR5 16 Go SO-DIMM",
    description="Fonctionne parfaitement, testée", prix="44", disponible=True,
)


# Première ouverture d'Edge et du tableau sur une machine de CI chargée.
OUVERTURE_MS = 45000


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)


class SchemaSqlite(Base):
    def ecritures(self):
        """Octets 24 à 27 du fichier : +1 par transaction écrite."""
        return int.from_bytes((self.root / "crm.sqlite").read_bytes()[24:28], "big")

    def test_creation_en_une_seule_ecriture(self):
        """Une écriture disque par table faisait dépasser 5 s à une machine lente."""
        with crm.database(self.root) as db:
            noms = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertLessEqual(set(crm.SCHEMA), noms)
        self.assertEqual(self.ecritures(), 1)
        for _ in range(3):
            with crm.database(self.root) as db:
                self.assertFalse(db.in_transaction)
        self.assertEqual(self.ecritures(), 1, "rouvrir n'écrit rien")

    def test_ouvertures_simultanees(self):
        erreurs, depart = [], threading.Barrier(12)

        def ouvre():
            try:
                depart.wait()
                with crm.database(self.root):
                    pass
            except Exception as exc:
                erreurs.append(repr(exc))

        fils = [threading.Thread(target=ouvre) for _ in range(12)]
        [f.start() for f in fils]
        [f.join() for f in fils]
        self.assertEqual(erreurs, [])

    def test_base_existante_incomplete_completee_sans_perte(self):
        with closing(sqlite3.connect(self.root / "crm.sqlite")) as db, db:
            db.execute(crm.SCHEMA["sante"])
            db.execute("INSERT INTO sante(composant,statut) VALUES('discord','ok')")
            db.execute("CREATE TABLE ancienne(x)")
        with crm.database(self.root) as db:
            self.assertEqual(db.execute("SELECT statut FROM sante").fetchone()[0], "ok")
            self.assertEqual(db.execute("SELECT count(*) FROM inventaire").fetchone()[0], 0)

    def test_colonnes_manquantes_ajoutees(self):
        with closing(sqlite3.connect(self.root / "x.sqlite")) as db:
            db.execute("CREATE TABLE t(a)")
            for _ in range(2):
                preparer_schema(db, {"t": "CREATE TABLE IF NOT EXISTS t(a, b TEXT)"}, {"t": {"b": "TEXT"}})
            self.assertEqual([r[1] for r in db.execute("PRAGMA table_info(t)")], ["a", "b"])


class Rafale(unittest.TestCase):
    def test_connexions_en_attente_pendant_un_blocage(self):
        """Serveur ouvert mais occupé : les connexions patientent au lieu d'être refusées."""
        with Serveur(("127.0.0.1", 0), Handler) as httpd:
            clients = []
            try:
                for _ in range(20):
                    clients.append(socket.create_connection(httpd.server_address, timeout=5))
            finally:
                [c.close() for c in clients]
        self.assertEqual(len(clients), 20)


class ReponseLente(Base):
    """Une réponse en retard ne ferme pas la fenêtre que l'on remplit."""

    def setUp(self):
        super().setUp()
        self.httpd = Serveur(("127.0.0.1", 0), Handler)
        self.httpd.origin = f"http://127.0.0.1:{self.httpd.server_port}"
        self.httpd.instance, self.httpd.root = "test", self.root
        self.httpd.cfg = dict(config(), port=self.httpd.server_port)
        self.httpd.worker = NS(is_alive=lambda: True)
        fil = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        fil.start()
        self.addCleanup(fil.join, 10)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        ingest(self.root, ANNONCE, self.httpd.cfg)

    def test_edge_premiere_reponse_lente_attendue(self):
        """Première réponse en 7 s : le tableau l'attend, il n'empile pas d'autres demandes."""
        from playwright.sync_api import sync_playwright

        # Compte les demandes reçues pendant la première : ne dépend pas de la vitesse du PC.
        vraie, suivi = assistant_ram.history, dict(appels=0, en_cours=False, empilees=0)

        def lente(*args, **kwargs):
            suivi["appels"] += 1
            suivi["empilees"] += suivi["en_cours"]
            if suivi["appels"] == 1:
                suivi["en_cours"] = True
                time.sleep(7)
                suivi["en_cours"] = False
            return vraie(*args, **kwargs)

        with patch.object(assistant_ram, "history", lente), sync_playwright() as pw:
            nav = pw.chromium.launch(channel="msedge", headless=True)
            try:
                page = nav.new_page()
                page.goto(self.httpd.origin, timeout=OUVERTURE_MS)
                page.locator(".flux-raw-details > summary").click(timeout=45000)
                page.locator("#list article").wait_for(timeout=OUVERTURE_MS)
                self.assertEqual(suivi["empilees"], 0, "la première demande a été abandonnée puis relancée")
                self.assertIn("Searcher local actif", page.inner_text("#status"))
            finally:
                nav.close()

    def test_edge_fenetre_conservee(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            nav = pw.chromium.launch(channel="msedge", headless=True)
            try:
                page = nav.new_page()
                page.set_default_timeout(10000)
                page.goto(self.httpd.origin, timeout=OUVERTURE_MS)
                page.locator(".flux-raw-details > summary").click(timeout=45000)
                page.click("#list article button", timeout=OUVERTURE_MS)
                page.fill("#verify [name=titre]", "déjà saisi")
                retard = dict(actif=True, vus=0)

                def ralentir(route):
                    if retard["actif"]:
                        retard["vus"] += 1
                        return  # pas de réponse : le tableau abandonne après 4,5 s
                    route.continue_()

                page.route("**/etat/0", ralentir)
                fin = time.monotonic() + 12
                while retard["vus"] < 2 and time.monotonic() < fin:
                    page.wait_for_timeout(100)
                self.assertGreaterEqual(retard["vus"], 2, "la première réponse a bien été abandonnée")
                # Un retard isolé : ni coupure affichée, ni liste vidée, ni saisie perdue.
                self.assertIn("Searcher local actif", page.inner_text("#status"))
                self.assertEqual(page.locator("#list article").count(), 1)
                self.assertEqual(page.input_value("#verify [name=titre]"), "déjà saisi")
                self.assertTrue(page.locator("#verify [name=titre]").is_visible())
                # Deuxième retard de suite : là, la panne s'affiche, mais la saisie reste.
                page.get_by_text("reconnexion automatique", exact=False).wait_for()
                self.assertTrue(page.locator("#verify [name=titre]").is_visible())
                retard["actif"] = False
                page.get_by_text("Searcher local actif", exact=False).wait_for()
                page.locator("#list article").wait_for()
            finally:
                nav.close()


if __name__ == "__main__":
    unittest.main()
