"""Partie Discord des PC portables : alerte, boucle de surveillance et commandes /pc."""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone

import discord
from discord import app_commands

import alarme
import autobuy
import envoi
import pc
import vinted
from moteur import euros, moins_cotisations
from moteur_pc import EvaluationPC, cout, journaliser_pc, marche, nom_classe, verifier_lien_pc

log = logging.getLogger("chasseur")
VERT, JAUNE, ROUGE, ORANGE, GRIS, BLEU = 0x2ECC71, 0xF1C40F, 0xE74C3C, 0xE67E22, 0x95A5A6, 0x5865F2


def embed_pc(ev: EvaluationPC, pepite: bool) -> discord.Embed:
    s, bonne = ev.specs, not ev.exclue
    tete = "⛔" if ev.exclue else "🔥 PÉPITE" if pepite else "💻"
    court = " · ".join(filter(None, [s.cpu or (f"{s.gen}e gén." if s.gen else ""), s.gpu, f"{s.ram} Go" if s.ram else "", s.disque]))
    titre = f"{tete} {s.nom} · {court} · {euros(ev.prix)}" if court else f"{tete} {s.nom} · {euros(ev.prix)}"
    e = discord.Embed(title=titre[:256], url=ev.url, color=ROUGE if ev.exclue else VERT if pepite else JAUNE,
                      timestamp=datetime.now(timezone.utc))
    lignes = []
    if ev.exclue:
        lignes.append(f"⛔ **{ev.exclue}**")
    if ev.reparations:
        lignes.append("❌ **Ce qui ne va pas : " + ", ".join(l.lower() for l, _ in ev.reparations) + "**")
        lignes.append("🔧 Réparation estimée : ~" + euros(sum(c for _, c in ev.reparations)) + " (" + ", ".join(f"{l.lower()} {euros(c)}" for l, c in ev.reparations) + ")")
    elif bonne:
        lignes.append(f"✅ **Rien à réparer d'annoncé** · {ev.etat or 'état ?'}")
    if s.prisee:
        lignes.append("⭐ **Référence recherchée**" + (f" · {s.serie.upper()}" if s.serie else ""))
    if ev.tout_compris <= 100:
        lignes.append("🟢 **Moins de 100 € tout compris**")
    lignes.append(f"💰 **Marge potentielle : ~{euros(ev.marge)}**")
    lignes.append(f"*revente ~{euros(ev.valeur)} − achat {euros(ev.total)} − port {euros(ev.port)}{moins_cotisations(ev)}"
                  + (f" − pièces {euros(sum(c for _, c in ev.reparations))}" if ev.reparations else "") + "*")
    if ev.fiche and ev.fiche.description:
        extrait = " ".join(ev.fiche.description.split())
        lignes.append("\n> " + (extrait[:277] + "…" if len(extrait) > 280 else extrait))
    e.description = "\n".join(lignes)[:4000]
    disque = f"{s.stockage // 1000} To" if s.stockage and s.stockage >= 1000 else f"{s.stockage} Go" if s.stockage else "?"
    e.add_field(name="⚙️ Fiche technique", value="\n".join(filter(None, [
        f"Processeur : **{s.cpu or '?'}**" + (f" ({s.gen}e gén.)" if s.classe.startswith("intel") and "gén" not in s.cpu else ""),
        f"RAM : **{f'{s.ram} Go' if s.ram else '?'}** · Disque : **{disque} {s.disque}**",
        f'Écran : **{s.taille:g}"**' if s.taille else "", f"Carte graphique : **{s.gpu}**" if s.gpu else "",
        "" if s.mac or s.chromebook else f"Windows 11 : **{'oui' if s.windows11 else 'non'}**"])))
    e.add_field(name="📈 Revente", value=f"~{euros(ev.valeur)}\n*{ev.source}*" + (f"\n{', '.join(ev.detail)}" if ev.detail else ""))
    f = ev.fiche
    if f and f.vendeur:
        e.add_field(name="👤 Vendeur", value=f"{f.vendeur}\n" + (f"⭐ {f.note} · {f.avis} avis" if f.avis else "aucun avis")
                    + (f"\n🕐 {f.ajoute}" if f.ajoute else ""))
    if ev.notes:
        e.add_field(name="⚠️ À savoir", value="\n".join(f"• {x}" for x in ev.notes)[:1024], inline=False)
    if ev.image:
        e.set_image(url=ev.image)
    e.set_footer(text="Vérifie avant d'acheter : photo du PC allumé · BIOS sans mot de passe. Marge = estimation.")
    return e


