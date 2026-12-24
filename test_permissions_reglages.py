"""Permissions propriétaire sur le salon de réglages, sans Discord live."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import discord
from discord import app_commands

import reglages
import salon_reglages as sr
from searcher import config


def interaction(uid=1, ch=21, guild=True):
    return NS(
        user=NS(id=uid, send=AsyncMock()),
        channel_id=ch,
        guild=NS(id=1) if guild else None,
        response=NS(
            is_done=lambda: False,
            defer=AsyncMock(),
            send_message=AsyncMock(),
            send_modal=AsyncMock(),
            edit_message=AsyncMock(),
        ),
        followup=NS(send=AsyncMock()),
        edit_original_response=AsyncMock(),
    )


class Permissions(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.fichier = self.root / "reglages.json"
        patcher = patch.object(reglages, "FICHIER", self.fichier)
        patcher.start()
        self.addCleanup(patcher.stop)
        channel = NS(id=21, send=AsyncMock())
        self.salon = sr.SalonReglages(
            self.root, 1, dict(config(), dry_run=True), channel, lambda *_: True
        )

    async def test_inconnu_refuse_bouton_et_modal(self):
        i = interaction(uid=99)
        await self.salon.bouton(i, "pause")
        texte = i.response.send_message.call_args.kwargs.get("content") or i.response.send_message.call_args.args[0]
        self.assertIn("refusé", texte.lower())
        self.assertFalse((self.root / "PAUSE").exists())
        i2 = interaction(uid=99)
        await self.salon.ouvrir_filtre(i2)
        i2.response.send_modal.assert_not_called()

    async def test_proprietaire_pause_et_filtre(self):
        i = interaction()
        await self.salon.bouton(i, "pause")
        self.assertTrue((self.root / "PAUSE").exists())
        i2 = interaction()
        await self.salon.proposer(i2, {"mots_exclus": ["kit incomplet"]})
        self.assertEqual(reglages.lire_overlay(self.fichier)["mots_exclus"], ["kit incomplet"])

    async def test_bascule_sensible_demande_confirmation_privee(self):
        i = interaction()
        await self.salon.proposer(i, {"dry_run": False})
        i.user.send.assert_awaited()
        self.assertIsNotNone(self.salon.pending)
        self.assertFalse(self.fichier.exists() and reglages.lire_overlay(self.fichier).get("dry_run") is False)
        autre = interaction(uid=99, guild=False)
        await self.salon.pending._decider(autre, True)
        self.assertNotEqual(reglages.lire_overlay(self.fichier).get("dry_run"), False)
        ok = interaction(guild=False)
        await self.salon.pending._decider(ok, True)
        self.assertIs(reglages.lire_overlay(self.fichier).get("dry_run"), False)

    async def test_source_vinted_exige_mp(self):
        i = interaction()
        await self.salon.proposer(i, {"source_annonces": "vinted"})
        i.user.send.assert_awaited()
        self.assertNotEqual(
            reglages.lire_overlay(self.fichier).get("source_annonces"), "vinted"
        )

    async def test_commande_statut_refuse_inconnu(self):
        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        sr.enregistrer_commandes(client, lambda: self.salon)
        cmd = client.tree.get_command("statut")
        i = interaction(uid=7)
        await cmd.callback(i)
        texte = i.response.send_message.call_args.kwargs.get("content") or (
            i.response.send_message.call_args.args[0]
            if i.response.send_message.call_args.args
            else ""
        )
        self.assertIn("refusé", texte.lower())
        await client.close()


if __name__ == "__main__":
    unittest.main()
