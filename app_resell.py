"""Fenêtre Windows du service V1 en simulation."""
from contextlib import contextmanager
import ctypes
import json
import os
from pathlib import Path
import shutil
import socket
import tomllib
import subprocess
import sys
import time
import tempfile
import urllib.request

URL = "http://127.0.0.1:47832"
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def projet_valide(base):
    return all((base / name).is_file() for name in ("resell_v1.py", "config.toml"))


def resoudre_base(lanceur=None):
    """Le dossier explicite est prioritaire et ne doit jamais être ignoré."""
    emplacement = lanceur or (sys.executable if getattr(sys, "frozen", False) else __file__)
    dossier = Path(emplacement).resolve().parent
    force = os.environ.get("RESELL_APP_BASE")
    if force:
        candidats = [Path(force).expanduser().resolve()]
    else:
        candidats = [dossier]
        if dossier.name.casefold() == "dist":
            candidats.append(dossier.parent)
        candidats += [dossier.parent / "Resell-V1.0", Path.home() / "Documents" / "Resell-V1.0"]
    for base in candidats:
        if projet_valide(base):
            return base
    raise RuntimeError("Projet Resell introuvable. Vérifiez resell_v1.py et config.toml "
                       "dans " + str(candidats[0]) + " ou définissez RESELL_APP_BASE.")


def raccourci_bureau(exe):
    """Utilise le Bureau Windows réel, y compris si celui-ci est redirigé."""
    commande = r"""
$ErrorActionPreference = 'Stop'
$bureau = [Environment]::GetFolderPath('DesktopDirectory')
if (-not $bureau) { throw 'Bureau inaccessible' }
$lien = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $bureau 'Resell.lnk'))
$lien.TargetPath = $env:RESELL_CIBLE
$lien.WorkingDirectory = Split-Path -LiteralPath $env:RESELL_CIBLE
$lien.Arguments = ''
$lien.IconLocation = $env:RESELL_CIBLE + ',0'
$lien.Description = 'Resell CRM'
$lien.Save()
"""
    subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", commande],
                   env=dict(os.environ, RESELL_CIBLE=str(exe)), check=True)


def installer():
    """Copie le binaire compilé dans la V1 existante, sans lancer le CRM."""
    source = Path(__file__).resolve().parent / "dist" / "Resell.exe"
    projet = source.parent.parent
    if os.environ.get("RESELL_APP_BASE"):
        base = resoudre_base(source)
    else:
        bases = (projet.parent / "Resell-V1.0", Path.home() / "Documents" / "Resell-V1.0")
        base = next((p for p in bases if projet_valide(p)), None)
        if base is None:
            raise RuntimeError("Resell-V1.0 introuvable. Définissez RESELL_APP_BASE.")
    if not source.is_file() or source.stat().st_size == 0:
        raise RuntimeError("Compilation manquante ou vide.")
    destination = base / "Resell.exe"
    with tempfile.NamedTemporaryFile(dir=base, prefix=".Resell-", delete=False) as fichier:
        temporaire = Path(fichier.name)
    try:
        shutil.copyfile(source, temporaire)
        temporaire.replace(destination)
    except PermissionError as exc:
        raise RuntimeError("Fermez Resell.exe et vérifiez les droits sur le dossier V1.") from exc
    finally:
        temporaire.unlink(missing_ok=True)
    raccourci_bureau(destination)
    print("Resell installé sur le Bureau. Application :", destination)


@contextmanager
def instance_unique():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel.CreateMutexW(None, False, r"Local\Resell-CRM-47832")
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


