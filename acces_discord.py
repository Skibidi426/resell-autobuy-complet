"""Connexion au bot Discord local. Aucun jeton dans le projet."""
import getpass
import re
import sys
import discord
from keyring.backends.Windows import WinVaultKeyring

BOT_ID = 1584637526549864582
SERVICE = "Resell-Autobuy/Discord"
ACCOUNT = str(BOT_ID)
JETON = re.compile(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")


def valider_jeton(token):
    """Refuse localement un jeton mal copié (espaces, préfixe, caractères)."""
    if (not isinstance(token, str) or not token
            or not JETON.fullmatch(token)):
        return "Format de jeton invalide : colle uniquement le jeton, sans espace ni préfixe « Bot »."
    return None


async def connexion(client, remplacer=False):
    vault = WinVaultKeyring()
    token = None if remplacer else vault.get_password(SERVICE, ACCOUNT)
    nouveau = not token
    if nouveau:
        if not sys.stdin.isatty():
            raise SystemExit("Une console locale interactive est requise.")
        token = getpass.getpass("Nouveau jeton Discord (masqué, enregistré dans le coffre Windows après vérification) : ").strip()
        if not token:
            raise SystemExit("Annulé.")
    erreur = valider_jeton(token)
    if erreur:
        raise SystemExit(erreur)
    try:
        await client.login(token)
    except discord.LoginFailure:
        raise SystemExit("Jeton refusé. Relance Configurer-Discord.bat avec le jeton à jour.") from None
    except ValueError:
        raise SystemExit("Jeton refusé avant envoi par la bibliothèque (format inattendu).") from None
    if client.user.id != BOT_ID:
        raise SystemExit("Ce jeton appartient à un autre bot. Aucun enregistrement ni envoi.")
    if nouveau:
        vault.set_password(SERVICE, ACCOUNT, token)
        print("Jeton du bot vérifié et enregistré dans le coffre Windows.")
