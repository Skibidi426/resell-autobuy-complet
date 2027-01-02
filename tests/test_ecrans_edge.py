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
from unittest.mock import patch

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


def remplir_suite(root):
    """Objectifs, contrôles et temps, pour les photos d'écran et les vues déjà remplies."""
    from diagnostic_iphone import POINTS, enregistrer_diagnostic
    from objectifs_resell import definir_objectifs

    definir_objectifs(dict(objectif_profit_net=500, objectif_ca=1500, objectif_flips=10), root=root)
    for modele, echecs in (("iPhone 13", ()), ("iPhone 12", ("cameras", "true_tone")), ("iPhone 14 Pro", ("face_id",))):
        enregistrer_diagnostic(dict(modele=modele, batterie_pct=88, etat_cosmetique="tres_bon",
                                    points={p: p not in echecs for p in POINTS}), root=root)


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

    def ouvrir(self, scenario, viewport=None):
        """Joue ``scenario(page)`` ; échoue sur toute erreur JavaScript ou alerte."""
        from playwright.sync_api import sync_playwright

        erreurs = []
        with sync_playwright() as pw:
            nav = pw.chromium.launch(channel="msedge", headless=True)
            try:
                page = nav.new_page(viewport=viewport or dict(width=1360, height=900))
                page.set_default_timeout(15000)
                page.on("pageerror", lambda e: erreurs.append(str(e)))
                page.on("dialog", lambda d: (erreurs.append("alerte " + d.message), d.dismiss()))
                page.goto(self.httpd.origin, timeout=45000)
                # La première ouverture est lente sur la CI Windows ; les écrans gardent 15 s.
                page.get_by_text("Searcher local actif", exact=False).wait_for(timeout=45000)
                scenario(page)
            finally:
                nav.close()
        self.assertEqual(erreurs, [])

    def vue(self, page, nom):
        page.click('button.nav[data-view="%s"]' % nom)
        page.locator("#view-" + nom).wait_for()

    def test_edge_simulateur_dit_ce_qui_a_ete_lu(self):
        def simuler(page, titre, description, prix):
            for champ, valeur in (("titre", titre), ("desc", description), ("prix", prix)):
                page.fill("#sim-" + champ, valeur)
            page.click("#sim-go")
            page.locator("#sim-lecture", has_text="«").wait_for()
            return page.inner_text("#sim-out").lower()

        def scenario(page):
            self.vue(page, "regles")
            texte = simuler(page, "iPhone 13 128 Go", "caméra HS, bloqué iCloud", "90")
            self.assertIn("refusée", texte)
            self.assertIn("icloud", texte)
            self.assertNotIn("aucun\nred flags", texte)
            # Les règles seules acceptent cette RAM : l'écran doit dire que le chercheur l'écarte.
            page.evaluate("document.querySelector('#sim-out').replaceChildren()")
            texte = simuler(page, "RAM DDR5 16 Go SO-DIMM", "ne démarre plus, erreurs memtest " + PIEGE, "40")
            self.assertIn("le chercheur l’écarte", texte)
            self.assertNotIn("verdict · autobuy", texte)

        self.ouvrir(scenario)

    def test_edge_pieces_radar_litiges_backups(self):
        def scenario(page):
            self.vue(page, "argus")
            page.locator("#argus tbody tr", has_text="iPhone 13").wait_for()
            ligne = page.locator("#argus tbody tr", has_text="iPhone 13").first.inner_text()
            self.assertIn("190,00", ligne)  # cote prudente, celle qui décide
            self.assertIn("310,00", ligne)  # cote marché, pour comparer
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

    def test_edge_bandeau_tests_rouges(self):
        import etat_ci

        def scenario(page):
            page.locator("#ci-texte", has_text="rouges").wait_for()
            self.assertTrue(page.is_visible("#ci-rouge"))
            self.assertIn("Ne mets pas le bot à jour", page.inner_text("#ci-rouge"))
            self.assertEqual(page.get_attribute("#ci-texte a", "href"), "https://github.com/a/b/actions/runs/1")
            self.vue(page, "alertes")
            page.locator("#sys-details .badge.bad", has_text="rouges").wait_for()
            etat_ci._cache.update(etat="vert")
            page.reload()
            self.vue(page, "alertes")
            page.locator("#sys-details .badge.ok", has_text="verts").wait_for()
            self.assertFalse(page.is_visible("#ci-rouge"))

        rouge = dict(etat="rouge", en_cours=False, url="https://github.com/a/b/actions/runs/1",
                     date="2026-12-25T07:15:48Z", verifie_a=time.time())
        with patch.dict(etat_ci._cache, rouge):
            self.ouvrir(scenario)

    def test_edge_projection_sous_dix_ventes(self):
        def scenario(page):
            self.vue(page, "croissance")
            page.locator("#cr-status", has_text="Ventes enregistrées : 2 sur 10").wait_for()
            for ident in ("#cr-chart", "#cr-kpis", "#cr-legend", "#cr-jalons"):
                self.assertFalse(page.is_visible(ident), ident)
            page.fill("#cr-marge", "20")
            page.fill("#cr-rotation", "6")
            page.locator("#cr-chart svg").wait_for()
            self.assertTrue(page.locator("#cr-status").is_hidden())
            self.assertIn("hypothèse", page.inner_text("#cr-calib"))
            self.assertTrue(page.is_visible("#cr-kpis") and page.is_visible("#cr-jalons"))

            for _ in range(8):
                crm.ajouter_inventaire(self.root, dict(titre="RAM DDR5 16 Go", niche="ddr5", statut="vendu",
                                                       prix_achat_cts=3000, prix_revente_reel_cts=5000))
            page.fill("#cr-marge", "")
            page.fill("#cr-rotation", "")
            page.locator("#cr-calib", has_text="10 ventes réelles").wait_for()
            self.assertTrue(page.is_visible("#cr-chart svg"))

        self.ouvrir(scenario)

    def test_edge_studio_vide_et_iphone_avec_defaut(self):
        remplir_suite(self.root)

        def scenario(page):
            self.vue(page, "argus")
            page.locator("#dg-table tbody tr", has_text="iPhone 12").wait_for()
            for modele, statut in (("iPhone 12", "À vendre avec défaut"), ("iPhone 13", "Prêt à vendre"),
                                   ("iPhone 14 Pro", "À reprendre")):
                self.assertIn(statut, page.locator("#dg-table tbody tr", has_text=modele).inner_text())
            self.assertIn("dont 1 avec un défaut", page.inner_text("#dg-kpis"))
            tableau = page.locator("#rep-table").bounding_box()
            cadre = page.locator(".table-wrap:has(#rep-table)").bounding_box()
            self.assertLessEqual(tableau["width"], cadre["width"] + 1)  # toutes les pièces visibles
            self.vue(page, "revente")
            page.click("#rv-generer")
            page.locator("#rv-meta", has_text="Écris un titre").wait_for()
            self.assertEqual(page.input_value("#rv-out-titre"), "")
            page.fill("#rv-titre", "RAM DDR5 16 Go")
            page.click("#rv-generer")
            page.locator("#rv-meta", has_text="aperçu").wait_for()
            self.assertIn("16 Go", page.input_value("#rv-out-titre"))

        self.ouvrir(scenario)

    def test_edge_calculateur_sans_prix(self):
        def scenario(page):
            self.vue(page, "argus")
            page.locator("#rep-out", has_text="Marge nette").wait_for()
            for prix in ("", "abc"):
                page.fill("#rep-achat", prix)
                page.locator("#rep-out", has_text="Indique un prix").wait_for()
                self.assertNotIn("Marge nette", page.inner_text("#rep-out"))
                page.fill("#rep-achat", "0")
                page.locator("#rep-out", has_text="Marge nette").wait_for()

        self.ouvrir(scenario)

    def test_edge_telephone(self):
        def scenario(page):
            page.set_viewport_size(dict(width=390, height=844))
            for nom in ("journal", "vendeurs"):
                page.click('button.nav[data-view="%s"]' % nom)
                page.locator("#view-" + nom).wait_for()
                menu = page.locator(".sidebar").bounding_box()
                self.assertLess(menu["height"], 80)  # une page courte n'étire pas le menu
                icone = page.locator("button.nav.actif").bounding_box()
                self.assertTrue(0 <= icone["x"] and icone["x"] + icone["width"] <= 390, icone)
            stop = page.locator("#stop").bounding_box()
            self.assertLessEqual(stop["x"] + stop["width"], 380)

        self.ouvrir(scenario)

    def test_edge_objectifs_et_capital(self):
        def scenario(page):
            self.vue(page, "croissance")
            page.get_by_text("Aucun objectif fixé", exact=False).wait_for()
            page.click("#ob-edit")
            page.fill("#ob-form [name=objectif_profit_net]", "beaucoup")
            page.click("#ob-form .btn.primary")
            page.locator("#ob-form output.bad").wait_for()
            page.fill("#ob-form [name=objectif_profit_net]", "500,50")
            page.fill("#ob-form [name=objectif_flips]", "10")
            page.click("#ob-form .btn.primary")
            page.locator("#ob-jauges .gauge").nth(1).wait_for()
            self.assertEqual(page.locator("#ob-jauges .gauge").count(), 2)
            self.assertIn("140,00", page.inner_text("#ob-jauges"))  # 40 + 100 € sur deux ventes
            self.assertIn("2 sur 10", page.inner_text("#ob-jauges"))
            # Rouvrir montre les objectifs fixés : enregistrer ne les efface pas.
            page.click("#ob-edit")
            self.assertEqual(page.input_value("#ob-form [name=objectif_profit_net]"), "500,5")
            page.click("#ob-close")

            page.fill("#al-budget", "1000")
            page.press("#al-budget", "Enter")
            page.locator("#al-kpis", has_text="1 000,00").wait_for()
            page.locator("#al-parts .hbar").nth(1).wait_for()
            page.locator("#al-plan .mini > div").first.wait_for()
            page.locator("#al-alertes", has_text="iPhone 14 Pro (20 j)").wait_for()

        self.ouvrir(scenario)

    def test_edge_etiquette_et_temps(self):
        def scenario(page):
            self.vue(page, "stock")
            ligne = page.locator("#rh-table tbody tr", has_text="RAM DDR5 32 Go Corsair")
            ligne.locator("input").fill("30")
            ligne.locator("input").press("Enter")
            page.locator("#rh-table tbody tr", has_text="RAM DDR5 32 Go Corsair").locator(".badge.ok").wait_for()
            self.assertIn("80,00", page.locator("#rh-table tbody tr", has_text="Corsair").inner_text())  # 40 € en 30 min
            page.locator("#stock tbody tr", has_text=PIEGE).get_by_role("button", name="Étiquette").click()
            image = page.locator("#et-apercu")
            image.wait_for()
            image.evaluate("i => i.decode()")
            self.assertGreater(image.evaluate("i => i.naturalWidth"), 100)
            with page.context.expect_page() as fiche:
                page.click("#et-fiche")
            fiche.value.get_by_text("Fiche atelier", exact=False).first.wait_for()
            self.assertIn(PIEGE, fiche.value.inner_text("body"))

        self.ouvrir(scenario)

    def test_edge_controle_iphone(self):
        def scenario(page):
            self.vue(page, "argus")
            page.get_by_text("Aucun téléphone contrôlé", exact=False).wait_for()
            page.click("#dg-add")
            page.locator("#dg-points input").nth(13).wait_for()
            for case in page.locator("#dg-points input").all():
                case.check()
            page.uncheck("#dg-points [name=cameras]")
            page.fill("#dg-form [name=batterie_pct]", "87")
            page.fill("#dg-form [name=identifiant]", "490154203237519")
            page.click("#dg-form .btn.primary")
            page.locator("#dg-form output.bad", has_text="Luhn").wait_for()
            page.fill("#dg-form [name=identifiant]", "490154203237518")
            page.click("#dg-form .btn.primary")
            ligne = page.locator("#dg-table tbody tr", has_text="iPhone 13")
            ligne.wait_for()
            self.assertIn("Caméras", ligne.inner_text())
            self.assertIn("13 / 14", ligne.inner_text())
            with page.context.expect_page() as fiche:
                ligne.get_by_role("button", name="Certificat").click()
            fiche.value.get_by_text("défaut sur une caméra", exact=False).wait_for()
            # La correction repart du contrôle enregistré.
            ligne.get_by_role("button", name="Modifier le contrôle", exact=False).click()
            self.assertEqual(page.input_value("#dg-form [name=batterie_pct]"), "87")
            page.uncheck("#dg-points [name=face_id]")
            page.click("#dg-form .btn.primary")
            page.locator("#dg-table tbody tr .badge.bad", has_text="À reprendre").wait_for()
            self.assertEqual(page.locator("#dg-table tbody tr").count(), 1)

        self.ouvrir(scenario)

    def test_edge_calendrier_prepare_l_annonce(self):
        def scenario(page):
            self.vue(page, "revente")
            page.locator("#cp-semaine .day").nth(6).wait_for()
            self.assertEqual(page.locator("#cp-semaine .day").count(), 7)
            self.assertEqual(page.locator("#cp-semaine .slot").count(), 3)  # deux reçus, un à republier
            page.locator("#cp-semaine .slot.again", has_text="iPhone 14 Pro").wait_for()
            page.locator("#cp-semaine .slot", has_text="Kingston").click()
            self.assertEqual(page.input_value("#rv-titre"), "RAM DDR5 16 Go Kingston")

        self.ouvrir(scenario)

    def test_edge_argus_distingue_chargement_et_erreur(self):
        def scenario(page):
            page.route("**/api/argus/resume*", lambda route: route.fulfill(status=500, body="{}"))
            self.vue(page, "argus")
            page.locator("#argus-status", has_text="Argus indisponible").wait_for()
            self.assertIn("Argus illisible", page.inner_text("#argus"))
            self.assertEqual(page.locator("#argus .skeleton").count(), 0)

        self.ouvrir(scenario)

    def test_edge_argus_garde_le_tableau_apres_un_echec(self):
        def scenario(page):
            self.vue(page, "argus")
            page.locator("#argus tbody tr", has_text="iPhone 13").wait_for()
            self.assertTrue(page.locator("#argus-status").is_hidden())
            page.route("**/api/argus/resume*", lambda route: route.fulfill(status=500, body="{}"))
            self.vue(page, "cockpit")
            with page.expect_response(lambda reponse: "api/argus/resume" in reponse.url and reponse.status == 500):
                self.vue(page, "argus")
            page.locator("#view-argus .etat-vue", has_text="Données incomplètes").wait_for()
            self.assertIn("iPhone 13", page.locator("#argus").inner_text())
            self.assertNotIn("Argus indisponible", page.locator("#argus-status").inner_text())
            self.assertNotIn("Argus illisible", page.inner_text("#argus"))

        self.ouvrir(scenario)

    def test_edge_rentabilite_distingue_chargement_et_erreur(self):
        def scenario(page):
            self.vue(page, "marges")
            page.locator("#mg-ventes tbody tr").first.wait_for()
            self.assertTrue(page.locator("#mg-status").is_hidden())
            page.route("**/api/rentabilite/tableau*", lambda route: route.fulfill(status=500, body="{}"))
            page.select_option("#mg-niche", "iphone")
            page.locator("#mg-status", has_text="n'a pas pu être lue").wait_for()
            self.assertEqual(page.locator("#mg-kpis").inner_text().strip(), "")
            self.assertEqual(page.locator("#mg-mois").inner_text().strip(), "")
            self.assertFalse(page.locator("#mg-niches-carte").is_visible())
            self.assertEqual(page.locator("#mg-stock-sub").inner_text().strip(), "")
            self.assertEqual(page.locator("#mg-mention").inner_text().strip(), "")

        self.ouvrir(scenario)

    def test_edge_rentabilite_garde_les_chiffres_apres_un_echec(self):
        def scenario(page):
            self.vue(page, "marges")
            page.locator("#mg-ventes tbody tr").first.wait_for()
            avant = page.locator("#mg-kpis").inner_text()
            self.assertTrue(avant.strip())
            page.route("**/api/rentabilite/tableau*", lambda route: route.fulfill(status=500, body="{}"))
            self.vue(page, "cockpit")
            with page.expect_response(lambda reponse: "api/rentabilite/tableau" in reponse.url and reponse.status == 500):
                self.vue(page, "marges")
            page.locator("#view-marges .etat-vue", has_text="Données incomplètes").wait_for()
            self.assertEqual(page.locator("#mg-kpis").inner_text(), avant)
            self.assertNotIn("n'a pas pu être lue", page.locator("#mg-status").inner_text())

        self.ouvrir(scenario)

    def test_edge_rentabilite_premier_echec_affiche_erreur(self):
        def scenario(page):
            page.route("**/api/rentabilite/tableau*", lambda route: route.fulfill(status=500, body="{}"))
            self.vue(page, "marges")
            page.locator("#mg-status", has_text="n'a pas pu être lue").wait_for()
            self.assertEqual(page.locator("#mg-kpis").inner_text().strip(), "")
            self.assertEqual(page.locator("#mg-kpis .skeleton").count(), 0)

        self.ouvrir(scenario)

    def test_edge_cockpit_distingue_chargement_et_erreur(self):
        def scenario(page):
            page.locator("#kpis", has_text="bonne(s) affaire(s)").wait_for()
            self.assertTrue(page.locator("#cockpit-status").is_hidden())
            self.assertEqual(page.locator("#kpis .skeleton").count(), 0)
            page.route("**/api/radar/pepites*", lambda route: route.fulfill(status=500, body="{}"))
            page.click("#pepites-refresh")
            page.locator("#pepites-liste", has_text="Pépites indisponibles").wait_for()

        self.ouvrir(scenario)

    def test_edge_cockpit_garde_les_chiffres_apres_un_echec(self):
        def scenario(page):
            page.locator("#kpis", has_text="bonne(s) affaire(s)").wait_for()
            self.assertTrue(page.locator("#cockpit-status").is_hidden())
            page.route("**/api/crm/overview", lambda route: route.fulfill(status=500, body="{}"))
            with page.expect_response(lambda reponse: "api/crm/overview" in reponse.url and reponse.status == 500):
                with page.expect_response(lambda reponse: "api/stock/audit-reparations" in reponse.url):
                    page.click('button.nav[data-view="cockpit"]')
            self.assertIn("bonne(s) affaire(s)", page.locator("#kpis").inner_text())
            self.assertNotIn("Cockpit indisponible", page.locator("#cockpit-status").inner_text())
            self.assertGreater(page.locator("#kpis").locator("*").count(), 0)

        self.ouvrir(scenario)

    def test_edge_cockpit_premier_echec_affiche_indisponible(self):
        def scenario(page):
            page.route("**/api/crm/overview", lambda route: route.fulfill(status=500, body="{}"))
            page.reload()
            page.locator("#cockpit-status", has_text="Cockpit indisponible").wait_for()
            self.assertIn("Budget indisponible", page.locator("#budget").inner_text())
            self.assertEqual(page.locator("#kpis .skeleton").count(), 0)

        self.ouvrir(scenario)

    def test_edge_mes_annonces(self):
        import mes_annonces

        t = time.time()

        def releve(prix, ts):
            mes_annonces.ranger(self.root, [
                dict(article="7001", titre="iPhone 14 Pro", prix_cts=prix, vues=120, favoris=9, depuis=t - 20 * JOUR, url=""),
                dict(article="7002", titre="iPhone 12 " + PIEGE, prix_cts=19000, vues=None, favoris=None, depuis=None, url="")], ts)
            mes_annonces.preparer(self.root, ts)

        def scenario(page):
            self.vue(page, "mesannonces")
            page.locator("#ma-liste", has_text="désactivé").wait_for()
            releve(42000, t - JOUR)
            releve(42000, t)
            self.vue(page, "cockpit")
            self.vue(page, "mesannonces")
            carte = page.locator("#ma-liste article", has_text="iPhone 14 Pro")
            carte.get_by_text("À valider dans Discord").wait_for()
            self.assertIn("20 jours", carte.inner_text())
            self.assertIn(PIEGE, page.inner_text("#ma-liste"))  # affiché comme du texte
            page.locator("#ma-rapports li").wait_for()

        self.ouvrir(scenario)

    def test_edge_telephone_390_recherche_studio_annonces_cockpit(self):
        import mes_annonces

        t = time.time()
        mes_annonces.ranger(self.root, [
            dict(article="7001", titre="iPhone 14 Pro 128 Go écran à changer", prix_cts=42000, vues=120, favoris=9, depuis=t - 20 * JOUR, url="")], t)
        mes_annonces.preparer(self.root, t)

        def largeur(page):
            return page.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")

        def scenario(page):
            for nom in ("cockpit", "recherche", "revente", "mesannonces"):
                self.vue(page, nom)
                self.assertLessEqual(largeur(page), 1, nom)
            self.vue(page, "cockpit")
            page.locator("#pepites-filtres").wait_for()
            self.assertTrue(page.locator("#pepites-refresh").is_visible())
            self.vue(page, "recherche")
            page.locator("#rc-puces").wait_for()
            self.assertTrue(page.locator("#rc-modele").is_visible())
            self.assertTrue(page.locator("#rc-stockage").is_visible())
            page.fill("#rc-q", "écran cassé")
            page.click("#rc-form button[type=submit]")
            ligne = page.locator("#rc-table tbody tr", has_text="écran cassé")
            ligne.wait_for()
            wrap = page.locator("#rc-table").locator("xpath=..")
            self.assertLessEqual(wrap.evaluate("e => e.scrollWidth - e.clientWidth"), 1)
            detail = ligne.locator(".rc-mobile-detail")
            self.assertTrue(detail.is_visible())
            self.assertIn("cassé", detail.inner_text().lower())
            self.assertTrue(detail.locator(".badge").first.is_visible())
            self.assertTrue(page.locator("#rc-tri").is_visible())
            page.fill("#rc-q", "iPhone")
            page.select_option("#rc-tri", "achat_asc")
            page.locator("#rc-table tbody tr").first.wait_for()
            croissant = page.locator("#rc-table tbody tr .rc-mobile-prix").all_inner_texts()
            page.select_option("#rc-tri", "achat_desc")
            page.wait_for_function(
                "avant => JSON.stringify([...document.querySelectorAll('#rc-table tbody tr .rc-mobile-prix')].map(e => e.textContent)) !== JSON.stringify(avant)",
                arg=croissant,
            )
            decroissant = page.locator("#rc-table tbody tr .rc-mobile-prix").all_inner_texts()
            self.assertNotEqual(croissant, decroissant)
            self.assertLessEqual(largeur(page), 1)
            self.vue(page, "revente")
            page.locator("#sc-envoyer").scroll_into_view_if_needed()
            box = page.locator("#sc-envoyer").bounding_box()
            self.assertIsNotNone(box)
            self.assertLessEqual(box["x"] + box["width"], 390)
            self.assertGreaterEqual(box["height"], 40)
            self.vue(page, "mesannonces")
            carte = page.locator("#ma-liste article", has_text="iPhone 14 Pro")
            carte.wait_for()
            cadre = carte.bounding_box()
            self.assertLessEqual(cadre["x"] + cadre["width"], 390)
            self.assertLessEqual(largeur(page), 1)

        self.ouvrir(scenario, viewport=dict(width=390, height=844))

    def test_edge_regles_distingue_chargement_et_erreur(self):
        def scenario(page):
            self.vue(page, "regles")
            page.locator("#regles-status", has_text="règle(s)").wait_for()
            self.assertGreaterEqual(page.locator("#presets .preset").count(), 1)
            self.assertEqual(page.locator("#regles-liste .skeleton").count(), 0)

        self.ouvrir(scenario)

    def test_edge_regles_premier_echec_affiche_erreur(self):
        def scenario(page):
            page.route("**/api/autocop/regles*", lambda route: route.fulfill(status=500, body="{}"))
            self.vue(page, "regles")
            page.locator("#regles-status", has_text="Règles indisponibles").wait_for()
            self.assertIn("Règles indisponibles", page.inner_text("#regles-liste"))
            self.assertEqual(page.locator("#presets").inner_text().strip(), "")
            self.assertEqual(page.locator("#regles-liste .skeleton").count(), 0)

        self.ouvrir(scenario)

    def test_edge_regles_garde_la_liste_apres_un_echec(self):
        def scenario(page):
            self.vue(page, "regles")
            page.locator("#regles-status", has_text="règle(s)").wait_for()
            avant_liste = page.locator("#regles-liste").inner_text()
            avant_presets = page.locator("#presets").inner_text()
            self.assertTrue(avant_liste.strip())
            self.assertTrue(avant_presets.strip())
            page.route("**/api/autocop/regles*", lambda route: route.fulfill(status=500, body="{}"))
            self.vue(page, "cockpit")
            with page.expect_response(lambda reponse: "api/autocop/regles" in reponse.url and reponse.status == 500):
                self.vue(page, "regles")
            page.locator("#view-regles .etat-vue", has_text="Données incomplètes").wait_for()
            self.assertEqual(page.locator("#regles-liste").inner_text(), avant_liste)
            self.assertEqual(page.locator("#presets").inner_text(), avant_presets)
            self.assertNotIn("Règles indisponibles", page.locator("#regles-status").inner_text())
            self.assertNotIn("Règles indisponibles", page.inner_text("#regles-liste"))

        self.ouvrir(scenario)


if __name__ == "__main__":
    unittest.main()