async def diffuser_pc(bot, ev: EvaluationPC, vue_annonce):
    base = bot.base
    pepite = ev.marge >= base.get("pc_marge_mp")
    log.info("Alerte PC%s : %s à %s, marge ~%s", " (à vérifier)" if ev.specs.douteuse else "", ev.specs.nom, euros(ev.prix), euros(ev.marge))
    autobuy.lancer_auto(bot, ev)
    try:
        journaliser_pc(ev)
    except OSError:
        log.exception("Journal des alertes")
    if ev.specs.douteuse:  # modèle pas sûr : seulement pour la veille, qui regarde les photos
        return
    complete = await bot.eclairs.completer(ev.annonce_id, embed_pc(ev, pepite), vue_annonce(ev.annonce_id, ev.url))
    # Pas de MP sous le seuil de l'abonné, ni pour lui répéter l'éclair qui vient d'être complété.
    abonnes = [a["user_id"] for a in base.abonnes() if ev.marge >= a["seuil"] and not bot.eclairs.a_eu_un_mp(ev.annonce_id, a["user_id"])]
    await envoi.alerter(bot, abonnes, None if complete else base.get("pc_salon"),
                        lambda: {"embed": embed_pc(ev, pepite), "view": vue_annonce(ev.annonce_id, ev.url)})


