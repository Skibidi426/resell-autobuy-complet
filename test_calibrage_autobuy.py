"""Bornes du calibrage autobuy Vinted (DDR5 16 Go, iPhone 11-15)."""
import json
import tomllib
from pathlib import Path

import pytest

import calibrage_autobuy as C

ROOT = Path(__file__).resolve().parent


def cfg():
    return C.charger(ROOT)


def test_config_git_reste_en_simulation():
    data = tomllib.loads((ROOT / "config.toml").read_text(encoding="utf-8-sig"))
    assert data["dry_run"] is True
    assert data["autocop"] is False
    assert data["max_autocops_par_jour"] == 2


def test_fichier_calibrage_identique_aux_defauts():
    fichier = json.loads((ROOT / "calibrage_autobuy.json").read_text(encoding="utf-8"))
    assert fichier == C.DEFAUTS_JSON


def test_ddr5_prix_max_plafonne_a_50():
    assert C.prix_max_ddr5(16) == 50.0
    assert C.prix_max_ddr5(32) == 50.0
    assert C.prix_max_ddr5(8) is None


def _ddr5(prix, titre="Memória ram", description=None, go=16, **kw):
    item = dict(
        titre=titre,
        description=description or (
            "Memória RAM JUHOR 16GB DDR5 6000MHz (PC5-48000U) – XMP\n"
            "Vendo módulo de memória RAM desktop da marca JUHOR"
        ),
        prix=int(round(prix * 100)),
        go=go,
        motif="",
        niche="ddr5",
    )
    item.update(kw)
    return item


@pytest.mark.parametrize(
    "prix, attendu",
    [(9.99, False), (10.0, True), (20.0, True), (50.0, True), (50.01, False)],
)
def test_ddr5_bornes_prix(prix, attendu):
    assert C.evaluer_ddr5(_ddr5(prix), cfg())["ok"] is attendu


def test_ddr5_boite_seule_et_onboard_refuses():
    boite = _ddr5(15, titre="32GB DDR5 6000Mhz Cl30 Corsair - Scatola", description="ATTENZIONE SOLO SCATOLA", go=32)
    assert C.evaluer_ddr5(boite, cfg())["ok"] is False
    onboard = _ddr5(40, titre="Ddr5 16 gb onboard ram module ram", description="Ddr5 onboard 16 gb")
    assert C.evaluer_ddr5(onboard, cfg())["ok"] is False


def test_ddr3_refusee():
    item = _ddr5(31, titre="Lot de 4 barrettes Ram SK Hynix 16 Go Ddr3l", description="DDR3L 1600", go=16)
    assert C.evaluer_ddr5(item, cfg())["ok"] is False


def test_levee_doute_fiche_technique_juhor():
    item = _ddr5(20, doute_description=True, blocage_autocop=True)
    assert C.doute_fiche_technique_ddr5(item, cfg()) is True
    C.lever_doute_fiche_technique(item, ROOT)
    assert item["blocage_autocop"] is False
    assert item["doute_description"] is False


def test_doute_boite_seule_non_leve():
    item = _ddr5(
        15,
        titre="32GB DDR5 6000Mhz Cl30 Corsair - Scatola",
        description="ATTENZIONE SOLO SCATOLA",
        go=32,
        doute_description=True,
        blocage_autocop=True,
    )
    assert C.doute_fiche_technique_ddr5(item, cfg()) is False
    C.lever_doute_fiche_technique(item, ROOT)
    assert item["blocage_autocop"] is True


def test_doute_sans_frequence_non_leve():
    item = _ddr5(20, description="Barrette DDR5 16GB", doute_description=True, blocage_autocop=True)
    assert C.doute_fiche_technique_ddr5(item, cfg()) is False


@pytest.mark.parametrize(
    "modele, defauts, attendu",
    [
        ("iPhone 13", ["ecran_casse"], 80.0),
        ("iPhone 13", ["batterie_faible"], 122.0),
        ("iPhone 13", [], 152.0),
        ("iPhone 11", ["batterie_faible"], 37.0),
        ("iPhone 14 Pro", ["dos_casse"], 240.0),
        ("iPhone 12 mini", ["ecran_casse"], 14.0),
    ],
)
def test_prix_max_iphone(modele, defauts, attendu):
    assert C.prix_max_iphone(modele, defauts) == attendu


def test_prix_max_iphone_panne_cumulee_decote():
    seul = C.prix_max_iphone("iPhone 13", ["ecran_casse"])
    cumul = C.prix_max_iphone("iPhone 13", ["ecran_casse", "batterie_faible"])
    # batterie 30 + décote 10 pour la deuxième panne
    assert cumul == seul - 40


