"""Salon de réglages Discord et commandes slash. Réservé au propriétaire."""
from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path

import discord
from discord import app_commands

import pilote
import reglages
from searcher import cfg_live

SILENCE = discord.AllowedMentions.none()
PING = discord.AllowedMentions(everyone=False, roles=False, replied_user=False)


def propre(value):
    text = " ".join(str(value).split())
    if reglages.SECRET.search(text):
        return "Contenu masqué"
    return discord.utils.escape_markdown(text[:180])


async def accuser(i):
    """Discord abandonne une interaction sans réponse au bout de 3 secondes."""
    if not i.response.is_done():
        await i.response.defer(ephemeral=True, thinking=True)


async def repondre(i, text, view=None):
    kwargs = dict(content=text, ephemeral=True, allowed_mentions=SILENCE)
    if view is not None:
        kwargs["view"] = view
    if i.response.is_done():
        await i.followup.send(**kwargs)
    else:
        await i.response.send_message(**kwargs)


class Confirmation(discord.ui.View):
    def __init__(self, salon, proposition, resume):
        super().__init__(timeout=60)
        self.salon = salon
        self.proposition = proposition
        self.resume = resume
        self.limit = time.monotonic() + 60

    async def interaction_check(self, i):
        if i.user.id != self.salon.owner:
            await repondre(i, "Accès refusé.")
            return False
        return True

    @discord.ui.button(label="Confirmer", style=discord.ButtonStyle.danger)
    async def oui(self, i, button):
        await self._decider(i, True)

    @discord.ui.button(label="Annuler", style=discord.ButtonStyle.secondary)
    async def non(self, i, button):
        await self._decider(i, False)

    async def _decider(self, i, accept):
        if i.guild is not None or i.user.id != self.salon.owner:
            return await repondre(i, "Accès refusé.")
        if self.salon.pending is not self or time.monotonic() >= self.limit:
            return await repondre(i, "Demande périmée.")
        self.salon.pending = None
        self.stop()
        if accept:
            erreur = self.salon.appliquer(self.proposition)
            if erreur:
                msg = erreur
            else:
                msg = "Réglage sensible enregistré.\n" + self.salon.texte()
                if self.proposition.get("dry_run") is False:
                    msg += "\nRelance le bot pour passer réellement hors simulation."
        else:
            msg = "Modification annulée."
        await i.response.edit_message(content=msg, view=None)
        await self.salon.actualiser()

    async def on_timeout(self):
        if self.salon.pending is self:
            self.salon.pending = None


class SaisieMontant(discord.ui.Modal):
    valeur = discord.ui.TextInput(label="Montant en euros", max_length=12)

    def __init__(self, salon, cle, titre):
        super().__init__(title=titre, timeout=180)
        self.salon = salon
        self.cle = cle
        if cle == "budget_jour":
            centimes = reglages.budget_jour_centimes(salon.root, salon.cfg_live())
            self.valeur.default = f"{centimes / 100:.2f}"
        else:
            self.valeur.default = str(salon.cfg_live().get(cle, ""))

    async def on_submit(self, i):
        if not self.salon.proprietaire(i):
            return await repondre(i, "Accès refusé.")
        await self.salon.proposer(i, {self.cle: self.valeur.value})


class SaisieFiltre(discord.ui.Modal, title="Mots exclus"):
    texte = discord.ui.TextInput(
        label="Mots séparés par des virgules",
        style=discord.TextStyle.paragraph,
        max_length=1700,  # 40 mots de 40 caractères et leurs séparateurs
        required=False,
    )

    def __init__(self, salon):
        super().__init__(timeout=180)
        self.salon = salon
        self.texte.default = ", ".join(salon.cfg_live().get("mots_exclus") or [])

    async def on_submit(self, i):
        if not self.salon.proprietaire(i):
            return await repondre(i, "Accès refusé.")
        await self.salon.proposer(i, {"mots_exclus": self.texte.value})


