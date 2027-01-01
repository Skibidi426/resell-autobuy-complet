"""Tableau de bord de rentabilité : calculs par vente, cohérence avec la trésorerie, page Edge."""
import csv
import io
import re
import sys
import time
from datetime import datetime

import pytest

import compta_export
import crm
import reglages
from fiscalite_resell import calculer_fiscalite, enregistrer_taux_urssaf
from securite_vinted import FUSEAU
from tableau_rentabilite import payload_tableau
from test_crm_flux_live_reglages import _demarrer_serveur, _req
from tresorerie_resell import livre_police_csv, resume_tresorerie

MAINTENANT = datetime(2026, 3, 20, 12, tzinfo=FUSEAU).timestamp()
JOUR = 86400


def deal(root, titre, niche="iphone", statut="vendu", achat=10000, frais=500, rep=0, estime=20000, reel=20000,
         entree=10, vendu=0, pieces=(), maintenant=MAINTENANT):
    item = crm.ajouter_inventaire(root, dict(niche=niche, titre=titre, prix_achat_cts=achat, frais_vinted_cts=frais,
                                             cout_reparation_cts=rep, prix_revente_estime_cts=estime, statut="achete"))
    fin = maintenant - vendu * JOUR if statut == "vendu" else None
    with crm.database(root) as db:
        db.execute("UPDATE inventaire SET statut=?, prix_revente_reel_cts=?, prix_revente_estime_cts=?, created_at=?, "
                   "vendu_at=?, updated_at=? WHERE id=?",
                   (statut, reel if statut == "vendu" else None, estime, maintenant - (entree + vendu) * JOUR, fin, maintenant, item["id"]))
        for type_, cout, rembourse in pieces:
            db.execute("INSERT INTO pieces_posees(deal_id, type, etat, cout_cts, rembourse_cts, created_at) VALUES(?,?,?,?,?,?)",
                       (item["id"], type_, "neuve_compatible", cout, rembourse, maintenant))
    return item["id"]


def remplir(root, maintenant=MAINTENANT):
    return dict(
        gain=deal(root, "iPhone 13 écran", achat=9000, rep=5500, estime=19000, reel=21000,
                  pieces=[("ecran", 5000, 0), ("batterie", 1500, 1000)], maintenant=maintenant),
        perte=deal(root, "iPhone 12 batterie", achat=12000, rep=3000, reel=14000, vendu=1, maintenant=maintenant),
        ram=deal(root, "DDR5 32 Go", niche="ddr5", achat=4000, frais=0, estime=None, reel=7000, entree=4, maintenant=maintenant),
        ancien=deal(root, "iPhone 11", achat=5000, reel=9000, vendu=40, maintenant=maintenant),
        sans_prix=deal(root, "iPhone sans prix", reel=None, maintenant=maintenant),
        stock=deal(root, "iPhone 14", statut="en_vente", achat=15000, estime=30000, maintenant=maintenant),
        piege=deal(root, "iPhone XR", statut="en_vente", achat=9000, estime=8000, maintenant=maintenant),
        annule=deal(root, "Annulé", statut="annule", maintenant=maintenant),
    )


def lire(root, taux=0.0, **query):
    return payload_tableau(root, query=query, cfg={"taux_urssaf": taux}, maintenant=MAINTENANT)


def test_chaque_vente_au_centime(tmp_path):
    ids = remplir(tmp_path)
    r = lire(tmp_path, periode="mois")
    ventes = {v["id"]: v for v in r["ventes"]}
    assert set(ventes) == {ids["gain"], ids["perte"], ids["ram"]}
    gain = ventes[ids["gain"]]
    # Pièces : 50 + 15 - 10 remboursés = 55 €. Net : 210 - 90 - 5 - 55 = 60 €.
    assert (gain["reparation_cts"], gain["net_cts"], gain["ecart_prevu_cts"], gain["jours"]) == (5500, 6000, 2000, 10.0)
    assert (gain["marge_pct"], gain["roi_pct"]) == (28.6, 40.0)
    assert ventes[ids["perte"]]["net_cts"] == -1500
    assert ventes[ids["ram"]]["ecart_prevu_cts"] is None
    t = r["total"]
    assert (t["nb"], t["nb_pertes"], t["vente_cts"], t["net_cts"], t["net_moyen_cts"]) == (3, 1, 42000, 7500, 2500)
    # Les parts redonnent exactement le prix de vente.
    assert t["achat_cts"] + t["frais_cts"] + t["reparation_cts"] + t["cotisations_cts"] + t["net_cts"] == t["vente_cts"]


