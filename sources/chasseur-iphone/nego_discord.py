"""Partie Discord du radar « à négocier » : salon, passages réguliers et commandes /nego."""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime

import discord
from discord import app_commands

import autobuy
import envoi
import nego
import nego_suite
import nego_envoi
import nego_x2
import questions
import vinted
from moteur import euros, nombre

log = logging.getLogger("chasseur")
VIOLET, GRIS = 0x9B59B6, 0x95A5A6
ICONES = {"ram": "🧠", "ssd": "💾", "iphone": "📱", "pc": "💻"}


def embed_nego(n: nego.Nego, plafond: float = 0) -> discord.Embed:
    cout = n.offre + vinted.frais_protection(n.offre) + n.port
    e = discord.Embed(title=f"{ICONES[n.type]} {n.titre}"[:256], url=n.url, color=VIOLET, description="\n".join(filter(None, [
        f"🤝 **Propose {n.offre} €** au lieu de {euros(n.prix)}",
        f"💰 Marge à ce prix : **~{euros(round(n.marge(n.offre)))}**",
        f"🛑 Ne dépasse pas **{n.maximum} €**" + (f" (il reste ~{euros(round(n.marge(n.maximum)))})" if n.maximum < n.prix else f" : même au prix affiché, il reste ~{euros(round(n.marge(n.prix)))}"),
        f"💳 Environ {euros(round(cout))} tout compris : au-dessus de ton plafond de {euros(plafond)}, n'envoie pas avant de pouvoir payer" if plafond and cout > plafond else "",
        *(f"• {x}" for x in n.notes)])))
    e.add_field(name="🔎 Lu dans l'annonce", value=n.nom[:1000], inline=False)
    f = n.fiche
    e.add_field(name="👤 Vendeur", value=(f"⭐ {f.note} · {f.avis} avis" if f.avis else "aucun avis") + (f" · en ligne {f.ajoute}" if f.ajoute else ""), inline=False)
    e.add_field(name="💬 Message à copier", value=f"```{n.message}```", inline=False)
    if n.image:
        e.set_thumbnail(url=n.image)
    e.set_footer(text="1. Copie et envoie  2. « Je l'ai envoyée »  3. Dis-moi ce qu'il répond. 25 offres par jour maximum sur Vinted.")
    return e


ACTIONS = {"envoyee": ("Je l'ai envoyée", "📨"), "prix": ("Il propose un prix", "💬"), "accepte": ("Il accepte", "✅"), "refuse": ("Il refuse", "❌")}


def vue_nego(url: str, id_: int | None = None) -> discord.ui.View:
    v = discord.ui.View(timeout=None)
    v.add_item(discord.ui.Button(label="Ouvrir l'annonce", emoji="🤝", url=url, row=0))
    for a in ACTIONS if id_ else ():
        v.add_item(BoutonNego(a, id_))
    return v


def _reponse(base, id_: int, vendeur: float | None) -> str:
    situation, prix, message = nego_suite.repondre(base, id_, vendeur)
    conseil = {"accord": f"✅ **{euros(prix or 0)}, c'est dans nos prix.** Regarde encore les photos, puis envoie :",
               "contre": f"💬 **On coupe la poire en deux : {euros(prix or 0)}.** Envoie :",
               "dernier": f"🛑 **Notre maximum : {euros(prix or 0)}.** Après, on arrête. Envoie :",
               "merci": "👋 **Trop cher, on s'arrête là.** Tu peux envoyer :"}[situation]
    return f"{conseil}\n```{message}```"


class ModalPrix(discord.ui.Modal, title="Combien il en demande ?"):
    prix = discord.ui.TextInput(label="Son prix, en euros", placeholder="Exemple : 45", max_length=8)

    def __init__(self, id_: int):
        super().__init__()
        self.id_ = id_

    async def on_submit(self, interaction: discord.Interaction):
        try:
            p = nombre(self.prix.value)
            assert 0 < p < 10000
        except (ValueError, AssertionError):
            return await interaction.response.send_message("❌ Écris juste un nombre, par exemple 45.", ephemeral=True)
        await interaction.response.send_message(_reponse(interaction.client.base, self.id_, p), ephemeral=True)


