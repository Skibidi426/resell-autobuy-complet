"""Commandes Discord /objectifs et /etiquette, strictement owner-only.

Chaque commande vérifie ``securite_discord.est_proprietaire_discord``
(fail-closed). Aucun secret, aucun appel réseau hors Discord.
"""
from __future__ import annotations

from securite_discord import (
    REFUS_PROPRIETAIRE,
    brancher_arbre,
    cfg_pour_garde,
    est_proprietaire_discord,
    journal_refus_securite,
)


def _euros(valeur):
    if valeur is None:
        return "—"
    try:
        n = float(valeur or 0.0)
    except (TypeError, ValueError):
        n = 0.0
    return f"{n:,.2f} €".replace(",", " ").replace(".", ",")


def _pct(valeur):
    if valeur is None:
        return "—"
    try:
        n = float(valeur)
    except (TypeError, ValueError):
        return "—"
    return f"{n:.1f} %".replace(".", ",")


def barre_progression(pct, largeur=12):
    """Barre ASCII propre pour Discord (0–100 %, bornée)."""
    try:
        n = float(pct or 0.0)
    except (TypeError, ValueError):
        n = 0.0
    n = max(0.0, min(100.0, n))
    try:
        largeur = max(4, min(int(largeur), 20))
    except (TypeError, ValueError):
        largeur = 12
    plein = int(round((n / 100.0) * largeur))
    plein = max(0, min(largeur, plein))
    return "█" * plein + "░" * (largeur - plein)


def lien_etiquette(lot_id, cfg=None):
    cfg = cfg or {}
    try:
        port = int(cfg.get("port") or 47832)
    except (TypeError, ValueError):
        port = 47832
    try:
        ident = int(lot_id)
    except (TypeError, ValueError):
        ident = 0
    return f"http://127.0.0.1:{port}/api/stock/etiquette.html?id={ident}"


def embed_objectifs(progression):
    """Embed Discord : progression, barre, projection et flips restants."""
    import discord
    from style_discord import couleur, pied

    progression = progression or {}
    realise = progression.get("realise") or {}
    objectifs = progression.get("objectifs") or {}
    prog = progression.get("progression") or {}
    rythme = progression.get("rythme") or {}
    projection = progression.get("projection") or {}
    plan = progression.get("plan_action") or {}
    statut_rythme = str(rythme.get("statut") or "")
    if statut_rythme == "retard":
        statut = "URGENT_3DS_CAPTCHA"
    elif statut_rythme == "avance":
        statut = "SUCCES_REVENTE"
    else:
        statut = "AUTOBUY_ALERTE"
    pct_profit = prog.get("profit_net_pct")
    barre = barre_progression(pct_profit if pct_profit is not None else 0)
    carte = discord.Embed(
        title="Objectifs mensuels · projection fin de mois",
        description=(
            f"Mois **{progression.get('mois') or '—'}** · "
            f"jour {int(progression.get('jour') or 0)}/"
            f"{int(progression.get('jours_dans_mois') or 0)} · "
            f"fuseau {progression.get('fuseau') or 'Europe/Paris'}"
        ),
        color=couleur(statut),
    )
    carte.add_field(
        name="Profit net",
        value=(
            f"{barre} {_pct(pct_profit)}\n"
            f"{_euros(realise.get('profit_net_eur'))} / "
            f"{_euros(objectifs.get('objectif_profit_net'))}"
        )[:1024],
        inline=False,
    )
    carte.add_field(
        name="CA / flips / ROI",
        value=(
            f"CA {_euros(realise.get('ca_eur'))} / {_euros(objectifs.get('objectif_ca'))} "
            f"({_pct(prog.get('ca_pct'))})\n"
            f"Flips {int(realise.get('flips') or 0)} / {int(objectifs.get('objectif_flips') or 0)} "
            f"({_pct(prog.get('flips_pct'))})\n"
            f"ROI {realise.get('roi_pct') or 0} % / {objectifs.get('objectif_roi_pct') or 0} % "
            f"({_pct(prog.get('roi_pct'))})"
        )[:1024],
        inline=False,
    )
    avance = rythme.get("avance_retard_eur")
    jours = rythme.get("avance_retard_jours")
    if statut_rythme == "avance":
        rythme_txt = f"Avance de {_euros(avance)} ({jours} j)"
    elif statut_rythme == "retard":
        rythme_txt = f"Retard de {_euros(abs(float(avance or 0)))} ({abs(float(jours or 0)):.1f} j)"
    elif statut_rythme == "non_defini":
        rythme_txt = "Objectif de profit non défini."
    else:
        rythme_txt = "Dans les temps."
    carte.add_field(name="Rythme à date", value=rythme_txt[:1024], inline=False)
    carte.add_field(
        name="Projection fin de mois",
        value=(
            f"Profit {_euros(projection.get('profit_net_eur'))} · "
            f"CA {_euros(projection.get('ca_eur'))} · "
            f"flips {projection.get('flips') or 0}"
        )[:1024],
        inline=False,
    )
    restants = plan.get("flips_restants")
    restants_txt = "—" if restants is None else str(int(restants))
    carte.add_field(
        name="Plan d'action",
        value=(
            f"Flips restants estimés : **{restants_txt}**\n"
            f"{plan.get('texte') or ''}"
        )[:1024],
        inline=False,
    )
    meilleur = progression.get("meilleur_flip") or {}
    niche = progression.get("meilleure_niche") or {}
    extras = []
    if meilleur:
        extras.append(
            f"Meilleur flip : {meilleur.get('titre') or '—'} · "
            f"{_euros(meilleur.get('profit_eur'))}"
        )
    if niche:
        extras.append(
            f"Meilleure niche : {niche.get('niche') or '—'} · "
            f"{_euros(niche.get('profit_eur'))}"
        )
    if extras:
        carte.add_field(name="Temps forts", value="\n".join(extras)[:1024], inline=False)
    carte.set_footer(text=pied(extra="Owner-only · objectifs locaux"))
    return carte


