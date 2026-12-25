"""Commandes Discord /capital et /diagnostic, strictement owner-only.

Chaque commande vérifie ``securite_discord.est_proprietaire_discord``
(fail-closed). Aucun secret, aucun appel réseau hors Discord.
"""
from __future__ import annotations

import asyncio
import logging

from securite_discord import (
    REFUS_PROPRIETAIRE,
    brancher_arbre,
    cfg_pour_garde,
    est_proprietaire_discord,
    journal_refus_securite,
)

DELAI_CALCUL_S = 120  # la copie de /backup attend sans fin une base occupée


async def _envoyer(interaction, **contenu):
    """Réponse privée, par le followup si Discord a déjà reçu une réponse."""
    import discord
    from salon_reglages import DEJA_REPONDU

    if not interaction.response.is_done():
        try:
            return await interaction.response.send_message(ephemeral=True, **contenu)
        except discord.HTTPException as exc:
            if exc.code != DEJA_REPONDU:
                raise
    await interaction.followup.send(ephemeral=True, **contenu)


async def repondre_en_prive(interaction, calcul, indisponible):
    """Accuse réception, lance le calcul hors de la boucle, puis répond au propriétaire.

    Sans réponse, Discord coupe l'interaction après 3 secondes, et un calcul fait dans la
    boucle gèle tout le bot. ``calcul`` renvoie une carte, ou un texte à afficher."""
    from salon_reglages import accuser

    await accuser(interaction, ephemeral=True, thinking=True)
    try:
        resultat = await asyncio.wait_for(asyncio.to_thread(calcul), DELAI_CALCUL_S)
        if isinstance(resultat, str):
            await _envoyer(interaction, content=resultat)
        else:
            await _envoyer(interaction, embed=resultat)
    except Exception as exc:
        logging.warning("Commande sans résultat (%s)", type(exc).__name__)
        await _envoyer(interaction, content=indisponible)


def _euros(valeur):
    try:
        n = float(valeur or 0.0)
    except (TypeError, ValueError):
        n = 0.0
    return f"{n:,.2f} €".replace(",", " ").replace(".", ",")


def embed_capital(allocation):
    """Embed Discord : trésorerie, liquidité, répartition et plan du jour."""
    import discord
    from style_discord import couleur, pied

    allocation = allocation or {}
    treso = allocation.get("tresorerie") or {}
    indice = int(allocation.get("indice_liquidite") or 0)
    if indice < 40:
        statut = "URGENT_3DS_CAPTCHA"
    elif allocation.get("nb_alertes"):
        statut = "AUTOBUY_ALERTE"
    else:
        statut = "SUCCES_REVENTE"
    carte = discord.Embed(
        title="Capital · allocation intelligente",
        description=(
            f"Indice de liquidité **{indice}/100** · "
            f"fuseau {allocation.get('fuseau') or 'Europe/Paris'}"
        ),
        color=couleur(statut),
    )
    carte.add_field(
        name="Trésorerie",
        value=(
            f"Libre {_euros(treso.get('budget_libre_eur'))}\n"
            f"Immobilisée {_euros(treso.get('capital_immobilise_eur'))}\n"
            f"Totale {_euros(treso.get('capital_total_eur'))}\n"
            f"Réserve recommandée {_euros(treso.get('reserve_securite_eur'))}\n"
            f"Investissable {_euros(treso.get('budget_investissable_eur'))}"
        )[:1024],
        inline=False,
    )
    repartition = allocation.get("repartition") or {}
    parts = repartition.get("parts") or {}
    budgets = repartition.get("budgets_eur") or {}
    carte.add_field(
        name="Répartition optimale",
        value=(
            f"RAM DDR5 : {parts.get('ram_ddr5', 0)} % · {_euros(budgets.get('ram_ddr5'))}\n"
            f"iPhone réparé : {parts.get('iphone_repare', 0)} % · "
            f"{_euros(budgets.get('iphone_repare'))}\n"
            f"Garde-fou anti-concentration : {repartition.get('concentration_max_pct', 70)} %"
        )[:1024],
        inline=False,
    )
    plan = allocation.get("plan_achat") or {}
    lignes = []
    for achat in plan.get("achats") or []:
        lignes.append(
            f"{int(achat.get('rang') or 0)}. {achat.get('niche')} · "
            f"max {_euros(achat.get('budget_max_unitaire_eur'))} · "
            f"{achat.get('motif') or ''}"
        )
    if not lignes:
        lignes.append("Aucun achat recommandé aujourd'hui.")
    carte.add_field(
        name="Plan d'achat du jour",
        value=(
            f"{int(plan.get('nb_achats_recommandes') or 0)} achat(s) "
            f"(plafond anti-ban {int(plan.get('max_autocops_par_jour') or 2)} / jour)\n"
            + "\n".join(lignes)
        )[:1024],
        inline=False,
    )
    alertes = allocation.get("alertes") or []
    if alertes:
        textes = [str(a.get("message") or a.get("code") or "") for a in alertes[:4]]
        carte.add_field(name="Alertes", value="\n".join(textes)[:1024], inline=False)
    carte.set_footer(text=pied(extra="Owner-only · capital local"))
    return carte


