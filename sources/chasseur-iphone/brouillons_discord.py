"""Salon de rédaction réservé au propriétaire."""

import asyncio
import logging
import subprocess
from types import SimpleNamespace

import discord
from discord import app_commands

import brouillons as local

log = logging.getLogger(__name__)
CLE = "salon_brouillons"
AIDE = "Envoie les photos d’un seul article dans un message avec @mention du bot et tes précisions. Ou utilise Applications → Créer un brouillon sur ton message. Les photos réduites et notes seront transmises à Codex pour rédaction. Sauvegarde sur le PC uniquement."


def autorise(bot, user, channel):
    return bool(
        bot.proprietaire_id
        and user.id == bot.proprietaire_id
        and channel
        and str(channel.id) == bot.base.interne(CLE)
        and not channel.permissions_for(channel.guild.default_role).view_channel
    )


def apercu(f):
    ref = f["id"]
    if f["statut"] == "en attente":
        return f"Photos sauvegardées sur le PC · n° {ref}. Rédaction en attente. Réessaie avec /brouillon reprendre {ref}."
    prix = f["prix"] + " €" if f["prix"] else "à définir"
    return (
        f"**Brouillon local n° {ref} · à relire**\n{f['titre']}\n\n{f['description'][:1020]}"
        f"\n\n{f['categorie']} · Prix — {prix}\nÀ confirmer — {f['a_confirmer'][:350] or '—'}"
        f"\nTaille — {f.get('taille') or '—'} · Boost souhaité — {'Oui' if f.get('boost') else 'Non'}"
        f"\nCouverture — {f.get('couverture', 'non demandée')}"
        "\nVersion complète dans annonce.txt sur le PC."
    )


async def repondre(interaction, ref, resultat):
    fichiers = []
    if (
        ref.isascii()
        and ref.isdigit()
        and len(ref) <= 22
        and autorise(interaction.client, interaction.user, interaction.channel)
    ):
        rep = local.chemin(ref)
        for nom in ("annonce.txt", "couverture.png"):
            fichier = rep / nom
            if (
                fichier.is_file()
                and not fichier.is_symlink()
                and fichier.stat().st_size < interaction.filesize_limit
            ):
                fichiers.append(discord.File(fichier))
    try:
        await interaction.followup.send(
            resultat[:1990],
            ephemeral=True,
            files=fichiers,
            allowed_mentions=discord.AllowedMentions.none(),
        )
    finally:
        for fichier in fichiers:
            fichier.close()


async def traiter(bot, ref, source=None, choix=None):
    async with bot.verrou_brouillons:
        try:
            if source and not local.chemin(ref).exists():
                pieces = source.attachments
                if (
                    not 1 <= len(pieces) <= local.MAX_PHOTOS
                    or any(a.size > local.MAX_OCTETS for a in pieces)
                    or sum(a.size for a in pieces) > 48 * 1024**2
                ):
                    return "Envoie 1 à 10 photos JPG, PNG ou WebP, 12 Mo par photo et 48 Mo au total."
                donnees = [await a.read() for a in pieces]
                notes = (
                    source.content.replace(bot.user.mention, "")
                    .replace(f"<@!{bot.user.id}>", "")
                    .strip()
                )
                if len(notes) > local.MAX_NOTES:
                    return f"Raccourcis ton message : {local.MAX_NOTES} caractères au maximum, pour ne perdre aucun défaut."
                await asyncio.to_thread(local.creer, ref, donnees, notes, choix)
            fiche = local.lire(ref)
        except (ValueError, OSError, discord.HTTPException, SyntaxError):
            return "Brouillon introuvable ou photo illisible. Vérifie le numéro et les images JPG, PNG ou WebP."
        try:
            fiche = await asyncio.to_thread(local.rediger, ref)
            if fiche.get("couverture") == "en attente":
                fiche = await asyncio.to_thread(local.generer_couverture, ref)
        except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
            log.warning("Rédaction %s en attente (%s)", ref, type(exc).__name__)
        return apercu(fiche)


async def message(bot, msg):
    if (
        not msg.guild
        or not msg.attachments
        or not autorise(bot, msg.author, msg.channel)
    ):
        return
    if bot.user.id not in msg.raw_mentions and not bot.intents.message_content:
        return
    async with msg.channel.typing():
        resultat = await traiter(bot, str(msg.id), msg)
    if autorise(bot, msg.author, msg.channel):
        await msg.channel.send(
            resultat, allowed_mentions=discord.AllowedMentions.none()
        )


