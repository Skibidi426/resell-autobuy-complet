"""Partie Discord de la RAM : alerte, boucle de surveillance et commandes /ram."""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone

import discord
from discord import app_commands

import autobuy
import envoi
import ram
import references
import vinted
from moteur import euros, moins_cotisations
from moteur_ram import EvaluationRam, estimer, journaliser_ram, marche, nom_classe, verifier_lien_ram

log = logging.getLogger("chasseur")
VERT, JAUNE, ROUGE, BLEU = 0x2ECC71, 0xF1C40F, 0xE74C3C, 0x5865F2


def embed_ram(ev: EvaluationRam, pepite: bool) -> discord.Embed:
    r = ev.ram
    tete = "⛔" if ev.exclue else "🔥 PÉPITE" if pepite else "🧠"
    e = discord.Embed(title=f"{tete} {r.nom} · {euros(ev.prix)}"[:256], url=ev.url, color=ROUGE if ev.exclue else VERT if pepite else JAUNE,
                      timestamp=datetime.now(timezone.utc))
    lignes = [f"⛔ **{ev.exclue}**"] if ev.exclue else []
    lignes += [f"💰 **Marge potentielle : ~{euros(ev.marge)}**",
               f"*revente ~{euros(ev.valeur)} − achat {euros(ev.total)} − port {euros(ev.port)}{moins_cotisations(ev)}*"]
    if ev.mediane:
        lignes.append(f"📊 Prix demandé d'habitude : {euros(round(ev.mediane))}")
    if ev.fiche and ev.fiche.description:
        extrait = " ".join(ev.fiche.description.split())
        lignes.append("\n> " + (extrait[:277] + "…" if len(extrait) > 280 else extrait))
    e.description = "\n".join(lignes)[:4000]
    e.add_field(name="⚙️ Barrette", value="\n".join([
        f"Type : **{f'DDR{r.type}' if r.type else '?'}** · **{r.total or '?'} Go**" + (f" ({r.nb}×{r.unite})" if r.nb > 1 else ""),
        f"Pour : **{ {'portable': 'PC portable', 'fixe': 'PC fixe', 'serveur': 'serveur'}.get(r.format, 'à vérifier')}**" + (" *(supposé)*" if r.format_deduit else ""),
        " · ".join(filter(None, [f"{r.mhz} MHz" if r.mhz else "", f"CL{r.cl}" if r.cl else "", r.marque, "RGB" if r.rgb else "", ev.etat])) or "-"]))
    e.add_field(name="📈 Revente", value=f"~{euros(ev.valeur)}\n*{ev.source}*" + (f"\n{', '.join(ev.detail)}" if ev.detail else ""))
    f = ev.fiche
    if f and f.vendeur:
        e.add_field(name="👤 Vendeur", value=f"{f.vendeur}\n" + (f"⭐ {f.note} · {f.avis} avis" if f.avis else "aucun avis") + (f"\n🕐 {f.ajoute}" if f.ajoute else ""))
    if ev.notes:
        e.add_field(name="⚠️ À savoir", value="\n".join(f"• {x}" for x in ev.notes)[:1024], inline=False)
    if ev.image:
        e.set_image(url=ev.image)
    e.set_footer(text="Vérifie avant d'acheter : lis l'étiquette sur la photo. Marge = estimation.")
    return e


async def diffuser_ram(bot, ev: EvaluationRam, vue_annonce):
    base = bot.base
    pepite = ev.marge >= base.get("ram_marge_mp")
    log.info("Alerte RAM%s : %s à %s, marge ~%s", " (à vérifier)" if ev.douteuse else "", ev.ram.nom, euros(ev.prix), euros(ev.marge))
    try:
        bot.achat.alerte(bot, ev)
    except Exception:
        log.exception("AUTOCOP DDR5 indisponible")
    autobuy.lancer_auto(bot, ev)
    try:
        journaliser_ram(ev)
    except OSError:
        log.exception("Journal des alertes")
    if await bot.eclairs.completer(ev.annonce_id, embed_ram(ev, pepite), vue_annonce(ev.annonce_id, ev.url)):
        return  # déjà prévenu : le message vient d'être complété
    if ev.douteuse:  # deviné : seulement pour la veille, qui lit l'étiquette sur les photos
        return
    # Le seuil MP des abonnés est réglé pour les téléphones : la RAM a le sien.
    await envoi.alerter(bot, [a["user_id"] for a in base.abonnes()] if pepite else [], base.get("ram_salon"),
                        lambda: {"embed": embed_ram(ev, pepite), "view": vue_annonce(ev.annonce_id, ev.url)})


