"""« Sous le prix, état à demander » : « bon état » écrit, mais rien ne dit que le téléphone marche."""
import json
import sys

import pytest

import achat
import alerte_fonctionne as F
import flux_crm
import moteur_rentabilite as M
import niches
import reglages
import searcher
from etiquettes_annonce import lire as etiquettes
from test_alerte_fonctionne import IPHONE_14, MARCHE
from test_chaine_vinted import CFG, MP, article, chaine, hors_ligne, relire_et_envoyer  # noqa: F401
from test_crm_flux_live_reglages import _demarrer_serveur, _inserer_event, _req

BON_ETAT = article("5000201", "iPhone 13 128 Go", "130.00", "iPhone 13 128 Go en bon état, vendu avec son câble.")


def analyser(description, titre="iPhone 13 128 Go", prix="130.00", **cfg):
    return niches.analyse_iphone(dict(url="https://www.vinted.fr/items/5000299", titre=titre, description=description, prix=prix,
                                      disponible=True), dict(CFG, niches_actives=["iphone"], **cfg))


def alerte(*a, **k):
    x = analyser(*a, **k)
    return (x.get("rentabilite") or {}).get("alerte") if not x["motif"] else None


@pytest.mark.parametrize("texte", [
    "iPhone 13 en bon état.", "Très bonne état", "Vendu TBE avec sa boîte", "Comme neuf, avec câble", "État : très bon",
    "Een mooie iPhone 13 in prima staat", "Goede staat", "Guter Zustand", "Das Handy ist in einem sehr guten Zustand.",
    "Ottime condizioni", "Buono stato generale", "En muy buen estado", "Em muito bom estado.", "iPhone 13 good condition",
])
def test_bon_etat_sans_preuve_alerte_a_part(texte):
    x = analyser(texte)
    rent = x["rentabilite"]
    assert x["motif"] == "" and rent["alerte"] == F.ALERTE_ETAT, (x["motif"], rent["motifs"])
    assert rent["statut"] == "rejet"  # tout code qui achète refuse l'annonce
    assert F.a_signaler(rent) and not F.est_fonctionne(rent) and "demande-lui" in rent["risques"][0]


@pytest.mark.parametrize("texte", [
    "iPhone 13 128 Go", "Envoi rapide", "iPhone 13 en mauvais état", "Pas en très bon état", "État moyen", "Zustand siehe Bilder",
    "Bon état mais l'écran a un souci", "Bon état sauf la vitre arrière", "Très bon état, juste un accroc", "Bon état, l'écran est fissuré",
    "Bon état, Face ID ne marche pas", "Bon état, iCloud bloqué", "Bon état, bloqué SFR", "Bon état, non testé", "Bon état, vendu pour pièces",
    "Bon état, écran remplacé non original", "Guter Zustand, aber das Display flackert", "Good condition but no sound", "Nicht in gutem Zustand",
    "Buone condizioni, tranne il vetro posteriore", "Je recherche un iPhone 13 en bon état",
])
def test_defaut_reserve_ou_silence_pas_d_alerte(texte):
    assert alerte(texte) is None


def test_memes_limites_que_l_alerte_fonctionne():
    assert alerte(MARCHE) == F.ALERTE
    for titre in ("iPhone 12 mini 128 Go", "Coque iPhone 13", "Boîte iPhone 13 128 Go", "Lot iPhone 13 et iPhone 11", "Borsa karl", "iPhone X 64 Go", "Burga Phone case iPhone 13",
                  "iPhone 13 hoesje"):
        assert alerte("Très bon état", titre=titre) is None, titre
    # Même prix maximum que « Fonctionne » : au centime près, les deux s'arrêtent ensemble.
    for titre in ("iPhone 11 64 Go", "iPhone 13 128 Go", "iPhone 15 Pro 256 Go"):
        oui = max(p for p in range(30, 260) if alerte(MARCHE, titre=titre, prix=f"{p}.00"))
        assert alerte("Très bon état", titre=titre, prix=f"{oui}.00") == F.ALERTE_ETAT, titre
        assert alerte("Très bon état", titre=titre, prix=f"{oui + 1}.00") is None, titre
        assert oui <= F.PLAFOND_LIVRE
    assert alerte("Très bon état", titre="iPhone 13 avec coque") == F.ALERTE_ETAT
    assert alerte("Très bon état", prix="45.00") is None  # bien trop bas pour un téléphone en bon état


def test_batterie_citee_sans_sante_comptee_dans_le_prix():
    sans, avec, connue = (analyser(t, prix="110.00")["rentabilite"] for t in ("Bon état", "Bon état, batterie d'origine", "Bon état, batterie 88 %"))
    assert sans["reparations"] == connue["reparations"] == 0 < avec["reparations"] and avec["prix_max"] < sans["prix_max"]


