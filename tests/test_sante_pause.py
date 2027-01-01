"""Pendant une pause, la santé du searcher n'est écrite qu'au début et à la reprise."""
import searcher


def test_pause_une_ecriture_puis_une_a_la_reprise(tmp_path, monkeypatch):
    notes = []
    monkeypatch.setattr(
        "crm.noter_sante",
        lambda root, composant, **k: notes.append((composant, k.get("statut"))) or True,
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


def test_nouvel_essai_de_pause_attend_cinq_secondes():
    # Première entrée en pause : tout de suite, même si le battement « ok » est récent.
    assert searcher.faut_noter_sante(True, False, False, 10.0, 9.0) is True
    # Échec : pas de nouvel essai avant 5 s.
    assert searcher.faut_noter_sante(True, False, True, 12.0, 10.0) is False
    assert searcher.faut_noter_sante(True, False, True, 15.0, 10.0) is True
    # Pause déjà signalée : plus d'écriture. Reprise : « ok » tout de suite.
    assert searcher.faut_noter_sante(True, True, False, 16.0, 10.0) is False
    assert searcher.faut_noter_sante(False, True, False, 16.0, 15.5) is True


def test_ecriture_pause_ratee_sera_retentee(tmp_path, monkeypatch):
    (tmp_path / "PAUSE").touch()

    def refuse(*_a, **_k):
        raise OSError("base occupée")

    monkeypatch.setattr("crm.noter_sante", refuse)
    assert searcher.noter_battement(tmp_path, {"source_annonces": "dossier"}, False) is False

    notes = []
    monkeypatch.setattr("crm.noter_sante", lambda root, composant, **k: notes.append(k.get("statut")) or True)
    assert searcher.noter_battement(tmp_path, {"source_annonces": "dossier"}, False) is True
    assert notes == ["pause"]
