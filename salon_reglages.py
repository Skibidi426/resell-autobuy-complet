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
from securite_discord import (
    REFUS_PROPRIETAIRE,
    brancher_arbre,
    cfg_pour_garde,
    est_proprietaire_discord,
    garde_interaction,
    journal_refus_securite,
)

SILENCE = discord.AllowedMentions.none()
DEJA_REPONDU = 40060  # code Discord : interaction déjà accusée
VERROUILLE = "Fichier de réglages verrouillé par un autre programme. Vérifie avec /statut, puis réessaie."
AUTOCOP_ARRETE = "Autocop est arrêté. Réactive-le dans #autocop."
LIBELLES = {
    "plafond_euros": "Plafond article",
    "plafond_livre_euros": "Plafond livré",
    "budget_jour": "Budget Autocop par jour",
    "format_ram": "Format RAM",
    "mots_inclus": "Mots obligatoires",
    "mots_exclus": "Mots exclus",
    "dry_run": "Mode",
    "source_annonces": "Source",
    "niches_actives": "Niches actives",
    "pause": "Surveillance",
}


def lisible(cle, valeur):
    if cle in reglages.MONTANTS:
        return f"{valeur} €"
    if cle in ("mots_inclus", "mots_exclus"):
        return reglages.abreger(discord.utils.escape_markdown(", ".join(valeur)), 500) or "aucun"
    if cle == "dry_run":
        return "simulation" if valeur else "ACHATS RÉELS"
    if cle == "niches_actives":
        return (
            ", ".join(
                str(x).upper() if str(x).strip().lower() in ("ddr4", "ddr5") else str(x)
                for x in (valeur or [])
            )
            or "DDR5"
        )
    if cle == "pause":
        return "en pause" if valeur else "en cours"
    return str(valeur)


def _basculer_niche(actuelles, niche, actif=None):
    cible = str(niche).strip().lower()
    courant = []
    for x in actuelles or ["ddr5"]:
        n = str(x).strip().lower()
        if n and n not in courant:
            courant.append(n)
    if not courant:
        courant = ["ddr5"]
    presente = cible in courant
    vouloir = (not presente) if actif is None else bool(actif)
    if vouloir and not presente:
        return [*courant, cible]
    if not vouloir and presente:
        restantes = [n for n in courant if n != cible]
        if not restantes:
            raise ValueError("Au moins une niche doit rester active.")
        return restantes
    return courant


async def accuser(i, **kwargs):
    """Accuse réception : Discord attend une réponse en 3 secondes.

    Le bot iPhone utilise la même application Discord. S'il tourne aussi, il reçoit la
    commande et peut répondre avant nous. La suite passe quand même par followup."""
    try:
        await i.response.defer(**kwargs)
    except discord.HTTPException as exc:
        if exc.code != DEJA_REPONDU:
            raise


async def repondre(i, text, view=None):
    kwargs = dict(content=text, ephemeral=True, allowed_mentions=SILENCE)
    if view is not None:
        kwargs["view"] = view
    if not i.response.is_done():
        try:
            return await i.response.send_message(**kwargs)
        except discord.HTTPException as exc:
            if exc.code != DEJA_REPONDU:
                raise
    await i.followup.send(**kwargs)


class Confirmation(discord.ui.View):
    """Accord en message privé : une minute, une seule fois, propriétaire seulement."""

    def __init__(self, salon, proposition):
        super().__init__(timeout=60)
        self.salon = salon
        self.proposition = proposition
        self.limit = time.monotonic() + 60

    async def interaction_check(self, i):
        return await garde_interaction(
            i,
            getattr(self.salon, "cfg", None),
            action="confirmation_reglages",
            owner_repli=self.salon.owner,
        )

    @discord.ui.button(label="Confirmer", style=discord.ButtonStyle.danger)
    async def oui(self, i, button):
        await self._decider(i, True)

    @discord.ui.button(label="Annuler", style=discord.ButtonStyle.secondary)
    async def non(self, i, button):
        await self._decider(i, False)

    async def _decider(self, i, accept):
        salon = self.salon
        if i.guild is not None or not salon.proprietaire(i, salon_ok=False):
            if not salon.proprietaire(i, salon_ok=False):
                journal_refus_securite(getattr(i.user, "id", None), "confirmation_reglages_decider")
            return await repondre(i, REFUS_PROPRIETAIRE)
        await accuser(i)
        async with salon.lock:
            if salon.pending is not self or time.monotonic() >= self.limit:
                return await repondre(i, "Demande périmée.")
            salon.pending = None
            self.stop()
            msg = salon.appliquer(self.proposition) if accept else "Modification annulée."
        await i.edit_original_response(content=msg, view=None)
        await salon.actualiser()

    async def on_timeout(self):
        if self.salon.pending is self:
            self.salon.pending = None


