"""Identité visuelle Discord : palette, badges, embeds et stylisation du serveur.

Aucun secret, aucun appel réseau. Les salons critiques ne sont jamais
supprimés ni renommés.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone

# Palette par statut (entiers Discord).
COULEURS = {
    "AUTOCOP_PEPITE": 0x10B981,  # vert émeraude
    "AUTOBUY_ALERTE": 0x2563EB,  # bleu électrique
    "URGENT_3DS_CAPTCHA": 0xF97316,  # rouge / orange
    "REJET_INFO": 0x64748B,  # gris ardoise
    "SUCCES_REVENTE": 0xD4A017,  # or
    "SYSTEME": 0x7C3AED,  # violet
}

SALONS_CRITIQUES = (
    "reglages",
    "autocop",
    "autobuy",
    "reglages-autocop",
    "autop",
)

PLAN_SALONS = {
    "reglages": dict(
        categorie="Pilotage",
        topic="Réglages Autobuy : plafonds, budget, source, pause. Réservé au propriétaire.",
    ),
    "autocop": dict(
        categorie="Pilotage",
        topic="Pilote Autocop : règles, plafond, budget. Confirmation privée pour activer.",
    ),
    "autobuy": dict(
        categorie="Pilotage",
        topic="Budget journalier Autobuy. Aucun paiement sans clic ou règle armée.",
    ),
    "reglages-autocop": dict(
        categorie="Pilotage",
        topic="Presets, simulateur anti-pièges et pause d'urgence Autocop.",
    ),
    "autop": dict(
        categorie="Veille",
        topic="Filtres d'articles : alertes sans paiement automatique.",
    ),
}

GUIDE_ACCUEIL = (
    "**Guide Resell Autobuy**\n"
    "• `#reglages` — plafonds, budget, source, pause\n"
    "• `#autocop` — pilote et règles automatiques\n"
    "• `#reglages-autocop` — presets, simulateur, pause d'urgence\n"
    "• Commandes : `/statut` `/reglages` `/autocop` `/revente` `/serveur styliser`\n"
    "Simulation par défaut. Aucun achat réel tant que `dry_run` reste actif."
)

PREFIXE_GUIDE = "**Guide Resell Autobuy**"


def couleur(statut):
    return COULEURS.get(str(statut or "").upper(), COULEURS["SYSTEME"])


def badge_autocop():
    return "⚡ AUTOCOP"


def badge_autobuy():
    return "🎯 AUTOBUY"


def badge_confiance(score):
    try:
        n = int(score)
    except (TypeError, ValueError):
        n = 0
    return f"🛡️ CONFIANCE {n}/100"


def badge_marge(euros):
    try:
        n = float(euros)
    except (TypeError, ValueError):
        n = 0.0
    signe = "+" if n >= 0 else ""
    if abs(n - round(n)) < 0.05:
        return f"💰 MARGE {signe}{int(round(n))} €"
    return f"💰 MARGE {signe}{n:.2f} €"


def badge_vendeur(note=None, avis=None):
    try:
        note_f = float(note) if note not in (None, "") else None
    except (TypeError, ValueError):
        note_f = None
    try:
        avis_n = int(avis) if avis not in (None, "") else None
    except (TypeError, ValueError):
        avis_n = None
    if avis_n == 0 and not note_f:
        return "⭐ Vendeur sans avis"
    if note_f is None and avis_n is None:
        return "⭐ Vendeur"
    if note_f is None:
        return f"⭐ Vendeur ({avis_n} avis)"
    if avis_n is None:
        return f"⭐ Vendeur {note_f:.1f}"
    return f"⭐ Vendeur {note_f:.1f} ({avis_n} avis)"


def _horodatage(quand=None):
    if isinstance(quand, datetime):
        dt = quand if quand.tzinfo else quand.replace(tzinfo=timezone.utc)
    else:
        dt = datetime.now(timezone.utc)
    return dt.strftime("%d/%m/%Y %H:%M UTC")


def pied(niche=None, extra="", quand=None):
    parts = [_horodatage(quand)]
    if niche:
        parts.append(str(niche))
    if extra:
        parts.append(str(extra))
    return " · ".join(parts)[:2048]


def _discord():
    import discord

    return discord


def _embed(statut, title, description="", *, niche=None, footer_extra="", url=None, quand=None):
    discord = _discord()
    carte = discord.Embed(
        title=str(title or "")[:256],
        description=str(description or "")[:4096],
        color=couleur(statut),
        timestamp=datetime.now(timezone.utc) if quand is None else quand,
    )
    if url:
        carte.url = url
    carte.set_footer(text=pied(niche=niche, extra=footer_extra, quand=quand))
    return carte


def embed_autocop_pepite(annonce, *, niche=None, quand=None):
    x = dict(annonce or {})
    badges = [badge_autocop()]
    if x.get("score_confiance") is not None:
        badges.append(badge_confiance(x.get("score_confiance")))
    if x.get("marge_nette") is not None:
        badges.append(badge_marge(x.get("marge_nette")))
    if x.get("note_vendeur") is not None or x.get("avis_vendeur") is not None:
        badges.append(badge_vendeur(x.get("note_vendeur"), x.get("avis_vendeur")))
    titre = x.get("titre") or "Pépite Autocop"
    prix = x.get("prix")
    prix_txt = ""
    if isinstance(prix, (int, float)):
        prix_txt = f" · {prix / 100:.2f} €" if prix > 200 else f" · {float(prix):.2f} €"
    desc = " · ".join(badges) + "\n\n" + str(x.get("description") or titre)[:800]
    return _embed(
        "AUTOCOP_PEPITE",
        f"{badge_autocop()} {titre}{prix_txt}"[:256],
        desc,
        niche=niche or x.get("niche") or "ddr5",
        url=x.get("url") if not x.get("dry_run", True) else None,
        quand=quand,
    )


def embed_autobuy_alerte(x, cfg, action, extra=None, latence=""):
    """Alerte 1-clic Autobuy. Conserve les fragments exigés par les tests existants."""
    extra = list(extra or [])
    badges = [badge_autobuy()]
    if x.get("score_confiance") is not None:
        badges.append(badge_confiance(x.get("score_confiance")))
    if x.get("marge_nette") is not None:
        badges.append(badge_marge(x.get("marge_nette")))
    if x.get("note_vendeur") is not None or x.get("avis_vendeur") is not None:
        badges.append(badge_vendeur(x.get("note_vendeur"), x.get("avis_vendeur")))
    suffix = (" · " + " · ".join(extra)) if extra else ""
    niche = x.get("niche") or "ddr5"
    if niche == "iphone":
        go = x.get("go") or x.get("stockage") or ""
        modele = x.get("modele") or "iPhone"
        tete = f"{modele}" + (f" · {go} Go" if go else "")
        titre = (
            f"{tete} · {x['prix'] / 100:.2f} € hors frais{suffix}"
        )
    else:
        titre = (
            f"DDR5 · {x['go']} Go · {x['format'] or 'format non précisé'} · "
            f"{x['prix'] / 100:.2f} € hors frais{suffix}"
        )
    discord = _discord()
    title_md = discord.utils.escape_markdown(str(x.get("titre") or ""))
    desc_md = discord.utils.escape_markdown(str(x.get("description") or "")[:550])
    description = (
        " · ".join(badges)
        + f"\n\n**{title_md}**\n{desc_md}\n\n**{action}**"
    )
    carte = _embed(
        "AUTOBUY_ALERTE",
        titre[:256],
        description,
        niche=niche,
        footer_extra=("Valable 90 secondes après import · Clic unique" + (latence or "")),
        url=None if cfg.get("dry_run", True) else x.get("url"),
    )
    plafond_rep = int(cfg.get("budget_reparation_cts", 23000)) if isinstance(cfg, dict) else 23000
    return _enrichir_embed_reparation(carte, x, plafond_total_cts=plafond_rep)


def embed_achat_manuel(x, action, extra=None):
    """Alerte sans bouton : annonce Leboncoin, à ouvrir et acheter soi-même."""
    x = dict(x or {})
    escape = _discord().utils.escape_markdown
    niche = x.get("niche") or "ddr5"
    go = f" · {x['go']} Go" if x.get("go") else ""
    tete = (x.get("modele") or "iPhone") if niche == "iphone" else "DDR5"
    suffix = (" · " + " · ".join(extra)) if extra else ""
    lieu = str(x.get("localisation") or "")
    description = (
        "🟠 LEBONCOIN"
        + (f" · {escape(lieu)}" if lieu else "")
        + f"\n\n**{escape(str(x.get('titre') or ''))}**\n"
        + escape(str(x.get("description") or "")[:550])
        + f"\n\n**{action}**\n{x['url']}"
    )
    carte = _embed(
        "REJET_INFO",
        f"Leboncoin · {tete}{go} · {x['prix'] / 100:.2f} €{suffix}",
        description,
        niche=niche,
        footer_extra="Achat manuel · aucun paiement par le bot",
        url=x["url"],
    )
    return _enrichir_embed_reparation(carte, x)



def _format_euros_cts(centimes):
    return f"{int(centimes or 0) / 100:.2f} €"


def _obtenir_diagnostic_reparation(x, plafond_total_cts=23000):
    diag = x.get("diagnostic_reparation")
    if isinstance(diag, dict) and "cout_total_estime_cts" in diag:
        return diag
    try:
        from diagnostic_reparation import diagnostiquer_annonce_iphone

        plateforme = "leboncoin" if "leboncoin" in str(x.get("url") or "").lower() else "vinted"
        prix_cts = int(x.get("prix_annonce_cts") or x.get("prix") or 0)
        return diagnostiquer_annonce_iphone(
            str(x.get("titre") or ""),
            str(x.get("description") or ""),
            prix_cts,
            plateforme=plateforme,
            plafond_total_cts=int(plafond_total_cts),
        )
    except Exception:
        return None


def _enrichir_embed_reparation(carte, x, *, plafond_total_cts=23000):
    """Enrichit un embed iPhone réparable sans toucher aux embeds RAM."""
    if str(x.get("niche") or "").strip().lower() != "iphone":
        return carte
    diag = _obtenir_diagnostic_reparation(x, plafond_total_cts=plafond_total_cts)
    if not diag or diag.get("exclu") or not diag.get("modele"):
        return carte
    pannes_txt = ", ".join(diag.get("pannes_libelles") or []) or "Aucune panne détectée"
    plafond_cts = int(diag.get("plafond_total_cts") or plafond_total_cts or 23000)
    cout_pieces_cts = int(diag.get("cout_pieces_estime_cts") or 0)
    cout_total_cts = int(diag.get("cout_total_estime_cts") or 0)
    revente_cts = int(diag.get("prix_revente_estime_cts") or 0)
    marge_cts = int(diag.get("marge_nette_estimee_cts") or 0)
    score = int(diag.get("score_confiance") or 0)
    est_pepite = bool(diag.get("est_pepite_reparation"))
    if est_pepite:
        titre_actuel = str(carte.title or "")
        if "Pépite réparation" not in titre_actuel:
            carte.title = f"🔥 Pépite réparation · {titre_actuel}"[:256]
        desc_actuelle = str(carte.description or "")
        if "Pépite réparation" not in desc_actuelle:
            carte.description = ("🔥 **Pépite réparation**\n" + desc_actuelle)[:4096]
    signe = "+" if marge_cts >= 0 else ""
    carte.add_field(name="🔧 Pannes détectées", value=pannes_txt[:1024], inline=False)
    carte.add_field(name="🧩 Coût pièces estimé", value=_format_euros_cts(cout_pieces_cts), inline=True)
    carte.add_field(
        name="💳 Coût tout compris",
        value=f"{_format_euros_cts(cout_total_cts)} / {_format_euros_cts(plafond_cts)} max",
        inline=True,
    )
    carte.add_field(name="🏷️ Revente estimée", value=_format_euros_cts(revente_cts), inline=True)
    carte.add_field(
        name="💰 Marge nette estimée",
        value=f"{signe}{_format_euros_cts(marge_cts)} (confiance {score}/100)",
        inline=True,
    )
    return carte


def embed_pepite_reparation(x, *, diagnostic=None, plafond_total_cts=23000, action="", quand=None):
    """Embed Discord dédié aux alertes iPhone réparables / Pépites réparation."""
    data = dict(x or {})
    data["niche"] = "iphone"
    if isinstance(diagnostic, dict):
        data["diagnostic_reparation"] = diagnostic
    diag = _obtenir_diagnostic_reparation(data, plafond_total_cts=plafond_total_cts) or {}
    est_pepite = bool(diag.get("est_pepite_reparation"))
    modele = diag.get("modele") or data.get("modele") or "iPhone"
    go = diag.get("stockage_go") or data.get("go") or data.get("stockage") or 0
    prix_cts = int(diag.get("prix_annonce_cts") or data.get("prix") or 0)
    tete = f"{modele}" + (f" · {go} Go" if go else "")
    prefixe = "🔥 Pépite réparation · " if est_pepite else "🔧 iPhone réparable · "
    titre = f"{prefixe}{tete} · {_format_euros_cts(prix_cts)}"[:256]
    escape = _discord().utils.escape_markdown
    badges = ["🔥 Pépite réparation"] if est_pepite else ["🔧 Réparation iPhone"]
    if diag.get("score_confiance") is not None:
        badges.append(badge_confiance(diag["score_confiance"]))
    if diag.get("marge_nette_estimee_cts") is not None:
        badges.append(badge_marge(diag["marge_nette_estimee_cts"] / 100))
    corps = (
        " · ".join(badges)
        + f"\n\n**{escape(str(data.get('titre') or modele))}**\n"
        + escape(str(data.get("description") or "")[:500])
    )
    if action:
        corps += f"\n\n**{action}**"
    carte = _embed(
        "AUTOCOP_PEPITE" if est_pepite else "AUTOBUY_ALERTE",
        titre,
        corps,
        niche="iphone",
        url=data.get("url") if not data.get("dry_run", True) else None,
        quand=quand,
    )
    return _enrichir_embed_reparation(carte, data, plafond_total_cts=plafond_total_cts)


def embed_urgent(texte, *, niche=None, quand=None):
    corps = str(texte or "")
    return _embed(
        "URGENT_3DS_CAPTCHA",
        "URGENCE AUTOBUY · 3DS / captcha",
        corps[:1800],
        niche=niche or "systeme",
        footer_extra="Validation manuelle · aucun contournement",
        quand=quand,
    )


def embed_rejet(titre, raison="", *, niche=None, quand=None):
    desc = str(raison or "Annonce écartée par le filtre local.")
    return _embed(
        "REJET_INFO",
        f"Rejet · {titre or 'annonce'}"[:256],
        desc,
        niche=niche or "ddr5",
        quand=quand,
    )


def embed_succes_revente(annonce, *, niche=None, quand=None):
    x = dict(annonce or {})
    titre = x.get("titre") or "Brouillon Vinted"
    prix = x.get("prix_conseille") or x.get("prix") or ""
    marge = x.get("marge")
    lignes = [badge_marge(marge) + "\n"] if marge is not None else []
    lignes += [f"**{titre}**", str(x.get("description") or "")[:1400]]
    if x.get("alerte"):
        lignes.append(f"\n⚠️ {x['alerte']}")
    if x.get("a_confirmer"):
        lignes.append("\n**À confirmer avant de publier** : " + ", ".join(map(str, x["a_confirmer"])))
    desc = "\n".join(lignes)[:2400]
    extra = f"prix conseillé {prix} €" if prix != "" else "brouillon local"
    return _embed(
        "SUCCES_REVENTE",
        f"Revente · {titre}"[:256],
        desc,
        niche=niche or x.get("niche") or "ddr5",
        footer_extra=extra,
        quand=quand,
    )


def _texte_ia(texte, maxi):
    """Texte produit à partir d'une annonce inconnue : ni lien cliquable ni mise en forme."""
    sans_lien = re.sub(r"(?i)(?:https?://|www\.|discord\.gg/)\S+", "(lien retiré)", str(texte or ""))
    return _discord().utils.escape_markdown(" ".join(sans_lien.split()))[:maxi]


