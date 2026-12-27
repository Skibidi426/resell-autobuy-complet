"""Recette HTTP du verdict IA sur serveur local et base jetable."""
from contextlib import contextmanager

import pytest

import reglages
import verdict_ia
from test_crm_flux_live_reglages import _demarrer_serveur, _req


ROUTE = "/api/autocop/ia"


@pytest.fixture(autouse=True)
def simulation(tmp_path, monkeypatch):
    monkeypatch.setenv("RESELL_SIMULATION_V1", "1")
    monkeypatch.setenv("RESELL_COLLECTE_V1", "0")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr(reglages, "FICHIER", tmp_path / "reglages.json")

    def interdit(*args, **kwargs):
        pytest.fail("Aucun appel Claude pendant la recette HTTP")

    monkeypatch.setattr(verdict_ia, "appeler_claude", interdit)


@contextmanager
def serveur(root):
    srv, thread = _demarrer_serveur(root, cfg_override={
        "dry_run": True, "autocop": False, "autorisation_plateforme": False,
    })
    try:
        yield srv
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join()


def lire(srv):
    code, etat = _req(srv, "GET", ROUTE)
    assert code == 200
    return etat


def test_defauts_et_journal(tmp_path):
    with serveur(tmp_path) as srv:
        etat = lire(srv)
        assert etat["seuil_ia"] == 30
        assert etat["ia_actif"] is True
        assert etat["achat_auto_pepite_100"] is True
        assert etat["timeout_ia"] == 45
        assert etat["journal"] == []
        assert etat["quota_bloque"] is False
        verdict_ia.ecrire_cache(tmp_path, {"url": "https://www.vinted.fr/items/12345-test"},
                                {"grade": "moyen", "justification": "Test local"})
        verdict_ia.marquer_quota(tmp_path)
        suivant = lire(srv)
        assert suivant["quota_bloque"] is True
        ligne, = suivant["journal"]
        assert ligne["grade"] == "moyen" and ligne["justification"] == "Test local"


def test_seuil_persiste_apres_redemarrage(tmp_path):
    with serveur(tmp_path) as srv:
        initial = lire(srv)
        code, reponse = _req(srv, "POST", ROUTE, {"seuil_ia": 42.75})
        assert code == 200 and reponse["seuil_ia"] == 42.75
        attendu = dict(initial, seuil_ia=42.75)
        assert lire(srv) == attendu
    with serveur(tmp_path) as relance:
        assert lire(relance) == attendu


def test_seuil_negatif_refuse_sans_ecraser(tmp_path):
    with serveur(tmp_path) as srv:
        initial = lire(srv)
        code, _ = _req(srv, "POST", ROUTE, {"seuil_ia": -1})
        assert code == 400
        assert lire(srv) == initial
