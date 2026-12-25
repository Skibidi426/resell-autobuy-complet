"""Panneaux privés du pilote. Aucun appel au moteur d'achat."""
import asyncio
import logging
from decimal import Decimal
from articles_autop import installer_articles
import re
import time
from pathlib import Path
import discord
import pilote
import reglages
from securite_discord import (
    REFUS_PROPRIETAIRE,
    cfg_pour_garde,
    est_proprietaire_discord,
    journal_refus_securite,
)

SILENCE = discord.AllowedMentions.none()
BUDGETS = (20, 30, 50, 70)


def propre(value):
    text = " ".join(str(value).split())
    if re.search(r"https?://|token|secret|cookie|password|bearer|[\w-]{25,}|@", text, re.I):
        return "Contenu masqué"
    return discord.utils.escape_markdown(text[:90])


def prive(ch, owner):
    guild = ch.guild
    if guild.owner_id != owner or ch.permissions_for(guild.default_role).view_channel:
        return False
    if not guild.me or not ch.permissions_for(guild.me).send_messages:
        return False
    return all(target.id in (owner, guild.me.id) or perm.view_channel is not True
               for target, perm in ch.overwrites.items())


async def repondre(i, text):
    fn = i.followup.send if i.response.is_done() else i.response.send_message
    await fn(text, ephemeral=True, allowed_mentions=SILENCE)


def bouton(view, label, key, callback, style=discord.ButtonStyle.secondary):
    b = discord.ui.Button(label=label, custom_id="pilote:" + key, style=style)
    b.callback = callback
    view.add_item(b)


def montant(text):
    value = str(text).strip().removesuffix("€").strip().replace(",", ".")
    if not re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,2})?", value):
        raise ValueError
    c = int(Decimal(value)*100)
    if not 100 <= c <= pilote.BUDGET_MAX_GLOBAL:
        raise ValueError
    return c


class Limites(discord.ui.Modal, title="Plafond et budget Autocop"):
    unitaire = discord.ui.TextInput(label="Par achat, frais compris (€)",max_length=12)
    jour = discord.ui.TextInput(label="Budget quotidien total (€)",max_length=12)

    def __init__(self, panels):
        super().__init__(timeout=180)
        self.panels=panels
        state=pilote.charger(panels.root)
        self.unitaire.default=str(state.get("plafond_euros",panels.plafond_defaut()))
        self.jour.default=str(state["budget_euros"])

    async def on_submit(self, i):
        await self.panels.proposer(i,"limites",(self.unitaire.value,self.jour.value))


class Regle(discord.ui.Modal, title="Nouvelle règle"):
    texte = discord.ui.TextInput(label="Référence et prix maximal", max_length=90,
                                 placeholder="DDR5 16 Go sous 40 €")

    def __init__(self, panels):
        super().__init__(timeout=180)
        self.panels = panels

    async def on_submit(self, interaction):
        await self.panels.proposer(interaction, "ajout", self.texte.value)


class Accord(discord.ui.View):
    def __init__(self, panels, state, proposition=None):
        super().__init__(timeout=60)
        self.panels = panels
        self.state = state
        self.proposition = proposition
        self.limit = time.monotonic() + 60
        bouton(self, "Enregistrer" if proposition else "Activer", "oui", self.oui, discord.ButtonStyle.success)
        bouton(self, "Annuler", "non", self.non)

    async def oui(self, i):
        await self.decider(i, True)

    async def non(self, i):
        await self.decider(i, False)

    async def decider(self, i, accept):
        p = self.panels
        if i.guild is not None or not est_proprietaire_discord(
            i.user.id, cfg_pour_garde(p.cfg, p.owner)
        ):
            journal_refus_securite(getattr(i.user, "id", None), "accord_pilote")
            return await repondre(i, REFUS_PROPRIETAIRE)
        async with p.lock:
            if p.pending is not self or time.monotonic() >= self.limit or pilote.charger(p.root) != self.state:
                return await repondre(i, "Demande périmée.")
            p.pending = None
            self.stop()
            if accept and p.valide() and self.proposition:
                pilote.sauvegarder(p.root, self.proposition)
                status = "Limites enregistrées. Pilote arrêté."
            elif accept and p.valide() and p.cfg.get("autocop",False):
                pilote.sauvegarder(p.root, dict(self.state, arme=True, confirme=True))
                status = "Activation confirmée."
            else:
                status = "Pilote arrêté."
            await i.response.edit_message(content=status, view=None)
            await p.actualiser()

    async def on_timeout(self):
        if self.panels.pending is self:
            self.panels.pending = None


