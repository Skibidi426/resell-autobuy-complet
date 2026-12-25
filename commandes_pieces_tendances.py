"""Commandes Discord /pieces et /tendances, strictement owner-only.

Chaque commande vérifie ``securite_discord.est_proprietaire_discord``
(fail-closed). Aucun secret, aucun appel réseau hors Discord.
"""
from __future__ import annotations

import math

from commandes_capital_diagnostic import repondre_en_prive
from securite_discord import (
    REFUS_PROPRIETAIRE,
    brancher_arbre,
    cfg_pour_garde,
    est_proprietaire_discord,
    journal_refus_securite,
)


def _euros(valeur):
    try:
        n = float(valeur or 0.0)
    except (TypeError, ValueError):
        n = 0.0
    if not math.isfinite(n):
        return "—"
    return f"{n:,.2f} €".replace(",", " ").replace(".", ",")


def embed_pieces(stock):
    """Embed Discord du stock pièces, alertes et capacité de réparation."""
    import discord
    from style_discord import couleur, pied

    stock = stock or {}
    alertes = list(stock.get("alertes") or [])
    statut = "URGENT_3DS_CAPTCHA" if any(a.get("niveau") == "rupture" for a in alertes) else (
        "AUTOBUY_ALERTE" if alertes else "SUCCES_REVENTE"
    )
    carte = discord.Embed(
        title="Pièces détachées iPhone · stock & réparation",
        description=(
            f"{int(stock.get('nb_articles') or 0)} référence(s) · "
            f"valeur immobilisée **{_euros(stock.get('valeur_immobilisee_eur'))}** · "
            f"{int(stock.get('nb_alertes') or 0)} alerte(s)"
        ),
        color=couleur(statut),
    )
    lignes_stock = []
    for art in (stock.get("articles") or [])[:8]:
        lignes_stock.append(
            f"{art.get('modele')} · {art.get('piece')} · "
            f"{int(art.get('quantite') or 0)} · PMP {_euros(art.get('pmp_eur'))}"
        )
    carte.add_field(
        name="Stock (extrait)",
        value=("\n".join(lignes_stock) if lignes_stock else "Aucune pièce en stock.")[:1024],
        inline=False,
    )
    if alertes:
        textes = []
        for alerte in alertes[:6]:
            textes.append(
                f"⚠ {alerte.get('modele')} · {alerte.get('piece')} · "
                f"{alerte.get('niveau')} ({int(alerte.get('quantite') or 0)}"
                f"/{int(alerte.get('seuil_alerte') or 0)})"
            )
        carte.add_field(name="Alertes réassort", value="\n".join(textes)[:1024], inline=False)
    else:
        carte.add_field(name="Alertes réassort", value="Aucune alerte.", inline=False)
    caps = [
        c
        for c in (stock.get("capacite_reparation") or [])
        if int(c.get("capacite") or 0) > 0
    ]
    if caps:
        lignes = [
            f"{c.get('modele')} · {int(c.get('capacite') or 0)} réparable(s)"
            for c in caps[:8]
        ]
        carte.add_field(
            name="Capacité de réparation immédiate",
            value="\n".join(lignes)[:1024],
            inline=False,
        )
    else:
        carte.add_field(
            name="Capacité de réparation immédiate",
            value="Aucun modèle réparable sans recommander.",
            inline=False,
        )
    carte.set_footer(text=pied(extra="Owner-only · stock local"))
    return carte


