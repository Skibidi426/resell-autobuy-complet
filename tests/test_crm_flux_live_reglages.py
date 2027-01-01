"""Tests du flux live delta (/api/flux/annonces), AUTOBUY CRM et réglages parité Discord."""
from __future__ import annotations

import json
import queue
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import assistant_ram
import pilote
import reglages
from searcher import config, database


def _demarrer_serveur(tmp_path: Path, cfg_override: dict | None = None, engine=None, autobuy_queue=None):
    cfg = dict(config())
    cfg["port"] = 0
    cfg["dry_run"] = True
    cfg["plafond_euros"] = "150.00"
    cfg["plafond_livre_euros"] = "150.00"
    cfg["autorisation_plateforme"] = True
    if cfg_override:
        cfg.update(cfg_override)

    srv = assistant_ram.Serveur(("127.0.0.1", 0), assistant_ram.Handler)
    srv.origin = f"http://127.0.0.1:{srv.server_port}"
    srv.instance = "test-flux"
    srv.root = tmp_path
    srv.cfg = cfg
    srv.engine = engine
    srv.autobuy_queue = autobuy_queue
    srv.worker = type("W", (), {"is_alive": staticmethod(lambda: True)})()

    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    return srv, t


def _req(srv, method: str, path: str, body: dict | None = None):
    url = srv.origin + path
    headers = {"Host": srv.origin[7:]}
    data = None
    if method == "DELETE":
        headers["Origin"] = srv.origin
    elif body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
        headers["Origin"] = srv.origin
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        return e.code, json.loads(raw) if raw else {}


def _inserer_event(root: Path, payload: dict, ts: float | None = None) -> int:
    with database(root) as db:
        cur = db.execute(
            "INSERT INTO events(url, data, ts, ms) VALUES(?, ?, ?, ?)",
            (
                payload.get("url", "https://www.vinted.fr/items/1"),
                json.dumps(payload, ensure_ascii=False),
                ts or time.time(),
                12.5,
            ),
        )
        return int(cur.lastrowid)


def test_csp_autorise_images_vinted_et_garde_script_strict():
    assert "script-src 'self'" in assistant_ram.CSP
    assert "https://*.vinted.net" in assistant_ram.CSP
    assert "https://*.vinted.fr" in assistant_ram.CSP
    assert "'unsafe-inline'" not in assistant_ram.CSP.split("script-src")[1].split(";")[0]


