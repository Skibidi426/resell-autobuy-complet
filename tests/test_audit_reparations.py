"""FIN-03 : base temporaire, serveur local sans worker ni navigateur."""
import sqlite3

import pytest

import compta_export
import crm
import fiscalite_resell
from test_crm_flux_live_reglages import _demarrer_serveur, _req


@pytest.fixture
def article(tmp_path):
    fiche = crm.ajouter_inventaire(tmp_path, dict(
        niche="iphone", titre="Écran", prix_achat_cts=10000, frais_vinted_cts=250,
        cout_reparation_cts=2501, statut="vendu", prix_revente_reel_cts=18000))
    with crm.database(tmp_path) as db:
        db.executemany("INSERT INTO pieces_posees(deal_id,type,etat,cout_cts,rembourse_cts) "
                       "VALUES(?, 'ecran','neuve_compatible',?,?)",
                       [(fiche["id"], 2800, 500), (fiche["id"], 200, None)])
    return fiche


def demande(root):
    ecart, = crm.audit_reparations(root)["ecarts"]
    return dict(id=ecart["id"], empreinte=ecart["empreinte"],
                pieces_cts=ecart["pieces_cts"], confirmer=True)


def test_demarrage_sans_creation(tmp_path):
    crm.auditer_demarrage(tmp_path)
    assert not (tmp_path / "crm.sqlite").exists()


def test_lecture_seule_et_cout_manuel(tmp_path, article, caplog):
    crm.ajouter_inventaire(tmp_path, dict(niche="iphone", titre="Devis", prix_achat_cts=10000,
                                         cout_reparation_cts=1678, statut="achete"))
    path = tmp_path / "crm.sqlite"
    avant = path.read_bytes()
    crm.auditer_demarrage(tmp_path)
    assert "1 écart" in caplog.text
    ecart, = crm.audit_reparations(tmp_path)["ecarts"]
    assert ecart["id"] == article["id"]
    assert (ecart["ecart_cts"], ecart["pieces_cts"]) == (-1, 2500)
    assert path.read_bytes() == avant


def test_http_et_comptabilite(tmp_path, article):
    srv, fil = _demarrer_serveur(tmp_path)
    route = "/api/stock/corriger-reparation"
    audit = "/api/stock/audit-reparations"
    try:
        code, resultat = _req(srv, "GET", audit)
        assert code == 200 and resultat == crm.audit_reparations(tmp_path)
        data = demande(tmp_path)
        for champ in (dict(confirmer=1), dict(id=True), dict(pieces_cts=True)):
            assert _req(srv, "POST", route, dict(data, **champ))[0] == 400
        assert _req(srv, "POST", route, dict(data, pieces_cts=0))[0] == 409
        code, reponse = _req(srv, "POST", route, data)
        assert code == 200 and reponse["corrige"] is True
        assert _req(srv, "POST", route, data)[1]["corrige"] is False
        assert _req(srv, "GET", audit) == (200, {"nombre": 0, "ecarts": []})
    finally:
        srv.shutdown()
        srv.server_close()
        fil.join(timeout=3)
    with crm.database(tmp_path) as db:
        lignes = db.execute("SELECT deal_id, avant_cts, apres_cts FROM journal_corrections_reparations").fetchall()
        assert list(map(tuple, lignes)) == [(article["id"], 2501, 2500)]
    fiche, = crm.lister_inventaire(tmp_path)
    assert fiche["version"] == (article["version"] or 0) + 1
    assert fiche["vendu_at"] == article["vendu_at"]
    profit = 18000 - 10000 - 250 - 2500
    assert crm.marge_realisee_cts(fiche) == profit
    assert compta_export._totaux(compta_export._lignes(tmp_path))["profit"] == profit
    fisc = fiscalite_resell.calculer_fiscalite(root=tmp_path, periode="tout")
    assert fisc["benefice_net_net_cts"] == profit - fisc["total_urssaf_cts"]


@pytest.mark.parametrize("sql", [
    "UPDATE inventaire SET titre='Nouvelle fiche'",
    "UPDATE pieces_posees SET cout_cts=cout_cts+1",
    "DELETE FROM pieces_posees",
])
def test_ecriture_concurrente_refusee(tmp_path, article, sql):
    data = demande(tmp_path)
    with crm.database(tmp_path) as db:
        db.execute(sql)
    with pytest.raises(ValueError) as err:
        crm.corriger_reparation(tmp_path, data)
    assert err.value.code_http == 409
    assert crm.lister_inventaire(tmp_path)[0]["cout_reparation_cts"] == 2501


def test_annulation_si_journal_indisponible(tmp_path, article):
    data = demande(tmp_path)
    with crm.database(tmp_path) as db:
        db.execute("CREATE TABLE journal_corrections_reparations(incompatible INTEGER)")
    with pytest.raises(sqlite3.OperationalError):
        crm.corriger_reparation(tmp_path, data)
    assert demande(tmp_path) == data
