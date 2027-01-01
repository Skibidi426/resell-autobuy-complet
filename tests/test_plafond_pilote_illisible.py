"""Un plafond illisible bloque l'achat. Base temporaire et pages factices uniquement."""
import asyncio
import json
import logging
import queue

import pytest

import achat as A
import crm
import flux_crm
import pilote as P
import reglages
import searcher
import securite_vinted
from tests.test_budget_achats_clic import REEL_TEST, annonce, clic

INVALIDES = [
    pytest.param("", id="vide"),
    pytest.param("   ", id="espaces"),
    pytest.param("abc", id="texte"),
    pytest.param(None, id="null"),
    pytest.param(float("nan"), id="nan"),
    pytest.param("nan", id="nan-texte"),
    pytest.param(float("inf"), id="inf"),
    pytest.param(float("-inf"), id="moins-inf"),
    pytest.param("inf", id="inf-texte"),
    pytest.param(-1, id="negatif"),
    pytest.param("-0.001", id="negatif-infime"),
    pytest.param("-20", id="negatif-texte"),
    pytest.param([], id="liste"),
    pytest.param({}, id="objet"),
]
invalides = pytest.mark.parametrize("valeur", INVALIDES)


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
    return eng


def fixer(eng, valeur):
    etat = P.charger(eng.root)
    etat["plafond_euros"] = valeur
    # Écriture directe : le fichier corrompu peut contenir des valeurs non finies.
    (eng.root / P.FICHIER).write_text(json.dumps(etat), encoding="utf-8")


def ordres(eng):
    eng.depense_journaliere()
    with A.database(eng.root) as db:
        return db.execute("SELECT total_centimes FROM orders").fetchall()


def mettre_en_file(eng):
    item = annonce(eng, 1, 2000)
    file = queue.Queue()
    code, rep = clic(eng, item, file)
    assert code == 202, rep
    return dict(file.get_nowait(), motif="", disponible=True)


@pytest.fixture
def recap(moteur, monkeypatch):
    paiements = []
    etat = {"paiement": paiements, "pendant_pause": None}

    class PageFactice:
        url = "https://www.vinted.fr/member"

        def is_closed(self):
            return False

        async def evaluate(self, script, arg=None):
            if script is A.CONTROLE or script == A.CONTROLE:
                if arg.get("payer"):
                    paiements.append(2500)
                return 2500 if 2500 <= arg["max"] else None
            return False

        async def goto(self, *args, **kwargs):
            raise AssertionError("Aucune navigation attendue.")

    async def aucun(*args, **kwargs):
        return None

    async def pause(genre):
        if etat["pendant_pause"]:
            etat["pendant_pause"]()

    monkeypatch.setattr(moteur, "relais_autorises", lambda: [])
    monkeypatch.setattr(moteur, "defi_visible", aucun)
    monkeypatch.setattr(moteur, "surveiller_defi", aucun)
    monkeypatch.setattr(moteur, "_chrono", lambda *args, **kwargs: None)
    monkeypatch.setattr(securite_vinted, "pause_humaine", pause)
    monkeypatch.setattr(crm, "enregistrer_achat", lambda *args, **kwargs: None)
    monkeypatch.setattr(crm, "noter_flux", lambda *args, **kwargs: None)
    monkeypatch.setattr(securite_vinted, "noter_checkout", lambda *args, **kwargs: None)
    etat["page"] = PageFactice()
    return etat


def preparer_auto(eng, monkeypatch):
    regle = {"id": "regle-factice"}
    etat = P.charger(eng.root)
    etat["regles"] = [regle]
    (eng.root / P.FICHIER).write_text(json.dumps(etat), encoding="utf-8")
    monkeypatch.setattr(P, "correspond", lambda *args, **kwargs: True)
    monkeypatch.setattr(A, "format_accepte", lambda *args, **kwargs: True)

    class Panneaux:
        def valide(self):
            return True

    eng.regle_auto = regle
    eng.panneaux = Panneaux()
    eng.cfg["capacites"] = [16]
    return annonce(eng, 1, 2000, titre="Barrette mémoire", niche="ddr5",
                   format="dimm", go=16)


def resume(eng, item, recap):
    return asyncio.run(
        eng._checkout_recapitulatif(item, recap["page"], "1", None, 10000, 0, 0, "direct")
    )


