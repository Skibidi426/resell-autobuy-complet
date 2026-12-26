"""Lanceur des MP Discord sans saisie d’identifiants numériques."""

import socket
import time
import asyncio
from searcher import config, plafond_livre_centimes
from discord_achat import main


def enregistrer_commandes_fiscalite_colis(
    client, owner_getter, root_getter, cfg_getter=None, guild=None
):
    """Déclare /urssaf et /colis (owner-only) avant la synchro slash unique."""
    from commandes_fiscalite_colis import enregistrer_commandes

    return enregistrer_commandes(
        client, owner_getter, root_getter, cfg_getter=cfg_getter, guild=guild
    )


def enregistrer_commandes_pieces_tendances(
    client, owner_getter, root_getter, cfg_getter=None, guild=None
):
    """Déclare /pieces et /tendances (owner-only) avant la synchro slash unique."""
    from commandes_pieces_tendances import enregistrer_commandes

    return enregistrer_commandes(
        client, owner_getter, root_getter, cfg_getter=cfg_getter, guild=guild
    )


def enregistrer_commandes_litiges_backup(
    client, owner_getter, root_getter, cfg_getter=None, guild=None
):
    """Déclare /litige et /backup (owner-only) avant la synchro slash unique."""
    from commandes_litiges_backup import enregistrer_commandes

    return enregistrer_commandes(
        client, owner_getter, root_getter, cfg_getter=cfg_getter, guild=guild
    )


def enregistrer_commandes_objectifs_etiquettes(
    client, owner_getter, root_getter, cfg_getter=None, guild=None
):
    """Déclare /objectifs et /etiquette (owner-only) avant la synchro slash unique."""
    from commandes_objectifs_etiquettes import enregistrer_commandes

    return enregistrer_commandes(
        client, owner_getter, root_getter, cfg_getter=cfg_getter, guild=guild
    )


def enregistrer_commandes_capital_diagnostic(
    client, owner_getter, root_getter, cfg_getter=None, guild=None
):
    """Déclare /capital et /diagnostic (owner-only) avant la synchro slash unique."""
    from commandes_capital_diagnostic import enregistrer_commandes

    return enregistrer_commandes(
        client, owner_getter, root_getter, cfg_getter=cfg_getter, guild=guild
    )


def enregistrer_commandes_planning_horaire(
    client, owner_getter, root_getter, cfg_getter=None, guild=None
):
    """Déclare /taux-horaire et /planning (owner-only) avant la synchro slash unique."""
    from commandes_planning_horaire import enregistrer_commandes

    return enregistrer_commandes(
        client, owner_getter, root_getter, cfg_getter=cfg_getter, guild=guild
    )


def avertissement_demarrage(cfg):
    """Affiche la configuration initiale sans présumer de l’armement du pilote."""
    if cfg["dry_run"]:
        return "Simulation, aucun paiement réel."
    message = (
        "PAIEMENT RÉEL possible sur clic AUTOBUY. "
        f"Plafond livré de {plafond_livre_centimes(cfg) / 100:.2f} EUR."
    )
    if cfg.get("autocop"):
        return message + " AUTOCOP activé dans la configuration. Achat sans clic possible si le pilote est armé et les conditions remplies."
    return message + " AUTOCOP désactivé dans la configuration initiale."


if __name__ == "__main__":
    cfg = config()
    print(avertissement_demarrage(cfg))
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
