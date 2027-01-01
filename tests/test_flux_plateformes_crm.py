"""Flux du cockpit : Vinted et Leboncoin dans une seule vue, avec les mêmes filtres."""
import re
import sys

import pytest

import flux_crm
import reglages
from test_crm_flux_live_reglages import _demarrer_serveur, _inserer_event

LBC = "https://www.leboncoin.fr/ad/informatique/%d"
VINTED = "https://www.vinted.fr/items/%d"


def ram(root, n, url, **champs):
    return _inserer_event(root, {"niche": "ddr5", "titre": f"RAM DDR5 n{n}", "prix": 3000 + n, "go": 32, "url": url % n, **champs})


def lire(root, **q):
    return flux_crm.payload_flux_annonces(root, {"dry_run": True}, {k: str(v) for k, v in q.items()})["annonces"]


def test_leboncoin_visible_malgre_beaucoup_d_annonces_vinted(tmp_path):
    ram(tmp_path, 1, LBC, source_collecte="chatgpt_lbc")
    ram(tmp_path, 2, LBC, source_collecte="<b>autre</b>")
    for n in range(10, 60):
        ram(tmp_path, n, VINTED)
    assert {a["plateforme"] for a in lire(tmp_path)} == {"vinted"}  # les 40 dernières : toutes Vinted
    lbc = lire(tmp_path, plateforme="leboncoin", limit=5)
    assert [(a["titre"], a["source_collecte"]) for a in lbc] == [("RAM DDR5 n2", ""), ("RAM DDR5 n1", "chatgpt_lbc")]
    vinted = lire(tmp_path, plateforme="vinted", niche="ddr5", limit=100)
    assert len(vinted) == 50 and {a["plateforme"] for a in vinted} == {"vinted"}


def test_plateforme_d_apres_l_hote_reel(tmp_path):
    """Une URL Vinted qui cite Leboncoin reste Vinted et ne prend la place d'aucune annonce Leboncoin."""
    hotes = ("https://leboncoin.fr", "https://www.leboncoin.fr", "https://m.leboncoin.fr", "https://WWW.LEBONCOIN.FR")
    for n, hote in enumerate(hotes, 1):
        ram(tmp_path, n, hote + "/ad/informatique/%d")
    for n in range(10, 30):
        ram(tmp_path, n, "https://www.vinted.fr/items/%d?ref=https://www.leboncoin.fr/ad/x/1")
    vinted = lire(tmp_path, plateforme="vinted")
    assert len(vinted) == 20 and {a["plateforme"] for a in vinted} == {"vinted"}
    lbc = lire(tmp_path, plateforme="leboncoin", limit=4)  # 20 lignes lues en base au plus
    assert len(lbc) == 4 and {a["plateforme"] for a in lbc} == {"leboncoin"}
    with pytest.raises(ValueError):
        lire(tmp_path, plateforme="ebay' OR 1=1")


@pytest.mark.skipif(sys.platform != "win32", reason="Edge Windows")
def test_edge_filtres_badges_et_etats(tmp_path, monkeypatch):
    playwright = pytest.importorskip("playwright.sync_api")
    monkeypatch.setattr(reglages, "FICHIER", tmp_path / "reglages.json")
    ram(tmp_path, 1, LBC, source_collecte="chatgpt_lbc", localisation="Lyon 69003")
    for n in range(10, 55):
        ram(tmp_path, n, VINTED)
    srv, _ = _demarrer_serveur(tmp_path)
    try:
        with playwright.sync_playwright() as pw:
            nav = pw.chromium.launch(channel="msedge", headless=True)
            page = nav.new_page(viewport={"width": 390, "height": 844})
            page.set_default_timeout(60000)
            playwright.expect.set_options(timeout=60000)
            erreurs = []
            page.on("pageerror", lambda e: erreurs.append(str(e)))
            page.goto(srv.origin, timeout=90000)
            flux, cartes = page.locator("#flux-live-cards"), page.locator("#flux-live-cards .flux-card")

            playwright.expect(flux).to_contain_text("Aucun iPhone pour le moment")
            page.click("#flux-f-ddr5")
            playwright.expect(cartes).to_have_count(40)
            page.click("#flux-p-leboncoin")
            playwright.expect(cartes).to_have_count(1)
            playwright.expect(cartes).to_contain_text("Leboncoin · Manuel")
            playwright.expect(cartes).to_contain_text("ChatGPT × LBC")
            playwright.expect(cartes).to_contain_text("Lyon")
            playwright.expect(page.locator("#flux-compteur")).to_have_text("1 annonce")
            assert cartes.locator("button", has_text=re.compile("AUTOBUY")).count() == 0
            assert page.get_attribute("#flux-p-leboncoin", "aria-pressed") == "true"
            assert page.get_attribute("#flux-p-toutes", "aria-pressed") == "false"

            # Une annonce Vinted arrive : elle ne s'affiche pas sous Leboncoin. Une annonce Leboncoin, si.
            ram(tmp_path, 70, VINTED)
            ram(tmp_path, 71, LBC)
            playwright.expect(cartes).to_have_count(2)
            playwright.expect(cartes.first).to_contain_text("RAM DDR5 n71")
            playwright.expect(flux).not_to_contain_text("RAM DDR5 n70")

            # Le message vide disparaît à la première annonce du filtre.
            page.click("#flux-f-ddr4")
            playwright.expect(flux).to_contain_text("Aucune barrette DDR4 sur Leboncoin")
            _inserer_event(tmp_path, {"niche": "ddr4", "titre": "RAM DDR4 neuve", "prix": 2000, "go": 16, "url": LBC % 80})
            playwright.expect(cartes).to_have_count(1)
            playwright.expect(flux).not_to_contain_text("Aucune barrette")

            # iPhone exclu de réparation : visible d'un coup d'œil, jamais « Admissible ».
            _inserer_event(tmp_path, {"niche": "iphone", "titre": "iPhone 13 bloqué iCloud", "prix": 4000, "url": LBC % 90})
            page.click("#flux-f-iphone")
            playwright.expect(cartes).to_have_count(1)
            playwright.expect(cartes.locator(".flux-badges-top")).to_contain_text("Exclu")
            playwright.expect(cartes.locator(".flux-badges-top")).not_to_contain_text("Admissible")
            page.click("#flux-f-ddr4")

            # Serveur en panne : message clair, pas de cartes de l'ancien filtre, reprise automatique.
            page.route("**/api/flux/**", lambda r: r.abort())
            page.click("#flux-p-vinted")
            playwright.expect(flux).to_contain_text("Annonces indisponibles")
            playwright.expect(cartes).to_have_count(0)
            page.unroute("**/api/flux/**")
            page.click("#flux-f-ddr5")
            playwright.expect(cartes).to_have_count(40)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert erreurs == []
            nav.close()
    finally:
        srv.shutdown()
        srv.server_close()
