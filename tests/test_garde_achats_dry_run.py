"""SEC-01 : aucun achat réel sous dry_run, aucun double achat."""
import asyncio
import json
import multiprocessing as mp
import socket
from pathlib import Path

import pytest

import crm
import searcher
from achat import Achat, permitted, simulation_active
from flux_crm import traiter_autobuy

ANNONCE = dict(
    url="https://www.vinted.fr/items/130013",
    titre="iPhone 13 128 Go écran cassé",
    description="Écran cassé, fonctionne, batterie 86 %.",
    prix="110.37", disponible=True, vendeur="alice", note_vendeur=4.9, avis_vendeur=80,
)
CFG = dict(dry_run=True, autorisation_plateforme=True, autocop=True,
           niches_actives=["iphone"], plafond_euros=200, capacites=[16, 32])


@pytest.fixture
def racine(tmp_path, monkeypatch):
    def interdit(*a, **k):
        pytest.fail("Accès réseau ou navigateur pendant la simulation")
    monkeypatch.setattr(Achat, "assurer_page", interdit)
    monkeypatch.delenv("RESELL_SIMULATION_V1", raising=False)
    return tmp_path


def item(racine, cfg=CFG):
    assert searcher.ingest(racine, ANNONCE, cfg)
    with searcher.database(racine) as db:
        brut, ts, ident = db.execute(
            "SELECT data, ts, id FROM events WHERE url=? ORDER BY id DESC LIMIT 1",
            (ANNONCE["url"],),
        ).fetchone()
    return dict(json.loads(brut), id=ident, ts=ts)


def stock(racine):
    return [l for l in crm.lister_inventaire(racine) if l.get("url") == ANNONCE["url"] or True]


def ordres_reels(racine):
    with searcher.database(racine) as db:
        try:
            return db.execute("SELECT count(*) FROM orders").fetchone()[0]
        except Exception:
            return 0


def test_execute_dry_run_simule_sans_navigateur(racine):
    x = item(racine)
    res = asyncio.run(Achat(racine, dict(CFG)).execute(x))
    assert str(res).startswith("Simulation uniquement"), res
    assert ordres_reels(racine) == 0
    assert len(crm.lister_inventaire(racine)) == 1


def test_autocop_dry_run_ne_paie_pas(racine):
    x = item(racine)
    moteur = Achat(racine, dict(CFG))
    res = asyncio.run(moteur.executer_autocop(x))
    assert res is None or "Simulation" in str(res) or "déjà" in str(res), res
    assert ordres_reels(racine) == 0
    assert moteur.page is None


def test_crm_autobuy_dry_run_ne_met_pas_en_file(racine):
    class File:
        def __init__(self):
            self.items = []
        def put_nowait(self, v):
            self.items.append(v)
    file = File()
    corps, code = traiter_autobuy(
        racine, dict(CFG),
        dict(confirme=True, url=ANNONCE["url"], prix="110.37", titre=ANNONCE["titre"], niche="iphone"),
        autobuy_queue=file,
    )
    assert code == 200 and corps.get("mode") == "simulation", corps
    assert file.items == []
    assert crm.lister_inventaire(racine) == []


def test_discord_passe_par_execute():
    src = Path("discord_achat.py").read_text(encoding="utf-8")
    assert "await self.engine.execute(self.x)" in src
    assert "await engine.execute(demande)" in src
    assert "checkout(" not in src


def test_checkout_direct_refuse_sans_verrou_env_si_dry_run(racine):
    moteur = Achat(racine, dict(CFG))
    moteur.page = None
    res = asyncio.run(moteur.checkout(dict(url=ANNONCE["url"], prix=11037)))
    assert "Simulation" in str(res) or "Vérifie" in str(res) or "Aucun" in str(res), res
    assert moteur._paiement_engage is False


def test_start_reel_refuse_si_dry_run(monkeypatch):
    cfg = dict(CFG, dry_run=True, autorisation_plateforme=True, autocop=True)
    assert simulation_active(cfg) is True
    assert permitted(cfg) is False
    import resell_v1
    src = Path(resell_v1.__file__).read_text(encoding="utf-8")
    assert "if not permitted(cfg) or not cfg.get(\"autocop\")" in src


def test_exe_pose_le_verrou_simulation():
    src = Path("resell_v1.py").read_text(encoding="utf-8")
    assert 'RESELL_SIMULATION_V1="1"' in src
    debut = src.index("def environnement")
    assert "RESELL_SIMULATION_V1" in src[debut:debut + 400]


def test_double_clic_une_seule_ligne(racine):
    x = item(racine)
    moteur = Achat(racine, dict(CFG))
    async def deux():
        return await asyncio.gather(moteur.execute(x), moteur.execute(x))
    a, b = asyncio.run(deux())
    textes = [str(a), str(b)]
    assert sum(t.startswith("Simulation uniquement") for t in textes) == 1, textes
    assert len(crm.lister_inventaire(racine)) == 1
    assert ordres_reels(racine) == 0


def test_redemarrage_ne_rachete_pas(racine):
    x = item(racine)
    premier = asyncio.run(Achat(racine, dict(CFG)).execute(x))
    assert str(premier).startswith("Simulation uniquement"), premier
    second = asyncio.run(Achat(racine, dict(CFG)).execute(x))
    assert "déjà traitée" in str(second), second
    assert len(crm.lister_inventaire(racine)) == 1


def _worker(racine, sortie):
    import json as _j
    from pathlib import Path as _P
    import searcher as _s
    from achat import Achat as _A
    import asyncio as _a
    root = _P(racine)
    with _s.database(root) as db:
        brut, ts, ident = db.execute(
            "SELECT data, ts, id FROM events WHERE url=? ORDER BY id DESC LIMIT 1",
            (ANNONCE["url"],),
        ).fetchone()
    x = dict(_j.loads(brut), id=ident, ts=ts)
    sortie.put(str(_a.run(_A(root, dict(CFG)).execute(x))))


def test_deux_processus_un_seul_achat(racine):
    item(racine)
    ctx = mp.get_context("spawn")
    sortie = ctx.Queue()
    procs = [ctx.Process(target=_worker, args=(str(racine), sortie)) for _ in range(2)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(30)
        assert p.exitcode == 0
    resultats = [sortie.get(timeout=5) for _ in procs]
    assert sum(r.startswith("Simulation uniquement") for r in resultats) == 1, resultats
    assert len(crm.lister_inventaire(racine)) == 1
