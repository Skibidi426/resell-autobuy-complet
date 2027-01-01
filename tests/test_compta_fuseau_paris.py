"""Les achats et les ventes sont classés par mois à l'heure de Paris."""
import csv
import io
import time
from datetime import datetime, timezone

import pytest

import compta_export
import crm


@pytest.fixture
def serveur_utc(monkeypatch):
    with monkeypatch.context() as m:
        m.setenv("TZ", "UTC")
        if hasattr(time, "tzset"):
            time.tzset()
        else:
            # Windows : simuler la conversion locale sans dépendre du fuseau de la machine.
            m.setattr(time, "localtime", time.gmtime)
        try:
            yield
        finally:
            m.undo()
            if hasattr(time, "tzset"):
                time.tzset()


def _utc(*args):
    return datetime(*args, tzinfo=timezone.utc).timestamp()


def _csv(root, mois=None):
    return list(csv.DictReader(
        io.StringIO(compta_export.export_csv(root, mois=mois).decode("utf-8-sig")),
        delimiter=";",
    ))


def _ajouter(root, achete, vendu):
    fiche = crm.ajouter_inventaire(root, dict(
        niche="ddr5", titre="Barrette DDR5", prix_achat_cts=4000,
        frais_vinted_cts=270, cout_reparation_cts=130,
        statut="vendu", prix_revente_reel_cts=10000,
    ))
    with crm.database(root) as db:
        db.execute(
            "UPDATE inventaire SET created_at=?, vendu_at=?, updated_at=? WHERE id=?",
            (achete, vendu, vendu, fiche["id"]),
        )


@pytest.mark.parametrize(
    "instant,precedent,attendu",
    [
        # 1er avril 2026, 00 h 30 à Paris (heure d'été).
        (_utc(2026, 3, 31, 22, 30), "2026-03", "2026-04"),
        # 1er janvier 2027, 00 h 30 à Paris (heure d'hiver).
        (_utc(2026, 12, 31, 23, 30), "2026-12", "2027-01"),
    ],
)
def test_achat_et_vente_a_minuit_paris_serveur_utc(tmp_path, serveur_utc, instant, precedent, attendu):
    assert time.strftime("%Y-%m", time.localtime(instant)) == precedent
    _ajouter(tmp_path, instant, instant)

    bon = _csv(tmp_path, attendu)
    assert len(bon) == 1
    assert bon[0]["mois"] == attendu
    assert bon[0]["achats_eur"] == "40.00"
    assert bon[0]["ventes_eur"] == "100.00"

    avant = _csv(tmp_path, precedent)
    assert all(l["achats_eur"] == "0.00" and l["ventes_eur"] == "0.00" for l in avant)
    assert [l["mois"] for l in _csv(tmp_path)] == [attendu]
    assert f'<td class="n">{attendu}</td><td class="n">44,00 €' in compta_export.export_html(tmp_path, attendu)
    assert "Barrette DDR5" not in compta_export.export_html(tmp_path, precedent)


def test_limites_de_mois_et_dates_absentes(serveur_utc):
    # Juste avant minuit à Paris, l'achat reste dans le mois précédent.
    assert compta_export._mois_de({"created_at": _utc(2026, 3, 31, 21, 59, 59)}) == "2026-03"
    assert compta_export._mois_de({"created_at": _utc(2026, 3, 31, 22, 0, 0)}) == "2026-04"
    assert compta_export._mois_de({}) == "—"
    for valeur in (None, "", 0, -1, "invalide"):
        assert compta_export._mois_de({"created_at": valeur}) == "—"
