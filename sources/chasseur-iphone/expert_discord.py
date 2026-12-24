"""Salon privé d'expertise, sans requêtes aux plateformes de vente."""

import asyncio
import hashlib
import logging
import subprocess
import time

import discord
from discord import app_commands

import crm_conseil
import crm_depenses
import crm_flux
import crm_lecture
import crm_stock
import expert_mobile

CLE = "salon_expert_mobile"
ERREURS = (
    ValueError,
    RuntimeError,
    subprocess.SubprocessError,
    OSError,
    discord.HTTPException,
    SyntaxError,
)
ACCUEIL = (
    "**Expert IA  ·  Achat et réparation**\nColle le texte d’une annonce : la lecture est immédiate et sans IA. "
    "Tu peux aussi ajouter jusqu’à quatre captures, lues par Codex ; masque les données personnelles.\n"
    "Tu obtiens l’avis, le plafond et un message à copier. Vérifie le coût des pièces et les risques avant d’acheter.\n"
    "Une piste enregistrée ne compte pas comme un achat."
)
log = logging.getLogger("expert")


def autorise(bot, user, channel):
    return bool(
        user.id == bot.proprietaire_id
        and channel
        and str(channel.id) == bot.base.interne(CLE)
        and not channel.permissions_for(channel.guild.default_role).view_channel
    )


def echapper(texte):
    return discord.utils.escape_markdown(str(texte))


def couper(lignes, limite=1900):
    """Garde des lignes entières : Discord refuse un message de plus de 2 000 caractères."""
    garde, reste = [], limite
    for i, ligne in enumerate(lignes):
        if len(ligne) + 1 > reste - 20:
            return "\n".join(garde + [f"… et {len(lignes) - i} de plus"])
        garde.append(ligne)
        reste -= len(ligne) + 1
    return "\n".join(garde)


def bloc(texte):
    """Bloc de code, avec le bouton « copier » de Discord."""
    return "```\n" + texte.replace("```", "'" * 3) + "\n```"


def texte_negociation(f, a_verifier=()):
    """Avis, offre et messages prêts à copier. Rien ne part vers le vendeur."""
    if a_verifier and not crm_conseil.bloquants(f):
        avis = "À vérifier"
        lignes = ["**Pas encore d’offre.** Il faut d’abord savoir :"]
        lignes += [f"- {echapper(x)[:150]}" for x in list(dict.fromkeys(a_verifier))[:8]]
    else:
        n = crm_conseil.negociation(f)
        avis = n["avis"]
        lignes = [f"**{avis}**", n["detail"]]
        if "offre" in n:
            lignes.append(
                f"Offre {expert_mobile.euros(n['offre'])} · plafond {expert_mobile.euros(n['plafond'])}"
            )
        if "message" in n:
            lignes += ["Message à copier :", bloc(n["message"])]
    if avis != "À écarter":
        etats = crm_conseil.lire_controles(f.get("controles"))
        if q := crm_conseil.questions(f, etats):
            lignes += ["À demander avant d’acheter :", bloc(q)]
    return couper(lignes)


def texte_lecture(lecture):
    """Résultat de la lecture d'une annonce collée, sans IA."""
    f = lecture["fiche"]
    euros = expert_mobile.euros
    lignes = [f"**{echapper(crm_conseil.nom_complet(f))} · {lecture['avis']}**"]
    montants = [f"Prix lu {euros(f['achat'])}" if f["achat"] else "Prix non trouvé"]
    if f["cible"]:
        montants.append(f"revente indicative {euros(f['cible'])}")
    if f["pieces"]:
        montants.append(f"pièces {euros(f['pieces'])}")
    lignes.append(" · ".join(montants))
    if lecture["avis"] == "Chiffré":
        c = expert_mobile.calcul(f)
        plafond = f"plafond {euros(c['maximum'])}" if c["maximum"] > 0 else "aucun prix ne laisse le bénéfice voulu"
        lignes.append(f"Marge estimée {euros(c['marge'])} · {plafond}")
    lignes.append("Panne : " + echapper(f["panne"]))
    lignes += [f"- {echapper(x)[:200]}" for x in lecture["alertes"]]
    return couper(lignes)


def fiche_connue(base, proprio, origine):
    """La fiche déjà créée pour cette annonce, ou None."""
    if not origine:
        return None
    ref = crm_flux.trouver(base, proprio, origine)
    return ref and next(
        (f for f in crm_stock.liste(base, proprio) if f["id"] == ref), None
    )


def lire_texte(base, proprio, texte):
    """(réponse, fiche à garder ou None, points à vérifier)."""
    lecture = crm_lecture.lire(base, texte)
    reponse = texte_lecture(lecture)
    a_verifier = [] if lecture["avis"] == "Chiffré" else lecture["alertes"] or ["Annonce incomplète"]
    if connue := fiche_connue(base, proprio, lecture["fiche"]["origine"]):
        nom = echapper(crm_conseil.nom_complet(connue))
        return reponse + f"\n**Déjà dans le CRM : {nom}, étape {connue['statut']}.**", None, a_verifier
    return reponse, lecture["fiche"], a_verifier