def embed_diagnostic(resume):
    """Embed Discord : iPhone prêts à publier vs à reprendre."""
    import discord
    from style_discord import couleur, pied

    resume = resume or {}
    nb_reprendre = int(resume.get("nb_a_reprendre") or 0)
    statut = "URGENT_3DS_CAPTCHA" if nb_reprendre else "SUCCES_REVENTE"
    if not resume.get("nb"):
        statut = "AUTOBUY_ALERTE"
    carte = discord.Embed(
        title="Diagnostic iPhone · contrôle 14 points",
        description=(
            f"{int(resume.get('nb') or 0)} appareil(s) contrôlé(s) · "
            f"fuseau {resume.get('fuseau') or 'Europe/Paris'}"
        ),
        color=couleur(statut),
    )
    carte.add_field(
        name="Prêts à publier",
        value=str(int(resume.get("nb_prets") or 0)),
        inline=True,
    )
    carte.add_field(
        name="À reprendre",
        value=str(nb_reprendre),
        inline=True,
    )
    grades = resume.get("grades") or {}
    carte.add_field(
        name="Grades",
        value=(
            f"A+ {int(grades.get('A+') or 0)} · A {int(grades.get('A') or 0)} · "
            f"B {int(grades.get('B') or 0)} · C {int(grades.get('C') or 0)}"
        ),
        inline=False,
    )
    lignes = []
    for fiche in (resume.get("diagnostics") or [])[:6]:
        lignes.append(
            f"{fiche.get('modele') or 'iPhone'} · grade {fiche.get('grade') or '—'} · "
            f"{fiche.get('statut') or '—'} · batterie {fiche.get('batterie_pct') or 0} %"
        )
    if lignes:
        carte.add_field(name="Derniers contrôles", value="\n".join(lignes)[:1024], inline=False)
    carte.set_footer(text=pied(extra="Owner-only · diagnostic local"))
    return carte


def enregistrer_commandes(client, owner_getter, root_getter, cfg_getter=None, guild=None):
    """Déclare `/capital` et `/diagnostic`. Idempotent. Propriétaire uniquement."""
    from discord import app_commands
    import discord

    portee = {} if guild is None else {"guild": guild}
    tree = getattr(client, "tree", None)
    if tree is None:
        tree = app_commands.CommandTree(client)
        client.tree = tree
    deja_capital = tree.get_command("capital", guild=guild) is not None
    deja_diagnostic = tree.get_command("diagnostic", guild=guild) is not None
    if deja_capital and deja_diagnostic:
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

    if not deja_capital:

        @tree.command(
            name="capital",
            description="Trésorerie, liquidité, répartition optimale et plan d'achat du jour",
            **portee,
        )
        @app_commands.default_permissions(administrator=True)
        async def capital(interaction: discord.Interaction):
            if not _autorise(interaction):
                await _refuser(interaction, "commande_capital")
                return

            def calcul():
                from allocation_capital import payload_allocation

                return embed_capital(payload_allocation(_root(), cfg=_cfg_garde()))

            await repondre_en_prive(
                interaction, calcul, "Allocation de capital indisponible pour le moment."
            )

    if not deja_diagnostic:

        @tree.command(
            name="diagnostic",
            description="Résumé des iPhone contrôlés : prêts à publier vs à reprendre",
            **portee,
        )
        @app_commands.default_permissions(administrator=True)
        async def diagnostic(interaction: discord.Interaction):
            if not _autorise(interaction):
                await _refuser(interaction, "commande_diagnostic")
                return

            def calcul():
                from diagnostic_iphone import payload_diagnostics

                return embed_diagnostic(payload_diagnostics(_root(), cfg=_cfg_garde()))

            await repondre_en_prive(
                interaction, calcul, "Diagnostics iPhone indisponibles pour le moment."
            )

    return tree