class BoutonNego(discord.ui.DynamicItem[discord.ui.Button], template=r"nego:(?P<action>envoyee|prix|accepte|refuse):(?P<id>\d+)"):
    """Suivi d'une négociation. Le bot ne contacte personne : il dit quoi répondre."""

    def __init__(self, action: str, id_: int):
        label, emoji = ACTIONS[action]
        super().__init__(discord.ui.Button(label=label, emoji=emoji, row=1, style=discord.ButtonStyle.primary if action == "envoyee" else discord.ButtonStyle.secondary,
                                           custom_id=f"nego:{action}:{id_}"))
        self.action, self.id_ = action, id_

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["action"], int(match["id"]))

    async def callback(self, interaction: discord.Interaction):
        base = interaction.client.base
        if not autobuy.est_proprietaire(interaction):
            return await interaction.response.send_message("🔒 Seul le propriétaire négocie ici.", ephemeral=True)
        n = nego_suite.lire(base, self.id_)
        if n is None:
            return await interaction.response.send_message("Cette négociation est trop ancienne.", ephemeral=True)
        if self.action == "envoyee":
            if not nego_suite.envoyee(base, self.id_):  # le même bouton sert encore après une contre-offre
                return await interaction.response.send_message("👍 Cette négociation est terminée." if n["etape"] in ("accord", "fini") else
                                                               f"📨 C'est noté : tu en es à {euros(n['derniere'])}. Dis-moi ce qu'il répond.", ephemeral=True)
            return await interaction.response.send_message(f"📨 C'est noté : {euros(n['offre'])} envoyés. Sans réponse, je te prépare une relance dans un jour.", ephemeral=True)
        if self.action == "prix":
            return await interaction.response.send_modal(ModalPrix(self.id_))
        if self.action == "accepte":
            prix = n["derniere"] or n["offre"]
            nego_suite.ecrire(base, self.id_, etape="accord", relance_le=None)
            return await interaction.response.send_message(f"🎉 **Accord à {euros(prix)} !** Regarde encore les photos, vérifie que le prix affiché a baissé, puis paie sur Vinted. Si le prix n'a pas bougé, envoie :\n"
                                                           f"```{nego_suite.texte('accord', n['langue'] or 'fr', prix)}```", ephemeral=True)
        await interaction.response.send_message(_reponse(base, self.id_, None), ephemeral=True)