def test_reparations_stock_et_mois(tmp_path):
    ids = remplir(tmp_path)
    r = lire(tmp_path)
    rep = r["reparations"]
    assert (rep["nb"], rep["total_cts"], rep["moyenne_cts"]) == (2, 8500, 4250)
    assert [(x["libelle"], x["nb"], x["cout_cts"]) for x in rep["par_type"]] == [
        ("Écran", 1, 5000), ("Batterie", 1, 500), ("Sans détail au carnet", None, 3000)]
    st = r["stock"]
    assert (st["nb"], st["cout_cts"], st["marge_attendue_cts"]) == (2, 25000, 13000)
    assert [x["id"] for x in st["a_suivre"]] == [ids["sans_prix"], ids["piege"]]
    assert [m["mois"] for m in r["par_mois"]][-2:] == ["2026-02", "2026-03"] and len(r["par_mois"]) == 12
    assert [m["net_cts"] for m in r["par_mois"]][-2:] == [3500, 7500]


def test_memes_chiffres_que_tresorerie_et_fiscalite(tmp_path):
    remplir(tmp_path)
    cfg = {"taux_urssaf": 0.123}
    total = lire(tmp_path, taux=0.123, periode="tout")["total"]
    tresorerie = resume_tresorerie(tmp_path, cfg, MAINTENANT)
    assert total["cotisations_cts"] > 0
    assert (total["net_cts"], total["vente_cts"]) == (tresorerie["ventes_nettes_cts"], tresorerie["ventes_encaissees_cts"])
    fisc = calculer_fiscalite(tmp_path, cfg=cfg, maintenant=MAINTENANT)
    assert (total["vente_cts"], total["cotisations_cts"]) == (fisc["ca_encaisse_cts"], fisc["cotisations_cts"])


def test_filtres_et_base_vide(tmp_path):
    vide = lire(tmp_path)
    assert vide["total"]["nb"] == 0 and vide["total"]["marge_pct"] is None and vide["ventes"] == []
    assert not (tmp_path / "crm.sqlite").exists()
    remplir(tmp_path)
    assert lire(tmp_path, niche="ddr5")["total"]["net_cts"] == 3000
    assert lire(tmp_path, periode="tout")["total"]["nb"] == 4
    for mauvais in ({"niche": "x"}, {"periode": "x"}):
        with pytest.raises(ValueError):
            lire(tmp_path, **mauvais)
    srv, _ = _demarrer_serveur(tmp_path)
    try:
        assert _req(srv, "GET", "/api/rentabilite/tableau?periode=tout")[0] == 200
        assert _req(srv, "GET", "/api/rentabilite/tableau?niche=x")[0] == 400
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.skipif(sys.platform != "win32", reason="Edge Windows")
def test_edge_page_rentabilite(tmp_path, monkeypatch):
    playwright = pytest.importorskip("playwright.sync_api")
    monkeypatch.setattr(reglages, "FICHIER", tmp_path / "reglages.json")
    srv, _ = _demarrer_serveur(tmp_path)
    try:
        with playwright.sync_playwright() as pw:
            nav = pw.chromium.launch(channel="msedge", headless=True)
            page = nav.new_page(viewport={"width": 1280, "height": 900}, timezone_id="UTC")
            page.set_default_timeout(60000)
            playwright.expect.set_options(timeout=60000)
            erreurs = []
            page.on("pageerror", lambda e: erreurs.append(str(e)))
            page.goto(srv.origin, timeout=90000)
            page.click('button.nav[data-view="marges"]')
            ventes = page.locator("#mg-ventes tbody")
            playwright.expect(ventes).to_contain_text("Aucune vente ce mois-ci")
            playwright.expect(page.locator("#mg-stock")).to_contain_text("Le stock est vide")

            remplir(tmp_path, datetime.now(FUSEAU).timestamp())
            page.click('#mg-periode [data-periode="tout"]')
            playwright.expect(ventes.locator("tr")).to_have_count(4)
            playwright.expect(page.locator("#mg-kpis")).to_contain_text(re.compile(r"\+110,00\s€"))
            playwright.expect(page.locator("#mg-rep")).to_contain_text("Écran")
            playwright.expect(page.locator("#mg-stock")).to_contain_text("Vendu sans prix de vente")
            page.select_option("#mg-niche", "ddr5")
            playwright.expect(ventes.locator("tr")).to_have_count(1)
            ventes.get_by_role("button", name="DDR5 32 Go").click()
            playwright.expect(page.locator("#deal-form [name=titre]")).to_have_value("DDR5 32 Go")
            page.keyboard.press("Escape")

            # Vendu le 1er avril à 0 h 30 à Paris, encore le 31 mars en UTC : la date suit le filtre.
            nuit = datetime(2026, 4, 1, 0, 30, tzinfo=FUSEAU).timestamp()
            deal(tmp_path, "DDR4 de minuit", niche="ddr4", maintenant=nuit)
            assert lire(tmp_path, niche="ddr4", periode="2026-04")["total"]["nb"] == 1
            page.select_option("#mg-niche", "ddr4")
            playwright.expect(ventes).to_contain_text("01/04/2026")
            page.set_viewport_size({"width": 390, "height": 844})
            for _ in range(40):  # le graphique est redessiné peu après le changement de taille
                if tient := page.evaluate("document.documentElement.scrollWidth <= innerWidth"):
                    break
                page.wait_for_timeout(250)
            assert tient
            assert erreurs == []
            nav.close()
    finally:
        srv.shutdown()
        srv.server_close()


