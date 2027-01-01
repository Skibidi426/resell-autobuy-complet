import pytest
import searcher
from vinted_searcher import requetes_catalogue


def analyser(titre, prix="22.00"):
    cfg = dict(searcher.config(), niches_actives=["ddr4", "ddr5", "iphone"],
               format_ram="tous", capacites=[16, 32], mots_exclus=[])
    return searcher.analyse(dict(titre=titre, description="Bon état général", prix=prix,
                                  disponible=True, url="https://www.vinted.fr/items/12345"), cfg)


@pytest.mark.parametrize("texte", ["SO-DIMM 16 Go", "SODIMM 32 Go", "DIMM 2x8 Go", "DIMM 2x16 Go"])
def test_cibles(texte):
    x = analyser("DDR4 " + texte)
    assert x["niche"] == "ddr4" and x["blocage_autocop"]
    assert not x["motif"]


@pytest.mark.parametrize("texte", ["DIMM 16 Go", "DIMM 2x8 Go HS", "SO-DIMM 8 Go",
                                    "DIMM 2x8 Go DDR5", "DIMM 2x8 Go ECC"])
def test_refus(texte):
    assert analyser("DDR4 " + texte)["motif"]


def test_requetes():
    assert len(requetes_catalogue({"niches_actives": ["ddr4"]})) == 4


@pytest.mark.parametrize("piege", ["iCloud", "Face ID HS", "bloqué opérateur", "contrefaçon"])
def test_pieges(piege):
    assert analyser("iPhone 13 dos cassé " + piege)["motif"]


def test_budget():
    x = analyser("iPhone 13 lentille caméra cassée", "190.00")
    assert x["budget_reparation_cts"] > 23000 and x["motif"]


def test_bon_vendeur_ne_leve_pas_le_verrou_ddr4():
    annonce = dict(url="https://www.vinted.fr/items/5000001", titre="RAM DDR4 SO-DIMM 16 Go", prix="15.00",
                   description="Barrette testée, fonctionne.", disponible=True,
                   vendeur="lea", avis_vendeur=50, note_vendeur=4.9)
    assert searcher.analyser_ram(annonce, searcher.config(), "ddr4")["blocage_autocop"] is True
