"""Ouvre le CRM sans Discord : utile quand Discord est en panne ou que le service est arrêté.

Même base, même adresse, aucune connexion à Discord ni à Vinted. Fermer la fenêtre l'arrête."""

import asyncio
import sys
import webbrowser
from types import SimpleNamespace

import crm_local
import crm_stock
from moteur import Base, charger_config


def proprietaire(base):
    """Celui du dernier démarrage, sinon l'unique propriétaire des fiches. Jamais deviné entre plusieurs."""
    if connu := base.interne("crm_proprietaire"):
        return int(connu)
    crm_stock.preparer(base)
    with base.cnx() as db:
        ids = [
            r[0] for r in db.execute("SELECT DISTINCT proprietaire FROM crm_fiche")
        ]
    if len(ids) != 1:
        raise RuntimeError(
            "Propriétaire inconnu : lance une fois le service Discord, puis réessaie."
        )
    return ids[0]


async def servir(base, ouvrir=webbrowser.open):
    bot = SimpleNamespace(base=base, proprietaire_id=proprietaire(base))
    try:
        await crm_local.demarrer(bot)
    except OSError:
        print("Le CRM est déjà ouvert.")
        ouvrir(crm_local.URL)
        return
    try:
        print(f"CRM ouvert : {crm_local.URL}\nFerme cette fenêtre pour l’arrêter.")
        ouvrir(crm_local.URL)
        await asyncio.Event().wait()
    finally:
        await bot.crm_runner.cleanup()


if __name__ == "__main__":
    try:
        asyncio.run(servir(Base(charger_config())))
    except KeyboardInterrupt:
        pass
    except RuntimeError as exc:
        sys.exit(str(exc))