class Panneaux:
    def __init__(self, root, owner, cfg, buy, cop):
        self.root, self.owner, self.cfg = Path(root), int(owner), cfg
        self.buy, self.cop = buy, cop
        self.lock = asyncio.Lock()
        self.pending = None
        self.messages = {}
        self.articles = None
        self.reglages = None

    async def signaler(self, x):
        if self.articles:
            try:
                if await self.articles.signaler(x):
                    reglages.noter_alerte(self.root, f"ARTICLE · {x['titre']} · {x['prix']/100:.2f} €")
            except (discord.HTTPException, OSError, ValueError):
                logging.warning("Alerte article indisponible.")

    def valide(self):
        return self.cop is not None and prive(self.cop,self.owner) and (self.buy is None or prive(self.buy,self.owner))

    def permis(self, i, ch):
        proprio = est_proprietaire_discord(
            getattr(getattr(i, "user", None), "id", None),
            cfg_pour_garde(self.cfg, self.owner),
        )
        return ch is not None and proprio and i.channel_id == ch.id and self.valide()

    def plafond_defaut(self):
        """Plafond livré de la configuration, celui que le moteur applique sans réglage du pilote."""
        return self.cfg.get("plafond_livre_euros") or self.cfg.get("plafond_euros", 50)

    async def limites(self,i):
        if not self.permis(i,self.cop):
            journal_refus_securite(getattr(i.user, "id", None), "pilote_limites")
            return await repondre(i, REFUS_PROPRIETAIRE)
        await i.response.send_modal(Limites(self))

    async def formulaire(self, i):
        if not self.permis(i, self.cop):
            journal_refus_securite(getattr(i.user, "id", None), "pilote_formulaire")
            return await repondre(i, REFUS_PROPRIETAIRE)
        await i.response.send_modal(Regle(self))

    async def proposer(self, i, action, value=None):
        ch = self.buy if action == "budget" or (action=="stop" and self.buy and i.channel_id==self.buy.id) else self.cop
        if not self.permis(i, ch):
            journal_refus_securite(getattr(i.user, "id", None), f"pilote:{action}")
            return await repondre(i, REFUS_PROPRIETAIRE)
        await i.response.defer(ephemeral=True, thinking=True)
        async with self.lock:
            state = pilote.charger(self.root)
            rules = state["regles"]
            proposition = None
            if action == "limites":
                try:
                    plafond, jour = map(montant,value)
                except ValueError:
                    return await repondre(i,f"Montants de 1 à {pilote.BUDGET_MAX_GLOBAL/100:g} €, deux décimales maximum.")
                if plafond > jour:
                    return await repondre(i,"Le budget quotidien doit couvrir le plafond par achat.")
                proposition=dict(state,plafond_euros=plafond/100,budget_euros=jour/100,arme=False,confirme=False)
            elif action == "budget":
                if value not in BUDGETS or value * 100 > pilote.BUDGET_MAX_GLOBAL:
                    return await repondre(i, "Budget refusé.")
                state["budget_euros"] = value
            elif action == "ajout":
                rule = pilote.analyser_reference(value)
                if (not any(rule.get(k) for k in ("go","format","coeur"))
                        or rule["max_centimes"] <= 0 or rule in rules
                        or len(rules) >= 15 or propre(value) == "Contenu masqué"):
                    return await repondre(i, "Règle vide, sensible, trop large, en double ou limite atteinte.")
                rules.append(rule)
            elif action == "retrait":
                if value not in rules:
                    return await repondre(i, "Règle déjà retirée.")
                rules.remove(value)
            elif action == "reprendre":
                if not self.cfg.get("autocop",False):
                    return await repondre(i,"Autocop est désactivé dans la configuration. Les réglages restent disponibles.")
            elif action != "stop":
                return await repondre(i, "Action inconnue.")
            state.update(arme=False, confirme=False)
            pilote.sauvegarder(self.root, state)
            self.pending = None
            msg = "Pilote arrêté."
            if action != "stop" and 0 < float(state["budget_euros"]) * 100 <= pilote.BUDGET_MAX_GLOBAL:
                accord = Accord(self, state, proposition)
                question = "Enregistrer sans activer sous 60 secondes ?" if proposition else "Activer ces réglages sous 60 secondes ?"
                if not proposition and not self.cfg.get("autocop",False):
                    await repondre(i,"Réglages enregistrés. Autocop désactivé dans la configuration.")
                    return await self.actualiser()
                try:
                    await i.user.send(self.resume(proposition or state) + "\n"+question,
                                      view=accord, allowed_mentions=SILENCE)
                    self.pending = accord
                    msg = "Confirme en message privé sous 60 secondes. Pilote suspendu."
                except discord.HTTPException:
                    msg = "Message privé impossible. Pilote arrêté."
            await repondre(i, msg)
            await self.actualiser()

    def resume(self, state):
        mode = "Simulation" if self.cfg.get("dry_run", True) else "ACHATS RÉELS"
        active = self.cfg.get("autocop") and state.get("arme") and state.get("confirme")
        rows = [f"**{mode}** · {'Actif' if active else 'Arrêté'} · {pilote.budget_centimes(state)/100:g} €/jour",
                f"Plafond par achat, frais compris · {state.get('plafond_euros',self.plafond_defaut())} €"]
        if not self.cfg.get("autocop"):
            rows.append("Autocop désactivé dans la configuration.")
        for n, rule in enumerate(state["regles"], 1):
            rows.append(f"{n}. {propre(rule['reference'])[:76]} · {rule['max_centimes']/100:g} € max")
        return "\n".join(rows)

    async def actualiser(self):
        if self.valide():
            await self._afficher()
        if self.reglages is not None:
            await self.reglages.afficher()

    async def _afficher(self):
        state = pilote.charger(self.root)
        buy, cop = discord.ui.View(timeout=None), discord.ui.View(timeout=None)
        for euros in BUDGETS:
            bouton(buy, f"{euros} €", str(euros), lambda i, v=euros: self.proposer(i, "budget", v))
        bouton(buy, "Arrêter", "stop", lambda i: self.proposer(i, "stop"), discord.ButtonStyle.danger)
        bouton(cop, "Plafond et budget", "limites", self.limites, discord.ButtonStyle.primary)
        bouton(cop, "Ajouter une règle", "ajout", self.formulaire)
        bouton(cop, "Activer", "reprendre", lambda i: self.proposer(i,"reprendre"),discord.ButtonStyle.success)
        bouton(cop, "Arrêter", "arreter", lambda i: self.proposer(i,"stop"),discord.ButtonStyle.danger)
        for n, rule in enumerate(state["regles"][:15], 1):
            bouton(cop, f"Retirer {n}", f"del{n}", lambda i, r=rule: self.proposer(i, "retrait", r))
        for ch, view, header in [(self.buy,buy,"Budget journalier"),(self.cop,cop,"Règles automatiques")]:
            if ch is None:
                continue
            body = f"**{header}**\n" + self.resume(state) + "\nToute modification suspend le pilote jusqu’à confirmation privée."
            if ch.id in self.messages:
                try:
                    await self.messages[ch.id].edit(content=body, view=view, allowed_mentions=SILENCE)
                    continue
                except discord.NotFound:
                    pass
            self.messages[ch.id] = await ch.send(body, view=view, allowed_mentions=SILENCE)

    async def trace(self, titre, prix_centimes, resultat):
        if self.valide():
            result = str(resultat).lower()
            if result.startswith("simulation"):
                result = "simulation"
            elif any(word in result for word in ("aucun paiement","arrêt","refusé","désactivé","bloqué")):
                result = "arrêt du moteur"
            elif result not in {"ok","refusé","échec","simulation","annulé","confirmé","en attente","succès","inconnu"}:
                result = "résultat à vérifier"
            texte = f"{propre(titre)} · {int(prix_centimes)/100:.2f} € · {result}"
            embed = None
            try:
                from style_discord import embed_systeme

                embed = embed_systeme("Trace Autocop", texte, niche="autocop")
            except Exception:
                embed = None
            kwargs = dict(allowed_mentions=SILENCE)
            if embed is not None:
                kwargs["embed"] = embed
            await self.cop.send(texte, **kwargs)
            reglages.noter_alerte(self.root, f"AUTOCOP · {titre} · {int(prix_centimes)/100:.2f} € · {result}")


