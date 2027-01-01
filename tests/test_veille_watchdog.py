import json
import subprocess
import sys
import time
from types import SimpleNamespace
from urllib.request import urlopen

import pytest

import veille_watchdog as wd


def _crash_worker(root, cfg, pulse, local, lock_dir):
    with (root / "attempts").open("a", encoding="utf-8") as file:
        file.write("started\n")
    raise SystemExit(1)


def test_verrou_interprocessus(tmp_path):
    path = tmp_path / "lock"
    script = (
        "import sys; from pathlib import Path; from veille_watchdog import instance\n"
        "with instance(Path(sys.argv[1])) as acquired: print(acquired)\n"
    )
    def attempt():
        return subprocess.check_output([sys.executable, "-c", script, str(path)], text=True).strip()

    with wd.instance(path) as acquired:
        assert acquired
        assert attempt() == "False"
    assert attempt() == "True"


@pytest.fixture
def crashes(tmp_path, monkeypatch):
    root = tmp_path / "local"
    delays = []
    alerts = []

    def pause(arret, seconds):
        delays.append(seconds)
        if len(delays) == 3:
            raise KeyboardInterrupt

    monkeypatch.setattr(wd, "worker", _crash_worker)
    monkeypatch.setattr(wd, "notifier", lambda: (alerts.append(True) or True))
    monkeypatch.setattr(wd, "attendre_reprise", pause)
    with pytest.raises(KeyboardInterrupt):
        wd.superviser(root, {})

    return root, delays, alerts


def test_redemarrage_apres_crash(crashes):
    root, delays, _ = crashes
    assert (root / "attempts").read_text().splitlines() == ["started"] * 3
    assert delays == [5, 10, 20]
    assert wd.statut(root)["redemarrages"] == 3


def test_une_alerte_par_incident(crashes):
    _, _, alerts = crashes
    assert alerts == [True]


def _wait_for(check, seconds=90):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.1)
    pytest.fail("Heartbeat ou libération du verrou non observé")


def test_veille_survit_au_relancement_du_crm(tmp_path):
    root = tmp_path / "local"
    wd_script = "import sys; from pathlib import Path; from veille_watchdog import superviser; superviser(Path(sys.argv[1]), {}, local=True)"
    crm_script = (
        "import sys; from pathlib import Path\n"
        "from assistant_ram import Serveur, Handler\n"
        "with Serveur(('127.0.0.1', 0), Handler) as server:\n"
        " server.origin = f'http://127.0.0.1:{server.server_port}'\n"
        " server.root, server.cfg = Path(sys.argv[1]), {'dry_run': True}\n"
        " print(server.origin, flush=True)\n"
        " server.serve_forever()\n"
    )
    with subprocess.Popen([sys.executable, "-c", wd_script, str(root)]) as veille:
        try:
            _wait_for(lambda: wd.statut(root)["veille_active"])
            before = wd.statut(root)
            for _ in range(2):
                with subprocess.Popen([sys.executable, "-c", crm_script, str(root)],
                                      stdout=subprocess.PIPE, text=True) as crm:
                    try:
                        origin = crm.stdout.readline().strip()
                        assert origin.startswith("http://127.0.0.1:")
                        with urlopen(origin + "/api/leboncoin/statut", timeout=60) as response:
                            assert json.load(response)["veille_active"] is True
                        assert veille.poll() is None
                    finally:
                        crm.terminate()
            _wait_for(lambda: wd.statut(root)["dernier_heartbeat"] != before["dernier_heartbeat"])
            assert wd.statut(root)["redemarrages"] == 0
        finally:
            veille.terminate()

    def worker_stopped():
        with wd.instance(root / ".veille-watchdog-worker.lock") as acquired:
            return acquired

    _wait_for(worker_stopped)


