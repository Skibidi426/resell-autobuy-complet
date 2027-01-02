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


@pytest.mark.parametrize("nombre", [0, 1])
def test_derniere_passe(tmp_path, monkeypatch, nombre):
    """Les volumes affichés viennent bien du bilan de la recherche en service."""
    import crm
    import scraper_vinted
    import vinted_searcher as vs
    from etat_services import dernier_catalogue
    from searcher import config

    connue = dict(id="42", url="https://www.vinted.fr/items/42", titre="Barrette RAM DDR5 16 Go", prix="20.00", description="")
    vs.marquer_vu(tmp_path, "42", 2000)
    monkeypatch.setattr(vs, "lire_catalogue_page", lambda *a, **k: [connue][:nombre])
    bilan = scraper_vinted.une_passe(tmp_path, dict(config(), niches_actives=["ddr5"]), None, scraper_vinted.lire_etat(tmp_path))
    crm.noter_sante(tmp_path, "edge_recherche", extra=bilan)
    crm.noter_sante(tmp_path, "searcher", detail="ingest")
    composants = crm.lire_sante(tmp_path)
    assert {c: composants["edge_recherche"]["extra"][c] for c in ("catalogue", "connus", "depots")} == dict(
        catalogue=nombre, connus=nombre, depots=0)
    assert f"déjà connues sans baisse {nombre}" in dernier_catalogue(dict(composants=composants))
    assert "indisponibles" in dernier_catalogue({})
