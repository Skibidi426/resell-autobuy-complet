"""Contrat du verdict IA, avec fausse horloge et sans exécution externe."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import verdict_ia as ia


ANNONCE = {"titre": "iPhone 14 Pro", "description": "Vitre fissurée", "prix": 150,
           "url": "https://www.vinted.fr/items/12345-iphone?ref=liste"}
RENT = {"statut": "revue", "modele": "iPhone 14 Pro", "stockage_go": 128,
        "prix": 150, "profit": 65, "revente": 300, "classification": {"pannes": ["ecran_casse"]}}
BON = {"grade": "pépite", "justification": "Marge prudente"}


@pytest.fixture(autouse=True)
def sans_processus(monkeypatch):
    def interdit(*args, **kwargs):
        pytest.fail("Appel externe interdit")
    monkeypatch.setattr(ia.subprocess, "run", interdit)


def test_json_dans_texte():
    texte = 'Réponse\n' + '~~~json\n{"grade":"PEPITE",\n"justification":"Marge prudente"}\n~~~\nFin.'
    assert ia.parser(texte) == BON
    assert ia.parser('{"verdict":"pépite 100 %","raison":"test"}') == {
        "grade": "pépite 100%", "justification": "test"}


@pytest.mark.parametrize("texte", ['{"grade":"excellent"}', '{"grade":"pépite 90%"}',
                                    '{"grade":', "pépite", "{}", None])
def test_inconnu_ou_invalide(texte):
    assert ia.parser(texte) is None


def test_prompt_informatif():
    texte = " ".join(ia.prompt(ANNONCE, RENT).casefold().split())
    assert "autocop" not in texte and "achat automatique" not in texte
    for champ in ("iphone 14 pro", "128", "vitre fissurée", "ecran_casse", "150", "65", "300"):
        assert champ in texte


def test_cache_persistant(tmp_path):
    appel = Mock(return_value=BON)
    premier = ia.evaluer_candidat(tmp_path, ANNONCE, RENT, appel=appel)
    assert premier == BON
    autre_slug = dict(ANNONCE, url="https://www.vinted.fr/items/12345-autre?source=partage")
    second = ia.evaluer_candidat(tmp_path, autre_slug, RENT, appel=appel)
    assert second["cache"] is True and second["grade"] == BON["grade"]
    assert second["justification"] == BON["justification"]
    appel.assert_called_once()


def test_quota_reporte_puis_expire_sans_cacher_erreur(tmp_path, monkeypatch):
    horloge = Mock(return_value=1000)
    monkeypatch.setattr(ia, "time", SimpleNamespace(time=horloge))
    run = Mock(side_effect=[
        SimpleNamespace(stdout="", stderr="429 Too Many Requests", returncode=1),
        SimpleNamespace(stdout='{"grade":"moyen"}', stderr="", returncode=0),
    ])
    monkeypatch.setattr(ia.subprocess, "run", run)
    assert ia.evaluer_candidat(tmp_path, ANNONCE, RENT)["erreur"] == "quota"
    assert ia.lire_cache(tmp_path, ANNONCE) is None
    horloge.return_value += 1
    for ident in (12345, 67890):
        annonce = dict(ANNONCE, url=f"https://www.vinted.fr/items/{ident}")
        report = ia.evaluer_candidat(tmp_path, annonce, RENT)
        assert report["reporte"] and report["erreur"] == "quota"
        assert ia.lire_cache(tmp_path, annonce) is None
    run.assert_called_once()
    horloge.return_value += 1800
    assert ia.evaluer_candidat(tmp_path, ANNONCE, RENT)["grade"] == "moyen"
    assert ia.lire_cache(tmp_path, ANNONCE)["grade"] == "moyen"
    assert run.call_count == 2


@pytest.mark.parametrize("grade,actif,attendu", [
    ("pépite", False, "ping"), ("pépite", True, "ping"),
    ("pépite 100%", False, "ping"), ("pépite 100%", True, "achat_et_ping"),
    ("moyen", True, "journal"), ("achète pas", True, "journal"),
])
def test_decision_sans_execution(grade, actif, attendu):
    assert ia.action({"grade": grade}, {"achat_auto_pepite_100": actif}) == attendu


def test_erreur_prioritaire():
    assert ia.action({"grade": "pépite 100%", "erreur": "quota"},
                     {"achat_auto_pepite_100": True}) == "aucune"


@pytest.mark.parametrize("modification", [dict(statut="confirmee"), dict(profit=0),
                                          dict(statut="rejet", motifs=["icloud"])])
def test_non_candidat(tmp_path, modification):
    appel = Mock()
    assert ia.evaluer_candidat(tmp_path, ANNONCE, dict(RENT, **modification), appel=appel) is None
    appel.assert_not_called()
