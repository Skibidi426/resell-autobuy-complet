"""Une consultation du CRM ne doit jamais changer le mode du serveur."""
import pytest
import flux_crm


@pytest.mark.parametrize("simulation", [True, False])
def test_consultation_sans_mutation(tmp_path, monkeypatch, simulation):
    cfg = {"dry_run": simulation, "plafond_euros": "50.00"}
    avant = dict(cfg)
    monkeypatch.setattr(flux_crm.reglages, "relire",
                        lambda copie: copie.update(dry_run=not simulation, plafond_euros="30.00"))
    assert flux_crm.payload_reglages(tmp_path, cfg)["dry_run"] is simulation
    assert cfg == avant
