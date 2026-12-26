"""Simulations hors ligne sur les deux bases temporaires du moteur et du CRM."""
import asyncio
import json
import time
from unittest.mock import AsyncMock

import pytest

import achat
import crm
import discord_achat


@pytest.fixture
def scenario(tmp_path, monkeypatch):
    monkeypatch.setenv("RESELL_SIMULATION_V1", "1")
    cfg = dict(dry_run=True, plafond_euros=50, formats=["DIMM"], capacites=[16])
    x = dict(id=1, url="https://www.vinted.fr/items/12345-ddr5", titre="DDR5 16 Go",
             prix=3001, port=3.49, protection=2.11, format="DIMM", go=16,
             motif="", disponible=True, ts=time.time())
    with achat.database(tmp_path) as db:
        db.execute("INSERT INTO events(id,url,data,ts) VALUES(?,?,?,?)",
                   (1, x["url"], json.dumps(x), x["ts"]))
    monkeypatch.setattr(achat.Achat, "assurer_page", AsyncMock(side_effect=AssertionError))
    return tmp_path, cfg, x


def verifier_stock(root):
    ligne, = crm.lister_inventaire(root)
    assert ligne["statut"] == "achete"
    assert ligne["prix_achat_cts"] == 3001
    assert ligne["frais_vinted_cts"] == 560
    with achat.database(root) as db:
        assert db.execute("SELECT etat,total_centimes FROM achats_simules").fetchall() == [
            ("termine", 3561)
        ]


def test_concurrence_et_repetition(scenario):
    root, cfg, x = scenario

    async def clics():
        return await asyncio.gather(*(achat.Achat(root, cfg).execute(x) for _ in range(5)))

    resultats = asyncio.run(clics())
    assert sum(r.startswith("Simulation") for r in resultats) == 1
    assert "déjà" in asyncio.run(achat.Achat(root, cfg).execute(x))
    verifier_stock(root)


@pytest.mark.parametrize("apres_stock", [False, True])
def test_reprise_crash(scenario, monkeypatch, apres_stock):
    root, cfg, x = scenario
    enregistrer = crm.enregistrer_achat

    def panne(*args):
        if apres_stock:
            enregistrer(*args)
        raise RuntimeError("interruption")

    with monkeypatch.context() as m:
        m.setattr(crm, "enregistrer_achat", panne)
        with pytest.raises(RuntimeError, match="interruption"):
            asyncio.run(achat.Achat(root, cfg).execute(x))
    with achat.database(root) as db:
        assert db.execute("SELECT etat FROM achats_simules").fetchone() == ("en_cours",)
        db.execute("DELETE FROM events")
    for _ in range(2):
        discord_achat.reprendre_simulations(root)
        verifier_stock(root)


def test_verrou_prioritaire(scenario, monkeypatch):
    root, cfg, x = scenario
    cfg.update(dry_run=False, autorisation_plateforme=True)
    assert not achat.permitted(cfg)
    moteur = achat.Achat(root, cfg)
    monkeypatch.setattr(moteur, "_checkout", AsyncMock(side_effect=AssertionError))
    assert "Simulation" in asyncio.run(moteur.execute(x))
    assert "Simulation" in asyncio.run(moteur.checkout(x))
    moteur.assurer_page.assert_not_called()
    moteur._checkout.assert_not_called()
    verifier_stock(root)


def test_verrou_active_pendant_reservation(scenario, monkeypatch):
    from unittest.mock import Mock

    root, cfg, x = scenario
    monkeypatch.delenv("RESELL_SIMULATION_V1")
    monkeypatch.delenv("RESELL_REEL_V1", raising=False)
    cfg.update(dry_run=False, autorisation_plateforme=True)
    moteur = achat.Achat(root, cfg)
    moteur.defi_visible = AsyncMock(return_value=None)
    moteur.motif_pause_urgence_autocop = lambda: None
    monkeypatch.setattr("securite_vinted.pause_humaine", AsyncMock())

    def reserver(*args, **kwargs):
        monkeypatch.setenv("RESELL_SIMULATION_V1", "1")
        return True

    monkeypatch.setattr(achat, "latest", reserver)
    stock = Mock()
    monkeypatch.setattr(crm, "enregistrer_achat", stock)
    monkeypatch.setattr(crm, "noter_flux", Mock())
    page = Mock()
    page.evaluate = AsyncMock(side_effect=lambda js, *args: 3561 if js == achat.CONTROLE else False)
    resultat = asyncio.run(moteur._checkout_recapitulatif(
        x, page, "12345", None, 5000, time.perf_counter(), None, "direct"
    ))
    assert "Simulation" in resultat
    assert not moteur._paiement_engage
    assert all(not call.args[1]["payer"] for call in page.evaluate.await_args_list
               if call.args[0] == achat.CONTROLE)
    stock.assert_not_called()
