"""La lecture ne vaut pas confirmation de livraison."""
import asyncio
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord

import discord_achat
import reglages
from achat import Achat
from resell_v1 import file_discord_en_attente
from salon_reglages import brancher_alertes
from searcher import config
from vinted_searcher import (FICHIER_ALERTES, deposer_alerte_ipc, lire_alertes_ipc,
                             transmettre_alertes_ipc)


def test_historique_et_premier_ajout(tmp_path):
    chemin = tmp_path / FICHIER_ALERTES
    chemin.write_text(json.dumps(dict(id="avant", texte="ancien")) + "\n")
    assert file_discord_en_attente(tmp_path) == 0
    assert list(tmp_path.iterdir()) == [chemin]
    deposer_alerte_ipc(tmp_path, "nouveau")
    assert file_discord_en_attente(tmp_path) == 1
    envoyer = AsyncMock(return_value=True)
    asyncio.run(transmettre_alertes_ipc(tmp_path, envoyer))
    asyncio.run(transmettre_alertes_ipc(tmp_path, envoyer))
    envoyer.assert_awaited_once_with("nouveau")
    assert file_discord_en_attente(tmp_path) == 0
    assert len(chemin.read_text().splitlines()) == 2


def test_echecs_independants_et_reprise(tmp_path):
    for message in ["a", "b", "c"]:
        deposer_alerte_ipc(tmp_path, message)
    envoyer = AsyncMock(side_effect=[False, OSError(), True])
    asyncio.run(transmettre_alertes_ipc(tmp_path, envoyer))
    assert file_discord_en_attente(tmp_path) == 2
    assert [a["texte"] for a in lire_alertes_ipc(tmp_path)] == ["a", "b"]
    relance = AsyncMock(return_value=True)
    asyncio.run(transmettre_alertes_ipc(tmp_path, relance))
    assert [c.args[0] for c in relance.await_args_list] == ["a", "b"]
    assert file_discord_en_attente(tmp_path) == 0


def test_salon_indisponible_puis_retabli(tmp_path):
    engine = Achat(tmp_path, dict(config(), dry_run=True))
    cop = SimpleNamespace(send=AsyncMock(side_effect=[OSError(), None]))
    brancher_alertes(engine, 11, panneaux=SimpleNamespace(cop=cop))
    deposer_alerte_ipc(tmp_path, "test")
    for restant in (1, 0, 0):
        asyncio.run(transmettre_alertes_ipc(tmp_path, engine.alerter_urgence))
        assert file_discord_en_attente(tmp_path) == restant
    assert cop.send.await_count == 2
