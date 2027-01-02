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
        (dossier / "ram.sqlite").write_bytes(b"sqlite")
    if stop:
        (tmp_path / "STOP").write_text("", encoding="utf-8")
    return tmp_path


def test_tout_conforme(tmp_path, capsys):
    assert V.main(["--root", str(_racine(tmp_path))]) == 0
    sortie = capsys.readouterr().out
    assert sortie.count("OK  ") == 8
    assert "STOP : absent" in sortie
    assert "autopilote : désarmé" in sortie
    assert "Bilan : OK" in sortie


def test_photos_coupees_et_budget(tmp_path, capsys):
    racine = _racine(tmp_path)
    assert V.main(["--root", str(racine)]) == 0
    assert "OK  photos : coupées ; budget 4 par annonce, 40/h, 200/jour" in capsys.readouterr().out
    (racine / "reglages.json").write_text('{"avis_photos_active": true}', encoding="utf-8")
    assert V.main(["--root", str(racine)]) == 1
    assert "KO  photos : activées" in capsys.readouterr().out
    (racine / "reglages.json").unlink()
    (racine / "photos_vinted.py").write_text("PHOTOS_ANNONCE_MAX = 4\nPHOTOS_HEURE_MAX = 400\nPHOTOS_JOUR_MAX = 200\n", encoding="utf-8")
    assert V.main(["--root", str(racine)]) == 1
    assert "KO  photos : attendues" in capsys.readouterr().out


def test_stop_present_reste_ok(tmp_path, capsys):
    assert V.main(["--root", str(_racine(tmp_path, stop=True))]) == 0
    assert "STOP : présent : racine" in capsys.readouterr().out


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


QUOTAS = """\
PAGES_HEURE_MAX = 60
PAGES_JOUR_MAX = 600
NUIT = (23, 0, 1, 2, 3, 4, 5, 6)
"""


def test_quotas_lus_dans_le_dossier_verifie(tmp_path, capsys):
    root = _racine(tmp_path)
    (root / "scraper_vinted.py").write_text(
        "PAGES_HEURE_MAX = 12\nPAGES_JOUR_MAX = 600\nNUIT = (23, 0, 1, 2, 3, 4, 5, 6)\n",
        encoding="utf-8",
    )
    assert V.main(["--root", str(root)]) == 1
    assert "KO  quotas" in capsys.readouterr().out


def test_quotas_tolerent_les_espaces(tmp_path, capsys):
    root = _racine(tmp_path)
    (root / "scraper_vinted.py").write_text(
        "PAGES_HEURE_MAX  =  60  # plafond\n"
        "PAGES_JOUR_MAX=600\n"
        "NUIT = ( 23, 0, 1, 2, 3, 4, 5, 6 )\n",
        encoding="utf-8",
    )
    assert V.main(["--root", str(root)]) == 0
    assert "OK  quotas" in capsys.readouterr().out


def test_quotas_fichier_illisible(tmp_path, capsys):
    root = _racine(tmp_path)
    (root / "scraper_vinted.py").mkdir()
    assert V.main(["--root", str(root)]) == 1
    sortie = capsys.readouterr().out
    assert "KO  quotas : scraper_vinted.py illisible" in sortie
    assert "Bilan : KO" in sortie


def test_historique_stop_seul_est_ko(tmp_path, capsys):
    root = _racine(tmp_path, historique=False)
    dossier = root / "simulation"
    dossier.mkdir()
    (dossier / "STOP").write_text("", encoding="utf-8")
    assert V.main(["--root", str(root)]) == 1
    sortie = capsys.readouterr().out
    assert "KO  historique : crm.sqlite et ram.sqlite absents ou vides" in sortie
    assert "STOP : présent : simulation" in sortie


def test_historique_fichier_vide_est_ko(tmp_path, capsys):
    root = _racine(tmp_path)
    (root / "simulation" / "crm.sqlite").write_bytes(b"")
    assert V.main(["--root", str(root)]) == 1
    assert "KO  historique : crm.sqlite absent ou vide" in capsys.readouterr().out


def test_stop_simulation_et_local(tmp_path, capsys):
    root = _racine(tmp_path)
    (root / "simulation" / "STOP").write_text("", encoding="utf-8")
    (root / "local").mkdir()
    (root / "local" / "STOP").write_text("", encoding="utf-8")
    assert V.main(["--root", str(root)]) == 0
    assert "STOP : présent : simulation, local" in capsys.readouterr().out


def test_autopilote_arme_est_ko(tmp_path, capsys):
    root = _racine(tmp_path)
    (root / "local").mkdir()
    (root / "local" / "autopilote.json").write_text(
        '{"arme": true, "confirme": true}', encoding="utf-8"
    )
    assert V.main(["--root", str(root)]) == 1
    assert "KO  autopilote" in capsys.readouterr().out


def test_autopilote_une_seule_cle_reste_ok(tmp_path, capsys):
    root = _racine(tmp_path)
    (root / "simulation" / "autopilote.json").write_text(
        '{"arme": true, "confirme": false}', encoding="utf-8"
    )
    assert V.main(["--root", str(root)]) == 0
    assert "OK  autopilote : désarmé" in capsys.readouterr().out


def test_autopilote_json_sans_objet_est_ko(tmp_path, capsys):
    root = _racine(tmp_path)
    (root / "simulation" / "autopilote.json").write_text("[]", encoding="utf-8")
    assert V.main(["--root", str(root)]) == 1
    sortie = capsys.readouterr().out
    assert "KO  autopilote : illisible" in sortie
    assert "Traceback" not in sortie


def test_autopilote_illisible_est_ko(tmp_path, capsys):
    root = _racine(tmp_path)
    (root / "simulation" / "autopilote.json").write_text("{", encoding="utf-8")
    assert V.main(["--root", str(root)]) == 1
    sortie = capsys.readouterr().out
    assert "KO  autopilote : illisible" in sortie
    assert "Traceback" not in sortie


def test_autocop_absent_reste_ko(tmp_path, capsys):
    root = _racine(tmp_path, config='dry_run = true\nniches_actives = ["ddr5", "iphone"]\n')
    (root / "scraper_vinted.py").write_text(QUOTAS, encoding="utf-8")
    assert V.main(["--root", str(root)]) == 1
    assert "KO  autocop" in capsys.readouterr().out