def test_flux_annonces_delta_filtre_iphone_photos_et_prix_max(tmp_path, monkeypatch):
    monkeypatch.setattr(reglages, "FICHIER", tmp_path / "reglages.json")
    id1 = _inserer_event(
        tmp_path,
        {
            "niche": "ddr5",
            "titre": "RAM Corsair DDR5 32 Go 6000 MHz",
            "prix": 4500,
            "go": 32,
            "format": "DIMM",
            "url": "https://www.vinted.fr/items/1001",
            "photo": "http://insecure.example/ram.jpg",
            "score_affaire": "EXCELLENTE",
            "motif": "",
        },
    )
    id2 = _inserer_event(
        tmp_path,
        {
            "niche": "iphone",
            "titre": "iPhone 13 Pro 128 Go écran cassé",
            "modele": "iPhone 13 Pro",
            "prix": 18000,
            "url": "https://www.vinted.fr/items/2002",
            "photo": "https://images1.vinted.net/t/03_0001/f800/iphone13pro.jpeg",
            "defauts": ["ecran_casse"],
            "score_affaire": "BONNE",
            "note_vendeur": 4.9,
            "avis_vendeur": 42,
            "motif": "",
        },
    )
    id3 = _inserer_event(
        tmp_path,
        {
            "niche": "iphone",
            "titre": "iPhone 12 bloqué iCloud",
            "modele": "iPhone 12",
            "prix": 7000,
            "url": "https://www.vinted.fr/items/2003",
            "photo": "javascript:alert(1)",
            "motif": "iCloud bloqué",
        },
    )

    srv, _ = _demarrer_serveur(tmp_path)
    try:
        # Tous les événements
        code, rep = _req(srv, "GET", "/api/flux/annonces?depuis_id=0&niche=tous")
        assert code == 200
        assert rep["ok"] is True
        assert rep["dernier_id"] == id3
        assert len(rep["annonces"]) == 3

        # Filtrage iPhone + sanitisation photos + prix max à payer
        code, rep_ip = _req(srv, "GET", "/api/flux/annonces?depuis_id=0&niche=iphone")
        assert code == 200
        assert len(rep_ip["annonces"]) == 2
        by_id = {a["id"]: a for a in rep_ip["annonces"]}
        assert by_id[id2]["photo"] == "https://images1.vinted.net/t/03_0001/f800/iphone13pro.jpeg"
        assert by_id[id2]["prix_max_a_payer_eur"] is not None
        assert by_id[id2]["vendeur_note"] == 4.9
        assert by_id[id2]["vendeur_avis"] == 42
        # javascript: rejeté
        assert by_id[id3]["photo"] == ""
        assert by_id[id3]["admissible"] is False

        # Admissibles uniquement sur iPhone
        code, rep_adm = _req(srv, "GET", "/api/flux/annonces?depuis_id=0&niche=iphone&admissibles=1")
        assert code == 200
        assert [a["id"] for a in rep_adm["annonces"]] == []  # 180 EUR : profit sous 60 EUR

        # Photo http:// rejetée sur DDR5
        code, rep_ddr = _req(srv, "GET", "/api/flux/annonces?depuis_id=0&niche=ddr5")
        assert code == 200
        assert len(rep_ddr["annonces"]) == 1
        assert rep_ddr["annonces"][0]["id"] == id1
        assert rep_ddr["annonces"][0]["photo"] == ""

        # Delta depuis_id=id2 ne renvoie que id3
        code, rep_delta = _req(srv, "GET", f"/api/flux/annonces?depuis_id={id2}&niche=tous")
        assert code == 200
        assert [a["id"] for a in rep_delta["annonces"]] == [id3]
    finally:
        srv.shutdown()
        srv.server_close()


def test_reglages_crm_get_post_validation_et_pause(tmp_path, monkeypatch):
    monkeypatch.setattr(reglages, "FICHIER", tmp_path / "reglages.json")
    srv, _ = _demarrer_serveur(tmp_path)
    try:
        code, r0 = _req(srv, "GET", "/api/crm/reglages")
        assert code == 200
        assert r0["ok"] is True
        assert r0["pause"] is False

        # Validation stricte
        code, _ = _req(srv, "POST", "/api/crm/reglages", {"source_annonces": "ebay"})
        assert code == 400
        code, _ = _req(srv, "POST", "/api/crm/reglages", {"max_autocops_par_jour": 25})
        assert code == 400
        code, _ = _req(srv, "POST", "/api/crm/reglages", {"niches_actives": []})
        assert code == 400

        # Enregistrement atomique valide + pause
        code, r1 = _req(
            srv,
            "POST",
            "/api/crm/reglages",
            {
                "dry_run": True,
                "autocop": True,
                "plafond_euros": 45,
                "max_autocops_par_jour": 4,
                "source_annonces": "vinted",
                "format_ram": "tous",
                "niches_actives": ["iphone", "ddr5"],
                "pause": True,
            },
        )
        assert code == 200
        assert r1["plafond_livre_euros"] == 45.0
        assert r1["max_autocops_par_jour"] == 4
        assert r1["source_annonces"] == "vinted"
        assert r1["format_ram"] == "tous"
        assert r1["niches_actives"] == ["iphone", "ddr5"]
        assert r1["autocop"] is True
        assert r1["pause"] is True
        assert (tmp_path / "PAUSE").exists()

        # Reprise
        code, r2 = _req(srv, "POST", "/api/crm/reglages", {"pause": False})
        assert code == 200
        assert r2["pause"] is False
        assert not (tmp_path / "PAUSE").exists()
    finally:
        srv.shutdown()
        srv.server_close()


