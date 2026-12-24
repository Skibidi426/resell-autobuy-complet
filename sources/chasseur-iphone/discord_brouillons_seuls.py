"""Client local de vente, expertise et stock. Ne lance aucune tâche du bot principal."""

import logging
from pathlib import Path
import discord
from discord import app_commands

import brouillons_discord as ventes
import expert_discord
import crm_local
from bot import verrou_unique
from moteur import Base, charger_config

log = logging.getLogger("brouillons")


class Atelier(discord.Client):
    def __init__(self, base):
        super().__init__(
            intents=discord.Intents(guilds=True, guild_messages=True),
            allowed_mentions=discord.AllowedMentions.none(),
        )
        self.base = base
        self.tree = app_commands.CommandTree(self)
        self.installe = False
        self.proprietaire_id = None

    async def setup_hook(self):
        info = await self.application_info()
        self.proprietaire_id = info.team.owner_id if info.team else info.owner.id
        # Avant les salons : une erreur Discord ne doit pas priver du CRM.
        try:
            await crm_local.demarrer(self)
        except OSError:
            log.exception("Port du CRM indisponible")
        ventes.commandes(self)
        expert_discord.commandes(self)
        # Enregistrer uniquement les commandes de vente et d'expertise, sans écraser les autres.
        for commande in self.tree.get_commands():
            try:
                await self.http.upsert_global_command(
                    info.id, commande.to_dict(self.tree)
                )
            except discord.HTTPException as exc:
                log.warning("Commande %s indisponible (%s)", commande.name, exc.code)

    async def close(self):
        if getattr(self,"crm_runner",None):
            await self.crm_runner.cleanup()
        await super().close()

    async def on_message(self, message):
        await ventes.message(self, message)

    async def on_ready(self):
        if self.installe:
            log.info("Reconnecté")
            return
        try:
            salons = [
                self.get_channel(self.base.get(cle))
                for cle in ("salon", "ram_salon", "toutes_salon")
            ]
            serveurs = {s.guild for s in salons if s}
            if len(serveurs) != 1:
                raise RuntimeError("Serveur cible non identifié")
            guild = serveurs.pop()
            membre = await guild.fetch_member(self.proprietaire_id)
            ancien = self.base.interne(ventes.CLE)
            canal = self.get_channel(int(ancien)) if ancien else None
            if ancien and not canal:
                try:
                    canal = await self.fetch_channel(int(ancien))
                except discord.NotFound:
                    pass
            if not canal:
                if any(c.name == "création-annonce" for c in guild.text_channels):
                    raise RuntimeError("Un salon du même nom existe déjà")
                droits = discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    attach_files=True,
                    read_message_history=True,
                )
                canal = await guild.create_text_channel(
                    "création-annonce",
                    topic="Création de brouillons sur PC • Première photo pour la couverture IA • Aucune publication",
                    overwrites={
                        guild.default_role: discord.PermissionOverwrite(
                            view_channel=False
                        ),
                        membre: droits,
                        guild.me: droits,
                    },
                )
                self.base.interne(ventes.CLE, str(canal.id))
            if canal.guild.id != guild.id or not ventes.autorise(self, membre, canal):
                raise RuntimeError("Salon non privé ou serveur différent")
            for personne in (membre, guild.me):
                p = canal.permissions_for(personne)
                if not (
                    p.view_channel
                    and p.attach_files
                    and p.send_messages
                    and p.read_message_history
                ):
                    raise RuntimeError("Accès incomplet au salon")
            panneau = None
            async for msg in canal.history(limit=40):
                if msg.author.id == self.user.id and any(
                    getattr(b, "custom_id", None) == "vente:creer:v1"
                    for ligne in msg.components
                    for b in ligne.children
                ):
                    panneau = msg
                    break
            if not panneau:
                panneau = await canal.send(ventes.PANNEAU, view=ventes.Panneau())
            verif = await canal.fetch_message(panneau.id)
            if not any(
                getattr(b, "custom_id", None) == "vente:creer:v1" and not b.disabled
                for ligne in verif.components
                for b in ligne.children
            ):
                raise RuntimeError("Bouton indisponible")
            try:
                lien=await expert_discord.installer(self,guild,membre)
                log.info("EXPERT %s",lien)
            except (RuntimeError,discord.HTTPException):
                log.exception("Installation expert")
            self.installe = True
            log.info("PRÊT %s", verif.jump_url)
        except Exception:
            log.exception("Installation interrompue")
            if not getattr(self, "crm_runner", None):
                await self.close()


if __name__ == "__main__":
    logging.basicConfig(
        filename=Path(__file__).with_suffix(".log"),
        encoding="utf-8",
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    verrou = verrou_unique()
    cfg = charger_config()
    Atelier(Base(cfg)).run(cfg.token, log_handler=None)
