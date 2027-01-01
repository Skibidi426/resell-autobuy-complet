"""Budget du jour : tous les achats réels, sur base temporaire et file factice."""
import asyncio
import json
import queue
import time

import pytest

import achat as A
import crm
import flux_crm
import pilote as P
import reglages
import securite_vinted

REEL_TEST = {
    "dry_run": False,
    "autorisation_plateforme": True,
    "plafond_euros": "60.00",
    "plafond_livre_euros": "60.00",
}


@pytest.fixture
def moteur(tmp_path, monkeypatch):
    monkeypatch.delenv("RESELL_REEL_V1", raising=False)
    monkeypatch.delenv("RESELL_SIMULATION_V1", raising=False)
    monkeypatch.setattr(reglages, "FICHIER", tmp_path / "reglages.json", raising=False)
    P.sauvegarder(tmp_path, {"arme": True, "confirme": True, "budget_euros": 50.0, "regles": []})
    eng = A.Achat(tmp_path, dict(REEL_TEST), None)

    async def interdit(*args, **kwargs):
        raise AssertionError("Aucun navigateur ni achat réel autorisé dans ce test.")

    monkeypatch.setattr(eng, "assurer_page", interdit)
    monkeypatch.setattr(eng, "checkout", interdit)
    return eng


def annonce(eng, numero=1, prix=2000, **extra):
    item = {
        "id": numero,
        "url": f"https://www.vinted.fr/items/{numero}",
        "titre": "Annonce factice",
        "prix": prix,
        "niche": "iphone",
        "ts": time.time(),
        "motif": "",
        "disponible": True,
        **extra,
    }
    with A.database(eng.root) as db:
        db.execute("CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, url TEXT, data TEXT, ts REAL, ms REAL)")
        db.execute("INSERT INTO events(id,url,data,ts,ms) VALUES(?,?,?,?,1)",
                   (numero, item["url"], json.dumps(item), time.time()))
    return item


def clic(eng, item, file=None, cfg=None, confirme=True):
    file = queue.Queue() if file is None else file
    data = {"url": item["url"], "id": item["id"], "titre": item["titre"],
            "prix": item["prix"] / 100, "niche": item["niche"],
            "confirme": confirme, "mode_confirme": "reel"}
    rep, code = flux_crm.traiter_autobuy(eng.root, eng.cfg if cfg is None else cfg, data, autobuy_queue=file)
    return code, rep


def reserver_clic(eng, item):
    file = queue.Queue()
    code, rep = clic(eng, item, file)
    assert code == 202, rep
    demande = file.get_nowait()
    assert eng.mode_auto is False
    return A.latest(eng.root, demande, reserve=True, total_centimes=demande["prix"], auto=eng.mode_auto)


def test_achat_par_clic_compte_dans_depense_du_jour(moteur):
    item = annonce(moteur, 1, 2000)
    assert reserver_clic(moteur, item)
    with A.database(moteur.root) as db:
        assert db.execute("SELECT total_centimes, auto FROM orders").fetchall() == [(2000, 0)]
    assert moteur.depense_journaliere() == 2000
    assert moteur.budget_autocop_disponible() == 3000

    suivant = annonce(moteur, 2, 3500)
    file = queue.Queue()
    code, rep = clic(moteur, suivant, file)
    assert code == 409 and "Budget du jour dépassé" in rep["error"]
    assert file.empty()


def test_achat_automatique_compte_toujours_et_se_cumule(moteur):
    auto = annonce(moteur, 1, 1200, niche="ddr5")
    assert A.latest(moteur.root, auto, reserve=True, total_centimes=1200, auto=True)
    assert moteur.depense_journaliere() == 1200

    manuel = annonce(moteur, 2, 2500)
    assert reserver_clic(moteur, manuel)
    assert moteur.depense_journaliere() == 3700

    trop = annonce(moteur, 3, 1400, niche="ddr5")
    assert not A.latest(moteur.root, trop, reserve=True, total_centimes=1400, auto=True)
    assert moteur.depense_journaliere() == 3700


@pytest.mark.parametrize("auto", [False, True])
def test_simulations_ne_comptent_pas(moteur, monkeypatch, auto):
    item = annonce(moteur, 1, 2000, niche="ddr5" if auto else "iphone")
    eng_cfg = {k: v for k, v in REEL_TEST.items() if k != "dry_run"}
    assert A.simulation_active(eng_cfg)
    file = queue.Queue()
    code, rep = clic(moteur, item, file, cfg=eng_cfg)
    assert (code, rep["mode"]) == (200, "simulation") and file.empty()

    monkeypatch.setattr(crm, "enregistrer_achat", lambda *args, **kwargs: None)
    moteur.cfg = eng_cfg
    moteur.mode_auto = auto
    # L'achat automatique est réservé en simulation directement dans la base temporaire.
    if auto:
        resultat = A._simuler(moteur.root, item, True)
    else:
        resultat = asyncio.run(moteur.execute(item))
    assert "Simulation uniquement" in resultat
    with A.database(moteur.root) as db:
        assert db.execute("SELECT COUNT(*) FROM achats_simules").fetchone()[0] == 1
    assert moteur.depense_journaliere() == 0


