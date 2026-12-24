"""
Chasseur d'iPhone : bot Discord qui surveille Vinted et t'envoie les bonnes affaires.

  python bot.py              lance le bot (token Discord dans config.toml)
  python bot.py --test-scan  fait un tour sur Vinted et affiche les alertes ici, sans Discord
  python bot.py --prix       affiche les prix de revente appris

Le mode d'emploi est dans LISEZMOI.md.
"""
from __future__ import annotations

import argparse
import atexit
import logging
import os
import socket
import sys
from logging.handlers import RotatingFileHandler

from moteur import DOSSIER, Base, Scanner, charger_config, euros, texte_evaluation

FICHIER_LOG = DOSSIER / "bot.log"
FICHIER_PID = DOSSIER / "bot.pid"
PORT_VERROU = 47613  # empêche de lancer deux bots en même temps

log = logging.getLogger("chasseur")


def configurer_logs():
    fmt = logging.Formatter("%(asctime)s  %(levelname)s  %(message)s", "%d/%m %H:%M:%S")
    racine = logging.getLogger()
    racine.setLevel(logging.INFO)
    fichier = RotatingFileHandler(FICHIER_LOG, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    fichier.setFormatter(fmt)
    racine.addHandler(fichier)
    if sys.stderr is not None:  # pas de console avec pythonw
        try:
            sys.stderr.reconfigure(encoding="utf-8")
            sys.stdout.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
        console = logging.StreamHandler()
        console.setFormatter(fmt)
        racine.addHandler(console)
    logging.getLogger("discord").setLevel(logging.WARNING)
    # le bot n'utilise pas la voix : inutile d'avertir que le module voix manque
    logging.getLogger("discord.client").addFilter(lambda r: "voice will NOT be supported" not in r.getMessage())


def verrou_unique() -> socket.socket:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", PORT_VERROU))
    except OSError:
        log.error("Le bot tourne déjà. Lance arreter.bat d'abord si tu veux le relancer.")
        sys.exit(1)
    FICHIER_PID.write_text(str(os.getpid()))
    atexit.register(lambda: FICHIER_PID.unlink(missing_ok=True))
    return s


def main():
    p = argparse.ArgumentParser(description="Bot Discord qui surveille Vinted et envoie les bonnes affaires iPhone.")
    p.add_argument("--test-scan", action="store_true", help="un tour sur Vinted, alertes affichées ici, sans Discord")
    p.add_argument("--prix", action="store_true", help="affiche les prix de revente appris")
    args = p.parse_args()

    configurer_logs()
    try:
        cfg = charger_config()
    except SystemExit as e:  # pour que l'erreur soit aussi dans bot.log (pas de console avec lancer.bat)
        log.error("%s", e.code)
        raise
    base = Base(cfg)

    if args.prix:
        for m in cfg.modeles.values():
            revente, source = base.estimer_revente(m, None)
            print(f"{m.nom:18} {euros(revente):>7}  ({source})")
        return

    if args.test_scan:
        verrou = verrou_unique()
        res = Scanner(base).tour()
        for ev in res.alertes:
            print("\n" + texte_evaluation(ev))
        print(f"\n{res.nouvelles} nouvelles annonces, {res.fiches} fiches lues, {len(res.alertes)} alertes.")
        verrou.close()
        return

    if not cfg.token:
        log.error("Il manque le token du bot : colle-le dans config.toml (token_discord). Voir LISEZMOI.md.")
        sys.exit(1)
    try:
        import discord_bot
    except ImportError:
        log.error("La bibliothèque discord.py n'est pas installée : double-clique sur installer.bat.")
        sys.exit(1)

    _verrou = verrou_unique()  # garder la référence tant que le bot tourne
    log.info("Démarrage du bot Discord...")
    discord_bot.lancer(base, cfg.token)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log.info("Arrêt demandé.")
