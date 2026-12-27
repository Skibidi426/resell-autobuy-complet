"""CRM-02 : recette quotidienne du CRM via l'API HTTP locale, en simulation."""
import json
import shutil
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

import pytest

import backup_crm
import compta_export
import crm
import fiscalite_resell as F
import tresorerie_resell as T
from test_crm_flux_live_reglages import _demarrer_serveur, _req

ACHAT, FRAIS, PIECE, VENTE = 12033, 455, 2517, 25099
MARGE = VENTE - ACHAT - FRAIS - PIECE


@pytest.fixture(autouse=True)
def simulation(monkeypatch):
    monkeypatch.setenv("RESELL_SIMULATION_V1", "1")
    monkeypatch.setenv("RESELL_COLLECTE_V1", "0")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")


@pytest.fixture
def racine(tmp_path):
    # Copie temporaire des bases de la V1 si elles existent, jamais les originales.
    source = Path(__file__).resolve().parents[1] / "simulation"
    for nom in ("crm.sqlite", "ram.sqlite", "offres.sqlite"):
        if (source / nom).is_file():
            shutil.copy2(source / nom, tmp_path / nom)
    return tmp_path


@contextmanager
def serveur(root):
    srv, thread = _demarrer_serveur(root)
    try:
        yield srv
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join()


def creer_achat(srv):
    code, deal = _req(srv, "POST", "/api/crm/inventaire", dict(
        niche="iphone", titre="iPhone 13 128 Go écran cassé", url="https://www.leboncoin.fr/ad/telephonie/3000000001",
        prix_achat_cts=ACHAT, frais_vinted_cts=FRAIS, statut="achete", notes="Source : Leboncoin · état : écran cassé"))
    assert code == 201, deal
    return deal


def fiche_atelier(srv, ident):
    code, vue = _req(srv, "GET", "/api/reparations/atelier?vendus=tous")
    assert code == 200, vue
    lignes = vue.get("telephones") or vue.get("lignes") or vue.get("items") or []
    for t in lignes:
        if t.get("id") == ident:
            return t
    raise AssertionError(f"deal {ident} absent de l'atelier : {list(vue)[:10]}")


def ajouter_piece(srv, ident):
    t = fiche_atelier(srv, ident)
    code, rep = _req(srv, "POST", "/api/reparations/atelier/piece", dict(
        id=ident, version=t["version"], empreinte=t["empreinte"], type="ecran",
        etat="neuve_compatible", fournisseur="F", cout_cts=PIECE))
    assert code == 200, rep
    return rep


def finances(root):
    inv = crm.lister_inventaire(root)
    compta = compta_export._totaux(compta_export._lignes(root))
    return dict(pnl=crm.pnl(inv)["pnl_realise_cts"], profit=compta["profit"], ventes=compta["ventes"],
                treso=T.resume_tresorerie(root), fisc=F.calculer_fiscalite(root=root, periode="tout"))


