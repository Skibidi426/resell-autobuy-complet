"""iPhone 12 mini retiré par le propriétaire : ni cherché, ni alerté, ni analysé, ni acheté."""
import asyncio
import json
from unittest.mock import AsyncMock

import pytest

import achat
import avis_claude
import discord_achat
import leboncoin_searcher
import moteur_rentabilite
import niches
from searcher import config, ingest

CFG = dict(config(), dry_run=True, niches_actives=["ddr5", "iphone"])
LIENS = ("https://www.vinted.fr/items/121212", "https://www.leboncoin.fr/ad/telephones_mobiles/121212")


def annonce(url, modele):
    return dict(
        url=url, titre=modele + " 128 Go écran cassé", prix="45.00", disponible=True, vendeur="alice_fiable",
        note_vendeur=4.9, avis_vendeur=80, nb_avis=80, nb_ventes=120, anciennete_jours=800,
        description="Écran fissuré, Face ID fonctionne, batterie 92 %, débloqué tout opérateur.")


def deposer(tmp_path, url, modele):
    ingest(tmp_path, annonce(url, modele), CFG)
    return discord_achat.fresh(tmp_path, 0)[0]


@pytest.mark.parametrize("url", LIENS)
def test_annonce_ignoree_jusqu_au_bout(tmp_path, url):
    x = deposer(tmp_path, url, "iPhone 12 mini")
    assert x["motif"] == "iPhone 12 mini ignoré"
    moteur, salon = achat.Achat(tmp_path, CFG, None), AsyncMock()
    asyncio.run(discord_achat.notify(salon, moteur, x))
    salon.send.assert_not_called()
    assert avis_claude.prendre(tmp_path) is None
    assert "Simulation" not in str(asyncio.run(moteur.execute(x)))


def test_temoin_iphone_13_mini_reste_suivi(tmp_path):
    x = deposer(tmp_path, LIENS[0], "iPhone 13 mini")
    assert not x["motif"] and achat.Achat(tmp_path, CFG, None).valid(x)


def test_anciens_reglages_ne_le_ramenent_pas(tmp_path):
    (tmp_path / moteur_rentabilite.FICHIER).write_text(json.dumps({
        "modeles_suivis": ["iPhone 12 Mini", "iPhone 13"], "revente": {"iPhone 12 Mini": 500},
        "recherches_iphone": [{"requete": "iphone 12 mini écran cassé"}, {"requete": "iphone 13 écran cassé"}]}), encoding="utf-8")
    cfg = moteur_rentabilite.charger(tmp_path)
    assert cfg["modeles_suivis"] == ["iPhone 13"]
    assert [r["requete"] for r in cfg["recherches_iphone"]] == ["iphone 13 écran cassé"]
    r = moteur_rentabilite.evaluer(annonce(LIENS[0], "iPhone 12 mini"), root=tmp_path, prix_euros=45)
    assert r["statut"] == "rejet" and r["profit"] is None


def test_absent_des_listes():
    assert not any("12 mini" in t for _, t in leboncoin_searcher.recherches(CFG))
    assert not any("12 mini" in t for g in leboncoin_searcher.REQUETES.values() for t in g)
    fiche = next(n for n in niches.lister(CFG) if n["id"] == "iphone")
    assert "iPhone 12 mini" not in fiche["modeles"] and "iPhone 13 mini" in fiche["modeles"]
