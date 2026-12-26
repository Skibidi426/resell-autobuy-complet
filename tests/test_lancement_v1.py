import asyncio
from unittest.mock import AsyncMock

import resell_v1 as v1
import searcher
from test_offres_leboncoin import importer_html, annonce_html


def test_verrou_relecture(monkeypatch):
    monkeypatch.setenv("RESELL_SIMULATION_V1", "1")
    cfg = dict(searcher.config(), dry_run=False, autocop=True, source_annonces="vinted",
               autorisation_plateforme=True, leboncoin_actif=True)
    monkeypatch.setattr(searcher, "_config", lambda: cfg.copy())
    live = searcher.cfg_live(cfg)
    assert live["dry_run"] and live["source_annonces"] == "dossier"
    assert not any(live[k] for k in ("autocop", "autorisation_plateforme", "leboncoin_actif"))


def test_import_vers_embed_prive(tmp_path, monkeypatch):
    import json
    import salons_pilote
    monkeypatch.setattr(v1, "ROOT", tmp_path)
    monkeypatch.setattr(salons_pilote, "prive", lambda ch, owner: owner == 1)
    importer_html(tmp_path, tmp_path / "test.html", annonce_html())
    (ident, brut), = v1.nouveaux(0)
    annonce = json.loads(brut)
    canal = AsyncMock()
    cfg = dict(searcher.config(), notifications=True, dry_run=True)
    assert asyncio.run(v1.notifier(canal, 1, cfg, annonce))
    args = canal.send.await_args.kwargs
    assert args["embed"].title and "Simulation" in args["content"] and "view" not in args
    assert not asyncio.run(v1.notifier(canal, 2, cfg, annonce))
    assert not asyncio.run(v1.notifier(canal, 1, cfg, dict(annonce, disponible=False)))
    assert canal.send.await_count == 1 and not v1.nouveaux(ident)
