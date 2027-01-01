from pathlib import Path
import socket
import sys
from unittest.mock import Mock

import pytest

import app_resell as app


def projet(base):
    base.mkdir(parents=True, exist_ok=True)
    (base / "resell_v1.py").write_text("# simulation")
    (base / "config.toml").write_text("dry_run = true")
    return base


@pytest.fixture
def maison(monkeypatch, tmp_path):
    monkeypatch.delenv("RESELL_APP_BASE", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    return tmp_path


def test_resolution_exe_et_dist(maison, monkeypatch):
    base = projet(maison / "Resell-V1.0")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(base / "Resell.exe"))
    assert app.resoudre_base() == base
    assert app.resoudre_base(base / "dist" / "Resell.exe") == base
    assert app.resoudre_base(maison / "outils" / "Resell.exe") == base


def test_priorite_et_refus_si_dossier_force_invalide(maison, monkeypatch):
    exe = projet(maison / "V1") / "Resell.exe"
    test = projet(maison / "copie isolée")
    monkeypatch.setenv("RESELL_APP_BASE", str(test))
    assert app.resoudre_base(exe) == test
    monkeypatch.setenv("RESELL_APP_BASE", str(maison / "absent"))
    with pytest.raises(RuntimeError, match="introuvable"):
        app.resoudre_base(exe)


@pytest.mark.parametrize("hors_windows", [False, True])
def test_port_occupe_affiche_erreur_sans_demarrer(maison, monkeypatch, hors_windows):
    if hors_windows:
        monkeypatch.delattr(socket, "SO_EXCLUSIVEADDRUSE", raising=False)
    base = projet(maison / "essai")
    monkeypatch.setattr(app, "__file__", str(base / "app_resell.py"))
    monkeypatch.setattr(app, "URL", app.URL)
    monkeypatch.setattr(sys, "argv", ["Resell.exe"])
    from contextlib import nullcontext
    monkeypatch.setattr(app, "instance_unique", lambda: nullcontext(True))
    lancement = Mock()
    monkeypatch.setattr(app.subprocess, "Popen", lancement)
    win = Mock()
    monkeypatch.setattr(app.ctypes, "windll", win, raising=False)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        port = sock.getsockname()[1]
        (base / "config.toml").write_text(f"port = {port}")
        assert app.main() == 1
        assert f"Port {port} déjà occupé" in win.user32.MessageBoxW.call_args.args[1]
    lancement.assert_not_called()


def test_deux_installations_sans_lancer_ni_modifier_la_configuration(maison, monkeypatch):
    cible = projet(maison / "Resell-V1.0")
    source = projet(maison / "source & essais")
    monkeypatch.setattr(app, "__file__", str(source / "app_resell.py"))
    dist = source / "dist"
    dist.mkdir()
    faux = Mock()
    monkeypatch.setattr(app.subprocess, "run", faux)
    for contenu in (b"premier", b"mise a jour"):
        (dist / "Resell.exe").write_bytes(contenu)
        app.installer()
        assert (cible / "Resell.exe").read_bytes() == contenu
        assert faux.call_args.kwargs["env"]["RESELL_CIBLE"] == str(cible / "Resell.exe")
        assert "Resell.lnk" in faux.call_args.args[0][-1]
        assert "DesktopDirectory" in faux.call_args.args[0][-1]
    assert faux.call_count == 2
    assert (cible / "config.toml").read_text() == "dry_run = true"
    assert not list(cible.glob(".Resell-*"))
    assert app.resoudre_base(cible / "Resell.exe") == cible


def test_echec_copie_preserve_existant(maison, monkeypatch):
    cible = projet(maison / "Resell-V1.0")
    dist = maison / "source" / "dist"
    dist.mkdir(parents=True)
    (dist / "Resell.exe").write_bytes(b"nouveau")
    (cible / "Resell.exe").write_bytes(b"ancien")
    monkeypatch.setattr(app, "__file__", str(dist.parent / "app_resell.py"))
    monkeypatch.setattr(app.shutil, "copyfile", Mock(side_effect=PermissionError))
    lien = Mock()
    monkeypatch.setattr(app, "raccourci_bureau", lien)
    with pytest.raises(RuntimeError, match="Fermez Resell"):
        app.installer()
    assert (cible / "Resell.exe").read_bytes() == b"ancien"
    assert not list(cible.glob(".Resell-*"))
    lien.assert_not_called()


@pytest.mark.skipif(sys.platform != "win32", reason="Batch Windows")
def test_installateur_batch_deux_passages(maison, monkeypatch):
    """Le vrai .bat et le lanceur s'exécutent avec compilation et Bureau fictifs."""
    import os
    import shutil
    import subprocess

    root = Path(app.__file__).parent
    source = maison / "code du projet"
    source.mkdir()
    cible = projet(maison / "Resell-V1.0")
    for fichier in ("Installer-Resell.bat", "app_resell.py"):
        shutil.copyfile(root / fichier, source / fichier)
    (source / "build_exe.bat").write_text(
        '@echo off\nif not exist dist mkdir dist\necho fictif>dist\\Resell.exe\nexit /b 0\n',
        encoding="ascii",
    )
    # La copie de test ne peut jamais appeler le Bureau Windows.
    (source / "app_resell.py").write_text(
        (source / 'app_resell.py').read_text(encoding='utf-8').replace('subprocess.run([', 'simuler([') + '\nimport pathlib\n'
        'def simuler(args, **kw):\n'
        '    assert args[0] == "powershell.exe"\n'
        '    pathlib.Path("bureau.simule").write_text(kw["env"]["RESELL_CIBLE"], encoding="utf-8")\n'
        , encoding="utf-8")
    env = dict(os.environ, PYTHONPATH=str(source), RESELL_APP_BASE=str(cible))
    for _ in range(2):
        subprocess.run(["cmd.exe", "/d", "/c", "Installer-Resell.bat"], cwd=source,
                       env=env, stdin=subprocess.DEVNULL, check=True, timeout=30)
        assert (cible / "Resell.exe").read_text().strip() == "fictif"
        assert (source / "bureau.simule").read_text(encoding="utf-8") == str(cible / "Resell.exe")
