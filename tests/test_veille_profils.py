import pytest
import profils_crm as profils
from surveiller_resell import surveiller


def test_arret_volontaire(tmp_path):
    for nom in ("STOP", "PAUSE"):
        marqueur = tmp_path / nom
        marqueur.touch()
        assert surveiller(tmp_path, {}, lambda: pytest.fail("Lancement interdit")) == 0
        marqueur.unlink()
    assert surveiller(tmp_path, {}, lambda: 0) == 0


def test_pause_pendant_attente(tmp_path):
    essais = []
    surveiller(tmp_path, {}, lambda: essais.append(1) or 1, lambda m: None,
              lambda s: (tmp_path / "STOP").touch())
    assert essais == [1]


def test_limite(tmp_path):
    messages, attentes = [], []
    assert surveiller(tmp_path, {"dry_run": True}, lambda: 1, messages.append, attentes.append) == 1
    assert len(messages) == 6 and sum(attentes) == 62


def test_profils(tmp_path):
    with pytest.raises(ValueError):
        profils.dossier(tmp_path, "../local")
    with pytest.raises(ValueError):
        profils.etat(tmp_path, "a", 1, reserver=True)
    profils.etat(tmp_path, "a", 1, signal="ok")
    assert profils.etat(tmp_path, "a", 1, reserver=True)["utilise"] == 1
    with pytest.raises(ValueError):
        profils.etat(tmp_path, "a", 1, reserver=True)
    a, b = profils.bilan(tmp_path, {"quotas_profils": {"a": 1, "b": 2}})
    assert a["utilise"] == 1 and b["utilise"] == 0 and b["sante"] == "pause"
