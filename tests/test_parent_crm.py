"""Diagnostic du processus parent du CRM : champ parent_actif de /etat/ et refus d'AUTOBUY orphelin.

Tests hors ligne : serveur local sur 127.0.0.1 (port libre), aucun achat, aucun réseau externe.
"""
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


class ParentFactice:
    def __init__(self, vivant):
        self.vivant = vivant

    def is_alive(self):
        return self.vivant


def _simuler_parent(monkeypatch, parent):
    monkeypatch.setattr(assistant_ram.mp, "parent_process", lambda: parent)


def _demarrer_serveur(tmp_path: Path, cfg_override: dict | None = None, autobuy_queue=None):
    cfg = dict(config())
    cfg["port"] = 0
    cfg["dry_run"] = True
    cfg["plafond_euros"] = "60.00"
    cfg["plafond_livre_euros"] = "60.00"
    cfg["autorisation_plateforme"] = True
    if cfg_override:
        cfg.update(cfg_override)
    srv = assistant_ram.Serveur(("127.0.0.1", 0), assistant_ram.Handler)
    srv.origin = f"http://127.0.0.1:{srv.server_port}"
    srv.instance = "test-parent"
    srv.root = tmp_path
    srv.cfg = cfg
    srv.engine = None
    srv.autobuy_queue = autobuy_queue
    srv.worker = type("W", (), {"is_alive": staticmethod(lambda: True)})()
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    return srv


def _req(srv, method: str, path: str, body: dict | None = None):
    headers = {"Host": srv.origin[7:]}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
        headers["Origin"] = srv.origin
    req = urllib.request.Request(srv.origin + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        brut = e.read().decode("utf-8")
        return e.code, json.loads(brut) if brut else {}


@pytest.fixture
def annonce(tmp_path):
    """L'annonce demandée, telle que la veille l'a enregistrée : relue avant un achat réel."""
    with database(tmp_path) as db:
        fiche = {"url": DEMANDE_REELLE["url"], "titre": "iPhone 13", "prix": 5500, "niche": "iphone", "motif": "", "disponible": True}
        db.execute("INSERT INTO events(id, url, data, ts, ms) VALUES(1, ?, ?, ?, 1)", (fiche["url"], json.dumps(fiche), time.time()))


@pytest.fixture
def serveur(tmp_path, monkeypatch):
    monkeypatch.setattr(reglages, "FICHIER", tmp_path / "reglages.json")
    pilote.sauvegarder(tmp_path, {"arme": True, "confirme": True, "budget_euros": 100.0, "regles": []})
    crees = []

    def fabrique(**kwargs):
        srv = _demarrer_serveur(tmp_path, **kwargs)
        crees.append(srv)
        return srv

    yield fabrique
    for srv in crees:
        srv.shutdown()
        srv.server_close()


DEMANDE_REELLE = {
    "id": 1,
    "url": "https://www.vinted.fr/items/42",
    "titre": "iPhone 13",
    "prix": 55,
    "niche": "iphone",
    "confirme": True,
    "mode_confirme": "reel",
}


# --- etat_parent() ---------------------------------------------------------------


def test_etat_parent_autonome_vaut_none():
    # Le processus de pytest n'a pas été lancé par multiprocessing : pas de parent.
    assert assistant_ram.etat_parent() is None


def test_etat_parent_vivant_ou_mort(monkeypatch):
    _simuler_parent(monkeypatch, ParentFactice(True))
    assert assistant_ram.etat_parent() is True
    _simuler_parent(monkeypatch, ParentFactice(False))
    assert assistant_ram.etat_parent() is False


def test_etat_parent_illisible_vaut_false_par_prudence(monkeypatch):
    def illisible():
        raise OSError("handle fermé")

    monkeypatch.setattr(assistant_ram.mp, "parent_process", illisible)
    assert assistant_ram.etat_parent() is False


# --- /etat/0 -----------------------------------------------------------------------


def test_etat_expose_parent_actif_null_en_autonome(serveur):
    srv = serveur()
    code, rep = _req(srv, "GET", "/etat/0")
    assert code == 200
    assert "parent_actif" in rep
    assert rep["parent_actif"] is None
    assert rep["alive"] is True


@pytest.mark.parametrize("vivant", [True, False])
def test_etat_expose_parent_actif_booleen(serveur, monkeypatch, vivant):
    _simuler_parent(monkeypatch, ParentFactice(vivant))
    srv = serveur()
    code, rep = _req(srv, "GET", "/etat/0")
    assert code == 200
    assert rep["parent_actif"] is vivant


# --- /api/crm/autobuy --------------------------------------------------------------


def test_autobuy_refuse_503_si_parent_mort_sans_rien_mettre_en_file(serveur, monkeypatch):
    _simuler_parent(monkeypatch, ParentFactice(False))
    file = queue.Queue()
    srv = serveur(cfg_override={"dry_run": False}, autobuy_queue=file)
    code, rep = _req(srv, "POST", "/api/crm/autobuy", DEMANDE_REELLE)
    assert code == 503
    assert rep["ok"] is False
    assert rep["parent_actif"] is False
    assert "parent" in rep["error"]
    assert file.empty()


def test_autobuy_refuse_503_si_parent_mort_meme_en_simulation(serveur, monkeypatch):
    _simuler_parent(monkeypatch, ParentFactice(False))
    srv = serveur()
    code, rep = _req(srv, "POST", "/api/crm/autobuy", DEMANDE_REELLE)
    assert code == 503
    assert rep["ok"] is False


def test_autobuy_transmis_si_parent_vivant(serveur, annonce, monkeypatch):
    _simuler_parent(monkeypatch, ParentFactice(True))
    file = queue.Queue()
    srv = serveur(cfg_override={"dry_run": False}, autobuy_queue=file)
    code, rep = _req(srv, "POST", "/api/crm/autobuy", DEMANDE_REELLE)
    assert code == 202
    assert rep["statut"] == "en_file"
    assert file.get_nowait()["url"] == DEMANDE_REELLE["url"]


def test_autobuy_autonome_inchange_simulation(serveur):
    # Sans parent (serveur de test, lancement autonome) : comportement d'avant conservé.
    srv = serveur()
    code, rep = _req(srv, "POST", "/api/crm/autobuy", DEMANDE_REELLE)
    assert code == 200
    assert rep["mode"] == "simulation"


def test_autobuy_autonome_inchange_reel_avec_file(serveur, annonce):
    file = queue.Queue()
    srv = serveur(cfg_override={"dry_run": False}, autobuy_queue=file)
    code, rep = _req(srv, "POST", "/api/crm/autobuy", DEMANDE_REELLE)
    assert code == 202
    assert file.get_nowait()["prix"] == 5500


def test_parent_mort_ne_bloque_pas_les_autres_routes(serveur, monkeypatch):
    _simuler_parent(monkeypatch, ParentFactice(False))
    srv = serveur()
    code, _ = _req(srv, "GET", "/api/crm/reglages")
    assert code == 200