@invalides
def test_flux_crm_refuse_plafond_pilote_invalide(moteur, caplog, valeur):
    caplog.set_level(logging.WARNING)
    item = annonce(moteur, 1, 2000)
    fixer(moteur, valeur)
    file = queue.Queue()
    code, rep = clic(moteur, item, file)
    assert code == 409, rep
    assert rep["error"] == P.MOTIF_PLAFOND_ILLISIBLE
    assert file.empty()
    assert moteur.budget_autocop_disponible() == 0
    assert P.MOTIF_PLAFOND_ILLISIBLE in caplog.text
    assert ordres(moteur) == []


@invalides
def test_crm_refuse_apres_mise_en_file(moteur, recap, caplog, valeur):
    caplog.set_level(logging.WARNING)
    demande = mettre_en_file(moteur)
    fixer(moteur, valeur)

    assert asyncio.run(moteur.execute(demande)) == P.MOTIF_PLAFOND_ILLISIBLE
    assert moteur.controle_crm(demande, 2500) == P.MOTIF_PLAFOND_ILLISIBLE
    assert asyncio.run(
        moteur._checkout_parcours(demande, recap["page"], 0)
    ) == P.MOTIF_PLAFOND_ILLISIBLE
    # Le contrôle total factice accepte tous les montants pour atteindre la revalidation.
    async def controle(script, arg=None):
        if script is A.CONTROLE or script == A.CONTROLE:
            if arg.get("payer"):
                recap["paiement"].append(2500)
            return 2500
        return False

    recap["page"].evaluate = controle
    assert resume(moteur, demande, recap) == P.MOTIF_PLAFOND_ILLISIBLE
    assert not A.latest(moteur.root, demande, reserve=True, total_centimes=2500,
                        auto=False, cfg_crm=moteur.cfg)
    assert recap["paiement"] == []
    assert ordres(moteur) == []
    assert P.MOTIF_PLAFOND_ILLISIBLE in caplog.text


@invalides
def test_crm_plafond_invalide_juste_avant_paiement(moteur, recap, caplog, valeur):
    caplog.set_level(logging.WARNING)
    demande = mettre_en_file(moteur)
    recap["pendant_pause"] = lambda: fixer(moteur, valeur)
    assert resume(moteur, demande, recap) == P.MOTIF_PLAFOND_ILLISIBLE
    assert recap["paiement"] == []
    assert ordres(moteur) == []
    assert P.MOTIF_PLAFOND_ILLISIBLE in caplog.text


@invalides
def test_autocop_refuse_plafond_pilote_invalide(moteur, recap, monkeypatch, caplog, valeur):
    caplog.set_level(logging.WARNING)
    item = preparer_auto(moteur, monkeypatch)
    fixer(moteur, valeur)

    etat = P.charger(moteur.root)
    assert asyncio.run(
        moteur.executer_autocop(item, regle=moteur.regle_auto, etat=etat,
                                panneaux=moteur.panneaux)
    ) == P.MOTIF_PLAFOND_ILLISIBLE

    moteur.mode_auto = True
    moteur.annonce_en_cours = item
    assert moteur.plafond_livre_actuel() == 0
    assert not moteur.valid(item, checkout=True)
    assert asyncio.run(moteur.execute(item)) == P.MOTIF_PLAFOND_ILLISIBLE
    assert asyncio.run(
        moteur._checkout_parcours(item, recap["page"], 0)
    ) == P.MOTIF_PLAFOND_ILLISIBLE
    assert resume(moteur, item, recap) == P.MOTIF_PLAFOND_ILLISIBLE
    assert not A.latest(moteur.root, item, reserve=True, total_centimes=2500, auto=True)
    assert recap["paiement"] == []
    assert ordres(moteur) == []
    assert P.MOTIF_PLAFOND_ILLISIBLE in caplog.text


@invalides
def test_autocop_plafond_invalide_juste_avant_paiement(moteur, recap, monkeypatch, caplog, valeur):
    caplog.set_level(logging.WARNING)
    item = preparer_auto(moteur, monkeypatch)
    moteur.mode_auto = True
    fixer(moteur, 40)
    recap["pendant_pause"] = lambda: fixer(moteur, valeur)
    assert resume(moteur, item, recap) == P.MOTIF_PLAFOND_ILLISIBLE
    assert recap["paiement"] == []
    assert ordres(moteur) == []
    assert P.MOTIF_PLAFOND_ILLISIBLE in caplog.text