def test_defaut_non_calibre_refuse():
    assert C.prix_max_iphone("iPhone 13", ["face_id_hs"]) is None
    assert C.prix_max_iphone("iPhone 16", ["ecran_casse"]) is None


def test_bonus_stockage():
    base = C.prix_max_iphone("iPhone 13", ["batterie_faible"], 128)
    plus = C.prix_max_iphone("iPhone 13", ["batterie_faible"], 256)
    assert plus == base + 35  # bonus 256 Go


def _iphone(prix, titre, description, **kw):
    item = dict(titre=titre, description=description, prix=int(round(prix * 100)), motif="", niche="iphone")
    item.update(kw)
    return item


def test_iphone_batterie_borne():
    desc = "Ich verkaufe ein gut erhaltenes iPhone 13 mit 128 GB Speicher. Der Batterie Ladezustand ist bei 75 %."
    assert C.evaluer_iphone(_iphone(120, "iPhone 13 128Gb", desc), cfg())["ok"] is True
    assert C.evaluer_iphone(_iphone(122, "iPhone 13 128Gb", desc), cfg())["ok"] is True
    assert C.evaluer_iphone(_iphone(123, "iPhone 13 128Gb", desc), cfg())["ok"] is False


def test_iphone_propre_hors_calibrage():
    item = _iphone(130, "Iphone 14 azul marino", "87% salud de bateria. Funciona perfectamente.")
    res = C.evaluer_iphone(item, cfg())
    assert res["ok"] is False
    assert "sans defaut" in res["raison"]


def test_accessoire_refuse():
    item = _iphone(39, "iPhoria necklace case for iPhone 12 mini", "iPhone 12 mini necklace case from iPhoria")
    assert C.evaluer_iphone(item, cfg())["ok"] is False


def test_annonce_deja_ecartee_refusee():
    item = _iphone(60, "iphone 12 mini", "pantalla rota", motif="Marge nette insuffisante")
    assert C.evaluer_iphone(item, cfg())["ok"] is False


def test_icloud_refuse():
    item = _iphone(40, "iPhone 13 128GB", "iPhone 13 bloqué iCloud, écran cassé")
    assert C.evaluer_iphone(item, cfg())["ok"] is False


def test_prix_plancher_iphone():
    item = _iphone(14.99, "iPhone 13", "écran cassé")
    assert C.evaluer_iphone(item, cfg())["ok"] is False


def test_doute_non_leve_si_vendeur_bloque():
    item = _ddr5(20, doute_description=True, blocage_autocop=True, motif_vendeur="Vendeur suspect")
    assert C.doute_fiche_technique_ddr5(item, cfg()) is False
    item2 = _ddr5(20, doute_description=True, blocage_autocop=True, niveau_vendeur="suspect")
    assert C.doute_fiche_technique_ddr5(item2, cfg()) is False


def _ecrire_calibrage(dossier, contenu):
    chemin = Path(dossier) / C.FICHIER
    if isinstance(contenu, str):
        chemin.write_text(contenu, encoding="utf-8")
    else:
        chemin.write_text(json.dumps(contenu), encoding="utf-8")
    return chemin


def test_calibrage_absent_garde_les_defauts(tmp_path):
    data = C.charger(tmp_path)
    assert data["ddr5"]["16"]["prix_max_article_euros"] == 50.0


def test_calibrage_illisible_ou_invalide_leve(tmp_path):
    strict = json.loads((ROOT / C.FICHIER).read_text(encoding="utf-8"))
    strict["ddr5"]["16"]["prix_max_article_euros"] = 20.0
    _ecrire_calibrage(tmp_path, strict)
    assert C.charger(tmp_path)["ddr5"]["16"]["prix_max_article_euros"] == 20.0

    _ecrire_calibrage(tmp_path, "{ ceci n'est pas du json")
    with pytest.raises(C.CalibrageInvalide):
        C.charger(tmp_path)

    _ecrire_calibrage(tmp_path, [1, 2, 3])
    with pytest.raises(C.CalibrageInvalide):
        C.charger(tmp_path)

    nan = json.loads((ROOT / C.FICHIER).read_text(encoding="utf-8"))
    nan["ddr5"]["16"]["prix_max_article_euros"] = float("nan")
    _ecrire_calibrage(tmp_path, json.dumps(nan))
    with pytest.raises(C.CalibrageInvalide):
        C.charger(tmp_path)

    infini = json.loads((ROOT / C.FICHIER).read_text(encoding="utf-8"))
    infini["frais_achat_euros"] = float("inf")
    _ecrire_calibrage(tmp_path, json.dumps(infini))
    with pytest.raises(C.CalibrageInvalide):
        C.charger(tmp_path)

    negatif = json.loads((ROOT / C.FICHIER).read_text(encoding="utf-8"))
    negatif["iphone"]["marge_cible_euros"]["defaut"] = -1
    _ecrire_calibrage(tmp_path, negatif)
    with pytest.raises(C.CalibrageInvalide):
        C.charger(tmp_path)

    texte = json.loads((ROOT / C.FICHIER).read_text(encoding="utf-8"))
    texte["ddr5"]["16"]["prix_max_article_euros"] = "20"
    _ecrire_calibrage(tmp_path, texte)
    with pytest.raises(C.CalibrageInvalide):
        C.charger(tmp_path)


