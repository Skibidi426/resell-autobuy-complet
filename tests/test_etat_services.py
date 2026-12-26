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

def test_activite_fenetre_et_confidentialite(tmp_path):
    import sqlite3
    from etat_services import activite

    db = sqlite3.connect(tmp_path / "ram.sqlite")
    db.executescript("""
        CREATE TABLE events(ts, data);
        CREATE TABLE orders(ts, auto);
        INSERT INTO events VALUES (99, '{}'), (100, '{"decision_regle":"autocop"}'),
          (500, '{"titre":"confidentiel"}'), (1001, '{}');
        INSERT INTO orders VALUES (0,1), (500,0), (600,1), (800,NULL);
    """)
    db.close()
    bilan, alertes = activite(tmp_path, 1000)
    assert not alertes
    assert "2 fiches" in bilan[0] and "1 décisions" in bilan[0]
    assert "1 réservations" in bilan[0] and "confidentiel" not in str(bilan)


def test_absence_base_sans_creation(tmp_path):
    from etat_services import activite

    _, alertes = activite(tmp_path, 1000)
    assert alertes == ["Activité SQLite non vérifiable."]
    assert not list(tmp_path.iterdir())


def test_quota_illisible(tmp_path):
    from etat_services import activite
    from securite_vinted import chemin_quota

    chemin_quota(tmp_path).write_text("{")
    bilan, alertes = activite(tmp_path, 1000)
    assert "Quota illisible." in alertes
    assert not bilan

@pytest.mark.parametrize("catalogue", [[], [{"id": "42", "prix": "20"}]])
def test_derniere_passe(tmp_path, monkeypatch, catalogue):
    import crm
    import vinted_searcher as vs
    from etat_services import dernier_catalogue

    monkeypatch.setattr(vs, "lire_catalogue_page", lambda *a, **k: catalogue)
    monkeypatch.setattr(vs, "doit_revoir", lambda *a: False)
    bilan = {}
    assert vs.produire_une_fois(tmp_path, {}, None, vus={"42"}, query="ddr5", bilan=bilan) == 0
    crm.noter_sante(tmp_path, "edge_recherche", extra=bilan)
    crm.noter_sante(tmp_path, "searcher", detail="ingest")
    composants = crm.lire_sante(tmp_path)
    assert composants["edge_recherche"]["extra"] == dict(
        catalogue=len(catalogue), connus=len(catalogue), depots=0
    )
    assert f"déjà connues sans baisse {len(catalogue)}" in dernier_catalogue(dict(composants=composants))
    assert "indisponibles" in dernier_catalogue({})


def test_passe_interrompue_sans_anciens_volumes(tmp_path, monkeypatch):
    import vinted_searcher as vs

    monkeypatch.setattr(vs, "lire_catalogue_page", lambda *a, **k: [{"id": "42"}])
    monkeypatch.setattr(vs, "_doit_arreter", lambda *a: True)
    bilan = dict(catalogue=10, connus=10, depots=0)
    assert vs.produire_une_fois(tmp_path, {}, None, vus=set(), query="ddr5", bilan=bilan) == 0
    assert not bilan