def embed_second_avis(annonce, avis, *, quand=None):
    """Avis de l'IA sur une annonce ambiguë. N'achète rien, ne bloque rien."""
    x = dict(annonce or {})
    vigilance = {"faible": "faible", "moyenne": "moyenne", "elevee": "élevée"}.get(avis.get("vigilance"), "inconnue")
    lignes = [f"**{_texte_ia(x.get('titre'), 200)}**", _texte_ia(avis.get("avis"), 600)]
    questions = [f"• {_texte_ia(q, 220)}" for q in avis.get("questions") or []]
    if questions:
        lignes += ["", "**À demander au vendeur**", *questions]
    return _embed(
        "URGENT_3DS_CAPTCHA" if vigilance == "élevée" else "REJET_INFO",
        f"Second avis IA · vigilance {vigilance}",
        "\n".join(lignes),
        niche=x.get("niche") or "ddr5",
        footer_extra="Information seulement, le filtre local décide",
        quand=quand,
    )


def embed_systeme(titre, texte="", *, niche=None, quand=None):
    return _embed(
        "SYSTEME",
        titre or "Système",
        texte or GUIDE_ACCUEIL,
        niche=niche or "systeme",
        quand=quand,
    )


def embed_decision_simu(dec, titre="", prix=""):
    """Simulateur Autocop : le titre commence toujours par « Simulateur »."""
    decision = getattr(dec, "decision", "") or ""
    if decision == "rejet":
        statut = "REJET_INFO"
    elif decision == "autobuy":
        statut = "AUTOBUY_ALERTE"
    else:
        statut = "AUTOCOP_PEPITE"
    discord = _discord()
    badges = [badge_confiance(getattr(dec, "score_confiance", 0))]
    if getattr(dec, "marge_nette", None) is not None:
        badges.append(badge_marge(dec.marge_nette))
    carte = _embed(
        statut,
        f"Simulateur · {str(decision).upper()}",
        discord.utils.escape_markdown(str(titre or ""))[:500]
        + "\n"
        + " · ".join(badges),
        niche=getattr(dec, "modele", None) or "ddr5",
        footer_extra=(f"Prix testé : {prix}" if prix != "" else ""),
    )
    carte.add_field(name="Règle", value=(getattr(dec, "regle", None) or {}).get("nom") or "aucune", inline=True)
    carte.add_field(name="Score anti-arnaque", value=f"{getattr(dec, 'score_confiance', 0)}/100", inline=True)
    carte.add_field(name="Modèle", value=getattr(dec, "modele", None) or "—", inline=True)
    carte.add_field(name="Défauts", value=", ".join(getattr(dec, "defauts", None) or []) or "aucun", inline=False)
    carte.add_field(name="Red flags", value=", ".join(getattr(dec, "red_flags", None) or []) or "aucun", inline=False)
    carte.add_field(name="Coût réparation", value=f"{float(getattr(dec, 'cout_reparation', 0) or 0):.2f} €", inline=True)
    carte.add_field(name="Marge nette", value=f"{float(getattr(dec, 'marge_nette', 0) or 0):.2f} €", inline=True)
    carte.add_field(name="ROI", value=f"{float(getattr(dec, 'roi_pct', 0) or 0):.2f} %", inline=True)
    if getattr(dec, "raison_downgrade", None):
        carte.add_field(name="Garde-fou", value=dec.raison_downgrade, inline=False)
    if getattr(dec, "explications", None):
        carte.add_field(name="Détail", value="\n".join(dec.explications)[:1000], inline=False)
    return carte


