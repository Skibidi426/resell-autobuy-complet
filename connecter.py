"""Lanceur des MP Discord sans saisie d’identifiants numériques."""

import socket
import time
import asyncio
from searcher import config, plafond_livre_centimes
from discord_achat import main

if __name__ == "__main__":
    cfg = config()
    print(
        "Simulation"
        if cfg["dry_run"]
        else "PAIEMENT RÉEL sur clic AUTOBUY uniquement, plafond livré "
        + f"{plafond_livre_centimes(cfg) / 100:.2f} EUR"
    )
    with socket.socket() as sock:
        if sock.connect_ex(("127.0.0.1", cfg["port"])) == 0:
            input(
                "Arrête le tableau local avec son bouton d’arrêt puis appuie sur Entrée."
            )
            time.sleep(1)
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        print("Connexion interrompue.", type(exc).__name__)
        raise SystemExit(1) from None
