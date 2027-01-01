"""Pendant une pause, la santé du searcher n'est écrite qu'au début et à la reprise."""
import searcher


def test_pause_une_ecriture_puis_une_a_la_reprise(tmp_path, monkeypatch):
    notes = []
    monkeypatch.setattr(
        "crm.noter_sante",
        lambda root, composant, **k: notes.append((composant, k.get("statut"))),
    )
    live = {"source_annonces": "dossier"}

    pause = searcher.noter_battement(tmp_path, live, False)
    assert pause is False and notes == [("searcher", "ok")]

    (tmp_path / "PAUSE").touch()
    pause = searcher.noter_battement(tmp_path, live, pause)
    assert pause is True and notes[-1] == ("searcher", "pause")
    for _ in range(3):
        pause = searcher.noter_battement(tmp_path, live, pause)
    assert notes == [("searcher", "ok"), ("searcher", "pause")]

    (tmp_path / "PAUSE").unlink()
    pause = searcher.noter_battement(tmp_path, live, pause)
    assert pause is False
    assert notes == [("searcher", "ok"), ("searcher", "pause"), ("searcher", "ok")]
