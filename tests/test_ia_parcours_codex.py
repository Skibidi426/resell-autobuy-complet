"""Parcours réel de décision et de notification, transports entièrement simulés."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

import discord_achat
import verdict_ia as ia


RENT = dict(statut="revue", profit=30, prix=110, modele="iPhone 13", stockage_go=128)
ANNONCE = dict(id=765, url="https://www.vinted.fr/items/765-test", titre="iPhone 13",
               rentabilite=RENT)


@pytest.fixture
def parcours(tmp_path, monkeypatch):
    def interdit(*args, **kwargs):
        pytest.fail("Aucune commande externe ni achat autorisé")
    monkeypatch.setattr(ia.subprocess, "run", interdit)
    appel = Mock(return_value={"grade": "pépite", "justification": "Test"})
    monkeypatch.setattr(ia, "appeler_claude", appel)
    canal = SimpleNamespace(send=AsyncMock())
    moteur = SimpleNamespace(root=tmp_path, valid=lambda x: True, execute=AsyncMock(side_effect=interdit),
                             cfg={"dry_run": True, "autocop": False})
    action = Mock(side_effect=ia.action)
    monkeypatch.setattr(ia, "action", action)
    yield moteur, canal, appel, action
    moteur.execute.assert_not_called()


@pytest.mark.parametrize("modif,attendu", [
    ({"profit": 29.99}, False), ({"profit": 30}, True), ({"profit": 35}, True),
    ({"statut": "confirmee"}, False), ({"profit": None}, False),
    ({"statut": "rejet", "motifs": ["icloud"]}, False),
    ({"statut": "rejet", "motifs": ["profit insuffisant"]}, True),
])
def test_seuil_et_exclusions(tmp_path, parcours, modif, attendu):
    _, _, appel, _ = parcours
    rent = dict(RENT, **modif)
    assert ia.est_candidat(rent, ia.charger(tmp_path)) is attendu
    verdict = ia.evaluer_candidat(tmp_path, ANNONCE, rent)
    assert (verdict is not None) is attendu
    assert appel.call_count == int(attendu)


@pytest.mark.parametrize("grade,option,decision", [
    ("pépite", True, "ping"), ("pépite", False, "ping"),
    ("pépite 100%", True, "achat_et_ping"), ("pépite 100%", False, "ping"),
    ("moyen", True, "journal"), ("achète pas", True, "journal"),
])
def test_parcours_et_doublon(tmp_path, parcours, grade, option, decision):
    moteur, canal, appel, action = parcours
    cfg = ia.sauver(tmp_path, {"achat_auto_pepite_100": option})
    verdict = {"grade": grade, "justification": "Simulation"}
    appel.return_value = verdict
    asyncio.run(discord_achat.notify(canal, moteur, dict(ANNONCE)))
    appel.assert_called_once()
    action.assert_called_once_with(verdict, cfg)
    assert action.side_effect(verdict, cfg) == decision
    assert ia.journal(tmp_path)[0]["grade"] == grade
    if decision == "journal":
        canal.send.assert_not_awaited()
    else:
        canal.send.assert_awaited_once()
        assert grade in canal.send.await_args.args[0].lower()
    attendus = {"765"} if decision == "achat_et_ping" else set()
    assert getattr(moteur, "_ia_achat_ids", set()) == attendus

    copie = dict(ANNONCE, url="https://www.vinted.fr/items/765-autre?ref=flux")
    asyncio.run(discord_achat.notify(canal, moteur, copie))
    appel.assert_called_once()
    action.assert_called_once()
    assert canal.send.await_count == int(decision != "journal")


@pytest.mark.parametrize("erreur", ["quota", "timeout", "reponse illisible"])
def test_erreur_sans_action(tmp_path, parcours, erreur):
    moteur, canal, appel, action = parcours
    appel.return_value = {"erreur": erreur}
    asyncio.run(discord_achat.notify(canal, moteur, dict(ANNONCE)))
    appel.assert_called_once()
    action.assert_called_once()
    assert action.side_effect(*action.call_args.args) == "aucune"
    assert not getattr(moteur, "_ia_achat_ids", set())
    canal.send.assert_not_awaited()
    if erreur == "quota":
        assert ia.quota_bloque(tmp_path)
        assert ia.lire_cache(tmp_path, ANNONCE) is None
