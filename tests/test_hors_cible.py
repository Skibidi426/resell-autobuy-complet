"""Les accessoires relevés par le chercheur ne comptent plus comme des téléphones dans le CRM."""
import json
import time

import pytest

import argus_vinted
import crm
import flux_crm
import radar_tendances
import recherche_crm
import reparation_crm
import simulateur_croissance
from hors_cible import est_accessoire, est_hors_cible
from searcher import database

COQUE = dict(niche="iphone", titre="Coque iPhone 13 Pro Max noire", description="Jamais servie, très bon état",
             prix=1000, motif="Accessoire hors cible")
HOUSSE = dict(niche="iphone", titre="Telefoonhoesje iPhone 11 Pro", description="Mooi hoesje",
              prix=450, motif="Prix trop bas pour un téléphone")
CASSE = dict(niche="iphone", titre="iPhone 13 128 Go écran cassé", description="Écran cassé, le reste fonctionne, iCloud libre",
             prix=9000, motif="Marge nette insuffisante")
DONNEUR = dict(niche="iphone", titre="iPhone 12 pour pièces", description="Carte mère morte, iCloud supprimé, pour pièces",
               prix=1500, motif="Prix trop bas pour un téléphone")
DVD = dict(niche="ddr5", titre="007 dvd film 2002", description="DVD", prix=24000, motif="Type, état ou pertinence")
RAM = dict(niche="ddr5", titre="DDR5 16 Go 5600 SO-DIMM", description="Testée", prix=4000, go=16, motif="")


@pytest.mark.parametrize("item,accessoire,hors", [
    (COQUE, True, True),
    (dict(COQUE, motif="Vendeur suspect (score 18)"), True, True),  # le titre suffit
    (HOUSSE, True, True),
    (dict(niche="iphone", titre="Handyhülle iPhone 13", prix=3000), True, True),
    (dict(niche="iphone", titre="iPhone 13 met hoesje", prix=15000), False, False),
    (dict(niche="iphone", titre="iPhone 13 128GB hoesje erbij", prix=15000), False, False),
    (dict(niche="iphone", titre="iPhone 11", prix_cts=150, raison=""), False, True),
    # Anciens relevés : de vrais téléphones y portent encore ce motif, le titre les sauve.
    (dict(niche="iphone", titre="iPhone 12 Pro comme neuf", prix=21500, motif="Accessoire hors cible"), False, False),
    (dict(niche="iphone", titre="iPhone 11", prix_cts=9000, raison="Accessoire hors cible"), False, False),
    (dict(niche="iphone", titre="Article", prix=1200, motif="Accessoire hors cible"), True, True),
    (CASSE, False, False),
    (dict(CASSE, titre="iPhone 13 128 Go + coque"), False, False),
    (DVD, True, True),
    (RAM, False, False),
    (dict(RAM, prix=1500), False, False),  # le prix plancher ne vaut que pour un téléphone
    (dict(titre="iPhone 13", prix=90.0), False, False),
    ({}, False, False),
    (None, False, False),
])
def test_accessoire_et_hors_cible(item, accessoire, hors):
    assert est_accessoire(item) is accessoire
    assert est_hors_cible(item) is hors


@pytest.fixture
def root(tmp_path):
    with database(tmp_path) as db:
        for i, x in enumerate((COQUE, HOUSSE, CASSE, DONNEUR, DVD, RAM)):
            d = dict(x, url=f"https://www.vinted.fr/items/{i + 1}", disponible=True)
            db.execute("INSERT INTO events(url,data,ts,ms) VALUES(?,?,?,?)", (d["url"], json.dumps(d), time.time(), 1.0))
    for i, x in enumerate((COQUE, HOUSSE, CASSE, DONNEUR, DVD, RAM)):
        crm.noter_flux(tmp_path, dict(x, url=f"https://www.vinted.fr/items/{i + 1}"))
    return tmp_path


def test_la_carte_d_une_coque_n_a_ni_badge_ni_marge(root):
    fiches = {f["titre"]: f for f in flux_crm.payload_flux_annonces(root, {}, {"limit": 20})["annonces"]}
    for x in (COQUE, HOUSSE):
        f = fiches[x["titre"]]
        assert f["est_pepite_reparation"] is False and f["exclu_reparation"] is True
        assert f["marge_estimee_eur"] is None and f["prix_max_a_payer_eur"] is None
        assert f["admissible"] is False and f["raison_rejet"]
    assert fiches[CASSE["titre"]]["exclu_reparation"] is False
    assert fiches[CASSE["titre"]]["marge_estimee_eur"] is not None


def test_la_liste_reparation_garde_les_telephones_seulement(root):
    titres = {f["titre"] for f in reparation_crm.payload_opportunites(root, {}, {})["opportunites"]}
    assert CASSE["titre"] in titres and DONNEUR["titre"] in titres
    assert not titres & {COQUE["titre"], HOUSSE["titre"]}


def test_argus_tendances_et_classement_sans_accessoire(root):
    assert {(m["modele"], m["capacite_go"]) for m in argus_vinted.resume(root)["modeles"]} == {("DDR5 16 Go", 16)}
    assert radar_tendances.analyser_tendances(root=root)["nb_observations"] == 2  # le téléphone cassé et la RAM
    titres = {x["titre"] for x in simulateur_croissance.payload_classement(root)["opportunites"]}
    assert DVD["titre"] not in titres and COQUE["titre"] not in titres and RAM["titre"] in titres


def test_la_recherche_ne_dit_plus_pepite_pour_une_coque(tmp_path):
    with database(tmp_path) as db:
        for i, x in enumerate((COQUE, CASSE)):
            d = dict(x, url=f"https://www.vinted.fr/items/{i + 1}", diagnostic_reparation=dict(est_pepite_reparation=True))
            db.execute("INSERT INTO events(url,data,ts,ms) VALUES(?,?,?,?)", (d["url"], json.dumps(d), time.time(), 1.0))
    pepites = {f["titre"]: f["pepite"] for f in recherche_crm.charger(tmp_path)[0]}
    assert pepites == {COQUE["titre"]: False, CASSE["titre"]: True}