def embed_tendances(radar):
    """Embed Discord des tendances de prix et des heures d'or."""
    import discord
    from style_discord import couleur, pied

    radar = radar or {}
    carte = discord.Embed(
        title="Radar tendances Vinted · DDR5 & iPhone",
        description=(
            f"{int(radar.get('nb_observations') or 0)} observation(s) · "
            f"sous-cote > {int(radar.get('seuil_sous_cote_pct') or 25)} % · "
            f"fuseau {radar.get('fuseau') or 'Europe/Paris'}"
        ),
        color=couleur("AUTOBUY_ALERTE"),
    )
    lignes = []
    for t in radar.get("tendances") or []:
        if not t.get("echantillon_30j") and not t.get("echantillon_7j"):
            continue
        var = t.get("variation_7j_vs_30j_pct")
        var_txt = "—" if var is None else f"{var:+.1f} %".replace(".", ",")
        med7 = t.get("mediane_7j")
        med30 = t.get("mediane_30j")
        lignes.append(
            f"**{t.get('niche')}** · méd. 7j {_euros(med7) if med7 is not None else '—'} · "
            f"30j {_euros(med30) if med30 is not None else '—'} · {var_txt}"
        )
    carte.add_field(
        name="Tendances 7 j vs 30 j",
        value=("\n".join(lignes) if lignes else "Pas encore assez d'observations.")[:1024],
        inline=False,
    )
    heures = (radar.get("heures_dor") or {}).get("heures") or []
    if heures:
        txt = "\n".join(
            f"{h.get('creneau')} · {int(h.get('nb_pepites') or 0)} pépite(s)"
            for h in heures[:5]
        )
    else:
        txt = "Aucune pépite sous-cotée horodatée."
    carte.add_field(name="Heures d'or (Europe/Paris)", value=txt[:1024], inline=False)
    arb = radar.get("arbitrage") or {}
    sous = arb.get("sous_cotes") or []
    lots = arb.get("lots_fort_levier") or []
    resume = (
        f"{int(arb.get('nb_sous_cotes') or 0)} sous-cotée(s) · "
        f"{int(arb.get('nb_lots') or 0)} lot(s)"
    )
    details = []
    for fiche in sous[:3]:
        details.append(
            f"{discord.utils.escape_markdown(str(fiche.get('titre') or fiche.get('niche')))} · "
            f"{_euros(fiche.get('prix_eur'))} · −{fiche.get('decote_pct')} %"
        )
    for fiche in lots[:2]:
        details.append(
            f"Lot {fiche.get('quantite_lot')}× {fiche.get('niche')} · "
            f"levier {_euros(fiche.get('levier_eur'))}"
        )
    carte.add_field(
        name="Arbitrage & lots",
        value=(resume + ("\n" + "\n".join(details) if details else ""))[:1024],
        inline=False,
    )
    carte.set_footer(text=pied(extra="Owner-only · radar local"))
    return carte


def enregistrer_commandes(client, owner_getter, root_getter, cfg_getter=None, guild=None):
    """Déclare `/pieces` et `/tendances`. Idempotent. Propriétaire uniquement."""
    from discord import app_commands
    import discord

    portee = {} if guild is None else {"guild": guild}
    tree = getattr(client, "tree", None)
    if tree is None:
        tree = app_commands.CommandTree(client)
        client.tree = tree
    deja_pieces = tree.get_command("pieces", guild=guild) is not None
    deja_tendances = tree.get_command("tendances", guild=guild) is not None
    if deja_pieces and deja_tendances:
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

    if not deja_pieces:

        @tree.command(
            name="pieces",
            description="Stock pièces iPhone, valeur immobilisée, alertes et capacité de réparation",
            **portee,
        )
        @app_commands.describe(modele="Filtrer un modèle, ex. iPhone 13")
        @app_commands.default_permissions(administrator=True)
        async def pieces(interaction: discord.Interaction, modele: str = ""):
            if not _autorise(interaction):
                await _refuser(interaction, "commande_pieces")
                return

            def calcul():
                from stock_pieces import normaliser_modele, payload_stock

                query = {}
                if modele.strip():
                    try:
                        query["modele"] = normaliser_modele(modele)
                    except ValueError:
                        return (
                            "Modèle iPhone inconnu. Exemple : iPhone 13 Pro. "
                            "Laisse vide pour tout voir."
                        )
                return embed_pieces(payload_stock(_root(), cfg=_cfg_garde(), query=query))

            await repondre_en_prive(
                interaction, calcul, "Stock pièces indisponible pour le moment."
            )

    if not deja_tendances:

        @tree.command(
            name="tendances",
            description="Tendances de prix DDR5/iPhone et heures d'or Vinted",
            **portee,
        )
        @app_commands.default_permissions(administrator=True)
        async def tendances(interaction: discord.Interaction):
            if not _autorise(interaction):
                await _refuser(interaction, "commande_tendances")
                return

            def calcul():
                from radar_tendances import payload_tendances

                return embed_tendances(payload_tendances(_root(), cfg=_cfg_garde()))

            await repondre_en_prive(
                interaction, calcul, "Radar tendances indisponible pour le moment."
            )

    return tree
