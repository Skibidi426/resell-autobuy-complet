"""Relance le service Discord et CRM en un double-clic (service.bat) : sauvegarde, arrêt de l'ancien, démarrage, vérification.

Ce service crée des brouillons, analyse tes captures et ouvre le CRM. Il ne lit pas Vinted et n'achète rien.
Le bot de surveillance, lui, se lance avec lancer.bat."""

import ctypes
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import crm_local
import sauvegarde

ICI = Path(__file__).resolve().parent
NOM = "discord_brouillons_seuls.py"
SANS_FENETRE = getattr(subprocess, "CREATE_NO_WINDOW", 0)
DETACHE = SANS_FENETRE | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)


def programme(pid):
    """Commande du programme portant ce numéro, vide s'il est terminé."""
    r = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", f"(Get-CimInstance Win32_Process -Filter 'ProcessId={int(pid)}').CommandLine"],
        capture_output=True, encoding="utf-8", errors="replace", creationflags=SANS_FENETRE, timeout=60,
    )
    return r.stdout.strip()


def script_lance(commande):
    """Script Python que cette commande exécute, None si ce n'est pas Python. Un nom cité en argument ne compte pas."""
    nombre = ctypes.c_int()
    decouper = ctypes.windll.shell32.CommandLineToArgvW
    decouper.argtypes, decouper.restype = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_int)], ctypes.POINTER(ctypes.c_wchar_p)
    if not commande.strip() or not (mots := decouper(commande, ctypes.byref(nombre))):
        return None
    programme_, *suite = [mots[i] for i in range(nombre.value)]
    ctypes.windll.kernel32.LocalFree(mots)
    if not re.fullmatch(r"pythonw?[\d.]*(?:\.exe)?", Path(programme_).name, re.I):
        return None
    while suite and suite[0].startswith("-"):
        option = suite.pop(0)
        if option in ("-c", "-m"):
            return None
        if option in ("-X", "-W") and suite:
            suite.pop(0)
    return Path(suite[0]) if suite else None


def arreter_ancien(dossier):
    """Arrête seulement ce service. Un autre programme, même Python, n'est jamais touché."""
    fichier = dossier / "bot.pid"
    numero = fichier.read_text().strip() if fichier.exists() else ""
    commande = programme(numero) if re.fullmatch(r"\d+", numero) else ""
    script = script_lance(commande)
    # Lancé sans chemin complet, il vient de ce dossier : c'est lui qui y a écrit son numéro.
    if not script or os.path.normcase(os.path.realpath(dossier / script.parent)) != os.path.normcase(os.path.realpath(dossier)):
        return False  # déjà arrêté, numéro repris par un autre programme, ou autre installation
    if script.name.lower() == "bot.py":
        raise RuntimeError("Le bot de surveillance tourne. Arrête-le avec arreter.bat, puis recommence.")
    if script.name.lower() != NOM:
        return False
    subprocess.run(["taskkill", "/F", "/PID", numero], capture_output=True, creationflags=SANS_FENETRE, timeout=60)
    for _ in range(40):
        if not programme(numero):
            fichier.unlink(missing_ok=True)
            return True
        time.sleep(0.25)
    raise RuntimeError("L’ancien service ne s’arrête pas. Redémarre le PC, puis recommence.")


def contrat(url):
    """Version du CRM qui répond, None si personne ne répond."""
    try:
        with urllib.request.urlopen(url + "/donnees", timeout=20) as r:
            return json.load(r).get("contrat", 0)
    except (OSError, ValueError):
        return None


def lancer(dossier, url, attendu, patience=90):
    journal = dossier / NOM.replace(".py", ".log")
    debut = journal.stat().st_size if journal.exists() else 0
    python = Path(sys.executable).with_name("pythonw.exe")
    p = subprocess.Popen(
        [str(python if python.exists() else sys.executable), "-X", "utf8", str(dossier / NOM)], cwd=dossier,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=DETACHE, close_fds=True,
    )
    fin = time.monotonic() + patience
    crm = False
    while time.monotonic() < fin:
        nouveau = journal.read_bytes()[debut:].decode("utf-8", "replace") if journal.exists() else ""
        crm = crm or contrat(url) == attendu
        if crm and "PRÊT" in nouveau:
            return True, ""
        if p.poll() is not None:
            break
        time.sleep(0.5)
    fautes = [x for x in nouveau.splitlines() if " ERROR " in x or re.match(r"[\w.]+(?:Error|Exception|Failure)\b", x)]
    return crm, (fautes or ["Discord n’a pas confirmé la connexion."])[-1][:300]


def main(dossier=ICI, url=crm_local.URL):
    print("1/3  Sauvegarde de la base…", flush=True)
    try:
        print("     " + sauvegarde.sauvegarder("avant redemarrage").name, flush=True)
    except (OSError, sqlite3.Error, sauvegarde.Abimee) as e:
        raise RuntimeError(f"la sauvegarde a échoué ({e}). Rien n’a été arrêté ni modifié.") from e
    print("2/3  Arrêt de l’ancien service…", flush=True)
    print("     Arrêté." if arreter_ancien(dossier) else "     Il ne tournait pas.", flush=True)
    print("3/3  Démarrage…", flush=True)
    crm, souci = lancer(dossier, url, crm_local.CONTRAT)
    if not souci:
        print(f"\nTout est prêt.\nCRM : {url}\nDiscord : salons création-annonce et expert-ia.")
        return 0
    print(f"\nLe CRM fonctionne ({url}), mais pas Discord :" if crm else "\nLe service n’a pas démarré :")
    print("  " + souci + f"\nDétails dans {NOM.replace('.py', '.log')}.")
    return 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        sys.exit(main())
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        sys.exit(f"\nArrêt : {e}")
