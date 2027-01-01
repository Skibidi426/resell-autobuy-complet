"""Un iPhone s'achète à la main, jamais seul : vérifié à l'entrée réelle de l'achat automatique."""
import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

import achat
import pilote
import regles_autocop
from discord_achat import fresh
from moteur_rentabilite import evaluer
from searcher import config, ingest

VENDEUR = dict(vendeur="alice_fiable", note_vendeur=4.9, avis_vendeur=80, nb_avis=80, nb_ventes=120, anciennete_jours=800)
IPHONE = dict(
    url="https://www.vinted.fr/items/150150", titre="iPhone 15 128 Go écran cassé", prix="45.00", disponible=True,
    description="Écran fissuré, Face ID fonctionne, batterie 92 %, aucun autre défaut, débloqué tout opérateur.", **VENDEUR)
RAM = dict(
    url="https://www.vinted.fr/items/160160", titre="RAM DDR5 16 Go SO-DIMM", prix="45.00", disponible=True,
    description="Fonctionne parfaitement, testée", **VENDEUR)


@pytest.fixture
def montage(tmp_path, monkeypatch):
    """Pilote armé, règle programmable active ; seule la simulation finale est remplacée."""
    simuler = Mock(return_value="Simulation uniquement.")
    monkeypatch.setattr(achat, "_simuler", simuler)
    cfg = dict(config(), dry_run=True, niches_actives=["ddr5", "iphone"])

    def monter(annonce, **champs):
        ingest(tmp_path, annonce, cfg)
        x = dict(fresh(tmp_path, 0)[0], **champs)
        regle = dict(id="essai", nom="Essai", niche="ddr5", mode="autocop", actif=True, programmable=True, prix_max_article=50.0)
        etat = dict(arme=True, confirme=True, budget_euros=70.0, plafond_euros="50.00", regles=[regle])
        pilote.sauvegarder(tmp_path, etat)
        moteur = achat.Achat(tmp_path, cfg, None)
        moteur.checkout = AsyncMock()
        moteur.execute = AsyncMock(wraps=moteur.execute)
        return moteur, x, lambda: asyncio.run(moteur.executer_autocop(x, regle=regle, etat=etat, panneaux=object()))

    return monter, simuler


def test_temoin_la_ram_ddr5_passe_en_automatique(montage):
    monter, simuler = montage
    moteur, _, lancer = monter(RAM)
    assert lancer() == "Simulation uniquement."
    moteur.execute.assert_awaited_once()
    simuler.assert_called_once()
    assert simuler.call_args.args[2] is True  # mode automatique
    moteur.checkout.assert_not_called()  # dry_run : jamais le vrai parcours


@pytest.mark.parametrize("niche", ["iphone", "ddr5", ""])
def test_iphone_confirme_jamais_achete_seul(montage, monkeypatch, tmp_path, niche):
    monter, simuler = montage
    # Le cas le plus favorable à l'achat : grille d'accord et niche parfois mal étiquetée.
    monkeypatch.setattr("grille_iphone.decision", lambda *a, **k: (True, ""))
    moteur, x, lancer = monter(IPHONE, niche=niche)
    assert evaluer(x, root=tmp_path, prix_euros=45)["statut"] == "confirmee"
    lancer()
    moteur.execute.assert_not_called()
    simuler.assert_not_called()
    moteur.checkout.assert_not_called()


def test_iphone_confirme_reste_achetable_a_la_main(montage):
    monter, simuler = montage
    moteur, x, _ = monter(IPHONE)
    assert asyncio.run(moteur.execute(x)) == "Simulation uniquement."
    assert simuler.call_args.args[2] is False
