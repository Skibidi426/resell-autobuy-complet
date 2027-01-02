"""« Fonctionne, sous le prix » : téléphone qui marche, acheté à la main uniquement."""
import json
import os
import sys

import pytest

import achat
import alerte_fonctionne as F
import flux_crm
import moteur_rentabilite as M
import reglages
import searcher
from etiquettes_annonce import lire as etiquettes
from test_crm_flux_live_reglages import _demarrer_serveur, _inserer_event
from test_chaine_vinted import CFG, MP, PHOTOS, article, chaine, hors_ligne, relire_et_envoyer  # noqa: F401

MARCHE = "Téléphone en bon état, tout fonctionne parfaitement. Face ID OK."
IPHONE_14 = article("5000101", "iPhone 14 128 Go", "170.00", MARCHE + " Batterie 88 %.")


def juger(prix, description=MARCHE, titre="iPhone 14 128 Go", **cfg):
    return M.evaluer(dict(titre=titre, description=description), cfg=dict(M.defauts(), **cfg), prix_euros=prix)


def test_alerte_avec_la_marge_du_calibrage():
    r = juger(170)
    assert F.est_fonctionne(r) and F.a_signaler(r)
    # 250 de revente - 170 - 14,19 (port 4,99 + protection 0,70 et 5 %)
    assert (r["revente"], r["reparations"], r["frais"], r["profit"]) == (250, 0, 14.19, 65.81)
    # Jamais un achat automatique : pour le moteur d'achat, l'annonce reste refusée.
    assert r["statut"] == "rejet" and r["pepite"] is False and not r["suspect"]


def test_reglage_abime_ne_casse_pas_le_moteur():
    r = juger(170, revente={"iPhone 14|128": "abîmé"})
    assert r["statut"] == "rejet" and r["motifs"] == ["pas un écran cassé"] and not F.est_fonctionne(r)


def test_prix_max_exact_et_plafond_livre():
    limite = juger(170)["prix_max"]
    assert F.est_fonctionne(juger(limite)) and juger(limite)["profit"] >= 40
    assert not F.est_fonctionne(juger(limite + 1))
    cher = juger(189, titre="iPhone 14 Pro Max 128 Go")
    assert cher["prix_max"] == 190  # 195 € port compris, même si la marge permettrait plus
    assert not F.est_fonctionne(juger(191, titre="iPhone 14 Pro Max 128 Go"))


def test_batterie_sous_80_payee_dans_la_marge():
    r = juger(150, MARCHE + " Batterie 76 %.")
    assert F.est_fonctionne(r) and r["reparations"] == 32 and r["classification"]["pannes"] == ["batterie"]
    assert r["prix_max"] < juger(150)["prix_max"]
    assert juger(150, MARCHE + " Batterie 81 %.")["reparations"] == 0
    assert not F.est_fonctionne(juger(165, MARCHE + " Batterie 76 %."))


def test_prix_anormalement_bas_marque_suspect():
    assert juger(120)["suspect"] and F.est_fonctionne(juger(120))
    assert not juger(155)["suspect"]


def test_revente_baissee_dans_le_crm_respectee():
    assert not F.est_fonctionne(juger(170, revente={"iPhone 14|128": 200}))


@pytest.mark.parametrize("description", [
    "iPhone 14 en parfait état.", "Bon état, prix négociable.", "Main propre", "Face ID OK, prix ferme.",
    "Vendu sans test, je ne sais pas s'il fonctionne.", "Non testé, fonctionne peut-être.",
    "Tout fonctionne sauf le Face ID.", "Fonctionne très bien, vitre arrière cassée.",
    "Fonctionne parfaitement mais l'écran est fissuré.", "Tout fonctionne, caméra HS.",
    "Tout fonctionne. iCloud bloqué.", "Fonctionne mais rayures profondes sur l'écran.",
    "Ne fonctionne plus.", "Tout fonctionne, écran non d'origine.",
    "Detalle de la pantalla, funciona muy bien.",
])
def test_defaut_doute_ou_silence_pas_d_alerte(description):
    assert not F.a_signaler(juger(150, description))


@pytest.mark.parametrize("description", [
    "Funziona perfettamente, nessun difetto.", "Funciona perfectamente.", "Alles funktioniert einwandfrei.",
    "Everything works, no issues.", "En bon état de fonctionnement.",
])
def test_toutes_les_langues_de_vinted(description):
    assert F.est_fonctionne(juger(150, description))


def test_iphone_12_mini_et_modeles_hors_liste_exclus():
    for titre in ("iPhone 12 mini 128 Go", "iPhone X 64 Go", "Coque iPhone 14"):
        assert not F.a_signaler(juger(45, titre=titre))


def test_ecran_casse_inchange():
    r = juger(80, "Écran fissuré, tout le reste fonctionne. Batterie 88 %.", titre="iPhone 13 128 Go écran cassé")
    assert r["statut"] == "confirmee" and "alerte" not in r