def test_autobuy_crm_garde_fous_simulation_et_file(tmp_path, monkeypatch):
    monkeypatch.setattr(reglages, "FICHIER", tmp_path / "reglages.json")
    srv, _ = _demarrer_serveur(tmp_path, {"dry_run": True, "plafond_euros": "50.00", "plafond_livre_euros": "50.00"})
    try:
        # Sans confirme=true -> 400
        code, _ = _req(srv, "POST", "/api/crm/autobuy", {"url": "https://www.vinted.fr/items/1", "prix": 40, "confirme": False})
        assert code == 400

        # URL non Vinted -> 400
        code, _ = _req(srv, "POST", "/api/crm/autobuy", {"url": "https://evil.example/items/1", "prix": 40, "confirme": True})
        assert code == 400

        # Prix > plafond -> 409
        code, _ = _req(srv, "POST", "/api/crm/autobuy", {"url": "https://www.vinted.fr/items/1", "prix": 99, "confirme": True})
        assert code == 409

        # PAUSE actif -> 409
        (tmp_path / "PAUSE").touch()
        code, _ = _req(srv, "POST", "/api/crm/autobuy", {"url": "https://www.vinted.fr/items/1", "prix": 40, "confirme": True})
        assert code == 409
        (tmp_path / "PAUSE").unlink()

        # Simulation valide -> 200 sans achat réel
        code, rep = _req(
            srv,
            "POST",
            "/api/crm/autobuy",
            {"url": "https://www.vinted.fr/items/1", "titre": "DDR5 32 Go", "prix": 45, "niche": "ddr5", "confirme": True},
        )
        assert code == 200
        assert rep["ok"] is True
        assert rep["mode"] == "simulation"
    finally:
        srv.shutdown()
        srv.server_close()

    # Mode réel sans moteur ni file -> 409
    def fiche(n, **champs):
        url = f"https://www.vinted.fr/items/{n}"
        return {"url": url, "id": _inserer_event(tmp_path, {"url": url, "motif": "", "disponible": True, **champs})}

    pilote.sauvegarder(tmp_path, {"arme": True, "confirme": True, "budget_euros": 100.0, "regles": []})
    srv2, _ = _demarrer_serveur(tmp_path, {"dry_run": False, "plafond_euros": "60.00", "plafond_livre_euros": "60.00"})
    try:
        code, rep = _req(
            srv2,
            "POST",
            "/api/crm/autobuy",
            {**fiche(2, niche="ddr5", prix=4500), "titre": "DDR5 32 Go", "prix": 45, "niche": "ddr5", "confirme": True, "mode_confirme": "reel"},
        )
        assert code == 409
        assert "moteur" in rep["error"]
        assert rep["ok"] is False
    finally:
        srv2.shutdown()
        srv2.server_close()

    # Mode réel avec file IPC -> 202 et élément transmis
    q = queue.Queue()
    srv3, _ = _demarrer_serveur(
        tmp_path,
        {"dry_run": False, "plafond_euros": "60.00", "plafond_livre_euros": "60.00"},
        autobuy_queue=q,
    )
    try:
        code, rep = _req(
            srv3,
            "POST",
            "/api/crm/autobuy",
            {**fiche(3, niche="iphone", prix=5500), "titre": "iPhone 13", "prix": 55, "niche": "iphone", "confirme": True, "mode_confirme": "reel"},
        )
        assert code == 202
        assert rep["ok"] is True
        assert rep["mode"] == "reel"
        demande = q.get_nowait()
        assert demande["url"] == "https://www.vinted.fr/items/3"
        assert demande["prix"] == 5500
    finally:
        srv3.shutdown()
        srv3.server_close()

def test_direct_sse_et_pause(tmp_path, monkeypatch):
    monkeypatch.setattr(reglages, "FICHIER", tmp_path / "reglages.json")
    srv, fil = _demarrer_serveur(tmp_path)
    try:
        with urllib.request.urlopen(srv.origin + "/api/flux/direct?niche=ddr5", timeout=5) as reponse:
            assert reponse.headers.get_content_type() == "text/event-stream"

            def lire():
                for _ in range(12):
                    ligne = reponse.readline()
                    if ligne.startswith(b"data: "):
                        return json.loads(ligne[6:])

            assert lire()["annonces"] == []
            identifiant = _inserer_event(tmp_path, {"niche": "ddr5", "titre": "DDR5", "prix": 3200})
            assert [a["id"] for a in lire()["annonces"]] == [identifiant]
            (tmp_path / "PAUSE").touch()
            pause = lire()
            assert pause["mode_pause"] and not pause["annonces"]
    finally:
        srv.shutdown()
        srv.server_close()
        fil.join(2)