class Formulaire(discord.ui.Modal, title="Créer une annonce"):
    def __init__(self):
        super().__init__(timeout=900)
        self.photos = discord.ui.FileUpload(min_values=1, max_values=10)
        self.prix = discord.ui.TextInput(placeholder="24,90", max_length=14)
        self.taille = discord.ui.TextInput(
            placeholder="M, 42, unique…", required=False, max_length=60
        )
        self.boost = discord.ui.Select(
            options=[
                discord.SelectOption(label="Non", value="non", default=True),
                discord.SelectOption(label="Oui, à prévoir", value="oui"),
            ]
        )
        self.titre = discord.ui.TextInput(
            placeholder="Vide pour laisser l’IA écrire le titre",
            required=False,
            max_length=80,
        )
        for label, champ in [
            ("Photos • la première sert de couverture IA", self.photos),
            ("Prix en euros", self.prix),
            ("Taille si applicable", self.taille),
            ("Prévoir un boost ? Aucun paiement", self.boost),
            ("Titre facultatif", self.titre),
        ]:
            self.add_item(discord.ui.Label(text=label, component=champ))

    async def on_submit(self, interaction):
        bot = interaction.client
        if not autorise(bot, interaction.user, interaction.channel):
            await interaction.response.send_message(
                "Salon ou utilisateur non autorisé.", ephemeral=True
            )
            return
        try:
            choix = local.options(
                self.prix.value,
                self.taille.value,
                self.boost.values == ["oui"],
                self.titre.value,
            )
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        ref = str(interaction.id)
        source = SimpleNamespace(attachments=self.photos.values, content="")
        resultat = await traiter(bot, ref, source, choix)
        await repondre(interaction, ref, resultat)


class Panneau(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Créer une annonce",
        style=discord.ButtonStyle.primary,
        custom_id="vente:creer:v1",
    )
    async def ouvrir(self, interaction: discord.Interaction, bouton: discord.ui.Button):
        if not autorise(interaction.client, interaction.user, interaction.channel):
            await interaction.response.send_message(
                "Réservé au propriétaire dans le salon privé.", ephemeral=True
            )
            return
        await interaction.response.send_modal(Formulaire())


PANNEAU = "**Nouvelle annonce**\nChoisis une vue d’ensemble en première photo. Codex analyse les originaux réduits et prépare une couverture IA séparée. Vérifie les défauts avant utilisation. Brouillon sur PC uniquement."


def commandes(bot):
    bot.add_view(Panneau())
    bot.verrou_brouillons = asyncio.Lock()
    installation = asyncio.Lock()
    groupe = app_commands.Group(
        name="brouillon", description="Préparer des annonces sur le PC", guild_only=True
    )
    bot.tree.add_command(groupe)

    @groupe.command(description="Créer ou retrouver le salon privé de rédaction")
    async def salon(interaction: discord.Interaction):
        if interaction.user.id != bot.proprietaire_id or not interaction.guild:
            await interaction.response.send_message(
                "Réservé au propriétaire du bot.", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        async with installation:
            ancien = bot.base.interne(CLE)
            if ancien:
                canal = bot.get_channel(int(ancien))
                if not canal:
                    try:
                        canal = await bot.fetch_channel(int(ancien))
                    except discord.NotFound:
                        canal = None
                if canal and (
                    canal.guild.id != guild.id
                    or not autorise(bot, interaction.user, canal)
                ):
                    await interaction.followup.send(
                        "Salon déjà associé à un autre serveur ou devenu public. Vérifie ses permissions.",
                        ephemeral=True,
                    )
                    return
            else:
                canal = None
            if not canal:
                droits = discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    attach_files=True,
                    read_message_history=True,
                )
                canal = await guild.create_text_channel(
                    "création-annonce",
                    topic=AIDE,
                    overwrites={
                        guild.default_role: discord.PermissionOverwrite(
                            view_channel=False
                        ),
                        interaction.user: droits,
                        guild.me: droits,
                    },
                )
                bot.base.interne(CLE, str(canal.id))
                await canal.send(PANNEAU, view=Panneau())
        await interaction.followup.send(
            f"{canal.mention} · {AIDE}",
            ephemeral=True,
            view=Panneau() if interaction.channel_id == canal.id else None,
        )

    async def verifier(interaction):
        if interaction.guild and autorise(bot, interaction.user, interaction.channel):
            return True
        await interaction.response.send_message(
            "Réservé au propriétaire dans le salon privé /brouillon salon.",
            ephemeral=True,
        )
        return False

    async def lancer(interaction, ref, source=None):
        await interaction.response.defer(ephemeral=True)
        resultat = await traiter(bot, ref, source)
        await repondre(interaction, ref, resultat)

    @bot.tree.context_menu(name="Créer un brouillon")
    @app_commands.guild_only()
    async def depuis_message(
        interaction: discord.Interaction, message: discord.Message
    ):
        if await verifier(interaction):
            if (
                message.author.id != interaction.user.id
                or message.channel.id != interaction.channel.id
            ):
                await interaction.response.send_message(
                    "Choisis un de tes propres messages dans ce salon.", ephemeral=True
                )
                return
            await lancer(interaction, str(message.id), message)

    @groupe.command(
        description="Reprendre la rédaction ou revoir un brouillon existant"
    )
    async def reprendre(interaction: discord.Interaction, numero: str):
        if await verifier(interaction):
            await lancer(interaction, numero)

    @groupe.command(description="Retrouver les dix derniers brouillons du PC")
    async def liste(interaction: discord.Interaction):
        if await verifier(interaction):
            lignes = []
            for rep in sorted(
                local.DOSSIER.glob("[0-9]*"),
                key=lambda p: p.stat().st_ctime,
                reverse=True,
            ):
                try:
                    fiche = local.lire(rep.name)
                except (ValueError, OSError):
                    continue
                lignes.append(f"{rep.name} · {fiche['titre'] or 'En attente'}")
                if len(lignes) == 10:
                    break
            await interaction.response.send_message(
                "\n".join(lignes) or "Aucun brouillon local.",
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )
