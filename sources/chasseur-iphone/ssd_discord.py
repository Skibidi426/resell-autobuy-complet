"""Partie Discord des SSD : alerte, boucle de surveillance et commandes /ssd."""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone

import discord
from discord import app_commands

import autobuy
import envoi
import vinted
from moteur import euros, moins_cotisations
from moteur_ssd import APPRIS_MIN, EvaluationSsd, journaliser_ssd, marche, nom_classe, verifier_lien_ssd

log = logging.getLogger("chasseur")
VERT, JAUNE, ROUGE, BLEU = 0x2ECC71, 0xF1C40F, 0xE74C3C, 0x5865F2


def embed_ssd(ev: EvaluationSsd, pepite: bool) -> discord.Embed:
    s = ev.ssd
    tete = "⛔" if ev.exclue else "🔥 PÉPITE" if pepite else "💾"
    e = discord.Embed(title=f"{tete} {s.nom} · {euros(ev.prix)}"[:256], url=ev.url, color=ROUGE if ev.exclue else VERT if pepite else JAUNE, timestamp=datetime.now(timezone.utc))
    lignes = [f"⛔ **{ev.exclue}**"] if ev.exclue else []
    lignes += [f"💰 **Marge potentielle : ~{euros(ev.marge)}**", f"*revente ~{euros(ev.valeur)} − achat {euros(ev.total)} − port {euros(ev.port)}{moins_cotisations(ev)}*"]
    if ev.mediane:
        lignes.append(f"📊 Prix demandé d'habitude : {euros(round(ev.mediane))}")
    if ev.fiche and ev.fiche.description:
        extrait = " ".join(ev.fiche.description.split())
        lignes.append("\n> " + (extrait[:277] + "…" if len(extrait) > 280 else extrait))
    e.description = "\n".join(lignes)[:4000]
    e.add_field(name="⚙️ Disque", value="\n".join(filter(None, [
        f"**{nom_classe(f'{s.type} {s.capacite}')}**" + (" *(type supposé)*" if s.type_deduit else ""),
        " · ".join(filter(None, [s.modele, s.marque if s.marque.lower() not in s.modele.lower() else "", ev.etat])),
        " · ".join(filter(None, [f"santé {s.sante} %" if s.sante is not None else "", f"{s.heures} h" if s.heures else ""])) or "usure pas indiquée"])))
    e.add_field(name="📈 Revente", value=f"~{euros(ev.valeur)}\n*{ev.source}*" + (f"\n{', '.join(ev.detail)}" if ev.detail else ""))
    f = ev.fiche
    if f and f.vendeur:
        e.add_field(name="👤 Vendeur", value=f"{f.vendeur}\n" + (f"⭐ {f.note} · {f.avis} avis" if f.avis else "aucun avis") + (f"\n🕐 {f.ajoute}" if f.ajoute else ""))
    if ev.notes:
        e.add_field(name="⚠️ À savoir", value="\n".join(f"• {x}" for x in ev.notes)[:1024], inline=False)
    if ev.image:
        e.set_image(url=ev.image)
    e.set_footer(text="Demande une capture CrystalDiskInfo avant d'acheter. Marge = estimation.")
    return e


async def diffuser_ssd(bot, ev: EvaluationSsd, vue_annonce):
    base = bot.base
    pepite = ev.marge >= base.get("ssd_marge_mp")
    log.info("Alerte SSD : %s à %s, marge ~%s", ev.ssd.nom, euros(ev.prix), euros(ev.marge))
    autobuy.lancer_auto(bot, ev)
    try:
        journaliser_ssd(ev)
    except OSError:
        log.exception("Journal des alertes")
    if await bot.eclairs.completer(ev.annonce_id, embed_ssd(ev, pepite), vue_annonce(ev.annonce_id, ev.url)):
        return  # déjà prévenu : le message vient d'être complété
    await envoi.alerter(bot, [a["user_id"] for a in base.abonnes()] if pepite else [], base.get("ssd_salon"),
                        lambda: {"embed": embed_ssd(ev, pepite), "view": vue_annonce(ev.annonce_id, ev.url)})


