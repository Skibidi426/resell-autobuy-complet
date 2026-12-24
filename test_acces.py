import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import discord

import acces_discord as A
from acces_discord import valider_jeton

JETON = "MTIzNDU2Nzg5.abcdefghijklmnop.qrstuvwxyz_-0123"
BON = SimpleNamespace(id=A.BOT_ID)


class Coffre:
    def __init__(self, valeur=None):
        self.valeur = valeur
        self.ecrit = []

    def get_password(self, service, compte):
        return self.valeur

    def set_password(self, service, compte, valeur):
        self.ecrit.append((service, compte, valeur))


class Client:
    def __init__(self, login=None, user=BON):
        self.user = user
        self._login = login

    async def login(self, token):
        if self._login is not None:
            raise self._login


class Acces(unittest.TestCase):
    def test_format(self):
        self.assertIsNone(valider_jeton(JETON))
        for bad in [
            "",
            " " + JETON,
            JETON + " ",
            "Bot " + JETON,
            JETON[:4] + " " + JETON[4:],
            JETON[:4] + "\n" + JETON[4:],
            JETON[:4] + "é" + JETON[4:],
            "abc",
            None,
            123,
        ]:
            with self.subTest(bad=repr(bad)):
                self.assertIsNotNone(valider_jeton(bad))

    def run_connexion(self, coffre, client, remplacer=False):
        with patch.object(A, "WinVaultKeyring", return_value=coffre):
            return asyncio.run(A.connexion(client, remplacer=remplacer))

    def test_login_valueerror(self):
        coffre = Coffre(JETON)
        with self.assertRaises(SystemExit) as cm:
            self.run_connexion(coffre, Client(login=ValueError("x")))
        self.assertIn("avant envoi", str(cm.exception))
        self.assertFalse(coffre.ecrit)

    def test_login_refuse(self):
        coffre = Coffre(JETON)
        with self.assertRaises(SystemExit) as cm:
            self.run_connexion(
                coffre,
                Client(login=discord.LoginFailure("x")),
            )
        self.assertIn("Jeton refusé", str(cm.exception))
        self.assertFalse(coffre.ecrit)

    def test_autre_bot(self):
        coffre = Coffre(JETON)
        autre = SimpleNamespace(id=123)
        with self.assertRaises(SystemExit) as cm:
            self.run_connexion(coffre, Client(user=autre))
        self.assertIn("autre bot", str(cm.exception))
        self.assertFalse(coffre.ecrit)

    def test_jeton_invalide_sans_appel(self):
        coffre = Coffre("abc")
        appels = []

        async def login(token):
            appels.append(token)

        client = Client()
        client.login = login
        with self.assertRaises(SystemExit):
            self.run_connexion(coffre, client)
        self.assertFalse(appels)

    def test_succes_enregistre(self):
        coffre = Coffre(None)
        appels = []

        async def login(token):
            appels.append(token)

        client = Client()
        client.login = login
        stdin = SimpleNamespace(isatty=lambda: True)
        with patch.object(A.sys, "stdin", stdin), patch.object(
            A.getpass, "getpass", return_value=JETON
        ):
            self.run_connexion(coffre, client)
        self.assertEqual(appels, [JETON])
        self.assertEqual(
            coffre.ecrit, [(A.SERVICE, A.ACCOUNT, JETON)]
        )

    def test_console_requise(self):
        coffre = Coffre(None)
        stdin = SimpleNamespace(isatty=lambda: False)
        with patch.object(A.sys, "stdin", stdin):
            with self.assertRaises(SystemExit) as cm:
                self.run_connexion(coffre, Client())
        self.assertIn("interactive", str(cm.exception))
        self.assertFalse(coffre.ecrit)


if __name__ == "__main__":
    unittest.main(verbosity=2)