async def boucle_pc(bot, vue_annonce):
    """Une page de portables à chaque tour, et une page de PC fixes une fois sur deux."""
    await bot.wait_until_ready()
    pause = numero = 0
    if (reste := float(bot.base.interne("pause_pc") or 0) - time.time()) > 0:
        log.warning("PC : pause demandée par Vinted, reprise dans %d min", reste // 60 + 1)
        await asyncio.sleep(reste)
    boucle = asyncio.get_running_loop()
    rappels = bot.eclairs.rappels("pc_salon")

    def tout_de_suite(ev):
        envoi.lancer(boucle, diffuser_pc(bot, ev, vue_annonce), "Alerte PC")

    while not bot.is_closed():
        attente = bot.rythme("pc_intervalle")
        if bot.base.get("pc_actif") and not bot.base.get("pause") and bot.bloque_jusqua <= time.time():
            try:
                numero += 1
                await asyncio.to_thread(bot.scanner_pc.tour, tout_de_suite, False, *rappels)
                if bot.base.get("pc_fixe") and numero % 2 == 0:
                    await asyncio.sleep(20)
                    await asyncio.to_thread(bot.scanner_pc.tour, tout_de_suite, True, *rappels)
                pause = 0
            except vinted.BlocageVinted as e:
                pause = min(max(pause * 2, 3600), 6 * 3600)
                attente = pause
                bot.base.interne("pause_pc", time.time() + pause)
                bot.base.interne("ralenti", time.time() + pause + 6 * 3600)
                log.warning("PC : Vinted freine (%s), pause de %d min", e, pause // 60)
            except Exception:
                log.exception("Erreur pendant le tour PC")
        await asyncio.sleep(attente)


def enregistrer_commandes_pc(bot, admin, vue_annonce):
    base = bot.base
    groupe = app_commands.Group(name="pc", description="PC portables pas chers")

    async def ok(interaction, texte):
        await interaction.response.send_message(texte, ephemeral=True)

    @groupe.command(name="voir", description="Tous les réglages et chiffres des PC portables")
    async def voir(interaction: discord.Interaction):
        with base.cnx() as db:
            total, alertes = db.execute("SELECT COUNT(*), SUM(statut='alerte') FROM pc WHERE vu_le>?", (time.time() - 86400,)).fetchone()
        g = base.get
        e = discord.Embed(title="💻 PC portables", color=BLEU, description=("🟢 Surveillance active" if g("pc_actif") else "⏸️ En pause")
                          + f" · {total} annonces et {alertes or 0} alertes sur 24 h")
        e.add_field(name="Salon", value=f"<#{g('pc_salon')}>" if g("pc_salon") else "aucun")
        e.add_field(name="Marge min / pépite", value=f"{euros(g('pc_marge'))} / {euros(g('pc_marge_mp'))}")
        e.add_field(name="Prix surveillés", value=f"{euros(g('pc_prix_min'))} à {euros(g('pc_prix_max'))}" if g("pc_prix_max") else f"tous, dès {euros(g('pc_prix_min'))}")
        e.add_field(name="⭐ Références recherchées", value=f"dès {euros(g('pc_marge_prisee'))} de marge")
        e.add_field(name="Filtres", inline=False, value=" · ".join([
            f"RAM min {g('pc_ram_min')} Go" if g("pc_ram_min") else "RAM : tout", f'écran max {g("pc_taille_max"):g}"' if g("pc_taille_max") else "écran : tout",
            "Windows 11 seulement" if g("pc_windows11") else "Windows 11 : pas obligatoire", "MacBook : oui" if g("pc_mac") else "MacBook : non",
            "PC fixes : oui" if g("pc_fixe") else "PC fixes : non", "Chromebook : oui" if g("pc_chromebook") else "Chromebook : non"]))
        e.add_field(name="Réparations comptées", inline=False, value=" · ".join(f"{l} {euros(cout(base, c))}" for c, (l, _) in pc.COUTS_PC.items()))
        await interaction.response.send_message(embed=e, ephemeral=True)

    @groupe.command(name="salon", description="Salon des alertes PC (par défaut : celui-ci) (admins)")
    @admin
    async def salon(interaction: discord.Interaction, salon: discord.TextChannel | None = None):
        cible = salon or interaction.channel
        if cible is None or isinstance(cible, discord.DMChannel):
            return await ok(interaction, "❌ Utilise cette commande dans un salon de serveur.")
        base.set("pc_salon", cible.id)
        await ok(interaction, f"✅ Les PC arriveront dans {cible.mention}.")

    @groupe.command(name="actif", description="Active ou met en pause la surveillance des PC (admins)")
    @admin
    async def actif(interaction: discord.Interaction, actif: bool):
        base.set("pc_actif", actif)
        await ok(interaction, "▶️ Surveillance des PC active." if actif else "⏸️ Surveillance des PC en pause.")

    @groupe.command(name="marge", description="Marge minimale pour une alerte PC, et marge d'une pépite (admins)")
    @admin
    @app_commands.describe(recherchees="marge minimale pour les séries recherchées (TUF, Legion, ROG, RTX...)")
    async def marge(interaction: discord.Interaction, euros_min: app_commands.Range[int, 0, 1000],
                    pepite: app_commands.Range[int, 0, 2000] | None = None, recherchees: app_commands.Range[int, 0, 1000] | None = None):
        base.set("pc_marge", euros_min)
        if recherchees is not None:
            base.set("pc_marge_prisee", recherchees)
        if pepite is not None:
            base.set("pc_marge_mp", pepite)
        await ok(interaction, f"✅ Alerte PC dès {euros_min} € de marge, pépite dès {euros(base.get('pc_marge_mp'))}.")

    @groupe.command(name="prix", description="Prix affichés à surveiller (maximum 0 = tous les prix) (admins)")
    @admin
    async def prix(interaction: discord.Interaction, maximum: app_commands.Range[int, 0, 10000], minimum: app_commands.Range[int, 1, 5000] = 20):
        if maximum and minimum >= maximum:
            return await ok(interaction, "❌ Le minimum doit être plus petit que le maximum.")
        base.set("pc_prix_min", minimum)
        base.set("pc_prix_max", maximum)
        await ok(interaction, f"✅ PC surveillés de {minimum} à {maximum} €." if maximum else f"✅ Tous les PC, dès {minimum} €.")

    @groupe.command(name="filtres", description="RAM min, taille max, Windows 11, PC fixes, MacBook, Chromebook (admins)")
    @app_commands.describe(ram_min="0 = tout", taille_max="en pouces, 0 = tout (14 = seulement les petits)", windows11="seulement les compatibles",
                           macbook="montrer les MacBook", chromebook="montrer les Chromebook")
    @admin
    async def filtres(interaction: discord.Interaction, ram_min: app_commands.Range[int, 0, 64] | None = None,
                      taille_max: app_commands.Range[float, 0, 20] | None = None, windows11: bool | None = None,
                      macbook: bool | None = None, chromebook: bool | None = None, pc_fixes: bool | None = None):
        for cle, v in (("pc_ram_min", ram_min), ("pc_taille_max", taille_max), ("pc_windows11", windows11), ("pc_mac", macbook), ("pc_chromebook", chromebook), ("pc_fixe", pc_fixes)):
            if v is not None:
                base.set(cle, v)
        await ok(interaction, "✅ Filtres mis à jour. `/pc voir` pour tout voir.")

    @groupe.command(name="piece", description="Ton vrai prix pour une réparation de PC (admins)")
    @app_commands.choices(piece=[app_commands.Choice(name=l, value=c) for c, (l, _) in pc.COUTS_PC.items()])
    @admin
    async def piece(interaction: discord.Interaction, piece: app_commands.Choice[str], prix: app_commands.Range[float, 0, 500]):
        base.interne(f"pc_piece:{piece.value}", prix)
        await ok(interaction, f"✅ {piece.name} : {euros(prix)}.")

    @groupe.command(name="marche", description="Prix demandés sur Vinted par type de processeur")
    async def marche_cmd(interaction: discord.Interaction):
        with base.cnx() as db:
            classes = [r[0] for r in db.execute("SELECT classe FROM pc WHERE classe IS NOT NULL AND abime=0 GROUP BY classe HAVING COUNT(*)>=5 ORDER BY COUNT(*) DESC LIMIT 25")]
        lignes = [(m["mediane"], f"**{nom_classe(c)}** : {euros(round(m['mediane']))} *({m['n']} annonces)*") for c in classes if (m := marche(base, c))]
        await interaction.response.send_message(ephemeral=True, embed=discord.Embed(
            title="💻 Prix demandés, PC en bon état", color=BLEU,
            description="Ramenés à un i5, 8 Go de RAM, SSD 256 Go. Compte environ 20 % de moins à la revente.\n\n"
                        + ("\n".join(x for _, x in sorted(lignes, reverse=True)) or "Pas encore assez d'annonces.")))

    @groupe.command(name="verifier", description="Analyse une annonce de PC portable Vinted : pannes, valeur, marge")
    async def verifier(interaction: discord.Interaction, lien: str, public: bool = False):
        await interaction.response.defer(ephemeral=not public, thinking=True)
        try:
            ev = await asyncio.to_thread(verifier_lien_pc, base, lien)
        except vinted.BlocageVinted:
            ev = "Vinted me freine en ce moment, réessaie plus tard."
        if isinstance(ev, str):
            await interaction.followup.send(f"❌ {ev}", ephemeral=True)
            return
        await interaction.followup.send(embed=embed_pc(ev, ev.marge >= base.get("pc_marge_mp")), ephemeral=not public)

    bot.tree.add_command(groupe)

    # -- alarme du téléphone
    son = app_commands.Group(name="alarme", description="Fait sonner ton téléphone quand une annonce vaut vraiment le coup")

    @son.command(name="installer", description="Comment brancher ton téléphone (admins)")
    @admin
    async def installer(interaction: discord.Interaction):
        await ok(interaction, "**Brancher l'alarme, 2 minutes :**\n1. Installe l'appli **ntfy** (Play Store ou App Store), gratuite et sans compte.\n"
                              f"2. Appuie sur **+** et abonne-toi au sujet : `{alarme.sujet(base)}`\n"
                              "3. Android : dans ntfy → Réglages → Paramètres des canaux → **priorité maximale**, choisis une sonnerie forte et autorise « Ne pas déranger ».\n"
                              "4. Tape `/alarme tester`.\n-# Ne partage pas ce nom de sujet : c'est comme un mot de passe.")

    @son.command(name="tester", description="Fait sonner ton téléphone maintenant (admins)")
    @admin
    async def tester(interaction: discord.Interaction):
        await ok(interaction, f"📳 J'envoie {alarme.SONNERIES} sonneries. Rien ? Refais `/alarme installer`.")

        def essai():
            for i in range(alarme.SONNERIES):
                alarme.publier(alarme.sujet(base), "Test de l'alarme", "Si ça sonne, c'est bon !")
                time.sleep(alarme.ECART)
        try:
            await asyncio.to_thread(essai)
        except OSError as e:
            log.warning("Alarme : %s", e)
            await interaction.followup.send(f"❌ ntfy ne répond pas : {e}", ephemeral=True)

    @son.command(name="active", description="Active ou coupe l'alarme (admins)")
    @admin
    async def active(interaction: discord.Interaction, active: bool):
        base.set("alarme_active", active)
        await ok(interaction, "🔔 Alarme active." if active else "🔕 Alarme coupée.")

    @son.command(name="silence", description="Heures sans sonnerie, ex. 0 à 8 (mets deux fois la même heure pour aucune) (admins)")
    @admin
    async def silence(interaction: discord.Interaction, debut: app_commands.Range[int, 0, 23], fin: app_commands.Range[int, 0, 23]):
        base.set("alarme_silence_debut", debut)
        base.set("alarme_silence_fin", fin)
        await ok(interaction, "🔔 Ça peut sonner à toute heure." if debut == fin else f"🌙 Pas de sonnerie de {debut} h à {fin} h (le MP Discord part quand même).")

    bot.tree.add_command(son)
