"""verifier_reprise.py : lecture seule, OK ou KO par point."""
from pathlib import Path

import verifier_reprise as V

CONFIG = """\
dry_run = true
autocop = false
niches_actives = ["ddr5", "iphone"]
"""


def _racine(tmp_path, config=CONFIG, historique=True, stop=False):
    (tmp_path / "config.toml").write_text(config, encoding="utf-8")
    if historique:
        dossier = tmp_path / "simulation"
        dossier.mkdir()
        (dossier / "crm.sqlite").write_bytes(b"sqlite")
    if stop:
        (tmp_path / "STOP").write_text("", encoding="utf-8")
    return tmp_path


def test_tout_conforme(tmp_path, capsys):
    assert V.main(["--root", str(_racine(tmp_path))]) == 0
    sortie = capsys.readouterr().out
    assert sortie.count("OK  ") == 6
    assert "STOP : absent" in sortie
    assert "Bilan : OK" in sortie


def test_stop_present_reste_ok(tmp_path, capsys):
    assert V.main(["--root", str(_racine(tmp_path, stop=True))]) == 0
    assert "STOP : présent" in capsys.readouterr().out


def test_ecarts_affiches_ko(tmp_path, capsys):
    cfg = "dry_run = false\nautocop = true\nniches_actives = [\"ddr5\"]\n"
    assert V.main(["--root", str(_racine(tmp_path, config=cfg, historique=False))]) == 1
    sortie = capsys.readouterr().out
    assert "KO  dry_run" in sortie
    assert "KO  autocop" in sortie
    assert "KO  niches" in sortie
    assert "KO  historique" in sortie
    assert "Bilan : KO" in sortie


def test_lecture_seule(tmp_path):
    root = _racine(tmp_path)
    avant = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    V.verifier(root)
    apres = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert avant == apres
    assert not (root / "reglages.json").exists()