def test_reglage_actif_par_defaut_et_desactivable(tmp_path, monkeypatch):
    fichier = tmp_path / "reglages.json"
    monkeypatch.setattr(reglages, "FICHIER", fichier)
    assert alerte("Très bon état") == F.ALERTE_ETAT
    x = analyser("Très bon état", alerte_etat_a_demander=False)
    assert x["motif"].startswith("Description à vérifier") and "alerte" not in x["rentabilite"]
    assert alerte(MARCHE, alerte_etat_a_demander=False) == F.ALERTE
    with pytest.raises(ValueError):
        reglages.valider({F.REGLAGE_ETAT: "non"})
    srv, _ = _demarrer_serveur(tmp_path)
    try:
        assert _req(srv, "GET", "/api/crm/reglages")[1][F.REGLAGE_ETAT] is True
        assert _req(srv, "POST", "/api/crm/reglages", {F.REGLAGE_ETAT: "non"})[0] == 400
        assert _req(srv, "POST", "/api/crm/reglages", {F.REGLAGE_ETAT: False})[0] == 200
        assert _req(srv, "GET", "/api/crm/reglages")[1][F.REGLAGE_ETAT] is False
    finally:
        srv.shutdown()
        srv.server_close()
    assert reglages.fusionner({}, fichier=fichier)[F.REGLAGE_ETAT] is False


def test_de_la_page_a_discord_et_au_crm(tmp_path, monkeypatch):
    canal = MP()
    chaine(tmp_path, monkeypatch, BON_ETAT, canal)
    (fiche,) = searcher.fresh(tmp_path, 0)
    (envoi,) = canal.alertes()
    carte = envoi["embed"].to_dict()
    texte = json.dumps(carte, ensure_ascii=False)
    assert "view" not in envoi  # aucun bouton d'achat
    assert carte["title"].startswith("❓ SOUS LE PRIX, ÉTAT À DEMANDER") and "FONCTIONNE, SOUS LE PRIX" not in texte
    assert "PÉPITE" not in texte and "Rien à réparer" not in texte and "Achat manuel uniquement" in texte
    assert ("fonctionne", "a_demander") in {(e["etiquette"], e["valeur"]) for e in etiquettes(fiche)}

    (crm,) = flux_crm.payload_flux_annonces(tmp_path, CFG)["annonces"]
    assert crm["verdict"]["code"] == "etat_a_demander" and crm["verdict"]["libelle"] == F.LIBELLE_ETAT
    assert crm["achat_manuel"] and crm["admissible"]
    assert "manuel uniquement" in flux_crm._relire_annonce(tmp_path, crm["id"], crm["url"], "iphone", 13000)[1]
    assert M.annoter_affichage([fiche])[0]["motif"].startswith(F.LIBELLE_ETAT)
    assert relire_et_envoyer(tmp_path, canal)["rentabilite"]["alerte"] == F.ALERTE_ETAT

    # Le vendeur complète son texte : la même annonce devient « Fonctionne ».
    chaine(tmp_path, monkeypatch, IPHONE_14, canal)
    assert canal.alertes()[-1]["embed"].to_dict()["title"].startswith("✅ FONCTIONNE, SOUS LE PRIX")


def test_autocop_arme_ne_tente_jamais_l_achat(tmp_path, monkeypatch):
    """Même avec l'autocop actif, la boucle passe son chemin (la fixture échoue si un achat est appelé)."""
    import pilote

    monkeypatch.setattr(achat.Achat, "autocop_actif", lambda self: True)
    monkeypatch.setattr(pilote, "charger", lambda root: dict(arme=True, confirme=True, regles=[dict(id="x")]))
    monkeypatch.setattr(pilote, "correspond", lambda *a, **k: True)
    canal = MP()
    chaine(tmp_path, monkeypatch, BON_ETAT, canal)
    assert len(canal.alertes()) == 1


@pytest.mark.skipif(sys.platform != "win32", reason="Edge Windows")
def test_edge_carte_et_case_du_reglage(tmp_path, monkeypatch):
    playwright = pytest.importorskip("playwright.sync_api")
    monkeypatch.setattr(reglages, "FICHIER", tmp_path / "reglages.json")
    x = analyser("Très bon état")
    _inserer_event(tmp_path, dict(x, url="https://www.vinted.fr/items/5000301"))
    srv, _ = _demarrer_serveur(tmp_path, dict(plafond_euros="50.00", plafond_livre_euros="50.00"))
    try:
        with playwright.sync_playwright() as pw:
            nav = pw.chromium.launch(channel="msedge", headless=True)
            page = nav.new_page(viewport={"width": 390, "height": 844})
            page.set_default_timeout(60000)
            page.goto(f"http://127.0.0.1:{srv.server_port}/#flux")
            carte = page.locator(".flux-card", has=page.locator(".flux-verdict-etat_a_demander"))
            carte.wait_for()
            assert F.LIBELLE_ETAT in carte.inner_text() and "demande si tout fonctionne" in carte.inner_text()
            assert carte.locator("button", has_text="AUTOBUY").count() == 0
            case = page.locator("#reg-alerte-etat")
            page.evaluate("location.hash = 'reglages'")
            case.wait_for()
            page.locator("#reg-limites", has_text="budget du jour").wait_for()  # réglages lus
            assert case.is_checked()
            case.uncheck()
            with page.expect_response(lambda r: "crm/reglages" in r.url and r.request.method == "POST") as rep:
                page.click("#reg-save")
            assert rep.value.request.post_data_json == {F.REGLAGE_ETAT: False} and rep.value.status == 200
            nav.close()
    finally:
        srv.shutdown()
        srv.server_close()
