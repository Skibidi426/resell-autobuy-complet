"""Réglages avancés et rentabilité du CRM : rien n'est écrasé, rien n'est perdu."""
import json
import re
import threading
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

import flux_crm
import pilote
import reglages
import reglages_extra
import regles_autocop as R

TOML = ("# garde\nleboncoin_actif = true\nleboncoin_intervalle_s = 120\n"
        "leboncoin_lent_min_s = 200\nleboncoin_lent_max_s = 400\n")


@pytest.fixture
def crm_isole(tmp_path, monkeypatch):
    toml = tmp_path / "config.toml"
    toml.write_text(TOML, encoding="utf-8")
    monkeypatch.setattr(reglages_extra, "_toml_path", lambda: toml)
    monkeypatch.setattr(reglages, "FICHIER", tmp_path / "reglages.json")
    cfg = {"dry_run": True, "plafond_euros": "50.00", "plafond_livre_euros": "50.00", "budget_jour": "50.00",
           "leboncoin_actif": True, "leboncoin_intervalle_s": 120, "leboncoin_lent_min_s": 200, "leboncoin_lent_max_s": 400}
    # Comme en vrai : config.toml est relu, seul reglages.json passe par cfg.
    monkeypatch.setattr(reglages, "relire", lambda c: c.update(tomllib.loads(toml.read_text(encoding="utf-8"))) or True)
    return tmp_path, cfg, toml


def test_lecture_donne_les_reglages_avances(crm_isole):
    root, cfg, _ = crm_isole
    pilote.sauvegarder(root, {"arme": True, "confirme": True, "budget_euros": 30.0, "regles": []})
    r = flux_crm.payload_reglages(root, cfg)
    assert (r["leboncoin_actif"], r["leboncoin_intervalle_s"], r["pilote_arme"]) == (True, 120, True)
    assert r["budget_jour"] == 30.0


def test_un_lot_refuse_n_ecrit_rien(crm_isole):
    root, cfg, toml = crm_isole
    for faux in ({"leboncoin_intervalle_s": 5}, {"budget_jour": ""}, {"pilote_arme": "oui"},
                 {"budget_jour": "nan"}, {"budget_jour": "inf"}, {"budget_jour": float("nan")},
                 {"leboncoin_lent_min_s": 900}, {"plateformes_autobuy": "leboncoin"}):
        with pytest.raises(ValueError):
            flux_crm.enregistrer_reglages_crm(root, cfg, {"max_autocops_par_jour": 1, "pause": True, **faux})
        assert toml.read_text(encoding="utf-8") == TOML
        assert not (root / "reglages.json").exists() and not reglages.pause_active(root)
        assert not (root / pilote.FICHIER).exists()


def test_budget_applique_au_pilote_et_desarme(crm_isole):
    root, cfg, toml = crm_isole
    pilote.sauvegarder(root, {"arme": True, "confirme": True, "budget_euros": 30.0, "regles": []})
    r = flux_crm.enregistrer_reglages_crm(root, cfg, {"budget_jour": 42.5})
    assert r["budget_jour"] == 42.5 and r["pilote_arme"] is False
    assert pilote.charger(root)["confirme"] is False
    assert json.loads((root / "reglages.json").read_text(encoding="utf-8"))["budget_jour"] == "42.50"
    assert toml.read_text(encoding="utf-8") == TOML


@pytest.mark.parametrize("demande", (None, False, True))
def test_budget_et_pilote_dans_le_meme_envoi(crm_isole, demande):
    """Changer le budget désarme. Seul un « Pilote armé » explicite, confirmé à l'écran, réarme."""
    root, cfg, _ = crm_isole
    pilote.sauvegarder(root, {"arme": True, "confirme": True, "budget_euros": 30.0, "regles": []})
    envoi = {"budget_jour": 42.5} if demande is None else {"budget_jour": 42.5, "pilote_arme": demande}
    r = flux_crm.enregistrer_reglages_crm(root, cfg, envoi)
    etat = pilote.charger(root)
    assert etat["budget_euros"] == 42.5
    assert (r["pilote_arme"], etat["arme"], etat["confirme"]) == ((True,) * 3 if demande else (False,) * 3)