def resume_stock(lignes, depenses=0, maintenant=None):
    """Ce qu'il faut faire d'abord, ce qui dort, puis le stock."""
    maintenant = maintenant or time.time()
    euros = expert_mobile.euros
    stock = [r for r in lignes if r["statut"] in crm_stock.STATUTS[1:6]]
    capital = sum(
        r["achat"] + r["port"] + r["protection"] + r["pieces"] - (r.get("recu_vendeur") or 0)
        for r in stock
    )
    gain = round(sum(r["calcul"].get("realise", 0) for r in lignes) - depenses, 2)
    texte = [
        "**Stock et ventes**",
        f"Capital en stock {euros(round(capital, 2))} · Bénéfice réalisé {euros(gain)}"
        + (f" ({euros(depenses)} de dépenses générales déduites)" if depenses else ""),
    ]

    def nom(r):
        return (f"{r['quantite']} × " if r.get("quantite", 1) > 1 else "") + echapper(crm_conseil.nom_complet(r)[:65])

    faire = sorted(
        (r for r in lignes if r["afaire"]),
        key=lambda r: (r["afaire"]["rang"], r.get("depuis") or r["date"] or 0),
    )
    if faire:
        texte += ["", f"**À faire ({len(faire)})**"]
        texte += [
            ("🔴 " if r["afaire"]["rang"] == 0 else "- ") + f"{nom(r)} : {r['afaire']['texte']}"
            for r in faire[:8]
        ]
        if len(faire) > 8:
            texte.append(f"… et {len(faire) - 8} autres dans le CRM")
    dort = [(int((maintenant - (r["date"] or maintenant)) / 86400), r) for r in stock]
    dort = sorted((x for x in dort if x[0] >= 30), key=lambda x: -x[0])
    if dort:
        texte += ["", f"**En stock depuis 30 jours ou plus ({len(dort)})**"]
        texte += [f"- {nom(r)} · {r['statut']} · {j} j" for j, r in dort[:5]]
    if stock:
        texte += ["", f"**En stock ({len(stock)})**"]
    for r in stock[:12]:
        reste = 0
        if not r["lot"] and crm_conseil.TELEPHONE.search(r["modele"]):
            etats = crm_conseil.lire_controles(r.get("controles"))
            reste = sum(k not in etats for k in crm_conseil.CONTROLES)
        texte.append(
            f"- {nom(r)} · {r['statut']} · coût {euros(r['calcul']['cout'])}"
            + (f" · {reste} contrôle{'s' if reste > 1 else ''} à faire" if reste else "")
        )
    return couper(texte)


