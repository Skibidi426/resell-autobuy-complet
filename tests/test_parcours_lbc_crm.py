"""Import manuel et CRM sur boucle locale, sans moteur d'achat."""
from contextlib import contextmanager
import sys

import pytest

import leboncoin_searcher as lbc
import searcher
from test_crm_flux_live_reglages import _demarrer_serveur, _req
from test_leboncoin_searcher import ad, ad_iphone, page


@contextmanager
def tableau(root):
    serveur, fil = _demarrer_serveur(root, {"leboncoin_actif": False})
    try:
        yield serveur
    finally:
        serveur.shutdown()
        serveur.server_close()
        fil.join(timeout=3)


@pytest.fixture
def donnees(tmp_path):
    source = tmp_path / "recherche.html"
    source.write_text(page(ad(), ad_iphone()), encoding="utf-8")
    cfg = dict(searcher.config(), dry_run=True, leboncoin_actif=False,
               niches_actives=["iphone", "ddr5"])
    for _ in range(2):
        assert lbc.main(["--fichier", str(source), "--root", str(tmp_path)]) == lbc.CODE_OK
        searcher.scan(tmp_path, cfg)
    return tmp_path


def test_import_manuel_et_stock_apres_redemarrage(donnees):
    stock = "/api/crm/inventaire"
    flux = "/api/flux/annonces?depuis_id=0&niche="
    with tableau(donnees) as srv:
        code, resultat = _req(srv, "GET", flux + "tous")
        assert code == 200 and len(resultat["annonces"]) == 2
        code, resultat = _req(srv, "GET", flux + "ddr5")
        assert code == 200
        annonce, = resultat["annonces"]
        assert annonce["plateforme"] == "leboncoin" and annonce["prix"] == 40
        code, fiche = _req(srv, "POST", stock, {
            "titre": annonce["titre"], "prix_achat_cts": 4000,
            "prix_revente_estime_cts": 5500,
        })
        assert code == 201
        chemin = f"{stock}/{fiche['id']}"
        assert _req(srv, "PATCH", chemin, {"statut": "en_vente"})[0] == 200
    with tableau(donnees) as srv:
        code, articles = _req(srv, "GET", stock)
        assert code == 200 and len(articles) == 1
        assert articles[0]["titre"] == annonce["titre"]
        assert articles[0]["statut"] == "en_vente"
        assert _req(srv, "DELETE", chemin)[0] == 200
        assert _req(srv, "GET", stock) == (200, [])


@pytest.mark.skipif(sys.platform != "win32", reason="Edge Windows")
def test_edge_filtre_leboncoin_local(donnees):
    from playwright.sync_api import expect, sync_playwright

    # Machine chargée : les délais Playwright par défaut (5 s) expirent alors que
    # le clic est en cours ou que le flux local se rafraîchit. On attend plus longtemps.
    expect.set_options(timeout=20000)

    with tableau(donnees) as srv, sync_playwright() as pw:
        navigateur = pw.chromium.launch(channel="msedge", headless=True)
        try:
            onglet = navigateur.new_page(service_workers="block")
            onglet.route("**/*", lambda r: r.continue_()
                         if r.request.url.startswith(srv.origin + "/") else r.abort())
            erreurs = []
            onglet.on("pageerror", lambda exc: erreurs.append(str(exc)))
            onglet.goto(srv.origin, timeout=30000)
            onglet.locator('[data-view="cockpit"]').click(timeout=30000)
            cartes = onglet.locator("#flux-live-cards")
            onglet.locator("#flux-f-ddr5").click(timeout=30000)
            expect(cartes).to_contain_text("RAM DDR5")
            expect(cartes).to_contain_text("Leboncoin")
            onglet.locator("#flux-f-iphone").click(timeout=30000)
            expect(cartes).to_contain_text("iPhone 13")
            expect(cartes).not_to_contain_text("RAM DDR5")
            assert not erreurs
        finally:
            navigateur.close()
