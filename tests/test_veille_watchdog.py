import json
import subprocess
import sys
import time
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

    def pause(seconds):
        delays.append(seconds)
        if len(delays) == 3:
            raise KeyboardInterrupt

    monkeypatch.setattr(wd, "worker", _crash_worker)
    monkeypatch.setattr(wd, "notifier", lambda: alerts.append(True))
    monkeypatch.setattr(wd.time, "sleep", pause)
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
                        with urlopen(origin + "/api/leboncoin/statut", timeout=10) as response:
                            assert json.load(response)["veille_active"] is True
                        assert veille.poll() is None
                    finally:
                        crm.terminate()
            _wait_for(lambda: wd.statut(root)["dernier_heartbeat"] != before["dernier_heartbeat"])
            assert wd.statut(root)["redemarrages"] == 0
        finally:
            veille.terminate()

    def worker_stopped():
        with wd.instance(tmp_path / ".veille-watchdog-worker.lock") as acquired:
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