def test_recette_quotidienne_complete(racine):
    with serveur(racine) as srv:
        deal = creer_achat(srv)
        ident = deal["id"]
        assert deal["statut"] == "achete" and deal["prix_achat_cts"] == ACHAT
        for statut in ("recu", "en_reparation"):
            code, deal = _req(srv, "PATCH", f"/api/crm/inventaire/{ident}", dict(statut=statut))
            assert code == 200 and deal["statut"] == statut, deal
        ajouter_piece(srv, ident)
        code, deal = _req(srv, "PATCH", f"/api/crm/inventaire/{ident}", dict(statut="en_vente"))
        assert code == 200 and deal["cout_reparation_cts"] == PIECE, deal
        code, brouillon = _req(srv, "POST", "/api/revente/generer", dict(
            inventaire_id=ident, sauver=True, prix="250.99", etat="Bon état", titre="iPhone 13 128 Go"))
        assert code == 201, brouillon
        code, liste = _req(srv, "GET", "/api/revente/brouillons")
        assert code == 200 and len(liste) == 1
        # Redémarrage du CRM au milieu du parcours : tout est conservé.
    with serveur(racine) as srv:
        code, inv = _req(srv, "GET", "/api/crm/inventaire")
        ligne, = [d for d in inv if d["id"] == ident]
        assert ligne["statut"] == "en_vente" and ligne["cout_reparation_cts"] == PIECE
        code, liste = _req(srv, "GET", "/api/revente/brouillons")
        assert code == 200 and len(liste) == 1
        code, kanban = _req(srv, "GET", "/api/stock/kanban")
        assert code == 200
        code, deal = _req(srv, "PATCH", f"/api/crm/inventaire/{ident}", dict(
            statut="vendu", prix_revente_reel_cts=VENTE, plateforme_vente="leboncoin"))
        assert code == 200 and deal["statut"] == "vendu", deal
        assert deal["marge_realisee_cts"] == MARGE, deal
        # Double clic sur la vente : même requête rejouée, aucun changement.
        code, encore = _req(srv, "PATCH", f"/api/crm/inventaire/{ident}", dict(
            statut="vendu", prix_revente_reel_cts=VENTE, plateforme_vente="leboncoin"))
        assert code == 200 and encore["marge_realisee_cts"] == MARGE
        code, inv = _req(srv, "GET", "/api/crm/inventaire")
        assert len([d for d in inv if d["id"] == ident]) == 1
        for chemin in ("/api/crm/overview", "/api/stock/kanban", "/api/rentabilite/horaire",
                       "/api/fiscalite/resume", "/api/tresorerie/resume", "/api/ventes/suivi"):
            code, _ = _req(srv, "GET", chemin)
            assert code == 200, chemin
    f = finances(racine)
    assert f["pnl"] == MARGE and f["profit"] == MARGE and f["ventes"] == VENTE
    t = f["treso"]
    assert t["ventes_encaissees_cts"] == VENTE
    assert t["ventes_nettes_cts"] == MARGE - t["cotisations_urssaf_cts"]
    assert f["fisc"]["total_urssaf_cts"] == t["cotisations_urssaf_cts"]


def test_saisie_invalide_refusee_sans_ecriture(racine):
    with serveur(racine) as srv:
        _, avant = _req(srv, "GET", "/api/crm/inventaire")
        for mauvais in (dict(niche="iphone", titre="x", prix_achat_cts=-5),
                        dict(niche="inconnue", titre="x"),
                        dict(niche="iphone", titre="")):
            code, _ = _req(srv, "POST", "/api/crm/inventaire", mauvais)
            assert code == 400, (mauvais, code)
        _, apres = _req(srv, "GET", "/api/crm/inventaire")
        assert len(apres) == len(avant)


def test_suppression_puis_restauration_depuis_sauvegarde(racine):
    with serveur(racine) as srv:
        deal = creer_achat(srv)
        ident = deal["id"]
        ajouter_piece(srv, ident)
        code, backup = _req(srv, "POST", "/api/systeme/backups/creer", {})
        assert code == 201, backup
    snap = sorted(backup_crm.dossier_sauvegardes(racine).glob("*"))
    copies = [p for d in snap if d.is_dir() for p in d.rglob("crm.sqlite")]
    assert copies, snap
    with serveur(racine) as srv:
        code, rep = _req(srv, "DELETE", f"/api/crm/inventaire/{ident}")
        assert code == 200 and rep["deleted"] is True
        _, inv = _req(srv, "GET", "/api/crm/inventaire")
        assert not [d for d in inv if d["id"] == ident]
    shutil.copy2(copies[-1], racine / "crm.sqlite")
    with serveur(racine) as srv:
        _, inv = _req(srv, "GET", "/api/crm/inventaire")
        ligne, = [d for d in inv if d["id"] == ident]
        assert ligne["prix_achat_cts"] == ACHAT
        with closing(sqlite3.connect(racine / "crm.sqlite")) as db:
            assert db.execute("SELECT COUNT(*) FROM pieces_posees WHERE deal_id=?", (ident,)).fetchone()[0] == 1