def test_compta_donne_les_memes_chiffres(tmp_path):
    """Achat en mars, vente en avril, 12,8 % de cotisations : Rentabilité, Fiscalité et exports concordent."""
    mars = datetime(2026, 3, 20, 12, tzinfo=FUSEAU).timestamp()
    avril = datetime(2026, 4, 2, 12, tzinfo=FUSEAU).timestamp()
    enregistrer_taux_urssaf({"taux_pct": 12.8}, root=tmp_path)
    for titre, prix in (("Vendu", 10000), ("Sans prix", None)):
        fiche = crm.ajouter_inventaire(tmp_path, dict(
            niche="ddr5", titre=titre, prix_achat_cts=4000, frais_vinted_cts=500, cout_reparation_cts=1000,
            statut="vendu", prix_revente_reel_cts=prix))
        with crm.database(tmp_path) as db:
            db.execute("UPDATE inventaire SET created_at=?, vendu_at=?, updated_at=? WHERE id=?", (mars, avril, avril, fiche["id"]))
    attendu = payload_tableau(tmp_path, {"periode": "2026-04"})["total"]
    assert (attendu["nb"], attendu["net_cts"], attendu["cotisations_cts"]) == (1, 3220, 1280)

    fisc = calculer_fiscalite(root=tmp_path, periode="2026-04")
    assert (fisc["benefice_net_net_cts"], fisc["nb_ventes"], fisc["nb_ventes_sans_prix"]) == (3220, 1, 1)

    lignes = {x["mois"]: x for x in csv.DictReader(
        io.StringIO(compta_export.export_csv(tmp_path).decode("utf-8-sig")), delimiter=";")}
    assert (lignes["2026-03"]["achats_eur"], lignes["2026-03"]["ventes_eur"]) == ("80.00", "0.00")
    assert (lignes["2026-04"]["achats_eur"], lignes["2026-04"]["ventes_eur"]) == ("0.00", "100.00")
    assert lignes["2026-04"]["net_apres_urssaf_eur"] == "32.20"
    assert float(lignes["2026-04"]["roi_pct"]) == pytest.approx(attendu["roi_pct"], abs=0.1)
    page = compta_export.export_html(tmp_path, "2026-04")
    assert "32,20 €" in page and "Cotisations URSSAF" in page


