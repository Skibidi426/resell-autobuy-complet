"""Fichier de réglages : lecture, écriture, budgets et mots-clés. Tout est hors ligne."""
import json

import pytest

import reglages as R
import searcher

CFG = dict(
    plafond_euros="50.00",
    plafond_livre_euros="50.00",
    budget_jour="50.00",
    dry_run=True,
    autorisation_plateforme=True,
)


@pytest.fixture(autouse=True)
def fichier(tmp_path, monkeypatch):
    """Un reglages.json vide pour chaque test."""
    monkeypatch.setattr(R, "FICHIER", tmp_path / "reglages.json")


# -- lecture et écriture ---------------------------------------------------------


def test_sans_fichier_config_toml_s_applique():
    cfg = searcher.config()
    assert cfg["mots_inclus"] == [] and not R.FICHIER.exists()


def test_tout_est_relu_au_prochain_lancement():
    toml = (searcher.ROOT / "config.toml").read_bytes()
    R.enregistrer(
        {
            "plafond_livre_euros": "45,5 €",
            "plafond_euros": "40",
            "budget_jour": "20",
            "format_ram": "SO-DIMM",
            "mots_inclus": "Corsair, Kingston",
            "mots_exclus": ["Reconditionné"],
        }
    )
    R.enregistrer({"budget_jour": 30})  # garde les autres valeurs
    cfg = searcher.config()
    assert (cfg["plafond_livre_euros"], cfg["plafond_euros"], cfg["budget_jour"]) == ("45.50", "40.00", "30.00")
    assert cfg["format_ram"] == "sodimm"
    assert cfg["mots_inclus"] == ["Corsair", "Kingston"] and cfg["mots_exclus"] == ["Reconditionné"]
    assert (searcher.ROOT / "config.toml").read_bytes() == toml  # jamais modifié
    assert [p.name for p in R.FICHIER.parent.iterdir()] == ["reglages.json"]  # pas de fichier temporaire


@pytest.mark.parametrize("cle", ["token", "proprietaire_id", "autorisation_plateforme", "autocop"])
def test_cles_protegees(cle):
    with pytest.raises(ValueError):
        R.enregistrer({cle: True}, cfg=CFG)
    R.FICHIER.write_text(json.dumps({cle: True, "format_ram": "dimm"}), encoding="utf-8")
    assert R.lire_overlay() == {"format_ram": "dimm"}


@pytest.mark.parametrize(
    "contenu",
    ["", "{", "[]", '{"dry_run": 0}', '{"plafond_livre_euros": "500"}', '{"budget_jour": "beaucoup"}', '{"mots_exclus": 3}'],
)
def test_fichier_abime_arrete_le_demarrage(contenu):
    """Repartir sur config.toml remettrait en service des limites plus larges, sans prévenir."""
    R.FICHIER.write_text(contenu, encoding="utf-8")
    with pytest.raises(ValueError, match="reglages.json illisible"):
        searcher.config()
    assert R.FICHIER.read_text(encoding="utf-8") == contenu  # rien n'est effacé


def test_fichier_verrouille_n_est_pas_un_fichier_absent(monkeypatch):
    def refus(_chemin):
        raise PermissionError

    monkeypatch.setattr(R, "lire_json", refus)
    with pytest.raises(ValueError, match="illisible"):  # et non « aucun réglage »
        R.lire_overlay()


# -- budgets ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "cle, valeur",
    [
        ("plafond_euros", "50,01"),
        ("plafond_euros", "0"),
        ("plafond_livre_euros", "51"),
        ("budget_jour", "0,99"),
        ("budget_jour", "5000,01"),
        ("budget_jour", "-5"),
        ("budget_jour", "1e3"),
        ("budget_jour", "abc"),
        ("budget_jour", ""),
        ("budget_jour", None),
    ],
)
def test_montants_refuses(cle, valeur):
    with pytest.raises(ValueError, match="Montant"):
        R.enregistrer({cle: valeur}, cfg=CFG)
    assert not R.FICHIER.exists()


def test_plafond_article_jamais_au_dessus_du_livre():
    bas = dict(CFG, plafond_euros="40.00", plafond_livre_euros="40.00")
    with pytest.raises(ValueError, match="livré"):
        R.preparer({"plafond_euros": "45"}, bas)
    # Baisser le livré baisse aussi l'article, au lieu d'une erreur.
    assert R.preparer({"plafond_livre_euros": "30"}, CFG) == {
        "plafond_livre_euros": "30.00",
        "plafond_euros": "30.00",
    }
    # config.toml incohérent : les autres réglages restent modifiables.
    assert R.preparer({"format_ram": "dimm"}, dict(CFG, plafond_livre_euros="30.00")) == {"format_ram": "dimm"}


@pytest.mark.parametrize("autorisation", [False, None, "true", 1])
def test_mode_reel_refuse_sans_autorisation(autorisation):
    with pytest.raises(ValueError, match="autorisation_plateforme"):
        R.enregistrer({"dry_run": False}, cfg=dict(CFG, autorisation_plateforme=autorisation))
    assert not R.FICHIER.exists()


# -- mots-clés -------------------------------------------------------------------


@pytest.mark.parametrize("liste", ["mots_inclus", "mots_exclus"])
@pytest.mark.parametrize("mots", ["a", "!!", "x" * 41, "mon token", ",".join(f"mot{n}" for n in range(41))])
def test_mots_refuses(liste, mots):
    with pytest.raises(ValueError):
        R.valider({liste: mots})


def test_mots_nettoyes():
    assert R.valider({"mots_inclus": " Corsair ;kingston,\ncorsair, "}) == {"mots_inclus": ["Corsair", "kingston"]}
    assert R.valider({"mots_inclus": ""}) == {"mots_inclus": []}


def test_mot_a_la_fois_obligatoire_et_exclu():
    with pytest.raises(ValueError, match="corsair"):
        R.preparer({"mots_exclus": "CORSAIR"}, dict(CFG, mots_inclus=["Corsair"]))


@pytest.mark.parametrize(
    "mots, gardee",
    [([], True), (["corsair"], True), (["kingston", "TRES BON etat"], True), (["kingston"], False)],
)
def test_mots_obligatoires(mots, gardee):
    annonce = dict(titre="RAM Corsair DDR5", description="Très bon état")
    assert R.mots_inclus_ok(annonce, {"mots_inclus": mots}) is gardee
