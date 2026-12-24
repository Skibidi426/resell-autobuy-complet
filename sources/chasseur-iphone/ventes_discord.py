"""Partie Discord du tracker : boucle de vérification, tableau « ce qui se vend vraiment » et commandes /ventes."""
from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime

import discord
from discord import app_commands

import annonce
import pc
import ram
import ssd
import ventes
import vinted
from moteur import euros

log = logging.getLogger("chasseur")
VERT, BLEU = 0x2ECC71, 0x5865F2
TITRES = {"ram": "🧠 RAM", "ssd": "💾 SSD", "pc": "💻 PC", "iphone": "📱 iPhone", "niche": "🧪 Niches à l'essai"}


def pluriel(n: int, mot: str) -> str:
    return f"{n} {mot}{'s' if n > 1 else ''}"


def ligne(b: ventes.Bilan) -> str:
    c = b.conseil
    if c is None:
        return f"**{ventes.nom(b.type, b.classe)}** · {pluriel(b.vendues, 'vente')} sur {b.suivies}, trop tôt"
    etoile = "✅" if b.confiance == "fiable" else "🟡"
    return (f"{etoile} **{ventes.nom(b.type, b.classe)}** · affiche **{euros(c[0])}**, accepte {euros(c[1])}, pire cas {euros(c[2])}"
            f" · {b.vendues} vendues sur {b.suivies}")


def tableau(base) -> discord.Embed:
    e = discord.Embed(title="📊 Ce qui se vend vraiment", color=VERT,
                      description="Je relis des annonces déjà vues pour savoir lesquelles sont parties, et à quel prix affiché.\n"
                                  "✅ fiable (15 ventes ou plus) · 🟡 premier avis (5 à 14)")
    tous = ventes.bilans(base)
    a = ventes.bilan(base, "alerte", "toutes")
    if a.suivies >= 5:
        autres = [b for b in tous if b.type in TITRES and b.type != "niche"]
        v, s = sum(b.vendues for b in autres), sum(b.suivies for b in autres)
        e.add_field(name="🎯 Mes alertes", inline=False, value=f"**{a.vendues} sur {a.suivies}** étaient parties un à deux jours après ({round(100 * a.part)} %)."
                                                               + (f" Les annonces ordinaires : {v} sur {s} ({round(100 * v / s)} %)." if s >= 20 else "") + "\nPlus l'écart est grand, plus le bot trouve de vraies affaires.")
    for type_, titre in TITRES.items():
        du_type = [b for b in tous if b.type == type_]
        surs = [b for b in du_type if b.conseil][:7]
        if surs:
            e.add_field(name=titre, value="\n".join(ligne(b) for b in surs)[:1024], inline=False)
        elif du_type:
            e.add_field(name=titre, value=f"{pluriel(sum(b.vendues for b in du_type), 'vente')} sur {pluriel(sum(b.suivies for b in du_type), 'annonce')} et "
                                          f"{pluriel(len(du_type), 'référence')} : pas encore assez pour un conseil (il en faut 5 par référence).", inline=False)
    c = ventes.compte(base)
    e.set_footer(text=f"{sum(c.values())} annonces suivies · {c.get('vendue', 0)} vendues · prix affichés, l'acheteur a pu négocier")
    e.timestamp = discord.utils.utcnow()
    return e


async def maj_tableau(bot):
    """Un seul message, modifié à chaque fois : pas de pollution."""
    base = bot.base
    salon = await bot.salon_infos()
    if salon is None or not ventes.compte(base):
        return
    e = await asyncio.to_thread(tableau, base)
    if (ancien := base.interne("ventes_message")):
        try:
            await salon.get_partial_message(int(ancien)).edit(embed=e)
            return
        except discord.NotFound:
            pass
        except discord.HTTPException as err:
            log.warning("Tableau des ventes : %s", err)
            return
    m = await salon.send(embed=e)
    base.interne("ventes_message", str(m.id))