async def boucle_ssd(bot, vue_annonce):
    await bot.wait_until_ready()
    pause = 0
    if (reste := float(bot.base.interne("pause_ssd") or 0) - time.time()) > 0:
        await asyncio.sleep(reste)
    boucle = asyncio.get_running_loop()
    rappels = bot.eclairs.rappels("ssd_salon")

    def tout_de_suite(ev):
        envoi.lancer(boucle, diffuser_ssd(bot, ev, vue_annonce), "Alerte SSD")

    while not bot.is_closed():
        attente = bot.rythme("ssd_intervalle")
        if bot.base.get("ssd_actif") and not bot.base.get("pause") and bot.bloque_jusqua <= time.time():
            debut = time.time()
            try:
                await asyncio.to_thread(bot.scanner_ssd.tour, tout_de_suite, *rappels)
                pause, attente = 0, max(3, attente - (time.time() - debut))
            except vinted.BlocageVinted as e:
                pause = attente = min(max(pause * 2, 3600), 6 * 3600)
                bot.base.interne("pause_ssd", time.time() + pause)
                bot.base.interne("ralenti", time.time() + pause + 6 * 3600)
                log.warning("SSD : Vinted freine (%s), pause de %d min", e, pause // 60)
            except Exception:
                log.exception("Erreur pendant le tour SSD")
        await asyncio.sleep(attente)


def enregistrer_commandes_ssd(bot, admin):
    base = bot.base
    groupe = app_commands.Group(name="ssd", description="SSD pas chers")

    async def ok(interaction, texte):
        await interaction.response.send_message(texte, ephemeral=True)

    @groupe.command(name="voir", description="Tous les réglages et chiffres des SSD")
    async def voir(interaction: discord.Interaction):
        with base.cnx() as db:
            total, alertes = db.execute("SELECT COUNT(*), SUM(statut='alerte') FROM ssd WHERE vu_le>? AND statut!='releve'", (time.time() - 86400,)).fetchone()
        g = base.get
        e = discord.Embed(title="💾 SSD", color=BLEU, description=("🟢 Surveillance active" if g("ssd_actif") else "⏸️ En pause") + f" · {total} annonces et {alertes or 0} alertes sur 24 h")
        e.add_field(name="Salon", value=f"<#{g('ssd_salon')}>" if g("ssd_salon") else "aucun")
        e.add_field(name="Marge min / pépite", value=f"{euros(g('ssd_marge'))} / {euros(g('ssd_marge_mp'))}")
        e.add_field(name="Rentabilité min", value=f"{g('ssd_rentabilite')} % du prix payé")
        e.set_footer(text=f"Pas d'alerte sur une référence avant {APPRIS_MIN} annonces vues.")
        await interaction.response.send_message(embed=e, ephemeral=True)

    @groupe.command(name="salon", description="Salon des alertes SSD (par défaut : celui-ci) (admins)")
    @admin
    async def salon(interaction: discord.Interaction, salon: discord.TextChannel | None = None):
        cible = salon or interaction.channel
        if cible is None or isinstance(cible, discord.DMChannel):
            return await ok(interaction, "❌ Utilise cette commande dans un salon de serveur.")
        base.set("ssd_salon", cible.id)
        await ok(interaction, f"✅ Les SSD arriveront dans {cible.mention}.")

    @groupe.command(name="reglages", description="Active la surveillance, règle la marge minimale et celle d'une pépite (admins)")
    @admin
    async def reglages(interaction: discord.Interaction, actif: bool | None = None, marge: app_commands.Range[int, 0, 500] | None = None, pepite: app_commands.Range[int, 0, 1000] | None = None):
        for cle, v in (("ssd_actif", actif), ("ssd_marge", marge), ("ssd_marge_mp", pepite)):
            if v is not None:
                base.set(cle, v)
        await ok(interaction, f"✅ SSD {'actif' if base.get('ssd_actif') else 'en pause'}, alerte dès {euros(base.get('ssd_marge'))} de marge, MP dès {euros(base.get('ssd_marge_mp'))}.")

    @groupe.command(name="marche", description="Prix demandés sur Vinted par type et capacité")
    async def marche_cmd(interaction: discord.Interaction):
        with base.cnx() as db:
            classes = [x[0] for x in db.execute("SELECT classe FROM ssd WHERE classe IS NOT NULL AND abime=0 GROUP BY classe HAVING COUNT(*)>=5")]
        classes.sort(key=lambda c: (c.split()[0], int(c.split()[1])))
        lignes = [f"**{nom_classe(c)}** : {euros(round(m['mediane']))}, les moins chers vers {euros(round(m['bas']))} *({m['n']} annonces)*" for c in classes if (m := marche(base, c))]
        await interaction.response.send_message(ephemeral=True, embed=discord.Embed(title="💾 Prix demandés pour les SSD", color=BLEU,
                                                description="Ramenés à une bonne marque en bon état.\n\n" + ("\n".join(lignes) or "Pas encore assez d'annonces.")))

    @groupe.command(name="verifier", description="Analyse une annonce de SSD Vinted : type, usure, marge")
    async def verifier(interaction: discord.Interaction, lien: str, public: bool = False):
        await interaction.response.defer(ephemeral=not public, thinking=True)
        try:
            ev = await asyncio.to_thread(verifier_lien_ssd, base, lien)
        except vinted.BlocageVinted:
            ev = "Vinted me freine en ce moment, réessaie plus tard."
        if isinstance(ev, str):
            await interaction.followup.send(f"❌ {ev}", ephemeral=True)
            return
        await interaction.followup.send(embed=embed_ssd(ev, ev.marge >= base.get("ssd_marge_mp")), ephemeral=not public)

    bot.tree.add_command(groupe)
