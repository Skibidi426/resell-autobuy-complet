import pytest

from etat_services import diagnostic


@pytest.fixture
def services():
    return {
        "/etat/0": dict(parent_actif=True, alive=True, dry=False),
        "/api/systeme/sante": dict(
            ok=True, autocop=True, dry_run=False,
            composants={
                nom: dict(statut="ok", age_s=5)
                for nom in ("discord", "searcher", "edge_achat", "edge_recherche")
            },
        ),
    }


def test_services_actifs(tmp_path, services):
    assert diagnostic(tmp_path, services.get) == []


def test_lanceur_seul(tmp_path):
    (tmp_path / "STOP").touch()
    alertes = diagnostic(tmp_path, lambda route: {})
    assert "STOP" in alertes and "CRM inaccessible" in alertes[-1]
    assert (tmp_path / "STOP").exists()


@pytest.mark.parametrize("champ", ["parent_actif", "alive", "dry"])
def test_etat_incomplet(tmp_path, services, champ):
    services["/etat/0"].pop(champ)
    assert diagnostic(tmp_path, services.get)


@pytest.mark.parametrize("age", [181, -1, True, None, "1"])
def test_profil_sans_signal_fiable(tmp_path, services, age):
    services["/api/systeme/sante"]["composants"]["edge_achat"].update(
        age_s=age, detail="confidentiel"
    )
    assert diagnostic(tmp_path, services.get) == ["edge_achat sans signal récent."]


def test_pause_et_simulation(tmp_path, services):
    (tmp_path / "PAUSE").touch()
    services["/api/systeme/sante"].update(autocop=False, dry_run=True)
    alertes = diagnostic(tmp_path, services.get)
    assert "PAUSE" in alertes and len(alertes) == 3