@pytest.mark.parametrize("mode", ["clic", "auto"])
def test_echecs_avant_reservation_ne_comptent_pas(moteur, monkeypatch, mode):
    item = annonce(moteur, 1, 2000)
    assert A.latest(moteur.root, {**item, "id": 999}, reserve=True,
                    total_centimes=2000, auto=(mode == "auto")) is False

    monkeypatch.setattr(securite_vinted, "autoriser_checkout_reel",
                        lambda *args, **kwargs: {"ok": False, "motif": "Échec factice."})

    async def alerte(message):
        return None

    monkeypatch.setattr(moteur, "alerter_urgence", alerte)
    assert asyncio.run(moteur.execute(item)) == "Échec factice."

    class FileEnPanne:
        def put_nowait(self, demande):
            raise queue.Full()

    code, _ = clic(moteur, item, FileEnPanne())
    assert code == 503
    assert moteur.depense_journaliere() == 0


@pytest.mark.parametrize("annulation", ["non_confirme", "pause", "stop"])
def test_annulations_ne_comptent_pas(moteur, annulation):
    item = annonce(moteur, 1, 2000)
    file = queue.Queue()
    if annulation == "non_confirme":
        code, _ = clic(moteur, item, file, confirme=False)
        assert code == 400
    else:
        (moteur.root / ("PAUSE" if annulation == "pause" else "STOP")).touch()
        if annulation == "pause":
            code, _ = clic(moteur, item, file)
            assert code == 409
        for auto in (False, True):
            moteur.mode_auto = auto
            resultat = asyncio.run(moteur.execute(item))
            assert resultat == "Annonce expirée, modifiée ou déjà traitée."
    assert file.empty()
    assert moteur.depense_journaliere() == 0


def test_clic_montant_inconnu_bloque_et_veille_ignoree(moteur):
    moteur.depense_journaliere()
    debut = time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d"))
    with A.database(moteur.root) as db:
        db.execute("INSERT INTO orders(url,version,ts,total_centimes,auto) VALUES('hier',1,?,4000,0)", (debut - 1,))
        db.execute("INSERT INTO orders(url,version,ts,total_centimes,auto) VALUES('hier-inconnu',2,?,NULL,0)", (debut - 1,))
    assert moteur.depense_journaliere() == 0
    with A.database(moteur.root) as db:
        db.execute("INSERT INTO orders(url,version,ts,total_centimes,auto) VALUES('inconnu',3,?,NULL,0)", (time.time(),))
    assert moteur.depense_journaliere() is None
    assert moteur.budget_autocop_disponible() is None

@pytest.mark.parametrize("auto", [False, True])
def test_checkout_annule_avant_reservation_ne_compte_pas(moteur, monkeypatch, auto):
    item = annonce(moteur, 1, 2000, niche="ddr5" if auto else "iphone")
    moteur.mode_auto = auto
    monkeypatch.setattr(moteur, "valid", lambda *args, **kwargs: True)
    monkeypatch.setattr(securite_vinted, "autoriser_checkout_reel", lambda *args, **kwargs: {"ok": True})

    async def annuler(*args, **kwargs):
        raise asyncio.CancelledError()

    monkeypatch.setattr(securite_vinted, "pause_humaine", annuler)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(moteur.execute(item))
    assert moteur.depense_journaliere() == 0


def mettre_en_file(eng, prix=2000):
    item = annonce(eng, 1, prix)
    file = queue.Queue()
    code, rep = clic(eng, item, file)
    assert code == 202, rep
    # La PR #165 transmet aussi ces champs depuis la fiche enregistrée.
    demande = file.get_nowait()
    return dict(demande, motif="", disponible=True)


def changer_etat(eng, changement):
    etat = P.charger(eng.root)
    if changement == "desarme":
        etat["arme"] = False
    elif changement == "non_confirme":
        etat["confirme"] = False
    elif changement == "budget":
        etat["budget_euros"] = 10
    elif changement == "budget_frais":
        etat["budget_euros"] = 22
    elif changement == "plafond":
        eng.cfg["plafond_livre_euros"] = "22.00"
    elif changement == "plafond_pilote":
        etat["plafond_euros"] = 22
    elif changement == "pause":
        (eng.root / "PAUSE").touch()
    elif changement == "simulation":
        eng.cfg["dry_run"] = True
    elif changement == "depense":
        eng.depense_journaliere()
        with A.database(eng.root) as db:
            db.execute(
                "INSERT INTO orders(url,version,ts,total_centimes,auto) VALUES('autre',99,?,3000,0)",
                (time.time(),),
            )
    elif changement == "inconnue":
        eng.depense_journaliere()
        with A.database(eng.root) as db:
            db.execute(
                "INSERT INTO orders(url,version,ts,total_centimes,auto) VALUES('autre',99,?,NULL,0)",
                (time.time(),),
            )
    P.sauvegarder(eng.root, etat)