class SalonReglages:
    def __init__(self, root, owner, cfg, channel, prive, panneaux=None, mp=None):
        self.root = Path(root)
        self.owner = int(owner)
        self.cfg = cfg
        self.ch = channel
        self.prive = prive
        self.panneaux = panneaux
        self.mp = mp
        self.msg = None
        self.pending = None
        self.lock = asyncio.Lock()

    def cfg_live(self):
        # self.cfg est partagé avec le moteur : proprietaire_id et mp_id, vérifiés
        # au démarrage, ne doivent pas être écrasés par les valeurs de config.toml.
        self.cfg.update(cfg_live(self.cfg))
        return self.cfg

    def texte(self):
        return "**Salon de réglages**\n" + reglages.resume(self.root, self.cfg_live())

    def proprietaire(self, i, salon_ok=True):
        if i.user.id != self.owner:
            return False
        if salon_ok and self.ch is not None and i.channel_id not in (
            self.ch.id,
            getattr(self.mp, "id", None),
        ):
            if i.guild is not None:
                return False
        if self.ch is not None and not self.prive(self.ch, self.owner):
            return False
        return True

    def appliquer(self, proposition):
        """Enregistre. Renvoie None, ou la raison du refus à afficher."""
        pause = proposition["pause"] if "pause" in proposition else None
        propres = {k: v for k, v in proposition.items() if k != "pause"}
        try:
            if propres:
                reglages.enregistrer(propres, cfg=self.cfg_live())
                live = self.cfg_live()
                if {"budget_jour", "plafond_livre_euros"} & set(propres):
                    # Limite d'achat modifiée : le pilote attend une nouvelle
                    # activation confirmée, comme depuis le salon autocop.
                    etat = pilote.charger(self.root)
                    if "budget_jour" in propres:
                        etat["budget_euros"] = float(live["budget_jour"])
                    etat.update(arme=False, confirme=False)
                    pilote.sauvegarder(self.root, etat)
            if pause is True:
                reglages.pauser(self.root)
            elif pause is False:
                reglages.reprendre(self.root)
        except ValueError as exc:
            return str(exc) or "Valeur refusée."
        except OSError as exc:
            logging.warning("Réglage non enregistré (%s)", type(exc).__name__)
            return "Fichier de réglages verrouillé par un autre programme. Réessaie."
        return None

    async def proposer(self, i, proposition, pause=None):
        if not self.proprietaire(i, salon_ok=False):
            return await repondre(i, "Accès refusé.")
        await accuser(i)
        if pause is not None:
            proposition = dict(proposition, pause=pause)
        try:
            if any(k != "pause" for k in proposition):
                reglages.valider({k: v for k, v in proposition.items() if k != "pause"})
        except ValueError as exc:
            return await repondre(i, str(exc) or "Valeur refusée.")
        sensible = False
        if proposition.get("dry_run") is False:
            sensible = True
        if str(proposition.get("source_annonces", "")).lower() == "vinted":
            sensible = True
        if pause is False and not self.cfg_live().get("dry_run", True):
            sensible = True
        if sensible:
            vue = Confirmation(self, proposition, self.texte())
            self.pending = vue
            try:
                await i.user.send(
                    "Confirmation privée requise sous 60 secondes.\n"
                    + self.texte()
                    + "\nNouveau réglage · "
                    + propre(proposition),
                    view=vue,
                    allowed_mentions=SILENCE,
                )
            except discord.HTTPException:
                self.pending = None
                return await repondre(i, "Message privé impossible. Aucun changement.")
            return await repondre(i, "Confirme en message privé sous 60 secondes.")
        erreur = self.appliquer(proposition)
        await repondre(i, erreur or "Réglage enregistré.\n" + self.texte())
        if not erreur:
            await self.actualiser()

    async def ouvrir_montant(self, i, cle, titre):
        if not self.proprietaire(i):
            return await repondre(i, "Accès refusé.")
        await i.response.send_modal(SaisieMontant(self, cle, titre))

    async def ouvrir_filtre(self, i):
        if not self.proprietaire(i):
            return await repondre(i, "Accès refusé.")
        await i.response.send_modal(SaisieFiltre(self))

    async def bouton(self, i, action, valeur=None):
        if not self.proprietaire(i):
            return await repondre(i, "Accès refusé.")
        if action == "plafond":
            return await self.ouvrir_montant(i, "plafond_euros", "Plafond article")
        if action == "livre":
            return await self.ouvrir_montant(i, "plafond_livre_euros", "Plafond livré")
        if action == "budget":
            return await self.ouvrir_montant(i, "budget_jour", "Budget quotidien")
        if action == "filtre":
            return await self.ouvrir_filtre(i)
        if action == "format":
            return await self.proposer(i, {"format_ram": valeur})
        if action == "dry":
            return await self.proposer(i, {"dry_run": valeur})
        if action == "source":
            return await self.proposer(i, {"source_annonces": valeur})
        if action == "pause":
            return await self.proposer(i, {}, pause=True)
        if action == "reprendre":
            return await self.proposer(i, {}, pause=False)
        return await repondre(i, "Action inconnue.")

    def vue(self):
        view = discord.ui.View(timeout=None)
        boutons = [
            ("Plafond article", "plafond", None, discord.ButtonStyle.primary),
            ("Plafond livré", "livre", None, discord.ButtonStyle.primary),
            ("Budget jour", "budget", None, discord.ButtonStyle.primary),
            ("Format any", "format", "any", discord.ButtonStyle.secondary),
            ("Format DIMM", "format", "dimm", discord.ButtonStyle.secondary),
            ("Format SO-DIMM", "format", "sodimm", discord.ButtonStyle.secondary),
            ("Mots exclus", "filtre", None, discord.ButtonStyle.secondary),
            ("Simulation", "dry", True, discord.ButtonStyle.success),
            ("Mode réel", "dry", False, discord.ButtonStyle.danger),
            ("Source dossier", "source", "dossier", discord.ButtonStyle.secondary),
            ("Source Vinted", "source", "vinted", discord.ButtonStyle.secondary),
            ("Pause", "pause", None, discord.ButtonStyle.danger),
            ("Reprendre", "reprendre", None, discord.ButtonStyle.success),
        ]
        for n, (label, action, valeur, style) in enumerate(boutons):
            b = discord.ui.Button(
                label=label, custom_id=f"reglage:{action}:{n}", style=style
            )

            async def callback(i, a=action, v=valeur):
                await self.bouton(i, a, v)

            b.callback = callback
            view.add_item(b)
        return view

    async def actualiser(self):
        """Rafraîchit ce panneau, et ceux du pilote qui montrent les mêmes limites."""
        if getattr(self.panneaux, "reglages", None) is self:
            await self.panneaux.actualiser()
        else:
            await self.afficher()

    async def afficher(self):
        if self.ch is None or not self.prive(self.ch, self.owner):
            return
        body = self.texte()
        view = self.vue()
        if self.msg:
            try:
                await self.msg.edit(content=body, view=view, allowed_mentions=SILENCE)
                return
            except discord.NotFound:
                self.msg = None
        self.msg = await self.ch.send(body, view=view, allowed_mentions=SILENCE)