def test_mois_comptable_a_l_heure_de_paris(tmp_path, monkeypatch):
    """1er avril 0 h 30 à Paris, encore le 31 mars en UTC : achat et vente comptent en avril."""
    monkeypatch.setenv("TZ", "UTC")
    if hasattr(time, "tzset"):
        time.tzset()
    else:  # Windows : la machine est simulée en UTC
        monkeypatch.setattr(compta_export.time, "localtime", time.gmtime)
    try:
        nuit = datetime(2026, 4, 1, 0, 30, tzinfo=FUSEAU).timestamp()
        deal(tmp_path, "DDR5 de minuit", niche="ddr5", achat=4000, frais=0, reel=7000, entree=0, maintenant=nuit)
        lignes = list(csv.DictReader(io.StringIO(compta_export.export_csv(tmp_path, "2026-04").decode("utf-8-sig")), delimiter=";"))
        assert [(x["mois"], x["achats_eur"], x["ventes_eur"]) for x in lignes] == [("2026-04", "40.00", "70.00")]
        assert not list(csv.DictReader(io.StringIO(compta_export.export_csv(tmp_path, "2026-03").decode("utf-8-sig")), delimiter=";"))
        assert [compta_export._mois_de({"created_at": x}) for x in (None, "", 0, -1)] == ["—"] * 4
        assert "01/04/2026" in livre_police_csv(tmp_path)
    finally:
        monkeypatch.undo()
        if hasattr(time, "tzset"):
            time.tzset()


@pytest.mark.skipif(sys.platform != "win32", reason="Edge Windows")
def test_edge_page_stock(tmp_path, monkeypatch):
    playwright = pytest.importorskip("playwright.sync_api")
    monkeypatch.setattr(reglages, "FICHIER", tmp_path / "reglages.json")
    srv, _ = _demarrer_serveur(tmp_path)
    try:
        with playwright.sync_playwright() as pw:
            nav = pw.chromium.launch(channel="msedge", headless=True)
            page = nav.new_page(viewport={"width": 1280, "height": 900})
            page.set_default_timeout(60000)
            playwright.expect.set_options(timeout=60000)
            erreurs = []
            page.on("pageerror", lambda e: erreurs.append(str(e)))
            page.goto(srv.origin, timeout=90000)
            page.click('button.nav[data-view="stock"]')
            playwright.expect(page.locator("#rotation")).to_contain_text("Ajoute un deal")

            remplir(tmp_path, datetime.now(FUSEAU).timestamp())
            page.select_option("#s-statut", "vendu")
            lignes = page.locator("#stock tbody tr")
            playwright.expect(lignes).to_have_count(5)
            # Vendu sans prix : à compléter, jamais une marge de 0 €.
            playwright.expect(lignes.filter(has_text="iPhone sans prix")).to_contain_text("prix à saisir")
            playwright.expect(page.locator(".kcard", has_text="iPhone sans prix")).to_contain_text("prix à saisir")
            playwright.expect(page.locator("#marge-chart")).not_to_contain_text("iPhone sans prix")
            playwright.expect(page.locator("#rotation tr")).to_have_count(2)

            # 110 € de profit sur 92 minutes : la vente sans prix n'entre pas dans le calcul.
            playwright.expect(page.locator("#rh-kpis")).to_contain_text(re.compile(r"71,74\s€.*1 vente\(s\) sans prix", re.S))
            playwright.expect(page.locator("#rh-table tbody tr")).to_have_count(4)

            kpis = page.locator("#fonds-kpis")
            playwright.expect(kpis).to_contain_text("Disponible")
            page.fill("#fonds", "1000")
            playwright.expect(kpis).to_contain_text(re.compile(r"capital 1\s000,00\s€ compris"))
            page.fill("#fonds", "abc")
            playwright.expect(page.locator("#liquidites")).to_have_text("capital invalide")

            playwright.expect(page.locator(".kcol:visible")).to_have_count(7)
            page.set_viewport_size({"width": 390, "height": 844})
            playwright.expect(page.locator(".kcol:visible")).to_have_count(1)  # colonnes vides masquées
            assert erreurs == []
            nav.close()
    finally:
        srv.shutdown()
