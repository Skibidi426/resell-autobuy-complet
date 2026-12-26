import asyncio
from unittest.mock import AsyncMock

import resell_v1 as v1
import searcher
from test_offres_leboncoin import importer_html, annonce_html


def test_verrou_relecture(monkeypatch):
    monkeypatch.setenv("RESELL_SIMULATION_V1", "1")
    monkeypatch.delenv("RESELL_COLLECTE_V1", raising=False)
    cfg = dict(searcher.config(), dry_run=False, autocop=True, source_annonces="vinted",
               autorisation_plateforme=True, leboncoin_actif=True)
    monkeypatch.setattr(searcher, "_config", lambda: cfg.copy())
    live = searcher.cfg_live(cfg)
    assert live["dry_run"] and live["source_annonces"] == "dossier"
    assert not any(live[k] for k in ("autocop", "autorisation_plateforme", "leboncoin_actif"))
    monkeypatch.setenv("RESELL_COLLECTE_V1", "1")
    live = searcher.cfg_live(cfg)
    assert live["leboncoin_actif"] and live["source_annonces"] == "vinted"
    assert live["dry_run"] and not live["autocop"]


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
    assert args["embed"].title and "aucun paiement" in args["content"] and "view" not in args
    assert not asyncio.run(v1.notifier(canal, 2, cfg, annonce))
    assert not asyncio.run(v1.notifier(canal, 1, cfg, dict(annonce, disponible=False)))
    assert canal.send.await_count == 1 and not v1.nouveaux(ident)


def test_plafonds_reels_sur_historique_fictif(tmp_path, monkeypatch):
    import sqlite3
    import achat
    import regles_autocop
    from contextlib import closing

    cfg = dict(searcher.config(), dry_run=False, autorisation_plateforme=True, autocop=True,
               plafond_livre_euros="50.00", plafond_euros="50.00", budget_jour="50.00",
               max_autocops_par_jour=2)
    monkeypatch.setattr(searcher, "config", lambda: cfg.copy())
    monkeypatch.setattr(regles_autocop, "trouver", lambda *_: dict(actif=True, mode="autocop",
                                                                prix_max_livre=50.0))
    item = dict(niche="ddr5", url="https://www.vinted.fr/items/12345")
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE orders(ts REAL, total_centimes INTEGER)")

        def accepte(total, ident="ddr5-16go-pepite"):
            return achat._autorisation_v1(db, tmp_path, item, total, ident)

        assert accepte(4200) and not accepte(4201)
        assert not accepte(100, "autre") and not accepte(0)
        assert accepte(5000, "ddr5-32go-pepite")
        cfg["plafond_livre_euros"] = "33.17"
        assert accepte(3317) and not accepte(3318)
        db.execute("INSERT INTO orders VALUES (strftime('%s','now'),3000)")
        assert accepte(2000) and not accepte(2001)
        db.execute("INSERT INTO orders VALUES (strftime('%s','now'),500)")
        assert not accepte(100)
        db.execute("DELETE FROM orders")
        db.execute("INSERT INTO orders VALUES (strftime('%s','now'),NULL)")
        assert not accepte(100)


def test_plafond_crm_au_centime(tmp_path, monkeypatch):
    import pytest
    import reglages
    from flux_crm import enregistrer_reglages_crm
    monkeypatch.setattr(reglages, "FICHIER", tmp_path / "reglages.json")
    cfg = searcher.config()
    enregistrer_reglages_crm(tmp_path, cfg, {"plafond_euros": 32.17})
    for valeur in (50.01, 42.004, 0, False):
        with pytest.raises(ValueError):
            enregistrer_reglages_crm(tmp_path, cfg, {"plafond_euros": valeur})
    assert searcher.config()["plafond_livre_euros"] == "32.17"