async def installer_reglages(client, root, owner, cfg, prive, guild, panneaux=None, mp=None):
    matches = [c for c in guild.text_channels if c.name == "reglages"]
    if (
        not matches
        and getattr(guild.me, "guild_permissions", None)
        and guild.me.guild_permissions.manage_channels
    ):
        perms = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            guild.me: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True
            ),
        }
        matches = [
            await guild.create_text_channel(
                "reglages", overwrites=perms, reason="Réglages privés Autobuy"
            )
        ]
    if len(matches) != 1 or not prive(matches[0], int(owner)):
        salon = SalonReglages(root, owner, cfg, None, prive, panneaux, mp)
        return salon
    salon = SalonReglages(root, owner, cfg, matches[0], prive, panneaux, mp)
    if salon.ch.permissions_for(guild.me).read_message_history:
        async for message in salon.ch.history(limit=50):
            if message.author.id == client.user.id and message.content.startswith(
                "**Salon de réglages**"
            ):
                salon.msg = message
                break
    await salon.actualiser()
    return salon


def enregistrer_commandes(client, salon_getter):
    tree = getattr(client, "tree", None)
    if tree is None:
        tree = app_commands.CommandTree(client)
        client.tree = tree

    def salon():
        s = salon_getter()
        if s is None:
            raise RuntimeError("Salon de réglages indisponible")
        return s

    async def garde(i):
        s = salon_getter()
        if s is None or i.user.id != s.owner:
            await repondre(i, "Accès refusé.")
            return None
        return s

    @tree.command(name="statut", description="État live du bot Autobuy")
    async def statut(interaction: discord.Interaction):
        s = await garde(interaction)
        if s is None:
            return
        await interaction.response.send_message(
            s.texte(), ephemeral=True, allowed_mentions=SILENCE
        )

    @tree.command(name="filtre", description="Gérer les mots exclus")
    @app_commands.describe(action="ajouter, retirer ou liste", mot="Mot à ajouter ou retirer")
    @app_commands.choices(
        action=[
            app_commands.Choice(name="liste", value="liste"),
            app_commands.Choice(name="ajouter", value="ajouter"),
            app_commands.Choice(name="retirer", value="retirer"),
        ]
    )
    async def filtre(
        interaction: discord.Interaction,
        action: app_commands.Choice[str],
        mot: str | None = None,
    ):
        s = await garde(interaction)
        if s is None:
            return
        actuel = list(s.cfg_live().get("mots_exclus") or [])
        if action.value == "liste":
            return await interaction.response.send_message(
                "Mots exclus · " + (", ".join(actuel) if actuel else "aucun"),
                ephemeral=True,
                allowed_mentions=SILENCE,
            )
        if not mot:
            return await interaction.response.send_message(
                "Indique un mot.", ephemeral=True, allowed_mentions=SILENCE
            )
        if action.value == "ajouter":
            actuel.append(mot)
        else:
            actuel = [m for m in actuel if m.lower() != mot.strip().lower()]
        await s.proposer(interaction, {"mots_exclus": actuel})

    groupe = app_commands.Group(name="reglage", description="Réglages live Autobuy")

    @groupe.command(name="voir", description="Afficher les réglages actuels")
    async def voir(interaction: discord.Interaction):
        s = await garde(interaction)
        if s is None:
            return
        await interaction.response.send_message(
            s.texte(), ephemeral=True, allowed_mentions=SILENCE
        )

    @groupe.command(name="plafond", description="Plafond du prix article")
    async def plafond(interaction: discord.Interaction, montant: str):
        s = await garde(interaction)
        if s is None:
            return
        await s.proposer(interaction, {"plafond_euros": montant})

    @groupe.command(name="livre", description="Plafond du total livré")
    async def livre(interaction: discord.Interaction, montant: str):
        s = await garde(interaction)
        if s is None:
            return
        await s.proposer(interaction, {"plafond_livre_euros": montant})

    @groupe.command(name="budget", description="Budget quotidien")
    async def budget(interaction: discord.Interaction, montant: str):
        s = await garde(interaction)
        if s is None:
            return
        await s.proposer(interaction, {"budget_jour": montant})

    @groupe.command(name="format", description="Format RAM : any, dimm ou sodimm")
    @app_commands.choices(
        valeur=[
            app_commands.Choice(name="any", value="any"),
            app_commands.Choice(name="dimm", value="dimm"),
            app_commands.Choice(name="sodimm", value="sodimm"),
        ]
    )
    async def format_ram(interaction: discord.Interaction, valeur: app_commands.Choice[str]):
        s = await garde(interaction)
        if s is None:
            return
        await s.proposer(interaction, {"format_ram": valeur.value})

    @groupe.command(name="dry_run", description="Simulation (true) ou achats réels (false)")
    async def dry_run(interaction: discord.Interaction, actif: bool):
        s = await garde(interaction)
        if s is None:
            return
        await s.proposer(interaction, {"dry_run": actif})

    @groupe.command(name="source", description="Source des annonces")
    @app_commands.choices(
        valeur=[
            app_commands.Choice(name="dossier", value="dossier"),
            app_commands.Choice(name="vinted", value="vinted"),
        ]
    )
    async def source(interaction: discord.Interaction, valeur: app_commands.Choice[str]):
        s = await garde(interaction)
        if s is None:
            return
        await s.proposer(interaction, {"source_annonces": valeur.value})

    @groupe.command(name="pause", description="Mettre la surveillance en pause")
    async def pause(interaction: discord.Interaction):
        s = await garde(interaction)
        if s is None:
            return
        await s.proposer(interaction, {}, pause=True)

    @groupe.command(name="reprendre", description="Reprendre la surveillance")
    async def reprendre_cmd(interaction: discord.Interaction):
        s = await garde(interaction)
        if s is None:
            return
        await s.proposer(interaction, {}, pause=False)

    tree.add_command(groupe)
    return tree


