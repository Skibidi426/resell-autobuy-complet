"""Historique du CRM avec la niche iPhone : rapide, et toujours à jour."""
import json
import os

import pytest

import assistant_ram as A
import niches
from searcher import config, ingest

CFG = dict(config(), niches_actives=["ddr5", "iphone"])
RAM = dict(url="https://www.vinted.fr/items/5000201", titre="Barrette RAM DDR5 16 Go SO-DIMM 4800", prix="30.00",
           description="Testée, fonctionne parfaitement.", disponible=True)
IPHONE = dict(url="https://www.vinted.fr/items/5000202", titre="iPhone 13 128 Go écran cassé", prix="80.00",
              description="Écran cassé, le reste fonctionne. Face ID OK, pas de compte iCloud.", disponible=True)


@pytest.fixture(autouse=True)
def memoire_vide():
    A._ANALYSES.clear()


@pytest.fixture
def analyses(monkeypatch):
    faites, vraie = [], A.reevaluate
    monkeypatch.setattr(A, "reevaluate", lambda data, cfg: faites.append(1) or vraie(data, cfg))
    return faites


@pytest.mark.parametrize("annonce", [
    RAM,
    dict(RAM, titre="Barrette RAM DDR5 8 Go", description="8 Go seulement."),
    dict(RAM, titre="Chargeur rapide", description="Neuf, jamais servi."),
    dict(RAM, titre="Téléphone Samsung S21", description="Écran cassé."),
])
def test_sans_iphone_meme_resultat_sans_l_analyse_iphone(annonce, monkeypatch):
    appels, vraie = [], niches.analyse_iphone
    monkeypatch.setattr(niches, "analyse_iphone", lambda d, cfg: appels.append(1) or vraie(d, cfg))
    rapide = niches.analyser(dict(annonce), CFG)
    assert not appels
    monkeypatch.setattr(niches, "_modele_cite", lambda d: True)  # comme avant : toujours les deux analyses
    monkeypatch.setattr(niches, "_annonce_iphone", lambda d: False)
    assert niches.analyser(dict(annonce), CFG) == rapide and appels


def test_iphone_toujours_analyse_et_niche_seule_aussi():
    assert niches.analyser(dict(IPHONE), CFG)["modele"] == "iPhone 13"
    assert niches.analyser(dict(RAM), dict(CFG, niches_actives=["iphone"]))["motif"]


def test_deuxieme_lecture_sans_nouvelle_analyse(tmp_path, analyses):
    ingest(tmp_path, RAM, CFG)
    ingest(tmp_path, IPHONE, CFG)
    premiere = A.history(tmp_path, cfg=CFG)
    assert len(analyses) == 2
    copie = json.dumps(premiere, sort_keys=True, default=str)
    for ligne in premiere:  # ce que fait la page ensuite ne doit pas abîmer la mémoire
        ligne.pop("description", None)
        ligne["motif"] = "changé"
    assert json.dumps(A.history(tmp_path, cfg=CFG), sort_keys=True, default=str) == copie
    assert len(analyses) == 2


def test_reglage_change_tout_est_refait(tmp_path, analyses):
    ingest(tmp_path, RAM, CFG)
    assert not A.history(tmp_path, cfg=CFG)[0]["motif"]
    assert A.history(tmp_path, cfg=dict(CFG, plafond_euros="10.00"))[0]["motif"]
    (tmp_path / "rentabilite.json").write_text("{}", encoding="utf-8")
    A.history(tmp_path, cfg=CFG)
    os.utime(tmp_path / "rentabilite.json", (1, 1))
    A.history(tmp_path, cfg=CFG)
    assert len(analyses) == 4


def test_annonce_modifiee_reanalysee_et_memoire_bornee(tmp_path, analyses, monkeypatch):
    monkeypatch.setattr(A, "_ANALYSES_MAX", 2)
    for prix in ("30.00", "28.00", "26.00"):
        ingest(tmp_path, dict(RAM, prix=prix), CFG)
        assert A.history(tmp_path, cfg=CFG)[0]["prix"] == A.cents(prix)
    assert len(analyses) == 3 and len(A._ANALYSES) == 2


def test_verification_avant_achat_recalcule_toujours(tmp_path, analyses):
    ingest(tmp_path, RAM, CFG)
    A.history(tmp_path, cfg=CFG)
    fiche = dict(RAM, id=1, port="4.50", protection="1.50", total="36.00")
    A.check(tmp_path, CFG, fiche)
    A.check(tmp_path, CFG, fiche)
    assert len(analyses) == 3


def test_prechargement_remplit_la_memoire_et_ne_plante_jamais(tmp_path, analyses, monkeypatch):
    ingest(tmp_path, RAM, CFG)
    A._precharger(tmp_path, CFG)
    A.history(tmp_path, cfg=CFG)
    assert len(analyses) == 1
    monkeypatch.setattr(A, "history", lambda *a, **k: 1 / 0)
    A._precharger(tmp_path, CFG)