class BoutonNegocier(discord.ui.DynamicItem[discord.ui.Button], template=r"negocier:(?P<id>\d+)"):
    """🤝 sous une bonne affaire : prix à proposer, message dans la langue du vendeur, puis le suivi. C'est toujours toi qui envoies."""

    def __init__(self, id_: int):
        super().__init__(discord.ui.Button(label="Négocier", emoji="🤝", row=0, style=discord.ButtonStyle.primary, custom_id=f"negocier:{id_}"))
        self.id_ = id_

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["id"]))

    async def callback(self, interaction: discord.Interaction):
        base = interaction.client.base
        if not autobuy.est_proprietaire(interaction):
            return await interaction.response.send_message("🔒 Seul le propriétaire négocie ici.", ephemeral=True)
        type_ = questions.categorie(base, self.id_)[0]
        if type_ == "vet":
            return await interaction.response.send_message("👕 Je ne calcule pas d'offre pour les vêtements.", ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            n = await asyncio.to_thread(nego.proposer, base, type_, self.id_)
        except vinted.AnnonceIntrouvable:
            return await interaction.followup.send("❌ L'annonce a été supprimée.", ephemeral=True)
        except (vinted.BlocageVinted, vinted.PageEnErreur, OSError):
            return await interaction.followup.send("🤷 Vinted n'a pas répondu, réessaie dans une minute.", ephemeral=True)
        if n is None:
            return await interaction.followup.send("🙅 Pas d'offre à faire : elle est vendue ou réservée, ou même avec 35 % de remise il ne te resterait pas assez.", ephemeral=True)
        await interaction.followup.send(embed=embed_nego(n, base.get("plafond_achat")), view=vue_nego(n.url, n.id), ephemeral=True)


async def relancer(bot):
    """Poste dans le salon les relances du jour, prêtes à copier."""
    for r in await asyncio.to_thread(nego_suite.a_relancer, bot.base):
        [m] = await envoi.alerter(bot, [], bot.base.get("nego_salon"), lambda r=r: {"view": vue_nego(r["url"], r["id"]), "embed": discord.Embed(
            title=f"⏰ Relance · {r['titre']}"[:256], url=r["url"], color=VIOLET, description="Pas de réponse depuis un jour ? Envoie une seule fois :\n"
            f"```{nego_suite.texte('relance', r['langue'] or 'fr', r['derniere'])}```")}) or [None]
        if m is None:  # rien n'est arrivé : la relance n'est pas perdue, elle revient dans une heure
            nego_suite.ecrire(bot.base, r["id"], relance_le=time.time() + 3600)


async def _publier(bot, n: nego.Nego):
    try:
        salon = bot.get_channel(bot.base.get("nego_salon")) or await bot.fetch_channel(bot.base.get("nego_salon"))
        m = await salon.send(embed=embed_nego(n, bot.base.get("plafond_achat")), view=vue_nego(n.url, n.id))
    except discord.HTTPException as e:
        log.warning("Salon à négocier : %s", e)
        return
    with bot.base.cnx() as db:
        db.execute("UPDATE nego SET message=? WHERE id=?", (m.id, n.id))


async def passage(bot) -> int:
    """Retire les annonces vendues, puis en propose de nouvelles."""
    boucle = asyncio.get_running_loop()
    for _, message in await asyncio.to_thread(nego.fermees, bot.base):
        try:
            salon = bot.get_channel(bot.base.get("nego_salon")) or await bot.fetch_channel(bot.base.get("nego_salon"))
            await salon.get_partial_message(message).delete()
        except discord.HTTPException:
            pass
    return await asyncio.to_thread(nego.passe, bot.base, lambda n: asyncio.run_coroutine_threadsafe(_publier(bot, n), boucle).result(30))


async def boucle_nego(bot):
    await bot.wait_until_ready()
    await asyncio.sleep(90)  # laisse démarrer les autres
    base = bot.base
    nego_x2.preparer(base)
    while not bot.is_closed():
        if base.interne("nego_x2_actif")=="1":
            if nego_x2.disponible(bot) and nego_x2.echeance(base, datetime.now()):
                try:
                    async with asyncio.timeout(165):
                        await nego_envoi.passage(bot)
                    base.interne("nego_x2_erreur","")
                except vinted.BlocageVinted:
                    vinted.session_bloquee.set()
                    base.interne("nego_x2_erreur","Blocage Vinted")
                except Exception as exc:
                    base.interne("nego_x2_erreur",str(exc)[:100] if type(exc) is RuntimeError else type(exc).__name__)
                    log.warning("Nego x2 interrompue (%s)",type(exc).__name__)
            await asyncio.sleep(1)
            continue
        dernier = float(base.interne("nego_dernier") or 0)
        if base.get("nego_salon"):
            try:
                await relancer(bot)
            except discord.HTTPException as e:
                log.warning("Relance : %s", e)
        if (base.get("nego_actif") and not base.calme_jusqua() and base.get("nego_salon") and not base.get("pause") and 9 <= datetime.now().hour < 23
                and bot.bloque_jusqua <= time.time() and time.time() - dernier >= base.get("nego_heures") * 3600):
            base.interne("nego_dernier", time.time())
            try:
                await passage(bot)
            except vinted.BlocageVinted as e:
                log.warning("À négocier : Vinted freine (%s), je réessaie au prochain passage", e)
                base.interne("ralenti", time.time() + 6 * 3600)
            except Exception:
                log.exception("Erreur pendant le radar à négocier")
        await asyncio.sleep(120)


def enregistrer_commandes_nego(bot, admin):
    base = bot.base
    groupe = app_commands.Group(name="nego", description="Annonces qui dorment, à négocier")

    async def ok(interaction, texte):
        await interaction.response.send_message(texte, ephemeral=True)

    @groupe.command(name="voir", description="Réglages du radar à négocier")
    async def voir(interaction: discord.Interaction):
        with base.cnx() as db:
            ouvertes = db.execute("SELECT COUNT(*) FROM nego WHERE statut='ouverte'").fetchone()[0]
        g, dernier = base.get, float(base.interne("nego_dernier") or 0)
        e = discord.Embed(title="🤝 À négocier", color=VIOLET, description=("🟢 Actif" if g("nego_actif") else "⏸️ En pause") + f" · {ouvertes} annonces ouvertes")
        e.add_field(name="Salon", value=f"<#{g('nego_salon')}>" if g("nego_salon") else "aucun")
        e.add_field(name="Budget max", value=f"{euros(g('nego_budget'))} tout compris")
        if base.interne("nego_x2_actif")=="1":
            date=int(float(base.interne("nego_x2_prochain") or 0))
            e.add_field(name="ChatGPT x2",value=f"Kits DDR4/DDR5, 9 h - 19 h, 17-39 min. Prochain passage <t:{date}:R>. Chrome requis.")
        else:
            e.add_field(name="Passage", value=f"toutes les {g('nego_heures'):g} h, de 9 h à 23 h" + (f"\ndernier <t:{int(dernier)}:R>" if dernier else ""))
        await interaction.response.send_message(embed=e, ephemeral=True)

    @groupe.command(name="budget", description="Prix maximum tout compris des annonces proposées (admins)")
    @admin
    async def budget(interaction: discord.Interaction, maximum: app_commands.Range[int, 10, 5000]):
        base.set("nego_budget", maximum)
        await ok(interaction, f"✅ Je propose des annonces jusqu'à {maximum} € tout compris.")

    @groupe.command(name="actif", description="Active ou met en pause le radar (admins)")
    @admin
    async def actif(interaction: discord.Interaction, actif: bool):
        base.set("nego_actif", actif)
        await ok(interaction, "▶️ Radar actif." if actif else "⏸️ Radar en pause.")

    @groupe.command(name="chercher", description="Cherche tout de suite des annonces à négocier (admins)")
    @admin
    async def chercher(interaction: discord.Interaction):
        if base.interne("nego_x2_actif")=="1":
            return await ok(interaction,"Le mode x2 est actif. Utilise /nego suivi pour consulter les offres.")
        if not base.get("nego_salon"):
            return await ok(interaction, "❌ Aucun salon réglé.")
        await interaction.response.defer(ephemeral=True, thinking=True)
        base.interne("nego_dernier", time.time())
        try:
            n = await passage(bot)
        except vinted.BlocageVinted:
            return await interaction.followup.send("Vinted me freine en ce moment, réessaie plus tard.", ephemeral=True)
        await interaction.followup.send(f"🤝 {n} nouvelle(s) annonce(s) dans <#{base.get('nego_salon')}>." if n else "Rien de nouveau à négocier pour l'instant.", ephemeral=True)

    @groupe.command(name="x2", description="Activer ou couper les offres automatiques ChatGPT sur kits DDR4 et DDR5")
    async def x2(interaction: discord.Interaction, actif: bool):
        if interaction.user.id != bot.proprietaire_id:
            return await ok(interaction,"Commande r\u00e9serv\u00e9e au propri\u00e9taire.")
        nego_x2.preparer(base)
        if actif:
            base.interne("nego_x2_prochain",nego_x2.prochain(datetime.now()).timestamp())
            base.set("nego_actif", True)
        base.interne("nego_x2_actif","1" if actif else "0")
        await ok(interaction, "Offres par message actives entre 9 h et 19 h. Chrome connect\u00e9 requis. Aucun achat par ce module." if actif else "Envois automatiques coup\u00e9s. Le radar classique reprend si actif.")

    @groupe.command(name="suivi", description="Derniers accords et offres automatiques x2")
    async def suivi(interaction:discord.Interaction):
        if interaction.user.id != bot.proprietaire_id:
            return await ok(interaction,"Commande r\u00e9serv\u00e9e au propri\u00e9taire.")
        nego_x2.preparer(base)
        with base.cnx() as db:
            lignes=db.execute("SELECT id,statut,derniere FROM nego_x2 WHERE statut!='hors cible' ORDER BY controle DESC LIMIT 10").fetchall()
        texte="\n".join(f"{r[0]} - {r[1]} - {r[2] or 0} EUR" for r in lignes) or "Aucune offre."
        erreur=base.interne("nego_x2_erreur")
        await ok(interaction,texte+("\nDernier incident : "+erreur if erreur else ""))

    bot.tree.add_command(groupe)
