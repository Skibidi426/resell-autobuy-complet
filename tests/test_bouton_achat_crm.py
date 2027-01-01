"""Bouton AUTOBUY du flux : rien ne part sans confirmation explicite du mode affiché."""
import queue
import sys
import time

import pytest

import flux_crm
import pilote
import reglages
from searcher import database
from test_crm_flux_live_reglages import _demarrer_serveur, _inserer_event

URL = "https://www.vinted.fr/items/3"
DEMANDE = {"url": URL, "titre": "DDR5 32 Go", "prix": 45, "niche": "ddr5"}
REEL = {"dry_run": False, "autorisation_plateforme": True, "plafond_euros": "60.00", "plafond_livre_euros": "60.00"}


def armer(root, **etat):
    pilote.sauvegarder(root, {"arme": True, "confirme": True, "budget_euros": 50.0, "regles": [], **etat})


def annonce(root, ts=None, **champs):
    return _inserer_event(root, {"niche": "ddr5", "titre": "DDR5 32 Go", "prix": 4500, "go": 32, "format": "DIMM",
                                 "url": URL, "motif": "", "disponible": True, **champs}, ts=ts)


def demander(root, cfg, **champs):
    file = queue.Queue()
    if "id" not in champs:
        champs["id"] = annonce(root, niche=champs.get("niche", "ddr5"))
    rep, code = flux_crm.traiter_autobuy(root, cfg, {**DEMANDE, **champs}, autobuy_queue=file)
    return code, rep, None if file.empty() else file.get_nowait()


@pytest.mark.parametrize("champs, attendu", [
    ({}, 400),
    ({"mode_confirme": "reel"}, 400),
    ({"confirme": "true", "mode_confirme": "reel"}, 400),
    ({"confirme": True}, 409),
    ({"confirme": True, "mode_confirme": "simulation"}, 409),
    ({"confirme": True, "mode_confirme": True}, 409),
    ({"confirme": True, "mode_confirme": "reel", "niche": "console"}, 400),
])
def test_mode_reel_refuse_sans_confirmation_complete(tmp_path, champs, attendu):
    armer(tmp_path)
    code, rep, transmis = demander(tmp_path, REEL, **champs)
    assert (code, rep["ok"], transmis) == (attendu, False, None)


@pytest.mark.parametrize("ident", ("abc", "1; DROP", -4, 1.5, True, [1], "٣", "9" * 30))
@pytest.mark.parametrize("dry_run", (True, False))
def test_identifiant_invalide_refuse(tmp_path, ident, dry_run):
    armer(tmp_path)
    code, rep, transmis = demander(tmp_path, dict(REEL, dry_run=dry_run), confirme=True, mode_confirme="reel", id=ident)
    assert (code, rep["ok"], transmis) == (400, False, None)


@pytest.mark.parametrize("etat, motif", [
    (None, "Pilote désarmé"),
    ({"arme": False}, "Pilote désarmé"),
    ({"confirme": False}, "Pilote désarmé"),
    ({"budget_euros": 44.99}, "il reste 44,99 €"),
])
def test_mode_reel_refuse_pilote_desarme_ou_budget_depasse(tmp_path, etat, motif):
    if etat is not None:
        armer(tmp_path, **etat)
    code, rep, transmis = demander(tmp_path, REEL, confirme=True, mode_confirme="reel")
    assert (code, transmis) == (409, None) and motif in rep["error"]


@pytest.mark.parametrize("depense, motif", [(600, "il reste 44,00 €"), (None, "incertaine"), (OSError, "incertaine")])
def test_mode_reel_compte_la_depense_du_jour(tmp_path, monkeypatch, depense, motif):
    import achat

    def lire(self):
        if depense is OSError:
            raise OSError
        return depense

    armer(tmp_path)
    monkeypatch.setattr(achat.Achat, "depense_journaliere", lire)
    code, rep, transmis = demander(tmp_path, REEL, confirme=True, mode_confirme="reel")
    assert (code, transmis) == (409, None) and motif in rep["error"]


def test_mode_reel_refuse_en_pause(tmp_path):
    armer(tmp_path)
    (tmp_path / "PAUSE").touch()
    assert demander(tmp_path, REEL, confirme=True, mode_confirme="reel")[::2] == (409, None)


def test_mode_reel_confirme_et_niche_conservee(tmp_path):
    armer(tmp_path)
    for niche in ("iphone", "ddr5", "ddr4"):
        code, rep, transmis = demander(tmp_path, REEL, confirme=True, mode_confirme="reel", niche=niche)
        assert (code, rep["mode"], transmis["niche"]) == (202, "reel", niche)


CONFIRME = {"confirme": True, "mode_confirme": "reel"}


def test_le_moteur_recoit_la_fiche_enregistree(tmp_path):
    from achat import Achat
    from searcher import config

    armer(tmp_path)
    ident = annonce(tmp_path, prix=4200)
    code, _, transmis = demander(tmp_path, REEL, **CONFIRME, id=ident, titre="Titre trafiqué")
    assert code == 202
    assert (transmis["titre"], transmis["prix"], transmis["id"]) == ("DDR5 32 Go", 4200, ident)
    # Le contrôle d'entrée du moteur accepte cette fiche (avant : KeyError 'motif'). Aucun achat lancé ici.
    assert Achat(tmp_path, dict(config(), **dict(REEL, dry_run=True))).valid(transmis) is True