def test_config_toml_hors_du_diff_calibrage():
    texte = (ROOT / "config.toml").read_text(encoding="utf-8-sig")
    assert "calibrage_autobuy" not in texte


def test_autocop_refuse_si_calibrage_strict_devenu_illisible(tmp_path):
    import asyncio

    import pilote as P
    from searcher import config, ingest
    from test_integration_moteur import importer

    strict = json.loads((ROOT / C.FICHIER).read_text(encoding="utf-8"))
    strict["ddr5"]["16"]["prix_max_article_euros"] = 20.0
    _ecrire_calibrage(tmp_path, strict)
    assert C.prix_max_ddr5(16, C.charger(tmp_path)) == 20.0
    _ecrire_calibrage(tmp_path, "{ illisible")

    cfg = dict(config(), dry_run=True)
    x = importer(tmp_path, cfg, prix="45.00")
    etat = {
        "arme": True,
        "confirme": True,
        "budget_euros": 70.0,
        "regles": [P.analyser_reference("ddr5 ram 16go en dessous de 70€")],
    }
    P.sauvegarder(tmp_path, etat)

    import achat as A

    eng = A.Achat(tmp_path, cfg, None)
    tentatives = []

    async def interdit(*args, **kwargs):
        tentatives.append(args)
        raise AssertionError("tentative d'achat alors que le calibrage est illisible")

    eng.checkout = interdit

    class Panneaux:
        def valide(self):
            return True

    res = asyncio.run(eng.executer_autocop(x, etat=etat, panneaux=Panneaux()))
    assert res is None
    assert tentatives == []


@pytest.mark.parametrize("prix", [float("nan"), "nan", float("inf"), float("-inf")])
def test_prix_annonce_non_fini_refuse(prix):
    ddr5 = _ddr5(20, doute_description=True, blocage_autocop=True)
    ddr5["prix"] = prix
    assert C.evaluer_ddr5(ddr5, cfg())["ok"] is False
    C.lever_doute_fiche_technique(ddr5)
    assert ddr5["blocage_autocop"] is True
    desc = "Ich verkaufe ein gut erhaltenes iPhone 13 mit 128 GB Speicher. Der Batterie Ladezustand ist bei 75 %."
    iphone = _iphone(120, "iPhone 13 128Gb", desc)
    iphone["prix"] = prix
    assert C.evaluer_iphone(iphone, cfg())["ok"] is False


@pytest.mark.parametrize(
    "cas, prix, doute_attendu",
    [
        ("defaut", "40.00", False),
        ("absent", "40.00", False),
        ("strict", "20.00", False),
        ("strict", "40.00", True),
        ("illisible", "20.00", True),
        ("nan", "20.00", True),
    ],
)
def test_ingest_classement_suit_calibrage_local(tmp_path, cas, prix, doute_attendu):
    import searcher
    from test_integration_moteur import ANNONCE_OK

    local = json.loads((ROOT / C.FICHIER).read_text(encoding="utf-8"))
    if cas == "strict":
        local["ddr5"]["16"]["prix_max_article_euros"] = 30.0
    elif cas == "nan":
        local["ddr5"]["16"]["prix_max_article_euros"] = float("nan")
    if cas == "illisible":
        _ecrire_calibrage(tmp_path, "{ illisible")
    elif cas != "absent":
        _ecrire_calibrage(tmp_path, local)

    reference = _ddr5(20)
    d = dict(ANNONCE_OK, titre=reference["titre"], description=reference["description"], prix=prix)
    # Titre réel de la fiche technique, format de bureau.
    d["titre"] = "RAM DDR5 16GB DIMM"
    searcher.ingest(tmp_path, d, dict(searcher.config(), dry_run=True, niches_actives=["ddr5"]))
    with searcher.database(tmp_path) as db:
        row = db.execute("SELECT data FROM events ORDER BY id DESC LIMIT 1").fetchone()
    assert row
    item = json.loads(row[0])
    assert not item.get("motif"), item
    assert bool(item.get("doute_description")) is doute_attendu, item
    assert bool(item.get("blocage_autocop")) is doute_attendu, item
    if doute_attendu:
        assert "calibrage_doute_leve" not in item
    else:
        assert item.get("calibrage_doute_leve")