async def alerter_discord(texte, owner_id, mp=None, cop=None, root=None):
    """Alerte urgente 3DS/captcha : MP propriétaire + salon autocop."""
    owner = discord.Object(id=int(owner_id))
    contenu = f"<@{owner.id}> **URGENCE AUTOBUY**\n{texte}"
    mentions = discord.AllowedMentions(
        users=[owner], roles=False, everyone=False, replied_user=False
    )
    envoyes = 0
    if mp is not None:
        try:
            await mp.send(contenu, allowed_mentions=mentions)
            envoyes += 1
        except Exception:
            logging.warning("Alerte MP impossible.")
    if cop is not None:
        try:
            await cop.send(contenu, allowed_mentions=mentions)
            envoyes += 1
        except Exception:
            logging.warning("Alerte autocop impossible.")
    if root is not None:
        reglages.noter_alerte(root, texte)
    return envoyes > 0


def brancher_alertes(engine, owner_id, mp=None, panneaux=None):
    cop = getattr(panneaux, "cop", None) if panneaux is not None else None

    async def notifier(texte):
        await alerter_discord(
            texte, owner_id, mp=mp, cop=cop, root=getattr(engine, "root", None)
        )

    engine.notifier = notifier
    engine.alerte_urgente = notifier
    return notifier