@pytest.mark.parametrize("base, demande, motif", [
    ({"ts": -95}, {}, "trop ancienne"),
    ({}, {"id": 999}, "inconnue"),
    ({"motif": "Mot exclu"}, {}, "écartée"),
    ({"motif": None}, {}, "écartée"),
    ({"disponible": False}, {}, "plus disponible"),
    ({"disponible": None}, {}, "plus disponible"),
    ({"prix": 4501}, {}, "prix a augmenté"),
    ({"prix": "45.00"}, {}, "illisible"),
    ({"url": URL + "9"}, {}, "ne correspond pas"),
    ({"niche": "iphone"}, {}, "ne correspond pas"),
])
def test_relecture_en_base_refuse(tmp_path, base, demande, motif):
    armer(tmp_path)
    base = dict(base)
    ts = time.time() + base.pop("ts", 0)
    ident = annonce(tmp_path, ts=ts, **base)
    code, rep, transmis = demander(tmp_path, REEL, **{**CONFIRME, "id": ident, **demande})
    assert (code, transmis) == (409, None) and motif in rep["error"] and "Aucun achat lancé" in rep["error"]


def test_annonce_modifiee_depuis_l_affichage(tmp_path):
    armer(tmp_path)
    ancienne = annonce(tmp_path)
    nouvelle = annonce(tmp_path, prix=4400)
    assert demander(tmp_path, REEL, **CONFIRME, id=ancienne)[::2] == (409, None)
    assert demander(tmp_path, REEL, **CONFIRME, id=nouvelle)[2]["prix"] == 4400


@pytest.mark.parametrize("mode", ("simulation", "reel"))
def test_dry_run_simule_toujours(tmp_path, mode):
    code, rep, transmis = demander(tmp_path, dict(REEL, dry_run=True), confirme=True, mode_confirme=mode)
    assert (code, rep["mode"], transmis) == (200, "simulation", None)


@pytest.mark.skipif(sys.platform != "win32", reason="Edge Windows")
def test_edge_confirmation_avant_tout_envoi(tmp_path, monkeypatch):
    playwright = pytest.importorskip("playwright.sync_api")
    monkeypatch.setattr(reglages, "FICHIER", tmp_path / "reglages.json")
    ident = annonce(tmp_path, titre="RAM DDR5 32 Go")
    armer(tmp_path)
    _inserer_event(tmp_path, {"niche": "ddr4", "titre": "RAM DDR4 vendue", "prix": 2000, "url": URL + "4", "motif": "Déjà vendue"})
    file = queue.Queue()
    srv, _ = _demarrer_serveur(tmp_path, autobuy_queue=file)
    envois = []
    try:
        with playwright.sync_playwright() as pw:
            nav = pw.chromium.launch(channel="msedge", headless=True)
            page = nav.new_page(viewport={"width": 390, "height": 844})
            page.set_default_timeout(60000)
            playwright.expect.set_options(timeout=60000)
            page.on("request", lambda r: envois.append(r.post_data_json) if r.url.endswith("/api/crm/autobuy") else None)
            page.goto(srv.origin, timeout=60000)
            page.click("#flux-f-ddr5")
            carte = page.locator(".flux-card")
            bouton = carte.locator("button.btn.primary")
            fenetre = page.locator("#achat-modal")

            # Simulation : article et prix affichés, annuler n'envoie rien.
            playwright.expect(bouton).to_have_text("AUTOBUY · simulation")
            bouton.click()
            playwright.expect(fenetre).to_contain_text("RAM DDR5 32 Go")
            playwright.expect(fenetre).to_contain_text("45,00 €")
            playwright.expect(fenetre).to_contain_text("Aucun achat ne part")
            fenetre.get_by_role("button", name="Annuler").click()
            playwright.expect(fenetre).to_have_count(0)
            assert envois == []

            # Le mode réel s'active pendant que la fenêtre de simulation est ouverte : refusé.
            bouton.click()
            playwright.expect(fenetre).to_contain_text("Simuler cet achat")
            srv.cfg["dry_run"] = False
            page.click("#achat-valider")
            playwright.expect(carte).to_contain_text("aucun achat lancé")
            assert envois[-1]["mode_confirme"] == "simulation" and file.empty()

            # Mode réel annoncé, puis confirmé. Un PC lent ne doit pas périmer l'annonce (90 s).
            bouton.click()
            playwright.expect(fenetre).to_contain_text("Un vrai paiement peut partir")
            assert file.empty()
            with database(tmp_path) as db:
                db.execute("UPDATE events SET ts=? WHERE id=?", (time.time(), ident))
            page.click("#achat-valider")
            playwright.expect(carte).to_contain_text("Demande transmise")
            assert file.get_nowait()["prix"] == 4500 and len(envois) == 2

            srv.cfg["dry_run"] = True
            page.reload()
            page.click("#flux-f-ddr5")
            bouton.click()
            page.click("#achat-valider")
            playwright.expect(carte).to_contain_text("Simulé, aucun achat")
            assert envois[-1]["confirme"] is True and file.empty()

            # Annonce écartée : lien seul.
            page.reload()
            page.click("#flux-f-ddr4")
            playwright.expect(page.locator(".flux-card")).to_contain_text("RAM DDR4 vendue")
            assert page.locator(".flux-card button", has_text="AUTOBUY").count() == 0
            nav.close()
    finally:
        srv.shutdown()
        srv.server_close()