@invalides
def test_flux_crm_refuse_plafond_livre_config_invalide(moteur, caplog, valeur):
    caplog.set_level(logging.WARNING)
    for simulation in (False, True):
        item = annonce(moteur, 2 if simulation else 1, 2000)
        file = queue.Queue()
        cfg = dict(moteur.cfg, plafond_livre_euros=valeur, dry_run=simulation)
        code, rep = clic(moteur, item, file, cfg=cfg)
        assert code == 409, rep
        assert "Plafond livré illisible" in rep["error"]
        assert file.empty()
    assert "Plafond livré illisible" in caplog.text


@invalides
def test_plafond_demande_crm_invalide_deja_refuse(moteur, caplog, valeur):
    caplog.set_level(logging.WARNING)
    demande = mettre_en_file(moteur)
    demande["plafond_livre_crm"] = valeur
    assert "Plafond de la demande CRM illisible" in moteur.controle_crm(demande, 2500)
    assert not A.latest(moteur.root, demande, reserve=True, total_centimes=2500,
                        auto=False, cfg_crm=moteur.cfg)
    assert "Plafond de la demande CRM illisible" in caplog.text
    assert ordres(moteur) == []


@invalides
def test_recherche_ne_rend_pas_eligible_avec_plafond_invalide(moteur, caplog, valeur):
    caplog.set_level(logging.WARNING)
    from tests.test_leboncoin_searcher import URL_VINTED, cfg as cfg_recherche, fiche

    donnees = dict(fiche(), url=URL_VINTED, prix="90.00")
    cfg = cfg_recherche(autocop=True, niches_actives=["ddr5"])
    etat = P.charger(moteur.root)
    etat["budget_euros"] = 200
    (moteur.root / P.FICHIER).write_text(json.dumps(etat), encoding="utf-8")
    fixer(moteur, "150.00")
    assert searcher.ingest(moteur.root, dict(donnees), cfg)
    with A.database(moteur.root) as db:
        bon = json.loads(db.execute("SELECT data FROM events ORDER BY id DESC LIMIT 1").fetchone()[0])
    assert "auto_eligible" in bon, bon

    fixer(moteur, valeur)
    searcher.ingest(moteur.root, dict(donnees), cfg)
    with A.database(moteur.root) as db:
        dernier = json.loads(db.execute("SELECT data FROM events ORDER BY id DESC LIMIT 1").fetchone()[0])
    assert "auto_eligible" not in dernier
    assert dernier["motif"] == "Prix hors budget"
    assert P.MOTIF_PLAFOND_ILLISIBLE in caplog.text


@pytest.mark.parametrize("valeur,attendu", [
    (50, 5000),
    (25, 2500),
    ("25,00", 2500),
    ("30.50", 3050),
    (30.5, 3050),
    (0, 0),
])
def test_plafonds_valides_inchanges(moteur, recap, valeur, attendu):
    fixer(moteur, valeur)
    item = annonce(moteur, 1, 1000)
    assert moteur.budget_autocop_disponible() == attendu
    moteur.mode_auto = True
    assert moteur.plafond_livre_actuel() == attendu
    moteur.mode_auto = False

    demande = dict(item, source="crm_autobuy", plafond_livre_crm=6000)
    refus = moteur.controle_crm(demande, 2500)
    assert (refus == "") is (2500 <= attendu)
    code, rep = clic(moteur, item)
    assert code == (202 if 1000 <= attendu else 409), rep

    result = resume(moteur, demande, recap)
    if attendu >= 2500:
        assert recap["paiement"] == [2500], result
        assert ordres(moteur) == [(2500,)]
    else:
        assert recap["paiement"] == [], result
        assert ordres(moteur) == []


@pytest.mark.parametrize("avec_plafond", [False, True])
def test_reservation_auto_valide_et_plafond_absent(moteur, monkeypatch, avec_plafond):
    item = preparer_auto(moteur, monkeypatch)
    if avec_plafond:
        fixer(moteur, "25.00")
    moteur.mode_auto = True
    assert moteur.budget_autocop_disponible() == (2500 if avec_plafond else 5000)
    assert A.latest(moteur.root, item, reserve=True, total_centimes=2500, auto=True)
    assert ordres(moteur) == [(2500,)]