def embed_etiquette(fiche, lien=""):
    """Embed Discord du résumé de fiche atelier."""
    import discord
    from style_discord import couleur, pied

    fiche = fiche or {}
    carte = discord.Embed(
        title="Fiche atelier · étiquette Code 128",
        description=(
            f"**{fiche.get('code_lot') or '—'}** · "
            f"{fiche.get('titre') or 'Lot'}"
        ),
        color=couleur("AUTOBUY_ALERTE"),
    )
    carte.add_field(
        name="Défaut / specs",
        value=str(fiche.get("defaut_specs") or "—")[:1024],
        inline=False,
    )
    carte.add_field(name="Coût d'achat", value=_euros(fiche.get("cout_achat_eur")), inline=True)
    carte.add_field(name="Coût pièces", value=_euros(fiche.get("cout_pieces_eur")), inline=True)
    carte.add_field(name="Prix cible", value=_euros(fiche.get("prix_cible_eur")), inline=True)
    carte.add_field(
        name="Marge nette estimée",
        value=_euros(fiche.get("marge_nette_eur")),
        inline=True,
    )
    carte.add_field(name="Date d'entrée", value=str(fiche.get("date_entree") or "—"), inline=True)
    if fiche.get("identifiant"):
        carte.add_field(name="IMEI / S/N", value=str(fiche.get("identifiant"))[:1024], inline=True)
    if lien:
        carte.add_field(name="Fiche imprimable", value=str(lien)[:1024], inline=False)
    carte.set_footer(text=pied(extra="Owner-only · étiquette locale"))
    return carte


def enregistrer_commandes(client, owner_getter, root_getter, cfg_getter=None, guild=None):
    """Déclare `/objectifs` et `/etiquette`. Idempotent. Propriétaire uniquement."""
    from discord import app_commands
    import discord

    portee = {} if guild is None else {"guild": guild}
    tree = getattr(client, "tree", None)
    if tree is None:
        tree = app_commands.CommandTree(client)
        client.tree = tree
    deja_objectifs = tree.get_command("objectifs", guild=guild) is not None
    deja_etiquette = tree.get_command("etiquette", guild=guild) is not None
    if deja_objectifs and deja_etiquette:
        return tree

    def _cfg_garde():
        owner = owner_getter() if callable(owner_getter) else owner_getter
        cfg = {}
        if cfg_getter is not None:
            cfg = cfg_getter() if callable(cfg_getter) else cfg_getter
            cfg = dict(cfg or {})
        return cfg_pour_garde(cfg, owner)

    def _root():
        return root_getter() if callable(root_getter) else root_getter

    brancher_arbre(tree, _cfg_garde)

    async def _refuser(interaction, action):
        journal_refus_securite(getattr(interaction.user, "id", None), action)
        await interaction.response.send_message(REFUS_PROPRIETAIRE, ephemeral=True)

    def _autorise(interaction):
        uid = getattr(getattr(interaction, "user", None), "id", None)
        return est_proprietaire_discord(uid, _cfg_garde())

    if not deja_objectifs:

        @tree.command(
            name="objectifs",
            description="Progression du mois, projection fin de mois et flips restants",
            **portee,
        )
        @app_commands.default_permissions(administrator=True)
        async def objectifs(interaction: discord.Interaction):
            if not _autorise(interaction):
                await _refuser(interaction, "commande_objectifs")
                return
            from objectifs_resell import payload_progression

            try:
                progression = payload_progression(_root(), cfg=_cfg_garde())
                carte = embed_objectifs(progression)
            except Exception:
                await interaction.response.send_message(
                    "Objectifs indisponibles pour le moment.", ephemeral=True
                )
                return
            await interaction.response.send_message(embed=carte, ephemeral=True)

    if not deja_etiquette:

        @tree.command(
            name="etiquette",
            description="Résumé de fiche atelier et lien local de l'étiquette Code 128",
            **portee,
        )
        @app_commands.describe(id="Identifiant du lot CRM")
        @app_commands.default_permissions(administrator=True)
        async def etiquette(interaction: discord.Interaction, id: int):
            if not _autorise(interaction):
                await _refuser(interaction, "commande_etiquette")
                return
            from etiquettes_stock import LotIntrouvable, payload_fiche_lot

            try:
                fiche = payload_fiche_lot(_root(), id)
                carte = embed_etiquette(fiche, lien_etiquette(id, _cfg_garde()))
            except LotIntrouvable:
                await interaction.response.send_message(
                    "Lot CRM introuvable.", ephemeral=True
                )
                return
            except Exception:
                await interaction.response.send_message(
                    "Fiche atelier indisponible pour le moment.", ephemeral=True
                )
                return
            await interaction.response.send_message(embed=carte, ephemeral=True)

    return tree