def _peut_gerer(guild):
    moi = getattr(guild, "me", None)
    perms = getattr(moi, "guild_permissions", None)
    return bool(perms and getattr(perms, "manage_channels", False))


async def _categorie(guild, nom, cache):
    if nom in cache:
        return cache[nom]
    existantes = [
        c
        for c in getattr(guild, "categories", []) or []
        if getattr(c, "name", "") == nom
    ]
    if existantes:
        cache[nom] = existantes[0]
        return cache[nom]
    if not _peut_gerer(guild) or not hasattr(guild, "create_category"):
        cache[nom] = None
        return None
    cat = await guild.create_category(nom, reason="Stylisation Resell Autobuy")
    cache[nom] = cat
    return cat


async def styliser_serveur_discord(guild, owner_id=None):
    """Organise catégories, sujets et guide. Ne supprime ni ne renomme aucun salon."""
    if guild is None:
        return dict(ok=False, raison="serveur absent", actions=[])
    if owner_id is not None and getattr(guild, "owner_id", None) not in (None, int(owner_id)):
        return dict(ok=False, raison="serveur non propriétaire", actions=[])
    actions = []
    cache = {}
    salons = list(getattr(guild, "text_channels", []) or [])
    for salon in salons:
        nom = getattr(salon, "name", "")
        plan = PLAN_SALONS.get(nom)
        if not plan:
            continue
        cat = await _categorie(guild, plan["categorie"], cache)
        kwargs = {}
        if cat is not None and getattr(salon, "category_id", None) != getattr(cat, "id", None):
            kwargs["category"] = cat
        topic = plan.get("topic")
        if topic and getattr(salon, "topic", None) != topic and hasattr(salon, "edit"):
            kwargs["topic"] = topic
        if kwargs and hasattr(salon, "edit"):
            try:
                await salon.edit(reason="Stylisation Resell Autobuy", **kwargs)
                actions.append(f"salon:{nom}")
            except Exception as exc:
                logging.warning("Stylisation salon %s impossible (%s)", nom, type(exc).__name__)
        # Interdit : salon.delete() / salon.edit(name=...)
    cible = next((s for s in salons if getattr(s, "name", "") == "reglages"), None)
    if cible is None and salons:
        cible = salons[0]
    if cible is not None and hasattr(cible, "send"):
        try:
            deja = False
            historique = getattr(cible, "history", None)
            if historique is not None:
                async for message in cible.history(limit=30):
                    contenu = getattr(message, "content", "") or ""
                    if contenu.startswith(PREFIXE_GUIDE):
                        deja = True
                        break
            if not deja:
                msg = await cible.send(GUIDE_ACCUEIL)
                if hasattr(msg, "pin"):
                    try:
                        await msg.pin()
                    except Exception:
                        pass
                actions.append("guide")
        except Exception as exc:
            logging.warning("Guide serveur non publié (%s)", type(exc).__name__)
    return dict(
        ok=True,
        actions=actions,
        critiques=list(SALONS_CRITIQUES),
        renommages=0,
        suppressions=0,
    )