def test_ecran_n_envoie_que_les_champs_modifies(crm_isole, monkeypatch):
    playwright = pytest.importorskip("playwright.sync_api")
    from assistant_ram import Handler, Serveur

    root, cfg, toml = crm_isole
    monkeypatch.setenv("AUTOBUY_CHATGPT_SANS_NAVIGATEUR", "1")
    pilote.sauvegarder(root, {"arme": True, "confirme": True, "budget_euros": 30.0, "regles": []})
    srv = Serveur(("127.0.0.1", 0), Handler)
    srv.origin, srv.instance, srv.root = f"http://127.0.0.1:{srv.server_port}", "test", root
    srv.cfg = dict(cfg, port=srv.server_port)
    srv.worker = SimpleNamespace(is_alive=lambda: True)
    fil = threading.Thread(target=srv.serve_forever, daemon=True)
    fil.start()
    try:
        with playwright.sync_playwright() as pw:
            try:
                nav = pw.chromium.launch(channel="msedge", headless=True)
            except playwright.Error as exc:
                pytest.skip(f"Edge indisponible : {exc}")
            page = nav.new_page(viewport={"width": 390, "height": 844})
            page.set_default_timeout(60000)
            page.goto(srv.origin, timeout=90000)
            playwright.expect(page.locator("#reg-lbc-cadence")).to_have_value("120", timeout=60000)
            assert page.is_checked("#reg-pilote") and page.is_checked("#reg-lbc")

            # Enregistrer sans toucher aux réglages avancés ne les envoie pas.
            page.select_option("#reg-format-ram", "dimm")
            with page.expect_response(lambda r: "crm/reglages" in r.url and r.request.method == "POST") as rep:
                page.click("#reg-save")
            assert rep.value.request.post_data_json == {"format_ram": "dimm"}
            assert rep.value.status == 200 and toml.read_text(encoding="utf-8") == TOML
            assert json.loads((root / "reglages.json").read_text(encoding="utf-8"))["format_ram"] == "dimm"
            assert pilote.charger(root)["arme"] is True
            assert not R.charger(root).get("pause_urgence")

            page.get_by_text("Réglages enregistrés").wait_for()
            page.click("#reg-extra summary")
            page.fill("#reg-antispam", "7")
            with page.expect_response(lambda r: "crm/reglages" in r.url and r.request.method == "POST") as rep:
                page.click("#reg-save")
            assert rep.value.request.post_data_json == {"antispam_max_par_minute": 7}
            assert "antispam_max_par_minute = 7" in toml.read_text(encoding="utf-8")
            playwright.expect(page.locator("#reg-msg")).to_have_text("Réglages enregistrés", timeout=60000)
            assert page.input_value("#reg-antispam") == "7"

            envois = []
            page.on("request", lambda q: envois.append(q.post_data_json) if q.method == "POST" and "crm/reglages" in q.url else None)

            # Un nombre vidé est signalé par le champ, rien ne part.
            page.fill("#reg-budget", "")
            page.click("#reg-save")
            assert page.evaluate("document.activeElement.id") == "reg-budget" and envois == []
            page.fill("#reg-budget", "30")

            # Paiement réel : un premier clic n'envoie rien.
            page.select_option("#reg-dry-run", "false")
            page.click("#reg-save")
            page.get_by_text("enregistre une deuxième fois pour confirmer").wait_for()
            assert envois == []
            page.select_option("#reg-dry-run", "true")

            # Rentabilité : les prix de la calibration se lisent sans se modifier, le calcul s'affiche en clair.
            page.click("[data-go=regles]")
            assert page.is_disabled("[data-rev='iPhone 14|128']") and page.is_disabled("[data-piece='iPhone 14|ecran']")
            page.fill("[data-k=frais_port]", "6.5")
            page.click("#rent-save")
            page.get_by_text("Rentabilité enregistrée").wait_for()
            garde = json.loads((root / "rentabilite.json").read_text(encoding="utf-8"))
            assert garde["revente"] == {} and garde["frais_port"] == 6.5
            page.locator("#rent-hist td", has_text="Port (€)").wait_for()
            page.fill("#rent-sim-titre", "iPhone 13 128 Go écran cassé")
            page.fill("#rent-sim-prix", "60")
            page.click("#rent-sim")
            page.get_by_text("Prix d’achat maximum").wait_for()
            texte = page.inner_text("#rentabilite-panel")
            assert not re.search(r"undefined|NaN|\[object|\[\]|\|128", texte), texte
            nav.close()
    finally:
        srv.shutdown()
        srv.server_close()
        fil.join(10)
