"""Câblage DDR4 dans salon_reglages (périmètre Grok) et verrou d'achat hors règles."""
import asyncio
import json
import re
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import discord
import pytest

import achat
import pilote
import reglages
import regles_autocop
import salon_reglages as S
import salons_pilote
import searcher

PROPRIO, BOT, INTRUS = 1, 2, 3
AUTOBUY, AUTOCOP, REGLAGES, MP = 11, 12, 13, 22


@pytest.fixture(autouse=True)
def config_locale(tmp_path, monkeypatch):
    texte = (searcher.ROOT / "config.toml").read_text("utf-8-sig")
    monkeypatch.setattr(searcher, "ROOT", tmp_path)
    monkeypatch.setattr(reglages, "FICHIER", tmp_path / "reglages.json")
    copie = texte
    for cle, valeur in {"autocop": True, "autorisation_plateforme": True}.items():
        copie, n = re.subn(rf"(?m)^{cle} = .*$", f"{cle} = {json.dumps(valeur)}", copie)
        assert n == 1
    (tmp_path / "config.toml").write_text(copie, "utf-8")


def _serveur():
    guild = NS(id=500, owner_id=PROPRIO, default_role=0, me=discord.Object(id=BOT), text_channels=[])
    for nom, num in (("autobuy", AUTOBUY), ("autocop", AUTOCOP), ("reglages", REGLAGES)):
        async def history(limit):
            if False:
                yield None
        ch = NS(
            id=num, name=nom, guild=guild, overwrites={}, history=history, send=AsyncMock(),
            permissions_for=lambda qui: NS(view_channel=bool(qui), send_messages=True, read_message_history=False),
        )
        guild.text_channels.append(ch)
    return guild


def _interaction(uid=PROPRIO, ch=REGLAGES, mp=False):
    resp = NS(defer=AsyncMock(), send_message=AsyncMock(), send_modal=AsyncMock(), edit_message=AsyncMock())
    resp.is_done = lambda: resp.defer.await_count > 0
    return NS(
        user=NS(id=uid, send=AsyncMock()),
        channel_id=MP if mp else ch,
        guild=None if mp else NS(id=500),
        response=resp,
        followup=NS(send=AsyncMock()),
        edit_original_response=AsyncMock(),
    )


def _reponse(i):
    appel = i.followup.send.await_args or i.response.send_message.await_args
    assert appel.kwargs["ephemeral"] is True
    return appel.kwargs.get("content") or appel.args[0]


def test_lisible_niches_et_bascule():
    assert S.lisible("niches_actives", ["ddr5", "ddr4"]) == "DDR5, DDR4"
    assert S._basculer_niche(["ddr5"], "ddr4") == ["ddr5", "ddr4"]
    assert S._basculer_niche(["ddr5", "ddr4"], "ddr4") == ["ddr5"]
    with pytest.raises(ValueError, match="Au moins une niche"):
        S._basculer_niche(["ddr4"], "ddr4", actif=False)


def test_bouton_niche_ddr4_active_et_desactive(tmp_path):
    async def scenario():
        cfg = searcher.config()
        cfg.update(proprietaire_id=PROPRIO, mp_id=MP)
        client = NS(guilds=[_serveur()], user=NS(id=BOT))
        s = (await salons_pilote.installer(client, tmp_path, PROPRIO, cfg)).reglages

        # Intrus refusé sur le bouton Niche DDR4
        bouton_ddr4 = next(b for b in s.vue().children if b.label == "Niche DDR4")
        i_intrus = _interaction(uid=INTRUS)
        await bouton_ddr4.callback(i_intrus)
        assert "Accès refusé" in _reponse(i_intrus)
        assert not reglages.FICHIER.exists()

        # Propriétaire active DDR4
        i_prop = _interaction()
        await bouton_ddr4.callback(i_prop)
        assert "Réglage enregistré." in _reponse(i_prop)
        assert "ddr4" in reglages.lire_overlay()["niches_actives"]

        # Deuxième clic : désactive DDR4
        i_prop2 = _interaction()
        await bouton_ddr4.callback(i_prop2)
        assert "Réglage enregistré." in _reponse(i_prop2)
        assert reglages.lire_overlay()["niches_actives"] == ["ddr5"]

    asyncio.run(scenario())


def test_ddr4_refus_achat_hors_regles_explicites():
    cfg = searcher.config()
    cfg["niches_actives"] = ["ddr5", "ddr4"]
    annonce = searcher.analyse(
        {
            "url": "https://www.vinted.fr/items/9990001-ram-ddr4-16go",
            "titre": "Barrette RAM DDR4 16Go SO-DIMM 3200MHz",
            "description": "Bon etat, testee et fonctionnelle",
            "prix": 2500,
            "disponible": True,
        },
        cfg,
    )
    assert annonce["niche"] == "ddr4"
    assert annonce.get("blocage_autocop") is True

    regle_ddr5 = pilote.analyser_reference("ddr5 16go sous 40€")
    assert pilote.correspond(annonce, regle_ddr5, 5000) is False
    assert achat.motif_verrou_autocop_ddr5(annonce, regle_ddr5) is not None
    assert regles_autocop.motif_refus_autocop_regle({"niche": "ddr4", "mode": "autocop", "prix_max_article": 30, "prix_max_livre": 35}) is not None
