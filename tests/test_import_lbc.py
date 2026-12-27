import asyncio
import json
from unittest.mock import AsyncMock

import pytest

import import_lbc
import searcher


def _cfg():
    return dict(searcher.config(), niches_actives=["ddr4", "ddr5", "iphone"])


def _annonce(ident="2900000001", prix=8000, **kw):
    ev = {
        "schema": 1, "type": "annonce", "source": "leboncoin", "id": ident,
        "url": f"https://www.leboncoin.fr/ad/telephonie/{ident}",
        "title": "iPhone 13 128 Go écran cassé", "description": "écran cassé, fonctionne, batterie 91%",
        "model": "iPhone 13", "storage_gb": 128, "battery_pct": 91, "photos": [],
        "city": "Rouen", "shipping": True,
        "published_at": "2026-12-27T20:00:00+01:00", "seen_at": "2026-12-27T20:01:00+01:00",
        "price_cents": prix,
        "estimate": {"repair": 3440, "fees": None, "total": None, "resale": 19000, "profit": None, "kind": "ecran"},
    }
    ev.update(kw)
    return ev


def _poser(inbox, nom, contenu):
    inbox.mkdir(parents=True, exist_ok=True)
    p = inbox / nom
    p.write_text(contenu if isinstance(contenu, str) else json.dumps(contenu, ensure_ascii=False), encoding="utf-8")
    return p


def _events(root):
    with searcher.database(root) as db:
        return [json.loads(r[0]) for r in db.execute("SELECT data FROM events ORDER BY id")]


def _alertes(root):
    f = root / "alertes_vinted.jsonl"
    if not f.exists():
        return []
    return [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]


def test_annonce_importee_flux_et_achat_manuel(tmp_path):
    root, inbox = tmp_path / "sim", tmp_path / "inbox"
    _poser(inbox, "1_2900000001.json", _annonce())
    res = import_lbc.passe(root, _cfg(), inbox)
    assert res == [("1_2900000001.json", "nouvelle")]
    assert (inbox / "traites" / "1_2900000001.json").exists()
    (item,) = _events(root)
    assert item["blocage_autocop"] is True and item["mode_achat"] == "manuel"
    assert item.get("decision_regle") not in ("autocop", "autobuy")
    assert "auto_eligible" not in item
    assert item["estimation_collecteur"]["repair"] == 3440
    assert item["id_leboncoin"] == "2900000001"


def test_tmp_ignore(tmp_path):
    root, inbox = tmp_path / "sim", tmp_path / "inbox"
    _poser(inbox, "2_2900000002.tmp", _annonce("2900000002"))
    assert import_lbc.passe(root, _cfg(), inbox) == []
    assert (inbox / "2_2900000002.tmp").exists()
    assert _events(root) == []


@pytest.mark.parametrize("contenu", [
    "{pas du json",
    {"schema": 2, "type": "captcha"},
    {"schema": 1, "type": "autre"},
    {"schema": 1, "type": "annonce", "id": "1"},
    dict(_annonce("2900000003"), price_cents="80"),
    dict(_annonce("2900000004"), url="https://example.com/ad/1"),
    dict(_annonce("2900000005"), seen_at="2026-12-27T20:01:00"),
    [1, 2],
])
def test_malforme_vers_rejets_avec_raison(tmp_path, contenu):
    root, inbox = tmp_path / "sim", tmp_path / "inbox"
    _poser(inbox, "3_x.json", contenu)
    assert import_lbc.passe(root, _cfg(), inbox) == [("3_x.json", "rejet")]
    assert (inbox / "rejets" / "3_x.json").exists()
    assert (inbox / "rejets" / "3_x.json.raison.txt").read_text(encoding="utf-8").strip()
    assert not (inbox / "3_x.json").exists()


def test_dedup_meme_prix_sans_nouvelle_alerte(tmp_path):
    root, inbox = tmp_path / "sim", tmp_path / "inbox"
    _poser(inbox, "1_a.json", _annonce())
    import_lbc.passe(root, _cfg(), inbox)
    _poser(inbox, "2_a.json", _annonce(description="écran cassé, batterie 91%, vendu avec coque"))
    assert import_lbc.passe(root, _cfg(), inbox) == [("2_a.json", "mise_a_jour")]
    evs = _events(root)
    assert len(evs) == 2 and evs[-1]["import_sans_alerte"] is True


def test_baisse_sans_amelioration_pas_de_reping(tmp_path):
    root, inbox = tmp_path / "sim", tmp_path / "inbox"
    _poser(inbox, "1_a.json", _annonce(prix=8000))
    import_lbc.passe(root, _cfg(), inbox)
    rang_avant = import_lbc._lire_fiche(root, "2900000001")[1]
    _poser(inbox, "2_a.json", _annonce(prix=7500))
    assert import_lbc.passe(root, _cfg(), inbox) == [("2_a.json", "baisse")]
    evs = _events(root)
    assert evs[-1]["prix"] == 7500
    if rang_avant >= import_lbc.rang_verdict(evs[-1]):
        assert all(e.get("import_sans_alerte") for e in evs[1:])