async def boucle_ventes(bot):
    """Une page à la fois, lentement. S'arrête deux heures si Vinted freine."""
    base = bot.base
    await asyncio.to_thread(ventes.preparer, base)
    await bot.wait_until_ready()
    dernier_tableau, faits = 0.0, 0
    while not bot.is_closed():
        attente = base.get("ventes_intervalle")
        pause = max(float(base.interne("pause_ventes") or 0), bot.bloque_jusqua) - time.time()
        if base.get("ventes_actif") and not base.get("pause") and pause <= 0:
            try:
                r = await asyncio.to_thread(ventes.un_controle, base)
                if r is None:
                    attente = 1800  # tout est à jour
                else:
                    faits += 1
                    if r[1] == "inconnu":
                        log.warning("Tracker : statut illisible pour %s", r[0]["url"])
                    if faits % 20 == 0:
                        log.info("Tracker : %s", ventes.compte(base))
            except vinted.BlocageVinted as e:
                base.interne("pause_ventes", time.time() + 2 * 3600)
                base.interne("ralenti", time.time() + 6 * 3600)
                log.warning("Tracker : Vinted freine (%s), pause de 2 h", e)
            except Exception:
                log.exception("Tracker")
        if time.time() - dernier_tableau > 3600:
            dernier_tableau = time.time()
            try:
                await maj_tableau(bot)
            except Exception:
                log.exception("Tableau des ventes")
        await asyncio.sleep(attente)


def reconnaitre(texte: str) -> tuple[str, str, object] | None:
    """« 2x8 go ddr4 3200 sodimm » ou « thinkpad t480 i5 16go » -> (type, classe, ce qui a été lu)."""
    t = ssd.normaliser(texte)
    ordinateur = re.search(r"\b(?:4|8|12|16|24|32) ?(?:go|gb)\b.*\bssd\b|\bssd\b.*\b(?:4|8|12|16|24|32) ?(?:go|gb)\b", t) or pc.lire_specs(texte).classe_prix  # de la RAM ET un SSD : c'est un PC
    if not ordinateur and not ssd.pas_un_ssd(texte) and (d := ssd.lire_ssd(texte)).capacite and d.type:
        return "ssd", f"{d.type} {d.capacite}", d
    r = ram.lire_ram(texte)
    if r.type and r.total and not pc.lire_specs(texte).classe_prix:
        return "ram", r.classe, r
    s = pc.lire_specs(texte)
    if s.classe_prix:
        t = texte.lower()  # ici on écrit court : « 16go ssd 256 »
        if not s.ram and (m := re.search(r"\b(4|8|12|16|24|32|64) ?(?:go|gb)\b(?! ?(?:ssd|hdd|nvme)(?! ?\d))", t)):  # « 16go ssd 256 » : 16 de RAM
            s.ram = int(m.group(1))
        if not s.stockage and (m := re.search(r"\b(?:ssd|nvme) ?(128|240|256|480|500|512|1000)\b", t)):
            s.stockage = int(m.group(1))
        return "pc", s.classe_prix, s
    return None


PAS_RECONNU = "Je n'ai pas reconnu. Pour un PC, il me faut le processeur. Écris par exemple `2x8 go ddr4 3200 sodimm`, `ssd nvme 1 to samsung 980 pro` ou `thinkpad t480 i5 16go ssd 256`."


def estimer(base, type_: str, objet):
    import moteur_pc
    import moteur_ram
    import moteur_ssd
    return {"ram": lambda: moteur_ram.estimer(base, objet), "ssd": lambda: moteur_ssd.estimer(base, objet), "pc": lambda: moteur_pc.estimer(base, objet, "", False)}[type_]()