class SaisieMontant(discord.ui.Modal):
    valeur = discord.ui.TextInput(label="Montant en euros", max_length=12)

    def __init__(self, salon, cle, titre):
        super().__init__(title=titre, timeout=180)
        self.salon = salon
        self.cle = cle
        self.valeur.default = str(salon.actuels().get(cle, ""))

    async def on_submit(self, i):
        if not self.salon.proprietaire(i):
            journal_refus_securite(getattr(i.user, "id", None), "modal_montant")
            return await repondre(i, REFUS_PROPRIETAIRE)
        await self.salon.proposer(i, {self.cle: self.valeur.value})


class SaisieFiltre(discord.ui.Modal, title="Mots-clés (RAM)"):
    # 1800 caractères : 40 mots de 40 lettres. Discord refuse une modale déjà trop remplie.
    inclus = discord.ui.TextInput(
        label="Obligatoires : au moins un doit être présent",
        style=discord.TextStyle.paragraph,
        placeholder="corsair, kingston",
        max_length=1800,
        required=False,
    )
    exclus = discord.ui.TextInput(
        label="Exclus, séparés par des virgules",
        style=discord.TextStyle.paragraph,
        placeholder="reconditionné, sans garantie",
        max_length=1800,
        required=False,
    )

    def __init__(self, salon):
        super().__init__(timeout=180)
        self.salon = salon
        cfg = salon.cfg_live()
        self.inclus.default = ", ".join(cfg.get("mots_inclus") or [])
        self.exclus.default = ", ".join(cfg.get("mots_exclus") or [])

    async def on_submit(self, i):
        if not self.salon.proprietaire(i):
            journal_refus_securite(getattr(i.user, "id", None), "modal_filtre")
            return await repondre(i, REFUS_PROPRIETAIRE)
        await self.salon.proposer(
            i, {"mots_inclus": self.inclus.value, "mots_exclus": self.exclus.value}
        )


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
        # Même verrou que #autobuy et #autocop : les trois modifient le pilote.
        self.lock = panneaux.lock if panneaux is not None else asyncio.Lock()
        self.moteur = None  # moteur d'achat, s'il tourne dans ce programme
        self.avertissement = ""

    def cfg_live(self):
        """Relit les réglages dans self.cfg, le dictionnaire que lit aussi le moteur."""
        lisibles = reglages.relire(self.cfg)
        self.avertissement = (
            "" if lisibles else "⚠️ Réglages illisibles, les dernières valeurs lues restent en service.\n"
        )
        return self.cfg

    def texte(self):
        etat = reglages.resume(self.root, self.cfg_live(), self.moteur)
        return "**Salon de réglages**\n" + self.avertissement + etat

    def proprietaire(self, i, salon_ok=True):
        cfg = cfg_pour_garde(self.cfg, self.owner)
        if not est_proprietaire_discord(getattr(getattr(i, "user", None), "id", None), cfg):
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

    def actuels(self):
        """Valeurs enregistrées, comparables à une proposition."""
        cfg = self.cfg_live()
        return dict(
            cfg,
            dry_run=cfg.get("dry_run_choisi", cfg.get("dry_run", True)),
            budget_jour=f"{reglages.budget_jour_centimes(self.root, cfg) / 100:.2f}",
            pause=reglages.pause_active(self.root),
        )

    def arreter_autocop(self):
        """Arrête Autocop et périme son activation en attente. Vrai s'il était actif."""
        if self.panneaux is not None:
            self.panneaux.pending = None
        etat = pilote.charger(self.root)
        if not (etat.get("arme") or etat.get("confirme")):
            return False
        pilote.sauvegarder(self.root, dict(etat, arme=False, confirme=False))
        return True

    def appliquer(self, changements):
        """Enregistre des changements vérifiés. Renvoie la réponse à afficher."""
        pause = changements.get("pause")
        propres = {k: v for k, v in changements.items() if k != "pause"}
        lignes = ["Réglage enregistré."]
        try:
            if propres:
                # Arrêté d'abord : jamais actif avec des limites que personne n'a confirmées.
                if self.arreter_autocop():
                    lignes.append(AUTOCOP_ARRETE)
                reglages.enregistrer(propres, cfg=self.cfg_live())
                # Le moteur lit les limites d'Autocop dans le pilote, pas dans reglages.json.
                etat = pilote.charger(self.root)
                limites = {}
                if "budget_jour" in propres:
                    limites["budget_euros"] = float(propres["budget_jour"])
                if "plafond_livre_euros" in propres and "plafond_euros" in etat:
                    livre = float(propres["plafond_livre_euros"])
                    limites["plafond_euros"] = min(float(etat["plafond_euros"]), livre)
                if limites:
                    pilote.sauvegarder(self.root, {**etat, **limites})
            if pause is True:
                reglages.pauser(self.root)
            elif pause is False:
                reglages.reprendre(self.root)
        except ValueError as exc:
            return str(exc) or "Valeur refusée."
        except OSError as exc:
            logging.warning("Réglage non enregistré (%s)", type(exc).__name__)
            return VERROUILLE
        if self.cfg_live()["dry_run"] and propres.get("dry_run") is False:
            lignes.append("Relance Lancer-Autobuy.bat pour l'appliquer. D'ici là, tout reste en simulation.")
        if (pause or propres.get("dry_run")) and reglages.achat_en_cours(self.moteur):
            lignes.append("⚠️ Un achat est déjà lancé. Vérifie Edge et Vinted.")
        return "\n".join([*lignes, self.texte()])

    async def proposer(self, i, proposition, pause=None):
        """Passage unique des boutons, modales et commandes."""
        if not self.proprietaire(i, salon_ok=False):
            journal_refus_securite(getattr(i.user, "id", None), "proposer_reglage")
            return await repondre(i, REFUS_PROPRIETAIRE)
        if pause is not None:
            proposition = dict(proposition, pause=pause)
        await accuser(i, ephemeral=True, thinking=True)
        async with self.lock:
            try:
                reponse = await self.traiter(i, proposition)
            except OSError as exc:
                logging.warning("Réglage non traité (%s)", type(exc).__name__)
                reponse = VERROUILLE
        await repondre(i, reponse)
        await self.actualiser()

    async def traiter(self, i, proposition):
        """Applique un changement, ou demande l'accord en privé s'il est sensible."""
        actuels = self.actuels()
        propres = {k: v for k, v in proposition.items() if k != "pause"}
        try:
            changements = reglages.preparer(propres, actuels) if propres else {}
        except ValueError as exc:
            return str(exc) or "Valeur refusée."
        if "pause" in proposition:
            changements["pause"] = proposition["pause"]
        self.pending = None  # toute nouvelle demande remplace la précédente
        changements = {k: v for k, v in changements.items() if v != actuels.get(k)}
        if not changements:
            return "C'est déjà réglé comme ça.\n" + self.texte()
        reprise_reelle = changements.get("pause") is False and not self.cfg.get("dry_run", True)
        if not reglages.sensible(changements) and not reprise_reelle:
            return self.appliquer(changements)
        # Comme dans #autocop, une modification arrête Autocop sans attendre l'accord.
        arret = ""
        if not reprise_reelle and self.arreter_autocop():
            arret = AUTOCOP_ARRETE + "\n"
        demande = [
            f"{LIBELLES[k]} : {lisible(k, actuels.get(k))} → **{lisible(k, v)}**"
            for k, v in changements.items()
        ]
        if changements.get("dry_run") is False:
            demande.append(
                f"Un clic sur AUTOBUY pourra payer jusqu'à {actuels['plafond_livre_euros']} € livré, "
                "sans autre question."
            )
        if changements.get("source_annonces") == "vinted":
            demande.append("Le bot ouvrira lui-même des pages Vinted.")
        if reprise_reelle:
            demande.append("Autocop reprendra s'il était actif.")
        vue = Confirmation(self, changements)
        try:
            await i.user.send(
                "**Confirmation privée requise sous 60 secondes.**\n" + "\n".join(demande),
                view=vue,
                allowed_mentions=SILENCE,
            )
        except discord.HTTPException:
            return arret + "Message privé impossible. Aucun changement."
        self.pending = vue
        return arret + "Confirme en message privé sous 60 secondes."

    async def ouvrir_montant(self, i, cle, titre):
        if not self.proprietaire(i):
            journal_refus_securite(getattr(i.user, "id", None), "ouvrir_montant")
            return await repondre(i, REFUS_PROPRIETAIRE)
        await i.response.send_modal(SaisieMontant(self, cle, titre))

    async def ouvrir_filtre(self, i):
        if not self.proprietaire(i):
            journal_refus_securite(getattr(i.user, "id", None), "ouvrir_filtre")
            return await repondre(i, REFUS_PROPRIETAIRE)
        await i.response.send_modal(SaisieFiltre(self))

    async def bouton(self, i, action, valeur=None):
        if not self.proprietaire(i):
            journal_refus_securite(getattr(i.user, "id", None), f"bouton_reglage:{action}")
            return await repondre(i, REFUS_PROPRIETAIRE)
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
        if action == "niche":
            actuelles = list(self.actuels().get("niches_actives") or ["ddr5"])
            try:
                nouvelles = _basculer_niche(actuelles, valeur)
            except ValueError as exc:
                return await repondre(i, str(exc))
            return await self.proposer(i, {"niches_actives": nouvelles})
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
            ("Mots-clés", "filtre", None, discord.ButtonStyle.secondary),
            ("Simulation", "dry", True, discord.ButtonStyle.success),
            ("Mode réel", "dry", False, discord.ButtonStyle.danger),
            ("Source dossier", "source", "dossier", discord.ButtonStyle.secondary),
            ("Source Vinted", "source", "vinted", discord.ButtonStyle.secondary),
            ("Pause", "pause", None, discord.ButtonStyle.danger),
            ("Reprendre", "reprendre", None, discord.ButtonStyle.success),
            ("Niche DDR4", "niche", "ddr4", discord.ButtonStyle.secondary),
        ]
        for n, (label, action, valeur, style) in enumerate(boutons):
            b = discord.ui.Button(
                label=label, custom_id=f"reglage:{action}:{n}", style=style
            )

            async def callback(i, a=action, v=valeur):
                await self.bouton(i, a, v)

            b.callback = callback
            view.add_item(b)

        async def _garde_vue(i, salon=self):
            return await garde_interaction(
                i, salon.cfg, action="vue_reglages", owner_repli=salon.owner
            )

        view.interaction_check = _garde_vue
        return view

    async def actualiser(self):
        """Rafraîchit ce panneau, et ceux du pilote qui montrent les mêmes limites.

        Le réglage est déjà enregistré : un panneau en retard n'est pas un échec."""
        try:
            if getattr(self.panneaux, "reglages", None) is self:
                await self.panneaux.actualiser()
            else:
                await self.afficher()
        except discord.HTTPException as exc:
            logging.warning("Panneaux non rafraîchis (%s)", type(exc).__name__)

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
    ch = matches[0] if len(matches) == 1 and prive(matches[0], int(owner)) else None
    salon = SalonReglages(root, owner, cfg, ch, prive, panneaux, mp)
    if isinstance(client, discord.Client):
        await publier_commandes(client, guild, salon)
    if ch is None:
        return salon
    if salon.ch.permissions_for(guild.me).read_message_history:
        async for message in salon.ch.history(limit=50):
            if message.author.id == client.user.id and message.content.startswith(
                "**Salon de réglages**"
            ):
                salon.msg = message
                break
    await salon.actualiser()
    return salon