async def installer(client, root, owner, cfg):
    pairs = []
    for guild in client.guilds:
        if guild.owner_id != int(owner):
            continue
        groups = [[c for c in guild.text_channels if c.name == name and prive(c, int(owner))]
                  for name in ("autobuy","autocop")]
        if all(len(group) == 1 for group in groups):
            pairs.append((groups[0][0],groups[1][0]))
    if len(pairs) == 1:
        panels = Panneaux(root, owner, cfg, *pairs[0])
        guild = panels.buy.guild
    else:
        guilds = [g for g in client.guilds if g.owner_id == int(owner)]
        if len(guilds) != 1:
            return None
        guild = guilds[0]
        channels = [ch for ch in guild.text_channels if ch.name=="autocop"]
        if not channels and getattr(guild.me,"guild_permissions",None) and guild.me.guild_permissions.manage_channels:
            perms={guild.default_role:discord.PermissionOverwrite(view_channel=False),
                   guild.me:discord.PermissionOverwrite(view_channel=True,send_messages=True,read_message_history=True)}
            channels=[await guild.create_text_channel("autocop",overwrites=perms,reason="Réglages privés Autocop")]
        cop = channels[0] if len(channels)==1 and prive(channels[0],int(owner)) else None
        panels = Panneaux(root, owner, cfg, None, cop)
    pilote.amorcer(root, cfg)
    for ch in (panels.buy, panels.cop):
        if ch is None:
            continue
        if ch.permissions_for(ch.guild.me).read_message_history:
            async for message in ch.history(limit=100):
                if message.author.id == client.user.id and message.content.startswith(("**Budget journalier**","**Règles automatiques**")):
                    if ch.id not in panels.messages:
                        panels.messages[ch.id] = message
                    elif message.components:
                        await message.edit(content="Réglages déplacés vers " + panels.messages[ch.id].jump_url,
                                           view=None, allowed_mentions=SILENCE)
    await panels.actualiser()
    try:
        panels.articles = await installer_articles(panels, prive, guild)
    except (discord.HTTPException, OSError, ValueError):
        logging.warning("Installation du salon autop impossible.")
    try:
        from salon_reglages import installer_reglages

        panels.reglages = await installer_reglages(
            client, root, owner, cfg, prive, guild, panneaux=panels
        )
    except (discord.HTTPException, OSError, ValueError, AttributeError):
        logging.warning("Installation du salon reglages impossible.")
        panels.reglages = None
    return panels if panels.articles or panels.valide() else None
