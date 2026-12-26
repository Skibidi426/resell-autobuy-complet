"""Lanceur facultatif, à utiliser à la place du lancement ordinaire."""
import http.client
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time

from watchdog_resell import delai_redemarrage, noter_redemarrage


def alerter(message):
    print(message, flush=True)
    adresse = os.getenv("RESELL_ALERTE_DISCORD", "")
    if not re.fullmatch(r"https://discord\.com/api/webhooks/\d+/[A-Za-z0-9._-]+", adresse):
        return False
    connexion = http.client.HTTPSConnection("discord.com", timeout=5)
    try:
        connexion.request("POST", adresse.removeprefix("https://discord.com"),
                          json.dumps({"content": message, "allowed_mentions": {"parse": []}}),
                          {"Content-Type": "application/json"})
        return 200 <= connexion.getresponse().status < 300
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connexion.close()


def surveiller(root, cfg, lancer, notifier=alerter, attendre=time.sleep):
    def suspendu():
        return any((root / nom).exists() for nom in ("STOP", "PAUSE"))

    echecs = 0
    while not suspendu():
        debut = time.monotonic()
        try:
            code = lancer()
        except OSError:
            code = 1
        if code == 0 or suspendu():
            return code
        if time.monotonic() - debut >= 900:
            echecs = 0
        if echecs >= 5:
            notifier("Resell arrêté après cinq relances. Vérification manuelle nécessaire.")
            return code
        delai = int(delai_redemarrage(echecs))
        notifier(f"Resell interrompu. Relance {echecs + 1}/5 prévue dans {delai} s.")
        for _ in range(delai):
            attendre(1)
            if suspendu():
                return code
        noter_redemarrage(root, cfg, tentatives=echecs)
        echecs += 1
    return 0


def principal():
    from searcher import config

    base = Path(__file__).resolve().parent
    cfg = config()
    root = base / ("simulation" if cfg["dry_run"] else "local")
    if not cfg["dry_run"] and sys.argv[1:] != ["--mode-reel"]:
        raise SystemExit("Mode réel non confirmé. Surveillance arrêtée.")

    def lancer():
        actuel = config()
        if actuel["dry_run"] != cfg["dry_run"] or actuel["port"] != cfg["port"]:
            alerter("Mode ou port modifié. Reprise manuelle nécessaire.")
            return 0
        with socket.socket() as test:
            test.settimeout(1)
            if test.connect_ex(("127.0.0.1", cfg["port"])) == 0:
                alerter("Port CRM déjà occupé. Aucune nouvelle instance lancée.")
                return 0
        if (root / "STOP").exists() or (root / "PAUSE").exists():
            return 0
        return subprocess.run([sys.executable, "-X", "utf8", "connecter.py"], cwd=base,
                              stdin=subprocess.DEVNULL, check=False).returncode

    return surveiller(root, cfg, lancer)


if __name__ == "__main__":
    try:
        raise SystemExit(principal())
    except KeyboardInterrupt:
        raise SystemExit(130)