def enregistrer_commandes(client, owner_getter, guild=None, guild_getter=None):
    """Ajoute `/serveur styliser`, réservé au propriétaire. Ne republie pas les autres commandes."""
    from discord import app_commands
    import discord

    portee = {} if guild is None else {"guild": guild}
    tree = getattr(client, "tree", None)
    if tree is None:
        tree = app_commands.CommandTree(client)
        client.tree = tree
    if tree.get_command("serveur", guild=guild) is not None:
        return tree
    from securite_discord import (
        REFUS_PROPRIETAIRE,
        brancher_arbre,
        est_proprietaire_discord,
        journal_refus_securite,
    )

    def _cfg_garde():
        o = owner_getter() if callable(owner_getter) else owner_getter
        return {"proprietaire_id": int(o)} if o is not None else {}

    brancher_arbre(tree, _cfg_garde)

    groupe = app_commands.Group(
        name="serveur",
        description="Organisation visuelle du serveur Discord",
        default_permissions=discord.Permissions(administrator=True),
    )

    async def _owner():
        o = owner_getter() if callable(owner_getter) else owner_getter
        return int(o) if o is not None else None

    @groupe.command(name="styliser", description="Organiser catégories, sujets et guide (sans rien supprimer)")
    async def styliser(interaction: discord.Interaction):
        owner = await _owner()
        if not est_proprietaire_discord(interaction.user.id, _cfg_garde()):
            journal_refus_securite(interaction.user.id, "commande_serveur")
            await interaction.response.send_message(REFUS_PROPRIETAIRE, ephemeral=True)
            return
        # Discord n'attend que 3 s ; ranger cinq salons en demande souvent plus.
        await interaction.response.defer(ephemeral=True, thinking=True)
        cible = interaction.guild
        if cible is None and guild_getter is not None:
            cible = guild_getter()
        resultat = await styliser_serveur_discord(cible, owner_id=owner)
        if not resultat.get("ok"):
            await interaction.followup.send(
                resultat.get("raison") or "Stylisation impossible.", ephemeral=True
            )
            return
        await interaction.followup.send(
            "Serveur organisé. Aucun salon critique n'a été renommé ni supprimé.",
            embed=embed_systeme("Serveur stylisé", GUIDE_ACCUEIL),
            ephemeral=True,
        )

    tree.add_command(groupe, **portee)
    return tree