class Decision(discord.ui.View):
    def __init__(self, fiche, ref, a_verifier=(), enregistrable=True):
        super().__init__(timeout=840)
        self.fiche = fiche
        self.ref = ref
        self.a_verifier = a_verifier
        if not enregistrable:
            self.remove_item(self.garder)

    async def interaction_check(self, i):
        return autorise(i.client, i.user, i.channel)

    @discord.ui.button(label="Garder comme piste", style=discord.ButtonStyle.success)
    async def garder(self, i, bouton):
        await i.response.defer()
        try:
            # Même référence à chaque clic : un double clic ne crée jamais deux pistes.
            await asyncio.to_thread(
                crm_stock.sauver, i.client.base, i.user.id, self.fiche, self.ref
            )
        except ValueError as exc:
            return await i.followup.send(f"Piste non enregistrée : {exc}", ephemeral=True)
        await i.edit_original_response(
            content=i.message.content[:1950] + "\n**Piste enregistrée dans le CRM.**",
            view=None,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @discord.ui.button(label="Préparer la négociation")
    async def negocier(self, i, bouton):
        await i.response.send_message(
            texte_negociation(self.fiche, self.a_verifier),
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @discord.ui.button(label="Ignorer")
    async def ignorer(self, i, bouton):
        await i.response.edit_message(
            content="Analyse ignorée. Aucune piste ajoutée.", view=None
        )


class Analyse(discord.ui.Modal, title="Expert achat-revente"):
    def __init__(self):
        super().__init__()
        self.notes = discord.ui.TextInput(
            required=False,
            max_length=4000,
            style=discord.TextStyle.paragraph,
            placeholder="Colle ici le texte de l’annonce : modèle, prix, description…",
        )
        self.photos = discord.ui.FileUpload(required=False, min_values=0, max_values=4)
        self.add_item(
            discord.ui.Label(
                text="Texte de l’annonce",
                description="Suffit à lui seul : lecture immédiate, sans IA",
                component=self.notes,
            )
        )
        self.add_item(
            discord.ui.Label(
                text="Captures (facultatif)",
                description="Lues par l’IA. Masque les coordonnées privées",
                component=self.photos,
            )
        )

    async def on_submit(self, i):
        if not autorise(i.client, i.user, i.channel):
            return await i.response.send_message(
                "Salon privé du propriétaire uniquement.", ephemeral=True
            )
        photos, texte = self.photos.values, self.notes.value.strip()
        if not photos and not texte:
            return await i.response.send_message(
                "Colle le texte de l’annonce ou ajoute au moins une capture.",
                ephemeral=True,
            )
        await i.response.defer(ephemeral=True, thinking=True)
        avant = ""
        if photos:
            try:
                return await self.par_ia(i, photos, texte)
            except ERREURS as exc:
                log.warning("Expert indisponible (%s)", type(exc).__name__)
                if not texte:
                    return await i.followup.send(
                        "Analyse des captures indisponible. Colle le texte de l’annonce, ou vérifie la connexion Codex et les captures JPG, PNG ou WebP de 12 Mo maximum.",
                        ephemeral=True,
                    )
                avant = "*Captures non lues (IA indisponible) : lecture du texte seulement.*\n"
        try:
            reponse, fiche, a_verifier = await asyncio.to_thread(
                lire_texte, i.client.base, i.user.id, texte
            )
        except ValueError as exc:
            return await i.followup.send(avant + str(exc), ephemeral=True)
        await self.repondre(i, avant + reponse, fiche, texte.encode(), a_verifier)

    async def par_ia(self, i, photos, texte):
        if any(a.size > 12 * 1024**2 for a in photos):
            raise ValueError("Taille")
        images = [await a.read() for a in photos]
        async with i.client.verrou_expert:
            donnees = await asyncio.to_thread(expert_mobile.extraire, images, texte)
            fiche, reponse = await asyncio.to_thread(
                expert_mobile.evaluer, i.client.base, donnees
            )
        await self.repondre(i, reponse, fiche, b"".join(images), fiche["a_verifier"])

    async def repondre(self, i, reponse, fiche, empreinte, a_verifier):
        ref = "expert" + hashlib.sha256(str(i.user.id).encode() + empreinte).hexdigest()
        suite = {"view": Decision(fiche, ref, a_verifier)} if fiche else {}
        await i.followup.send(
            reponse[:1990],
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
            **suite,
        )


async def ouvrir(i):
    if not autorise(i.client, i.user, i.channel):
        return await i.response.send_message(
            "Réservé au propriétaire dans #expert-ia.", ephemeral=True
        )
    await i.response.send_modal(Analyse())


class Panneau(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Analyser une annonce",
        style=discord.ButtonStyle.primary,
        custom_id="atelier:expert:v1",
    )
    async def lire(self, i, b):
        await ouvrir(i)


def commandes(bot):
    crm_stock.preparer(bot.base)
    bot.verrou_expert = asyncio.Lock()
    bot.add_view(Panneau())

    @bot.tree.command(
        name="expert", description="Analyser une capture dans le salon privé expert-ia"
    )
    @app_commands.guild_only()
    async def expert(interaction: discord.Interaction):
        await ouvrir(interaction)

    @bot.tree.command(
        name="stock", description="Voir le stock et les marges depuis Discord"
    )
    @app_commands.guild_only()
    async def bilan_mobile(interaction: discord.Interaction):
        if not autorise(bot, interaction.user, interaction.channel):
            return await interaction.response.send_message(
                "Salon privé #expert-ia uniquement.", ephemeral=True
            )
        await interaction.response.defer(ephemeral=True, thinking=True)
        proprio = bot.proprietaire_id
        lignes = await asyncio.to_thread(crm_stock.liste, bot.base, proprio)
        depenses = await asyncio.to_thread(crm_depenses.total, bot.base, proprio)
        await interaction.followup.send(
            resume_stock(lignes, depenses),
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )


async def installer(bot, guild, membre):
    connu = bot.base.interne(CLE)
    canal = bot.get_channel(int(connu)) if connu else None
    if not canal:
        if any(c.name == "expert-ia" for c in guild.text_channels):
            raise RuntimeError("Salon homonyme à vérifier")
        droits = discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            attach_files=True,
            read_message_history=True,
        )
        canal = await guild.create_text_channel(
            "expert-ia",
            topic="Annonces, pannes et prix d’achat maximum. Aucun contact avec les vendeurs.",
            overwrites={
                guild.default_role: discord.PermissionOverwrite(view_channel=False),
                membre: droits,
                guild.me: droits,
            },
        )
        bot.base.interne(CLE, str(canal.id))
    if canal.guild.id != guild.id or not autorise(bot, membre, canal):
        raise RuntimeError("Salon non privé")
    async for msg in canal.history(limit=40):
        if msg.author.id == bot.user.id and any(
            getattr(b, "custom_id", None) == "atelier:expert:v1"
            for r in msg.components
            for b in r.children
        ):
            if msg.content != ACCUEIL:
                await msg.edit(content=ACCUEIL)
            return msg.jump_url
    message = await canal.send(
        ACCUEIL,
        view=Panneau(),
    )
    return (await canal.fetch_message(message.id)).jump_url