@pytest.mark.parametrize("changement", ["desarme", "non_confirme", "budget", "pause", "inconnue"])
def test_crm_refus_apres_mise_en_file(moteur, changement):
    demande = mettre_en_file(moteur)
    assert demande["source"] == "crm_autobuy"
    assert demande["plafond_livre_crm"] == 6000
    changer_etat(moteur, changement)
    resultat = asyncio.run(moteur.execute(demande))
    assert "Aucun paiement" in resultat or "expirée" in resultat, resultat
    with A.database(moteur.root) as db:
        assert not db.execute("SELECT 1 FROM orders WHERE url=?", (demande["url"],)).fetchone()


@pytest.mark.parametrize(
    "changement,total,autorise",
    [
        (None, 2500, True),
        (None, 5000, True),
        (None, 5001, False),
        ("desarme", 2500, False),
        ("non_confirme", 2500, False),
        ("budget_frais", 2500, False),
        ("plafond", 2500, False),
        ("plafond_pilote", 2500, False),
        ("hausse_plafond", 3500, False),
        ("plafond_crm_initial", 3500, False),
        ("depense", 2500, False),
        ("inconnue", 2500, False),
        ("pause", 2500, False),
    ],
)
def test_crm_total_livre_revalide_avant_paiement(moteur, monkeypatch, changement, total, autorise):
    if changement in ("hausse_plafond", "plafond_crm_initial"):
        moteur.cfg["plafond_livre_euros"] = "30.00"
        demande = mettre_en_file(moteur)
        assert demande["plafond_livre_crm"] == 3000
        # L'iPhone peut avoir un plafond manuel supérieur à celui vérifié par le CRM.
        moteur.cfg["plafond_livre_euros"] = "60.00"
        if changement == "plafond_crm_initial":
            moteur.cfg["plafond_livre_euros"] = "30.00"
    else:
        demande = mettre_en_file(moteur)

    paiements = []

    class PageFactice:
        async def evaluate(self, script, arg=None):
            if script is A.CONTROLE or script == A.CONTROLE:
                if arg.get("payer"):
                    assert arg["max"] >= total
                    paiements.append(total)
                    return total
                return total if total <= arg["max"] else None
            return False

    async def aucun_defi(*args, **kwargs):
        return None

    async def pause(genre):
        if changement and changement not in ("hausse_plafond", "plafond_crm_initial"):
            changer_etat(moteur, changement)

    monkeypatch.setattr(moteur, "relais_autorises", lambda: [])
    monkeypatch.setattr(moteur, "defi_visible", aucun_defi)
    monkeypatch.setattr(moteur, "surveiller_defi", aucun_defi)
    monkeypatch.setattr(moteur, "_chrono", lambda *args, **kwargs: None)
    monkeypatch.setattr(securite_vinted, "pause_humaine", pause)
    monkeypatch.setattr(crm, "enregistrer_achat", lambda *args, **kwargs: None)
    monkeypatch.setattr(crm, "noter_flux", lambda *args, **kwargs: None)
    monkeypatch.setattr(securite_vinted, "noter_checkout", lambda *args, **kwargs: None)

    resultat = asyncio.run(
        moteur._checkout_recapitulatif(demande, PageFactice(), "1", None, 10000, 0, 0, "direct")
    )
    with A.database(moteur.root) as db:
        existe = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='orders'"
        ).fetchone()
        ordre = db.execute(
            "SELECT total_centimes FROM orders WHERE url=?", (demande["url"],)
        ).fetchone() if existe else None
    if autorise:
        assert paiements == [total], resultat
        assert ordre == (total,)
    else:
        assert paiements == [], resultat
        assert ordre is None, resultat


@pytest.mark.parametrize("changement", ["desarme", "budget_frais", "inconnue", "plafond"])
def test_crm_reservation_refuse_changement_atomique(moteur, changement):
    demande = mettre_en_file(moteur)
    changer_etat(moteur, changement)
    assert not A.latest(
        moteur.root, demande, reserve=True, total_centimes=2500, auto=False, cfg_crm=moteur.cfg
    )
    with A.database(moteur.root) as db:
        assert not db.execute("SELECT 1 FROM orders WHERE url=?", (demande["url"],)).fetchone()
