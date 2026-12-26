import json
import sys
from unittest.mock import MagicMock

import pytest

import app_resell as app


@pytest.mark.skipif(sys.platform != "win32", reason="Mutex Windows")
def test_instance_unique():
    with app.instance_unique() as premier:
        assert premier
        with app.instance_unique() as second:
            assert not second
    with app.instance_unique() as suivant:
        assert suivant


@pytest.mark.parametrize("erreur", [False, True])
def test_cycle_simule(tmp_path, monkeypatch, erreur):
    from contextlib import nullcontext
    monkeypatch.setattr(app, "instance_unique", lambda: nullcontext(True))
    root = tmp_path / "simulation"
    root.mkdir()
    (root / "services-v1.json").write_text(json.dumps({"pid": 42}))
    service = MagicMock(pid=42)
    service.poll.return_value = None
    start = MagicMock(return_value=service)
    monkeypatch.setattr(app, "demarrer", start)
    fenetre = MagicMock(side_effect=RuntimeError("WebView") if erreur else None)
    monkeypatch.setattr(app, "fenetre", fenetre)
    http = MagicMock()
    http.open.return_value.__enter__.return_value.read.side_effect = [
        b'{"dry":true,"alive":true}', b'{"stop":true}']
    monkeypatch.setattr(app, "HTTP", http)
    with pytest.raises(RuntimeError, match="WebView") if erreur else nullcontext():
        app.lancer(tmp_path, essai=True)
    start.assert_called_once_with(tmp_path, True)
    fenetre.assert_called_once_with(True)
    assert http.open.call_args.args[0].full_url == app.URL + "/stop"
    service.wait.assert_called_once()