def test_baisse_avec_amelioration_realerte(tmp_path, monkeypatch):
    root, inbox = tmp_path / "sim", tmp_path / "inbox"
    _poser(inbox, "1_a.json", _annonce(prix=8000))
    import_lbc.passe(root, _cfg(), inbox)
    with searcher.database(root) as db:
        db.execute("UPDATE inbox_lbc SET rang=0 WHERE id='2900000001'")
    monkeypatch.setattr(import_lbc, "rang_verdict", lambda item: 3)
    _poser(inbox, "2_a.json", _annonce(prix=6000))
    assert import_lbc.passe(root, _cfg(), inbox) == [("2_a.json", "baisse")]
    evs = _events(root)
    assert evs[-1].get("import_sans_alerte") is not True
    assert evs[-2].get("import_sans_alerte") is True


def test_retrait_marque_indisponible(tmp_path):
    root, inbox = tmp_path / "sim", tmp_path / "inbox"
    _poser(inbox, "1_a.json", _annonce())
    import_lbc.passe(root, _cfg(), inbox)
    _poser(inbox, "2_r.json", {"schema": 1, "type": "retrait", "id": "2900000001"})
    assert import_lbc.passe(root, _cfg(), inbox) == [("2_r.json", "retrait")]
    evs = _events(root)
    assert evs[-1]["disponible"] is False and evs[-1]["motif"] == "Indisponible"
    assert import_lbc._lire_fiche(root, "2900000001")[3] == 0
    _poser(inbox, "3_r.json", {"schema": 1, "type": "retrait", "id": "2999999999"})
    assert import_lbc.passe(root, _cfg(), inbox) == [("3_r.json", "retrait_inconnu")]


def test_captcha_un_ping_puis_reprise(tmp_path):
    root, inbox = tmp_path / "sim", tmp_path / "inbox"
    _poser(inbox, "1_c.json", {"schema": 1, "type": "captcha"})
    assert import_lbc.passe(root, _cfg(), inbox) == [("1_c.json", "captcha_ping")]
    assert len(_alertes(root)) == 1
    _poser(inbox, "2_c.json", {"schema": 1, "type": "captcha"})
    assert import_lbc.passe(root, _cfg(), inbox) == [("2_c.json", "captcha_sans_ping")]
    assert len(_alertes(root)) == 1
    # Toujours non résolu après 2 h : un seul rappel autorisé.
    assert import_lbc.traiter_captcha(root, {}, maintenant=__import__("time").time() + 7201) == "captcha_ping"
    assert len(_alertes(root)) == 2
    _poser(inbox, "3_r.json", {"schema": 1, "type": "reprise"})
    assert import_lbc.passe(root, _cfg(), inbox) == [("3_r.json", "reprise")]
    assert import_lbc._etat(root)[0] == 0
    _poser(inbox, "4_c.json", {"schema": 1, "type": "captcha"})
    assert import_lbc.passe(root, _cfg(), inbox) == [("4_c.json", "captcha_ping")]
    assert len(_alertes(root)) == 3


def test_notifier_ignore_mise_a_jour_silencieuse(tmp_path, monkeypatch):
    import resell_v1 as v1
    import salons_pilote

    monkeypatch.setattr(salons_pilote, "prive", lambda ch, owner: True)
    canal = AsyncMock()
    cfg = dict(searcher.config(), notifications=True)
    base = {"url": "https://www.leboncoin.fr/ad/telephonie/2900000001", "titre": "iPhone 13",
            "description": "écran cassé", "prix": 8000, "disponible": True, "motif": ""}
    assert asyncio.run(v1.notifier(canal, 1, cfg, dict(base, import_sans_alerte=True))) is False
    assert canal.send.await_count == 0


def test_chercheur_lbc_jamais_si_desactive_en_simulation(monkeypatch):
    monkeypatch.setenv("RESELL_SIMULATION_V1", "1")
    monkeypatch.setenv("RESELL_COLLECTE_V1", "1")
    cfg = dict(searcher._config(), leboncoin_actif=False)
    monkeypatch.setattr(searcher, "_config", lambda: cfg.copy())
    assert searcher.config()["leboncoin_actif"] is False
    cfg["leboncoin_actif"] = True
    assert searcher.config()["leboncoin_actif"] is True
    monkeypatch.setenv("RESELL_COLLECTE_V1", "0")
    assert searcher.config()["leboncoin_actif"] is False


def test_service_ne_lance_pas_le_chercheur_lbc(monkeypatch):
    monkeypatch.setenv("RESELL_SIMULATION_V1", "1")
    monkeypatch.setenv("RESELL_COLLECTE_V1", "1")
    cfg = dict(searcher._config(), leboncoin_actif=False)
    monkeypatch.setattr(searcher, "_config", lambda: cfg.copy())
    assert not searcher.config().get("leboncoin_actif")
