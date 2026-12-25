"""Écrans du tableau ouverts dans Edge, avec un stock d'exemple.

Hors ligne : serveur local sur un port libre, dossier temporaire.
"""
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import crm
from assistant_ram import Handler, Serveur
from searcher import config

JOUR = 86400
PIEGE = "<img src=x onerror=alert(1)>"


def remplir(root):
    """Stock d'exemple : ventes, téléphones à publier, article qui dort, annonces vues."""
    deals = [
        dict(titre="RAM DDR5 32 Go Corsair", niche="ddr5", statut="vendu", prix_achat_cts=4500, prix_revente_reel_cts=8500),
        dict(titre="iPhone 13 écran cassé", niche="iphone", statut="vendu", prix_achat_cts=12000,
             cout_reparation_cts=4000, prix_revente_reel_cts=26000),
        dict(titre="iPhone 12 " + PIEGE, niche="iphone", statut="recu", prix_achat_cts=9000, prix_revente_estime_cts=19000),
        dict(titre="iPhone 14 Pro", niche="iphone", statut="en_vente", prix_achat_cts=30000, prix_revente_estime_cts=42000),
        dict(titre="RAM DDR5 16 Go Kingston", niche="ddr5", statut="recu", prix_achat_cts=3000, prix_revente_estime_cts=5500),
    ]
    ids = [crm.ajouter_inventaire(root, d)["id"] for d in deals]
    for i, prix in enumerate([300, 310, 320, 330, 340, 150]):
        crm.noter_flux(root, dict(titre="iPhone 13 128 Go", prix=prix * 100, niche="iphone", vendeur="v%d" % i))
    vieux = time.time() - 20 * JOUR
    with closing(sqlite3.connect(Path(root) / "crm.sqlite")) as db, db:
        db.execute("UPDATE inventaire SET created_at=?, updated_at=? WHERE id=?", (vieux, vieux, ids[3]))
    return ids


class Ecrans(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ids = remplir(self.root)
        self.httpd = Serveur(("127.0.0.1", 0), Handler)
        self.httpd.origin = f"http://127.0.0.1:{self.httpd.server_port}"
        self.httpd.instance, self.httpd.root = "test", self.root
        self.httpd.cfg = dict(config(), port=self.httpd.server_port)
        self.httpd.worker = SimpleNamespace(is_alive=lambda: True)
        fil = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        fil.start()
        self.addCleanup(fil.join, 10)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def ouvrir(self, scenario):
        """Joue ``scenario(page)`` ; échoue sur toute erreur JavaScript ou alerte."""
        from playwright.sync_api import sync_playwright

        erreurs = []
        with sync_playwright() as pw:
            nav = pw.chromium.launch(channel="msedge", headless=True)
            try:
                page = nav.new_page(viewport=dict(width=1360, height=900))
                page.set_default_timeout(15000)
                page.on("pageerror", lambda e: erreurs.append(str(e)))
                page.on("dialog", lambda d: (erreurs.append("alerte " + d.message), d.dismiss()))
                page.goto(self.httpd.origin)
                page.get_by_text("Searcher local actif", exact=False).wait_for()
                scenario(page)
            finally:
                nav.close()
        self.assertEqual(erreurs, [])

    def vue(self, page, nom):
        page.click('button.nav[data-view="%s"]' % nom)
        page.locator("#view-" + nom).wait_for()

    def test_edge_pieces_radar_litiges_backups(self):
        def scenario(page):
            self.vue(page, "argus")
            page.locator("#pc-modele option").first.wait_for(state="attached")
            page.select_option("#pc-modele", "iPhone 13")
            page.select_option("#pc-piece", "batterie")
            page.fill("#pc-quantite", "2")
            page.fill("#pc-prix", "12,50")
            page.click("#pc-go")
            page.locator("#pc-out.ok").wait_for()
            self.assertIn("0 → 2", page.inner_text("#pc-out"))
            self.assertIn("25,00", page.inner_text("#pc-kpis"))
            page.locator("#pc-table tbody tr", has_text="iPhone 13").wait_for()

            self.vue(page, "croissance")
            page.locator("#mt-heures .heat-cell").nth(23).wait_for()
            page.locator("#mt-sous-cotes tbody tr", has_text="iPhone 13 128 Go").first.wait_for()

            self.vue(page, "alertes")
            page.click("#lt-add")
            page.fill("#lt-form [name=titre]", "iPhone 13 " + PIEGE)
            page.fill("#lt-ident", "490154203237519")
            self.assertFalse(page.locator("#lt-ident").evaluate("e => e.checkValidity()"))
            page.fill("#lt-ident", "490154203237518")
            page.click("#lt-form .btn.primary")
            page.locator("#lt-table tbody tr", has_text=PIEGE).wait_for()
            page.click("#bk-creer")
            page.locator("#bk-table .badge.ok", has_text="Vérifié").wait_for()

        self.ouvrir(scenario)


if __name__ == "__main__":
    unittest.main()
