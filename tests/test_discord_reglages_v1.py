"""Contrats V1 en simulation, sans connexion à Discord."""
import asyncio
import json
import sys
from contextlib import contextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
import pytest

import crm
import reglages
import resell_v1 as v1
import salons_pilote
import searcher
from test_crm_flux_live_reglages import _demarrer_serveur, _req


@pytest.fixture(autouse=True)
def simulation(tmp_path, monkeypatch):
    monkeypatch.setenv("RESELL_SIMULATION_V1", "1")
    monkeypatch.setenv("RESELL_COLLECTE_V1", "0")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr(reglages, "FICHIER", tmp_path / "reglages.json")
    monkeypatch.setattr(v1, "ROOT", tmp_path)
    monkeypatch.setattr(v1, "STATE", tmp_path / "services-v1.json")
    monkeypatch.setattr(v1, "REEL", tmp_path / "reel-actif")


@contextmanager
def serveur(root):
    srv, thread = _demarrer_serveur(root)
    try:
        yield srv
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join()


def test_commandes_et_alerte_privee(monkeypatch):
    owner = 123456789012345678
    cfg = dict(searcher.config(), notifications=True, proprietaire_id=owner)
    canal = SimpleNamespace(name="autop", send=AsyncMock())
    guild = SimpleNamespace(id=42, text_channels=[canal])
    client = discord.Client(intents=discord.Intents.none())

    def prive(channel, uid):
        return channel is canal and uid == owner

    monkeypatch.setattr(salons_pilote, "prive", prive)
    cible = v1.commandes(client, owner, guild, cfg, prive)
    assert cible is canal
    statut = client.tree.get_command("statut", guild=guild)
    voir = client.tree.get_command("reglages", guild=guild).get_command("voir")
    for commande in (statut, voir):
        reponse = SimpleNamespace(is_done=lambda: False, send_message=AsyncMock())
        interaction = SimpleNamespace(user=SimpleNamespace(id=owner), response=reponse)
        asyncio.run(commande.callback(interaction))
        reponse.send_message.assert_awaited_once()
        message = reponse.send_message.await_args.kwargs
        assert message["ephemeral"] and "simulation" in message["content"].lower()

    annonce = dict(url="https://www.leboncoin.fr/ad/ordinateurs/1234567890",
                   titre="Kit DDR5", prix=4200, disponible=True)
    assert asyncio.run(v1.notifier(cible, owner, cfg, annonce))
    assert not asyncio.run(v1.notifier(cible, owner + 1, cfg, annonce))
    assert not asyncio.run(v1.notifier(cible, owner, dict(cfg, notifications=False), annonce))
    canal.send.assert_awaited_once()
    envoi = canal.send.await_args.kwargs
    assert "aucun paiement" in envoi["content"] and "view" not in envoi
    assert annonce["url"] in envoi["embed"].description
    assert envoi["allowed_mentions"].to_dict()["parse"] == []


def test_reglages_apres_redemarrage(tmp_path):
    route = "/api/crm/reglages"
    choix = dict(dry_run=True, plafond_euros=43.25, max_autocops_par_jour=4,
                 format_ram="sodimm", niches_actives=["ddr5"], autocop=True, pause=True)
    with serveur(tmp_path) as premier:
        code, resultat = _req(premier, "POST", route, choix)
        assert code == 200 and resultat.items() >= choix.items()
    with serveur(tmp_path) as second:
        assert second.cfg is not premier.cfg
        code, relu = _req(second, "GET", route)
        assert code == 200 and relu.items() >= choix.items()
        assert relu["plafond_livre_euros"] == 43.25


def test_sante_systeme(tmp_path, monkeypatch):
    crm.noter_sante(tmp_path, "searcher", statut="ok")
    with serveur(tmp_path) as srv:
        # Le serveur de test est déjà actif. Aucun processus ni bot à lancer.
        monkeypatch.setattr(v1, "STOP", tmp_path / "STOP")
        monkeypatch.setattr(v1, "mp", Mock())
        v1.mp.Process.return_value.is_alive.return_value = False
        monkeypatch.setattr(v1, "logging", Mock())
        monkeypatch.setattr("session_discord.reserver", lambda root: nullcontext())
        v1.servir(srv.cfg, srv.origin, local=True)
        for discord_v1, attendu in (("connecté", "ok"), ("local", "pause"), ("erreur", "ko")):
            v1.publier(discord_v1)
            code, etat = _req(srv, "GET", "/api/systeme/sante")
            assert code == 200 and etat["dry_run"] is True
            composants = etat["composants"]
            assert composants["searcher"]["statut"] == "ok"
            assert composants["discord"]["statut"] == attendu
            assert composants["edge_achat"]["statut"] == "bloque"


def test_statut_bat(tmp_path, monkeypatch, capsys):
    bat = Path(v1.__file__).with_name("Statut-Resell.bat").read_text()
    assert "python -X utf8 resell_v1.py status" in bat.splitlines()
    monkeypatch.setattr(sys, "argv", ["resell_v1.py", "status"])
    monkeypatch.setattr(v1, "environnement", lambda: None)
    with serveur(tmp_path) as srv:
        monkeypatch.setattr(searcher, "config", lambda: dict(srv.cfg, port=srv.server_port))
        v1.publier("connecté", commandes=3, inscrites=3, alertes=True)
        assert v1.main() == 0
        sortie = capsys.readouterr().out
        assert "worker actifs" in sortie and "paiements en simulation" in sortie
        assert "Discord : connecté" in sortie and "3 / 3" in sortie
        v1.STATE.write_text(json.dumps(dict(v1.lire(), date=0)), encoding="utf8")
        assert v1.main() == 2
        assert "signal expiré" in capsys.readouterr().out
        srv.worker.is_alive = Mock(return_value=False)
        assert v1.main() == 1
        assert "worker actifs" not in capsys.readouterr().out