def chiffrer(base, texte: str) -> str | tuple:
    """(type, classe, objet, valeur, source, détail, défauts à écrire), ou la phrase qui explique pourquoi il n'y a pas de prix.

    Le prix appris est celui d'un objet qui marche. Une pièce de PC à changer s'enlève du prix ; une panne sans prix connu empêche tout conseil."""
    lu = reconnaitre(texte)
    if not lu:
        return PAS_RECONNU
    type_, classe, objet = lu
    d = pc.diagnostiquer_pc(texte, objet) if type_ == "pc" else (ram.diagnostiquer_ram if type_ == "ram" else ssd.diagnostiquer_ssd)(texte)
    if d.risques:
        return ("⛔ Tu as noté : " + ", ".join(v[0].lower() + v[1:] for v in d.risques) + ". Je ne donne ni prix ni annonce pour un objet à problème : "
                "répare-le ou teste-le d'abord. Si tu le vends en l'état, écris ce défaut dans l'annonce.")
    est = estimer(base, type_, objet)
    if not est:
        return "Je reconnais l'objet, mais je n'ai pas de prix pour lui."
    valeur, source, detail = est
    import moteur_pc
    pieces = [(libelle, moteur_pc.cout(base, cle)) for cle, libelle in d.reparations] if type_ == "pc" else []
    reste = valeur - sum(c for _, c in pieces)
    if pieces and reste < valeur * 0.3:
        return "⛔ Trop de choses à réparer (" + ", ".join(f"{l[0].lower() + l[1:]} {euros(c)}" for l, c in pieces) + f") pour un objet qui vaut environ {euros(round(valeur))} en bon état. Vends-le pour pièces."
    return type_, classe, objet, reste, source, list(detail) + [f"{l} : −{euros(c)}" for l, c in pieces], [l for l, _ in pieces]


def rediger(base, texte: str) -> str:
    """L'annonce de revente, prête à copier."""
    c = chiffrer(base, texte)
    return c if isinstance(c, str) else annonce.message(annonce.ecrire(c[0], c[2], c[3], c[6]))


def conseil(base, texte: str) -> discord.Embed | str:
    """Le prix de revente conseillé pour un objet décrit en quelques mots."""
    c = chiffrer(base, texte)
    if isinstance(c, str):
        return c
    type_, classe, objet, valeur, source, detail, _ = c
    b = ventes.bilan(base, type_, classe)
    e = discord.Embed(title=f"🏷️ {objet.nom or texte}"[:256], color=BLEU,
                      description=f"Affiche **{euros(round(valeur * 1.08))}**, accepte **{euros(round(valeur))}**, ne descends pas sous **{euros(round(valeur * 0.85))}**.")
    e.add_field(name="D'où vient ce prix", value=source + (("\n" + "\n".join(f"· {d}" for d in detail)) if detail else ""), inline=False)
    e.add_field(name=f"Ventes vues : {ventes.nom(type_, classe)}",
                value=(f"{b.vendues} vendues sur {b.suivies} suivies ({b.confiance})" + (f"\nPrix affiché des vendues : ~{euros(round(b.normal))}" if b.normal else "")
                       + (f"\nCelles qui restent : ~{euros(round(b.en_ligne))}" if b.en_ligne else "")) if b.suivies else "Aucune pour l'instant, le tracker cherche.", inline=False)
    e.set_footer(text="Estimation. Teste l'objet et mets de vraies photos : c'est ce qui fait vendre.")
    return e


def enregistrer_commandes_ventes(bot, admin):
    base = bot.base
    groupe = app_commands.Group(name="ventes", description="Ce qui se vend vraiment, et à quel prix revendre")

    @groupe.command(name="tableau", description="Les références qui partent et les prix conseillés")
    async def voir(interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        await interaction.followup.send(embed=await asyncio.to_thread(tableau, base), ephemeral=True)

    @groupe.command(name="conseil", description="À combien revendre ta RAM, ton SSD ou ton PC")
    @app_commands.describe(objet="Ex. : 2x8 go ddr4 3200 sodimm, ou thinkpad t480 i5 16go ssd 256")
    async def donner(interaction: discord.Interaction, objet: str):
        r = await asyncio.to_thread(conseil, base, objet[:200])
        await interaction.response.send_message(**({"content": r} if isinstance(r, str) else {"embed": r}), ephemeral=True)

    @groupe.command(name="annonce", description="Écrit ton annonce de revente : titre, description, prix et photos à faire")
    @app_commands.describe(objet="Ex. : 2x8 go ddr4 2666 sodimm crucial")
    async def ecrire(interaction: discord.Interaction, objet: str):
        await interaction.response.send_message((await asyncio.to_thread(rediger, base, objet[:200]))[:1990], ephemeral=True)

    @groupe.command(name="actif", description="Active ou coupe le tracker (admins)")
    @admin
    async def actif(interaction: discord.Interaction, actif: bool):
        base.set("ventes_actif", actif)
        await interaction.response.send_message("📊 Tracker actif." if actif else "⏸️ Tracker coupé.", ephemeral=True)

    bot.tree.add_command(groupe)
