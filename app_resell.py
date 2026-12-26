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
import urllib.request

URL = "http://127.0.0.1:47832"
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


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
        test.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            test.bind(("127.0.0.1", port))
        except OSError:
            raise RuntimeError(f"Port {port} déjà occupé par une autre instance. "
                               "Fermez-la ou utilisez un autre dossier/port.") from None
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
    if proprietaire(root, process):
        try:
            request = urllib.request.Request(URL + "/stop", b"{}", {
                "Origin": URL, "Content-Type": "application/json"})
            with HTTP.open(request, timeout=3) as response:
                if not json.load(response).get("stop"):
                    (root / "STOP").touch()
        except (OSError, ValueError):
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
            return
        root = base / "simulation"
        process = demarrer(base, local or essai)
        try:
            attendre(root, process)
            fenetre(essai)
        finally:
            arreter(root, process)


if __name__ == "__main__":
    # RESELL_APP_BASE : autre dossier projet (ex. copie de test avec données temporaires).
    base = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
    if base.name.lower() == "dist":
        base = base.parent
    if os.environ.get("RESELL_APP_BASE"):
        base = Path(os.environ["RESELL_APP_BASE"]).resolve()
    try:
        port = int(tomllib.loads((base / "config.toml").read_text("utf-8-sig")).get("port", 47832))
    except (OSError, ValueError):
        port = 47832
    globals()["URL"] = f"http://127.0.0.1:{port}"
    try:
        lancer(base, "--local" in sys.argv, "--test-local" in sys.argv)
    except Exception as exc:
        if "--test-local" in sys.argv:
            (base / "test-local.log").write_text(repr(exc), encoding="utf8")
        else:
            ctypes.windll.user32.MessageBoxW(None, str(exc), "Resell", 16)
        sys.exit(1)