def test_de_la_page_a_discord_et_au_crm(tmp_path, monkeypatch):
    canal = MP()
    chaine(tmp_path, monkeypatch, IPHONE_14, canal)
    (fiche,) = searcher.fresh(tmp_path, 0)
    assert fiche["motif"] == "" and F.est_fonctionne(fiche["rentabilite"])

    (alerte,) = canal.alertes()
    carte = alerte["embed"].to_dict()
    texte = json.dumps(carte, ensure_ascii=False)
    assert "view" not in alerte  # aucun bouton d'achat
    assert carte["title"].startswith("✅ FONCTIONNE, SOUS LE PRIX") and "PÉPITE" not in texte
    assert "Achat manuel uniquement" in texte and "Fonctionne, sous le prix" in texte
    assert ("fonctionne", "oui") in {(e["etiquette"], e["valeur"]) for e in etiquettes(fiche)}

    (crm,) = flux_crm.payload_flux_annonces(tmp_path, CFG)["annonces"]
    assert crm["verdict"]["code"] == "fonctionne" and crm["achat_manuel"] and crm["admissible"]
    assert flux_crm._relire_annonce(tmp_path, crm["id"], crm["url"], "iphone", 17000)[1].endswith("manuel uniquement.")
    assert M.annoter_affichage([fiche])[0]["motif"].startswith("Fonctionne, sous le prix")

    assert relire_et_envoyer(tmp_path, canal)["rentabilite"]["alerte"] == "fonctionne"  # avis de Claude sur chaque alerte
    chaine(tmp_path, monkeypatch, IPHONE_14, canal)
    assert len(canal.alertes()) == 1
    chaine(tmp_path, monkeypatch, dict(IPHONE_14, prix="150.00"), canal)
    assert len(canal.alertes()) == 2


def test_copie_au_salon_marque_le_prix_suspect():
    import salon_annonces

    rent = juger(120)
    x = dict(titre="iPhone 14", prix=12000, url="https://www.vinted.fr/items/1", niche="iphone", photos=PHOTOS, rentabilite=rent)
    texte = json.dumps(salon_annonces.carte(x, rent).to_dict(), ensure_ascii=False)
    assert "Fonctionne, sous le prix · prix suspect" in texte and "aucun paiement par le bot" in texte


def test_autocop_arme_ne_tente_jamais_l_achat(tmp_path, monkeypatch):
    """Même avec l'autocop actif, la boucle passe son chemin (la fixture échoue si un achat est appelé)."""
    monkeypatch.setattr(achat.Achat, "autocop_actif", lambda self: True)
    import pilote

    monkeypatch.setattr(pilote, "charger", lambda root: dict(arme=True, confirme=True, regles=[dict(id="x")]))
    monkeypatch.setattr(pilote, "correspond", lambda *a, **k: True)
    canal = MP()
    chaine(tmp_path, monkeypatch, IPHONE_14, canal)
    assert len(canal.alertes()) == 1


@pytest.mark.skipif(sys.platform != "win32", reason="Edge Windows")
def test_edge_carte_distincte_sans_bouton_d_achat(tmp_path, monkeypatch):
    playwright = pytest.importorskip("playwright.sync_api")
    monkeypatch.setattr(reglages, "FICHIER", tmp_path / "reglages.json")
    url = "https://www.vinted.fr/items/500010"
    for i, (titre, prix, description) in enumerate([
        ("iPhone 14 128 Go", 17000, MARCHE), ("iPhone 13 128 Go écran cassé", 9000, "Écran fissuré, tout le reste fonctionne. Batterie 88 %."),
    ]):
        rent = M.evaluer(dict(titre=titre, description=description), cfg=M.defauts(), prix_euros=prix / 100)
        _inserer_event(tmp_path, dict(niche="iphone", titre=titre, description=description, prix=prix, url=f"{url}{i}", motif="",
                                      disponible=True, rentabilite=rent))
    srv, _ = _demarrer_serveur(tmp_path)
    try:
        with playwright.sync_playwright() as pw:
            nav = pw.chromium.launch(channel="msedge", headless=True)
            page = nav.new_page(viewport={"width": 390, "height": 844})
            page.set_default_timeout(60000)
            page.goto(f"http://127.0.0.1:{srv.server_port}/#flux")
            marche = page.locator(".flux-card", has=page.locator(".flux-verdict-fonctionne"))
            marche.wait_for()
            assert "Fonctionne, sous le prix" in marche.inner_text() and "Achat manuel uniquement" in marche.inner_text()
            assert marche.locator("button", has_text="AUTOBUY").count() == 0
            assert "Pépite" not in marche.inner_text()
            assert page.locator(".flux-card button", has_text="AUTOBUY").count() == 1
            if os.environ.get("CAPTURE"):
                page.screenshot(path=os.environ["CAPTURE"], full_page=True)
            nav.close()
    finally:
        srv.shutdown()
        srv.server_close()