def test_statut_expose_par_la_route(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import routes_leboncoin

    monkeypatch.setattr(routes_leboncoin, "_import_chatgpt_lbc", lambda: None)
    replies = []
    handler = SimpleNamespace(server=SimpleNamespace(cfg={}), reply=replies.append)

    def get():
        assert routes_leboncoin.gerer_get(handler, "/api/leboncoin/statut", tmp_path)
        return replies[-1]

    assert get()["veille_active"] is False
    wd.enregistrer(tmp_path, dict(active=True, heartbeat=time.time(),
                                  dernier_heartbeat="2027-01-01T00:00:00+00:00", redemarrages=2))
    assert get()["veille_active"] is True
    assert replies[-1]["dernier_heartbeat"] == "2027-01-01T00:00:00+00:00"
    assert replies[-1]["redemarrages"] == 2
    monkeypatch.setattr(wd.time, "time", lambda: wd.lire(tmp_path)["heartbeat"] + wd.TIMEOUT)
    assert get()["veille_active"] is False


class FauxTube:
    def __init__(self, resultat):
        self.resultat = resultat

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        pass

    def poll(self, timeout):
        return self.resultat()


class FauxWorker:
    def __init__(self, **kwargs):
        self.vivant = False
        self.termine = False

    def start(self):
        self.vivant = True

    def is_alive(self):
        return self.vivant

    def terminate(self):
        self.termine = True
        self.vivant = False

    def join(self, timeout=None):
        pass

    def close(self):
        pass


def test_tube_ferme_et_alerte_retentee(tmp_path, monkeypatch, caplog):
    enfants = []
    tentatives = []
    delais = []
    root = tmp_path / "simulation"

    def tube_ferme():
        raise BrokenPipeError("tube fermé")

    def processus(**kwargs):
        enfant = FauxWorker(**kwargs)
        enfants.append(enfant)
        return enfant

    def alerte():
        tentatives.append(True)
        return len(tentatives) == 2

    ecrire = wd.enregistrer
    compteur = 0

    def statut(root, data):
        nonlocal compteur
        compteur += 1
        if compteur == 1:
            raise PermissionError("lecteur Windows")
        ecrire(root, data)

    def pause(arret, delai):
        delais.append(delai)
        if len(delais) == 3:
            raise KeyboardInterrupt

    monkeypatch.setattr(wd.mp, "Pipe", lambda **kw: (FauxTube(tube_ferme), FauxTube(None)))
    monkeypatch.setattr(wd.mp, "Process", processus)
    monkeypatch.setattr(wd, "notifier", alerte)
    monkeypatch.setattr(wd, "enregistrer", statut)
    monkeypatch.setattr(wd, "attendre_reprise", pause)
    with pytest.raises(KeyboardInterrupt):
        wd.superviser(root, {})

    assert all(enfant.termine for enfant in enfants)
    assert delais == [5, 10, 20]
    assert len(tentatives) == 2
    assert wd.lire(root)["alerte_envoyee"] is True
    assert wd.statut(root)["redemarrages"] == 3
    assert "Statut de la veille non enregistré" in caplog.text


def test_worker_bloque_apres_timeout(tmp_path, monkeypatch):
    enfant = FauxWorker()
    ticks = iter([0, 0, wd.TIMEOUT + 1])
    monkeypatch.setattr(wd.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(wd.mp, "Pipe", lambda **kw: (FauxTube(lambda: False), FauxTube(None)))
    monkeypatch.setattr(wd.mp, "Process", lambda **kw: enfant)

    def pause(arret, delai):
        raise KeyboardInterrupt

    monkeypatch.setattr(wd, "attendre_reprise", pause)
    with pytest.raises(KeyboardInterrupt):
        wd.superviser(tmp_path, {}, local=True)
    assert enfant.termine
    assert wd.statut(tmp_path)["redemarrages"] == 1


def test_verrous_de_la_simulation_et_du_reel_independants(tmp_path, monkeypatch):
    simulation, reel = tmp_path / "simulation", tmp_path / "local"
    ecritures = []

    def debut(root, data):
        ecritures.append(root)
        raise KeyboardInterrupt

    monkeypatch.setattr(wd, "publier_statut", debut)
    with wd.instance(simulation / ".veille-watchdog.lock") as acquired:
        assert acquired
        assert wd.superviser(simulation, {}) == 1
        with pytest.raises(KeyboardInterrupt):
            wd.superviser(reel, {})
    assert ecritures == [reel]


def test_demarrage_veille_depuis_service(tmp_path, monkeypatch):
    import reglages
    import resell_v1
    import searcher

    appels = []
    monkeypatch.setattr(sys, "argv", ["resell_v1.py", "service", "--local"])
    monkeypatch.setattr(resell_v1, "ROOT", tmp_path)
    monkeypatch.setattr(resell_v1, "REEL", tmp_path / "reel-actif")
    monkeypatch.setattr(resell_v1, "environnement", lambda: None)
    reglages_present = SimpleNamespace(exists=lambda: True)
    monkeypatch.setattr(reglages, "FICHIER", reglages_present)
    cfg = {"dry_run": True, "autocop": False, "port": 8765}
    monkeypatch.setattr(searcher, "config", lambda: cfg)
    monkeypatch.setattr(
        wd, "lancer", lambda root, *, simulation, local: appels.append((root, simulation, local))
    )
    monkeypatch.setattr(resell_v1, "servir", lambda *args: appels.append(args))

    assert resell_v1.main() == 0
    assert appels == [(tmp_path, True, True), (cfg, "http://127.0.0.1:8765", True)]


@pytest.mark.parametrize("simulation", [True, False])
def test_mode_explicite_dans_le_watchdog_detache(tmp_path, monkeypatch, simulation):
    import searcher

    appels = []
    monkeypatch.setattr(wd.os, "environ", {"RESELL_REEL_V1": "1", "RESELL_SIMULATION_V1": "1"})
    monkeypatch.setattr(wd, "configurer_journal", lambda path: None)
    monkeypatch.setattr(wd.subprocess, "Popen", lambda args, **kw: appels.append((args, kw)))

    def config():
        env_simulation = wd.os.environ.get("RESELL_SIMULATION_V1") == "1"
        assert env_simulation is simulation
        if simulation:
            assert "RESELL_REEL_V1" not in wd.os.environ
            assert wd.os.environ["RESELL_COLLECTE_V1"] == "0"
        return {"dry_run": env_simulation}

    monkeypatch.setattr(searcher, "config", config)
    monkeypatch.setattr(wd, "superviser", lambda root, cfg, local: appels.append((root, cfg, local)))

    wd.lancer(tmp_path, simulation=simulation, local=simulation)
    args, options = appels.pop()
    assert ("--simulation" if simulation else "--reel") in args
    assert ("--local" in args) is simulation
    assert options["stdin"] == subprocess.DEVNULL
    if wd.os.name == "nt":
        assert options["creationflags"] == (
            subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        )
        assert options["start_new_session"] is False
    else:
        assert options["start_new_session"] is True
    script = next(i for i, arg in enumerate(args) if arg.endswith("veille_watchdog.py"))
    monkeypatch.setattr(sys, "argv", args[script:])
    wd.main()
    assert appels == [(tmp_path, {"dry_run": simulation}, simulation)]


def test_alerte_de_retablissement_apres_echec_discord(tmp_path, monkeypatch):
    alertes = []
    worker_suivant = iter([FauxWorker(), FauxWorker()])
    polls = iter([True, True])

    def tube_echec():
        raise BrokenPipeError

    def stop_test():
        if next(polls, False):
            return True
        raise KeyboardInterrupt

    panne = FauxTube(tube_echec)
    reprise = FauxTube(stop_test)
    reprise.recv = time.time
    tubes = iter([(panne, FauxTube(None)), (reprise, FauxTube(None))])
    monkeypatch.setattr(wd.mp, "Pipe", lambda **kw: next(tubes))
    monkeypatch.setattr(wd.mp, "Process", lambda **kw: next(worker_suivant))
    monkeypatch.setattr(wd, "attendre_reprise", lambda arret, delai: None)

    def alerte(*, retablie=False):
        alertes.append(retablie)
        return retablie

    monkeypatch.setattr(wd, "notifier", alerte)
    with pytest.raises(KeyboardInterrupt):
        wd.superviser(tmp_path, {})
    assert alertes == [False, True]
    assert wd.lire(tmp_path)["alerte_envoyee"] is True


def test_fichier_arret_libere_le_verrou_sans_alerte(tmp_path, monkeypatch):
    enfant = FauxWorker()

    def demander_arret():
        (tmp_path / wd.ARRET).touch()
        return False

    def alerte_inattendue(**kwargs):
        pytest.fail("Un arrêt volontaire ne doit pas déclencher une alerte")

    monkeypatch.setattr(wd.mp, "Pipe", lambda **kw: (FauxTube(demander_arret), FauxTube(None)))
    monkeypatch.setattr(wd.mp, "Process", lambda **kw: enfant)
    monkeypatch.setattr(wd, "notifier", alerte_inattendue)

    assert wd.superviser(tmp_path, {}) == 0
    assert enfant.termine
    assert wd.statut(tmp_path)["veille_active"] is False
    assert wd.statut(tmp_path)["redemarrages"] == 0
    with wd.instance(tmp_path / ".veille-watchdog.lock") as acquired:
        assert acquired


def test_retour_au_delai_initial_apres_un_cycle_sain(tmp_path, monkeypatch):
    seconde = 0

    def tube_ferme():
        raise BrokenPipeError

    def suivre_heartbeat():
        nonlocal seconde
        if seconde >= 120:
            raise BrokenPipeError
        seconde += 30
        return True

    panne = FauxTube(tube_ferme)
    retabli = FauxTube(suivre_heartbeat)
    retabli.recv = time.time
    tubes = iter([(panne, FauxTube(None)), (retabli, FauxTube(None))])
    delais = []

    def pause(arret, attente):
        delais.append(attente)
        if len(delais) == 2:
            raise KeyboardInterrupt

    monkeypatch.setattr(wd.time, "monotonic", lambda: seconde)
    monkeypatch.setattr(wd.mp, "Pipe", lambda **kw: next(tubes))
    monkeypatch.setattr(wd.mp, "Process", FauxWorker)
    monkeypatch.setattr(wd, "attendre_reprise", pause)
    with pytest.raises(KeyboardInterrupt):
        wd.superviser(tmp_path, {}, local=True)

    assert delais == [wd.PERIOD, wd.PERIOD]
    assert wd.statut(tmp_path)["redemarrages"] == 2
