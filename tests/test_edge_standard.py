"""Contrôle du démarrage Edge sans réseau ni profil réel."""
import asyncio
from unittest.mock import AsyncMock, Mock

import edge_projet


def test_edge_standard(tmp_path, monkeypatch):
    page = AsyncMock()
    contexte = Mock(pages=[page])
    navigateur = Mock(launch_persistent_context=AsyncMock(return_value=contexte))
    service = Mock(chromium=navigateur)
    monkeypatch.setattr(edge_projet, "PROFIL", str(tmp_path))
    monkeypatch.setattr(edge_projet, "async_playwright", lambda: Mock(start=AsyncMock(return_value=service)))
    assert asyncio.run(edge_projet.ouvrir()) == (service, contexte, page)
    appel = navigateur.launch_persistent_context.await_args
    assert appel.args == (str(tmp_path),)
    assert appel.kwargs["channel"] == "msedge"
    assert appel.kwargs["headless"] is False
    assert set(appel.kwargs["args"]) <= {
        "--no-first-run", "--no-default-browser-check", "--start-maximized"
    }
    assert not appel.kwargs.get("ignore_default_args")
