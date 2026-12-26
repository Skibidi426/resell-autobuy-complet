import json
import sqlite3

import pytest

import leboncoin_searcher as L
import searcher
from offres_leboncoin import suivi, database


def annonce_html(**champs):
    a = dict(
        list_id=2345678901,
        subject="RAM DDR5 16 Go SO-DIMM",
        body="Barrette testée, fonctionne parfaitement.",
        price=[40],
        price_cents=4000,
        url="https://www.leboncoin.fr/ad/informatique/2345678901",
        status="active",
        owner=dict(name="Camille"),
        first_publication_date="2026-12-26 10:00:00",
    )
    a.update(champs)
    return a


def page_html(*annonces):
    data = json.dumps({
        "props": {"pageProps": {"searchData": {"total": len(annonces), "ads": list(annonces)}}}
    }, ensure_ascii=False)
    return f'<html><script id="__NEXT_DATA__" type="application/json">{data}</script></html>'


def importer_html(root, source, annonce):
    source.write_text(page_html(annonce), encoding="utf-8")
    assert L.main(["--fichier", str(source), "--root", str(root)]) == L.CODE_OK
    searcher.scan(root, dict(searcher.config(), dry_run=True, source_annonces="dossier"))


def preparer_offre(root):
    ident = ajouter(root, 120)
    demande = dict(id=ident, etat="préparée", revente=20000, frais=3000, marge=4000)
    return suivi(root, demande)["offres"][0]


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


def test_parcours_html_import_scan_suivi_et_centimes(tmp_path, capsys):
    root = tmp_path / "simulation"
    source = tmp_path / "page.html"
    importer_html(root, source, annonce_html())
    capsys.readouterr()

    catalogue = suivi(root)["annonces"]
    assert len(catalogue) == 1
    a = catalogue[0]
    assert a["annonce"] == "2345678901"
    assert a["vendeur"] == "camille"
    assert a["prix"] == 4000 and type(a["prix"]) is int

    # Un second import identique ne crée ni dépôt ni événement CRM supplémentaire.
    importer_html(root, source, annonce_html())
    assert "0 fiche(s) déposée(s)" in capsys.readouterr().out
    assert len(suivi(root)["annonces"]) == 1
    with database(root) as db:
        assert db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 1

    offre = suivi(root, dict(
        id=a["id"], etat="préparée", revente=8000, frais=1000, marge=4000,
    ))["offres"][0]
    assert offre["prix"] == 4000
    assert offre["plafond"] == 3000
    assert offre["ouverture"] == 2700
    assert suivi(root)["annonces"] == []


@pytest.mark.parametrize("prix", [35, 40])
def test_parcours_annonce_remplacee_indisponible_exclue(tmp_path, prix):
    root = tmp_path / "simulation"
    source = tmp_path / "page.html"
    importer_html(root, source, annonce_html())
    a = suivi(root)["annonces"][0]

    for _ in range(2):
        importer_html(root, source, annonce_html(status="sold", price=[prix], price_cents=prix * 100))
    with database(root) as db:
        assert db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 2
    assert suivi(root)["annonces"] == []
    with pytest.raises(ValueError, match="indisponible ou remplacée"):
        suivi(root, dict(
            id=a["id"], etat="préparée", revente=8000, frais=1000, marge=4000,
        ))
    importer_html(root, source, annonce_html())
    assert suivi(root)["annonces"][0]["id"] != a["id"]


@pytest.mark.parametrize("version", [True, 1.0])
def test_transition_version_non_entiere_refusee_sans_mutation(tmp_path, version):
    x = preparer_offre(tmp_path)
    with sqlite3.connect(tmp_path / "offres.sqlite") as db:
        avant = db.execute("SELECT contenu FROM offres").fetchone()[0]

    with pytest.raises(ValueError):
        suivi(tmp_path, dict(x, etat="envoyée", version=version))

    with sqlite3.connect(tmp_path / "offres.sqlite") as db:
        apres = db.execute("SELECT contenu FROM offres").fetchone()[0]
    assert apres == avant
    assert suivi(tmp_path)["offres"][0]["version"] == 1


def test_transitions_valides_persistent_apres_reouverture(tmp_path):
    x = preparer_offre(tmp_path)
    envoyee = suivi(tmp_path, dict(x, etat="envoyée"))["offres"][0]
    assert envoyee["version"] == 2
    contre = suivi(tmp_path, dict(envoyee, etat="contre-offre", contre=12000))["offres"][0]
    assert contre["version"] == 3
    acceptee = suivi(tmp_path, dict(contre, etat="acceptée"))["offres"][0]

    relue = suivi(tmp_path)["offres"][0]
    assert relue["etat"] == acceptee["etat"] == "acceptée"
    assert relue["version"] == acceptee["version"] == 4
    assert relue["contre"] == 12000
    assert relue["empreinte"] == acceptee["empreinte"]
    with sqlite3.connect(tmp_path / "offres.sqlite") as db:
        stockee = json.loads(db.execute("SELECT contenu FROM offres").fetchone()[0])
    assert stockee["etat"] == "acceptée" and stockee["version"] == 4
