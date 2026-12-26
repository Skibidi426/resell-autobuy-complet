import json
import pytest
from offres_leboncoin import suivi, database


def ajouter(root, numero, **champs):
    a = dict(url=f"https://www.leboncoin.fr/ad/telephones/{numero}", plateforme="leboncoin",
             titre="iPhone", disponible=True, prix=15000, vendeur="Alice")
    a.update(champs)
    with database(root) as db:
        return db.execute("INSERT INTO events(url,data,ts,ms) VALUES(?,?,1,0)",
                          (a["url"], json.dumps(a))).lastrowid


def test_suivi(tmp_path):
    ident = ajouter(tmp_path, 120)
    d = dict(id=ident, etat="préparée", revente=20000, frais=3000, marge=4000)
    x = suivi(tmp_path, d)["offres"][0]
    assert x["plafond"] == 13000 and x["ouverture"] == 11700
    with pytest.raises(ValueError):
        suivi(tmp_path, d)
    with pytest.raises(ValueError):
        suivi(tmp_path, dict(d, id=ajouter(tmp_path, 121, vendeur=" ALICE ")))
    y = suivi(tmp_path, dict(x, etat="envoyée"))["offres"][0]
    with pytest.raises(ValueError):
        suivi(tmp_path, dict(x, etat="envoyée"))
    z = suivi(tmp_path, dict(y, etat="contre-offre", contre=13001))["offres"][0]
    with pytest.raises(ValueError):
        suivi(tmp_path, dict(z, etat="acceptée"))
    assert suivi(tmp_path, dict(z, etat="refusée"))["offres"][0]["suites"] == ()


def test_filtrage(tmp_path):
    ajouter(tmp_path, 2, vendeur="")
    ajouter(tmp_path, 3, url="https://www.leboncoin.fr.exemple.org/ad/test/3")
    ajouter(tmp_path, 4, disponible=False)
    ajouter(tmp_path, 5, plateforme="vinted")
    assert suivi(tmp_path)["annonces"] == []
    ident = ajouter(tmp_path, 6)
    for n in (False, 1.5, -1, 15000):
        with pytest.raises(ValueError):
            suivi(tmp_path, dict(id=ident, etat="préparée", revente=15000, frais=100, marge=n))