async def boucle_ram(bot, vue_annonce):
    """La RAM passe devant tout le reste, avec son propre rythme."""
    await bot.wait_until_ready()
    pause = 0
    if (reste := float(bot.base.interne("pause_ram") or 0) - time.time()) > 0:
        log.warning("RAM : pause demandée par Vinted, reprise dans %d min", reste // 60 + 1)
        await asyncio.sleep(reste)
    boucle = asyncio.get_running_loop()

    rappels = bot.eclairs.rappels("ram_salon")

    def tour():
        return bot.scanner_ram.tour(tout_de_suite, *rappels)

    def tout_de_suite(ev):
        envoi.lancer(boucle, diffuser_ram(bot, ev, vue_annonce), "Alerte RAM")

    while not bot.is_closed():
        attente = bot.rythme("ram_intervalle")
        if bot.base.get("ram_actif") and not bot.base.get("pause") and bot.bloque_jusqua <= time.time():
            debut = time.time()
            try:
                await asyncio.to_thread(tour)
                pause = 0
                attente = max(3, attente - (time.time() - debut))
            except vinted.BlocageVinted as e:
                pause = min(max(pause * 2, 3600), 6 * 3600)
                attente = pause
                bot.base.interne("pause_ram", time.time() + pause)
                bot.base.interne("ralenti", time.time() + pause + 6 * 3600)
                log.warning("RAM : Vinted freine (%s), pause de %d min", e, pause // 60)
            except Exception:
                log.exception("Erreur pendant le tour RAM")
        await asyncio.sleep(attente)


def enregistrer_commandes_ram(bot, admin, vue_annonce):
    base = bot.base
    groupe = app_commands.Group(name="ram", description="Barrettes de RAM pas chères")

    async def ok(interaction, texte):
        await interaction.response.send_message(texte, ephemeral=True)

    @groupe.command(name="voir", description="Tous les réglages et chiffres de la RAM")
    async def voir(interaction: discord.Interaction):
        with base.cnx() as db:
            total, alertes = db.execute("SELECT COUNT(*), SUM(statut='alerte') FROM ram WHERE vu_le>? AND statut!='releve'", (time.time() - 86400,)).fetchone()
        g = base.get
        e = discord.Embed(title="🧠 RAM", color=BLEU, description=("🟢 Surveillance active" if g("ram_actif") else "⏸️ En pause")
                          + f" · {total} annonces et {alertes or 0} alertes sur 24 h")
        e.add_field(name="Salon", value=f"<#{g('ram_salon')}>" if g("ram_salon") else "aucun")
        e.add_field(name="Marge min / pépite", value=f"{euros(g('ram_marge'))} / {euros(g('ram_marge_mp'))}")
        e.add_field(name="Rentabilité min", value=f"{g('ram_rentabilite')} % du prix payé")
        e.add_field(name="Types", value=" · ".join(f"DDR{n} {'✅' if g(f'ram_ddr{n}') else '❌'}" for n in (3, 4, 5)))
        e.add_field(name="Port compté", value=euros(g("ram_port")))
        await interaction.response.send_message(embed=e, ephemeral=True)

    @groupe.command(name="salon", description="Salon des alertes RAM (par défaut : celui-ci) (admins)")
    @admin
    async def salon(interaction: discord.Interaction, salon: discord.TextChannel | None = None):
        cible = salon or interaction.channel
        if cible is None or isinstance(cible, discord.DMChannel):
            return await ok(interaction, "❌ Utilise cette commande dans un salon de serveur.")
        base.set("ram_salon", cible.id)
        await ok(interaction, f"✅ La RAM arrivera dans {cible.mention}.")

    @groupe.command(name="actif", description="Active ou met en pause la surveillance de la RAM (admins)")
    @admin
    async def actif(interaction: discord.Interaction, actif: bool):
        base.set("ram_actif", actif)
        await ok(interaction, "▶️ Surveillance de la RAM active." if actif else "⏸️ Surveillance de la RAM en pause.")

    @groupe.command(name="marge", description="Marge minimale, marge d'une pépite (MP) et % minimum du prix payé (admins)")
    @admin
    async def marge(interaction: discord.Interaction, euros_min: app_commands.Range[int, 0, 500], pepite: app_commands.Range[int, 0, 1000] | None = None,
                    pourcentage: app_commands.Range[int, 0, 200] | None = None):
        base.set("ram_marge", euros_min)
        if pepite is not None:
            base.set("ram_marge_mp", pepite)
        if pourcentage is not None:
            base.set("ram_rentabilite", pourcentage)
        await ok(interaction, f"✅ Alerte RAM dès {euros_min} € de marge et {base.get('ram_rentabilite')} % du prix payé, MP dès {euros(base.get('ram_marge_mp'))}.")

    @groupe.command(name="types", description="Quels types de RAM surveiller (admins)")
    @admin
    async def types(interaction: discord.Interaction, ddr3: bool | None = None, ddr4: bool | None = None, ddr5: bool | None = None):
        for n, v in ((3, ddr3), (4, ddr4), (5, ddr5)):
            if v is not None:
                base.set(f"ram_ddr{n}", v)
        await ok(interaction, "✅ " + " · ".join(f"DDR{n} {'oui' if base.get(f'ram_ddr{n}') else 'non'}" for n in (3, 4, 5)))

    @groupe.command(name="marche", description="Prix demandés sur Vinted par type et capacité")
    async def marche_cmd(interaction: discord.Interaction):
        with base.cnx() as db:
            classes = [x[0] for x in db.execute("SELECT classe FROM ram WHERE classe IS NOT NULL AND abime=0 AND classe NOT LIKE '%?%' AND classe NOT LIKE '%serveur%'"
                                                " GROUP BY classe HAVING COUNT(*)>=5 ORDER BY COUNT(*) DESC LIMIT 25")]
        classes.sort(key=lambda c: (c.split()[0], c.split()[1], int(c.split()[2])))
        lignes = [f"**{nom_classe(c)}** : {euros(round(m['mediane']))} *({m['n']} annonces)*" for c in classes if (m := marche(base, c))]
        await interaction.response.send_message(ephemeral=True, embed=discord.Embed(
            title="🧠 Prix demandés pour la RAM", color=BLEU,
            description="Compte environ 20 % de moins à la revente.\n\n" + ("\n".join(lignes) or "Pas encore assez d'annonces.")))

    @groupe.command(name="etiquette", description="Décode la référence écrite sur une barrette et dit jusqu'où tu peux payer")
    @app_commands.describe(reference="Ce qui est écrit sur l'étiquette, ex. M471A1K43DB1-CWE", nombre="Nombre de barrettes (1 par défaut)")
    async def etiquette(interaction: discord.Interaction, reference: str, nombre: app_commands.Range[int, 1, 8] = 1):
        e = references.decoder(reference[:100])
        if not e or not e.unite:
            return await ok(interaction, "❌ Je ne connais pas cette référence. Je lis Samsung (M471…), SK Hynix (HMA…), Micron (8ATF…), Crucial (CT8G4…) et Kingston (KVR…).")
        nb = nombre * e.nb
        texte = f"🏷️ **{references.resume(e)}**"
        est = await asyncio.to_thread(estimer, base, ram.Ram(type=e.type, format=e.format, total=e.unite * nb, nb=nb, mhz=e.mhz, marque=e.marque)) if e.format != "serveur" else None
        if est:
            maxi = (est[0] * 0.8 - base.get("ram_port") - 0.7) / 1.05  # il doit rester 20 % de marge, frais et port payés
            texte += f"\n{f'{nb} barrettes : revente' if nb > 1 else 'Revente'} vers **{euros(round(est[0]))}** *({est[1]})*\n" + (
                f"Ne paie pas plus de **{euros(int(maxi))}** affichés." if maxi >= 2 else "Trop peu de valeur : laisse tomber.")
        await ok(interaction, texte)

    @groupe.command(name="verifier", description="Analyse une annonce de RAM Vinted : type, valeur, marge")
    async def verifier(interaction: discord.Interaction, lien: str, public: bool = False):
        await interaction.response.defer(ephemeral=not public, thinking=True)
        try:
            ev = await asyncio.to_thread(verifier_lien_ram, base, lien)
        except vinted.BlocageVinted:
            ev = "Vinted me freine en ce moment, réessaie plus tard."
        if isinstance(ev, str):
            await interaction.followup.send(f"❌ {ev}", ephemeral=True)
            return
        await interaction.followup.send(embed=embed_ram(ev, ev.marge >= base.get("ram_marge_mp")), ephemeral=not public)

    bot.tree.add_command(groupe)
