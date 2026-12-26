"""OPC-02 : diagnostic et statut V1 en lecture seule, avec ports et bases simulés."""
import json
import socket
import sys

import pytest

import reglages
import resell_v1 as v1
import searcher


def test_port_en_ecoute_local():
    with socket.socket() as serveur:
        serveur.bind(("127.0.0.1", 0))
        serveur.listen(1)
        port = serveur.getsockname()[1]
        assert v1.port_en_ecoute(port) is True
    assert v1.port_en_ecoute(port) is False


def test_file_discord_en_attente(tmp_path):
    assert v1.file_discord_en_attente(tmp_path) == 0
    chemin = tmp_path / "alertes_vinted.jsonl"
    chemin.write_text(
        "\n".join([
            "",
            "pas du json",
            json.dumps([1, 2]),
            json.dumps({"id": "a", "texte": "A"}),
            json.dumps({"id": "a", "texte": "doublon"}),
            json.dumps({"id": "b", "texte": "B"}),
            json.dumps({}),
        ]),
        encoding="utf-8",
    )
    assert v1.file_discord_en_attente(tmp_path) == 2


def test_executable_resell(tmp_path):
    assert v1.executable_resell(tmp_path) is None
    (tmp_path / "Resell.exe").write_bytes(b"")
    assert v1.executable_resell(tmp_path) == "Resell.exe"
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist" / "Resell.exe").write_bytes(b"")
    assert v1.executable_resell(tmp_path) == str(tmp_path.joinpath("dist", "Resell.exe").relative_to(tmp_path))


def test_lignes_diagnostic_complet(tmp_path, monkeypatch):
    monkeypatch.setenv("RESELL_SIMULATION_V1", "1")
    root = tmp_path / "simulation"
    root.mkdir()
    base = tmp_path
    (base / "dist").mkdir()
    (base / "dist" / "Resell.exe").write_bytes(b"")
    cfg = dict(searcher.config(), dry_run=True, leboncoin_actif=True, port=47832)
    lignes = v1.lignes_diagnostic(cfg, root, base, ecoute=True)
    assert len(lignes) == 5
    assert lignes[0] == "CRM : port 47832 en écoute"
    assert "Mode simulation : oui" in lignes[1] and "dry_run : oui" in lignes[1]
    assert "actif" in lignes[2] and "aucune" in lignes[2]
    assert lignes[3] == "File Discord : 0 élément(s) en attente"
    assert "présent" in lignes[4] and "Resell.exe" in lignes[4]
    assert all("\n" not in ligne for ligne in lignes)


@pytest.mark.parametrize("etat, attendu", [
    ({"arret": 1}, "en pause"),
    ({"validation_requise": 1, "derniere_validation_ts": 1700000000}, "validation requise"),
])
def test_lignes_diagnostic_leboncoin_etat(tmp_path, monkeypatch, etat, attendu):
    import leboncoin_searcher as L

    monkeypatch.setenv("RESELL_SIMULATION_V1", "1")
    root = tmp_path / "simulation"
    root.mkdir()
    L.maj_etat(root, **etat)
    cfg = dict(searcher.config(), dry_run=True, leboncoin_actif=True, port=47832)
    lignes = v1.lignes_diagnostic(cfg, root, tmp_path, ecoute=False)
    assert lignes[0] == "CRM : port 47832 non en écoute"
    assert attendu in lignes[2]
    if "derniere_validation_ts" in etat:
        assert "dernière validation :" in lignes[2] and "aucune" not in lignes[2]
    assert "absent" in lignes[4]


def test_lignes_diagnostic_sans_dry_run(tmp_path, monkeypatch):
    import leboncoin_searcher as L

    monkeypatch.delenv("RESELL_SIMULATION_V1", raising=False)
    root = tmp_path / "simulation"
    root.mkdir()
    L.maj_etat(root, validation_requise=1)
    cfg = dict(searcher.config(), dry_run=False, leboncoin_actif=False, port=47832)
    lignes = v1.lignes_diagnostic(cfg, root, tmp_path, ecoute=False)
    assert "Mode simulation : non" in lignes[1] and "dry_run : non" in lignes[1]
    assert "validation requise" in lignes[2]


def test_status_lecture_seule_sans_creation(tmp_path, monkeypatch, capsys):
    root = tmp_path / "simulation"
    monkeypatch.setenv("RESELL_SIMULATION_V1", "1")
    monkeypatch.setattr(v1, "ROOT", root)
    monkeypatch.setattr(v1, "STATE", root / "services-v1.json")
    monkeypatch.setattr(reglages, "FICHIER", tmp_path / "reglages.json")
    monkeypatch.setattr(v1, "environnement", lambda: None)
    monkeypatch.setattr(v1, "etat", lambda url: {})
    monkeypatch.setattr(v1, "port_en_ecoute", lambda port: False)
    cfg = dict(searcher.config(), dry_run=True, leboncoin_actif=False, port=47832)
    monkeypatch.setattr(searcher, "config", lambda: cfg)
    monkeypatch.setattr(sys, "argv", ["resell_v1.py", "status"])
    assert v1.main() == 1
    sortie = capsys.readouterr().out
    assert "CRM : port 47832 non en écoute" in sortie
    assert "Mode simulation : oui · dry_run : oui" in sortie
    assert "Collecte Leboncoin : en pause" in sortie
    assert "File Discord : 0 élément(s) en attente" in sortie
    assert "Exécutable Resell : absent" in sortie
    assert not root.exists() and not (tmp_path / "reglages.json").exists()