async def publier_commandes(client, guild, salon):
    """Publie /statut et /reglages sur ce serveur seulement.

    Le bot iPhone utilise la même application Discord : une publication globale
    effacerait toutes ses commandes. Il a déjà /reglage et /filtre, d'où les noms."""
    # Enregistre seulement. La publication slash se fait ensuite en arrière-plan,
    # une fois /autocop, /revente et /serveur aussi déclarées.
    enregistrer_commandes(client, lambda: salon, guild)


def enregistrer_commandes(client, salon_getter, guild=None):
    """Déclare les commandes, sur un seul serveur si guild est donné."""
    portee = {} if guild is None else {"guild": guild}
    tree = getattr(client, "tree", None)
    if tree is None:
        tree = app_commands.CommandTree(client)
        client.tree = tree
    brancher_arbre(
        tree,
        lambda: (salon_getter().cfg if salon_getter() is not None else {}),
        lambda: (salon_getter().owner if salon_getter() is not None else None),
    )

    @tree.error
    async def erreur(interaction: discord.Interaction, error: app_commands.AppCommandError):
        if not isinstance(error, app_commands.CommandNotFound):  # commande du bot iPhone
            logging.error("Commande en échec", exc_info=error)

    def salon():
        s = salon_getter()
        if s is None:
            raise RuntimeError("Salon de réglages indisponible")
        return s

    async def garde(i):
        s = salon_getter()
        if s is None or not est_proprietaire_discord(
            getattr(getattr(i, "user", None), "id", None),
            cfg_pour_garde(getattr(s, "cfg", None), getattr(s, "owner", None)),
        ):
            journal_refus_securite(getattr(getattr(i, "user", None), "id", None), "commande_reglages")
            await repondre(i, REFUS_PROPRIETAIRE)
            return None
        return s

    groupe = app_commands.Group(
        name="reglages",
        description="Réglages live Autobuy DDR5",
        default_permissions=discord.Permissions(administrator=True),
    )

    @tree.command(name="statut", description="État live de l'Autobuy DDR5", **portee)
    @app_commands.default_permissions(administrator=True)
    async def statut(interaction: discord.Interaction):
        s = await garde(interaction)
        if s is None:
            return
        await repondre(interaction, s.texte())

    @groupe.command(name="filtre", description="Gérer les mots exclus et les mots obligatoires")
    @app_commands.describe(
        action="ajouter, retirer ou liste",
        mot="Mot à ajouter ou retirer",
        liste="Mots exclus par défaut",
    )
    @app_commands.choices(
        action=[
            app_commands.Choice(name="liste", value="liste"),
            app_commands.Choice(name="ajouter", value="ajouter"),
            app_commands.Choice(name="retirer", value="retirer"),
        ],
        liste=[
            app_commands.Choice(name="mots exclus", value="mots_exclus"),
            app_commands.Choice(name="mots obligatoires (au moins un)", value="mots_inclus"),
        ],
    )
    async def filtre(
        interaction: discord.Interaction,
        action: app_commands.Choice[str],
        mot: str | None = None,
        liste: app_commands.Choice[str] | None = None,
    ):
        s = await garde(interaction)
        if s is None:
            return
        cfg = s.cfg_live()
        cle = liste.value if liste else "mots_exclus"
        actuel = list(cfg.get(cle) or [])
        if action.value == "liste":
            lignes = [
                f"{LIBELLES[k]} · {lisible(k, cfg.get(k) or [])}"
                for k in ("mots_inclus", "mots_exclus")
            ]
            return await repondre(interaction, "\n".join(lignes))
        if not mot:
            return await repondre(interaction, "Indique un mot.")
        if action.value == "ajouter":
            actuel = ", ".join([*actuel, mot])  # plusieurs mots possibles, séparés par des virgules
        else:
            actuel = [m for m in actuel if m.lower() != mot.strip().lower()]
        await s.proposer(interaction, {cle: actuel})

    @groupe.command(name="voir", description="Afficher les réglages actuels")
    async def voir(interaction: discord.Interaction):
        s = await garde(interaction)
        if s is None:
            return
        await repondre(interaction, s.texte())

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

    @groupe.command(
        name="ddr4",
        description="Activer ou désactiver la niche DDR4 (recherche/CRM, hors autocop)",
    )
    async def ddr4_cmd(interaction: discord.Interaction, actif: bool):
        s = await garde(interaction)
        if s is None:
            return
        actuelles = list(s.actuels().get("niches_actives") or ["ddr5"])
        try:
            nouvelles = _basculer_niche(actuelles, "ddr4", actif=actif)
        except ValueError as exc:
            return await repondre(interaction, str(exc))
        await s.proposer(interaction, {"niches_actives": nouvelles})

    tree.add_command(groupe, **portee)
    return tree