def demarrer(base, local):
    port = int(URL.rsplit(":", 1)[1])
    with socket.socket() as test:
        exclusif = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)  # Windows seulement
        if exclusif is not None:
            test.setsockopt(socket.SOL_SOCKET, exclusif, 1)
        try:
            test.bind(("127.0.0.1", port))
        except OSError:
            raise RuntimeError(f"Port {port} déjà occupé par une autre instance. "
                               "Fermez le service existant puis relancez Resell.") from None
    if (base / "simulation" / "reel-actif").exists():
        raise RuntimeError("Mode réel actif. Démarrage refusé.")
    frozen = getattr(sys, "frozen", False)
    python = shutil.which("python.exe") if frozen else sys.executable
    if not python or not (base / "resell_v1.py").is_file():
        raise RuntimeError("Python ou resell_v1.py introuvable. Vérifiez l’installation.")
    env = os.environ.copy()
    for key in ("RESELL_REEL_V1", "PYTHONPATH", "PYTHONHOME"):
        env.pop(key, None)
    # Ne pas charger les DLL de PyInstaller dans le Python du projet.
    if frozen:
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    try:
        args = [python, "-X", "utf8", "resell_v1.py", "service"]
        if local:
            args.append("--local")
        return subprocess.Popen(args, cwd=base, env=env, creationflags=subprocess.CREATE_NO_WINDOW,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
    finally:
        if frozen:
            ctypes.windll.kernel32.SetDllDirectoryW(sys._MEIPASS)


def proprietaire(root, process):
    try:
        info = json.loads((root / "services-v1.json").read_text("utf8"))
        return info.get("pid") == process.pid
    except (OSError, ValueError):
        return False


def attendre(root, process):
    limite = time.monotonic() + 80
    while time.monotonic() < limite:
        if process.poll() is not None:
            raise RuntimeError("Service V1 interrompu. Vérifiez les dépendances et le port 47832.")
        if proprietaire(root, process):
            try:
                with HTTP.open(URL + "/etat/1", timeout=2) as response:
                    etat = json.load(response)
                if etat.get("dry") is not True:
                    raise RuntimeError("Simulation non confirmée.")
                if etat.get("alive"):
                    return
            except (OSError, ValueError):
                pass
        time.sleep(.25)
    raise RuntimeError("Délai de démarrage du CRM dépassé.")


def arreter(root, process):
    if process.poll() is not None:
        return
    # Ici et pas en tête : l'installateur lance ce fichier sans les autres modules.
    from journal_arret import noter_arret

    if proprietaire(root, process):
        try:
            request = urllib.request.Request(URL + "/stop", b"{}", {
                "Origin": URL, "Content-Type": "application/json"})
            with HTTP.open(request, timeout=3) as response:
                if not json.load(response).get("stop"):
                    noter_arret(root, "fermeture de l'application, route /stop sans effet")
                    (root / "STOP").touch()
        except (OSError, ValueError) as exc:
            noter_arret(root, f"fermeture de l'application, CRM injoignable ({type(exc).__name__})")
            (root / "STOP").touch()
    try:
        process.wait(timeout=45)
    except subprocess.TimeoutExpired:
        raise RuntimeError("Arrêt V1 non confirmé. Vérifiez Statut-Resell.bat.") from None


def fenetre(essai):
    import webview
    window = webview.create_window("Resell", URL, width=1280, height=850, min_size=(800, 540))
    if essai:
        def fermer():
            time.sleep(3)
            window.destroy()
        window.events.loaded += fermer
    webview.start(gui="edgechromium")


def lancer(base, local=False, essai=False):
    with instance_unique() as unique:
        if not unique:
            raise RuntimeError("Resell est déjà ouvert. Revenez à la fenêtre existante.")
        root = base / "simulation"
        process = demarrer(base, local or essai)
        try:
            attendre(root, process)
            fenetre(essai)
        finally:
            arreter(root, process)


def main():
    global URL
    base = None
    try:
        base = resoudre_base()
        port = int(tomllib.loads((base / "config.toml").read_text("utf-8-sig")).get("port", 47832))
        URL = f"http://127.0.0.1:{port}"
        lancer(base, "--local" in sys.argv, "--test-local" in sys.argv)
    except Exception as exc:
        if "--test-local" in sys.argv and base is not None:
            (base / "test-local.log").write_text(repr(exc), encoding="utf8")
        else:
            ctypes.windll.user32.MessageBoxW(None, str(exc), "Resell", 16)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