async def alerter_discord(texte, owner_id, mp=None, cop=None, root=None):
    """Alerte urgente 3DS/captcha : MP propriétaire + salon autocop."""
    owner = discord.Object(id=int(owner_id))
    # Le titre vient du vendeur : un lien déguisé ne doit pas s'afficher dans une urgence.
    contenu = f"<@{owner.id}> **URGENCE AUTOBUY**\n{discord.utils.escape_markdown(str(texte))}"
    mentions = discord.AllowedMentions(
        users=[owner], roles=False, everyone=False, replied_user=False
    )
    embed = None
    try:
        from style_discord import embed_urgent

        embed = embed_urgent(discord.utils.escape_markdown(str(texte)))
    except Exception:
        embed = None
    envoyes = 0
    if mp is not None:
        try:
            kwargs = dict(allowed_mentions=mentions)
            if embed is not None:
                kwargs["embed"] = embed
            await mp.send(contenu, **kwargs)
            envoyes += 1
        except Exception:
            logging.warning("Alerte MP impossible.")
    if cop is not None:
        try:
            kwargs = dict(allowed_mentions=mentions)
            if embed is not None:
                kwargs["embed"] = embed
            await cop.send(contenu, **kwargs)
            envoyes += 1
        except Exception:
            logging.warning("Alerte autocop impossible.")
    if root is not None:
        reglages.noter_alerte(root, texte)
    return envoyes > 0


def brancher_alertes(engine, owner_id, mp=None, panneaux=None):
    cop = getattr(panneaux, "cop", None) if panneaux is not None else None

    async def notifier(texte):
        return await alerter_discord(
            texte, owner_id, mp=mp, cop=cop, root=getattr(engine, "root", None)
        )

    engine.notifier = notifier
    engine.alerte_urgente = notifier
    return notifier
