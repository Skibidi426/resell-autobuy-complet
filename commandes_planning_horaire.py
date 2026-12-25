"""Commandes Discord /taux-horaire et /planning, strictement owner-only.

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
    try:
        n = float(valeur or 0.0)
    except (TypeError, ValueError):
        n = 0.0
    return f"{n:,.2f} €".replace(",", " ").replace(".", ",")


def _euros_h(valeur):
    return f"{_euros(valeur)}/h"


def embed_taux_horaire(payload):
    """Embed Discord : classement €/h net-net RAM DDR5 vs iPhone."""
    import discord
    from style_discord import couleur, pied

    payload = payload or {}
    glob = payload.get("global") or {}
    meilleure = payload.get("niche_plus_rentable")
    statut = "SUCCES_REVENTE" if glob.get("nb_ventes") else "AUTOBUY_ALERTE"
    carte = discord.Embed(
        title="Taux horaire · €/h net-net",
        description=(
            f"{int(glob.get('nb_ventes') or 0)} vente(s) · "
            f"URSSAF {float(0.0 if payload.get('taux_urssaf') is None else payload.get('taux_urssaf')) * 100:.1f} % · "
            f"fuseau {payload.get('fuseau') or 'Europe/Paris'}"
        ),
        color=couleur(statut),
    )
    carte.add_field(
        name="Global",
        value=(
            f"Profit net {_euros(glob.get('profit_net_eur'))}\n"
            f"Heures {float(glob.get('heures') or 0):.2f} h\n"
            f"Taux net {_euros_h(glob.get('taux_horaire_net'))}\n"
            f"Taux net-net {_euros_h(glob.get('taux_horaire_net_net'))}\n"
            f"Profit moyen / flip {_euros(glob.get('profit_moyen_flip_eur'))}"
        )[:1024],
        inline=False,
    )
    niches = payload.get("niches") or {}
    lignes = []
    for nom, libelle in (("ram_ddr5", "RAM DDR5"), ("iphone_repare", "iPhone réparé")):
        fiche = niches.get(nom) or {}
        lignes.append(
            f"{libelle} · {int(fiche.get('nb_ventes') or 0)} vente(s) · "
            f"{_euros_h(fiche.get('taux_horaire_net_net'))} net-net · "
            f"{float(fiche.get('heures') or 0):.2f} h"
        )
    carte.add_field(name="RAM DDR5 vs iPhone", value="\n".join(lignes)[:1024], inline=False)
    classement = payload.get("classement_niches") or []
    if classement:
        rangs = []
        for i, fiche in enumerate(classement, 1):
            rangs.append(
                f"{i}. {fiche.get('niche')} · {_euros_h(fiche.get('taux_horaire_net_net'))}"
            )
        carte.add_field(name="Classement €/h net-net", value="\n".join(rangs)[:1024], inline=False)
    if meilleure:
        carte.add_field(
            name="Niche la plus rentable à l'heure",
            value=str(meilleure),
            inline=False,
        )
    carte.set_footer(text=pied(extra="Owner-only · rentabilité locale"))
    return carte


def embed_planning(payload):
    """Embed Discord : prochains créneaux Vinted sur 48 h."""
    import discord
    from style_discord import couleur, pied

    payload = payload or {}
    creneaux = payload.get("creneaux_48h")
    if creneaux is None:
        from calendrier_publication import creneaux_sous_48h

        creneaux = creneaux_sous_48h(payload)
    statut = "SUCCES_REVENTE" if creneaux else "AUTOBUY_ALERTE"
    carte = discord.Embed(
        title="Planning · créneaux Vinted 48 h",
        description=(
            f"{len(creneaux)} créneau(x) · max "
            f"{int(payload.get('max_publications_jour') or 3)} / jour · "
            f"espacement {int(payload.get('espacement_min_min') or 45)} min · "
            f"fuseau {payload.get('fuseau') or 'Europe/Paris'}"
        ),
        color=couleur(statut),
    )
    if not creneaux:
        carte.add_field(
            name="Aucun créneau",
            value="Aucun article prêt à publier ou à republier sur les 48 prochaines heures.",
            inline=False,
        )
    else:
        lignes = []
        for creneau in creneaux[:8]:
            action = "republication" if creneau.get("action") == "republication" else "publication"
            lignes.append(
                f"{creneau.get('date')} {creneau.get('heure')} · {action} · "
                f"{creneau.get('titre') or 'article'}"
            )
        carte.add_field(name="Prochains créneaux", value="\n".join(lignes)[:1024], inline=False)
    pics = payload.get("pics") or {}
    carte.add_field(
        name="Pics d'audience",
        value=(
            f"Semaine : {', '.join(pics.get('semaine') or ['18:00-21:00'])}\n"
            f"Week-end : {', '.join(pics.get('weekend') or ['10:00-12:00', '17:00-21:00'])}"
        )[:1024],
        inline=False,
    )
    carte.set_footer(text=pied(extra="Owner-only · cadence humaine, aucune publication auto"))
    return carte


def enregistrer_commandes(client, owner_getter, root_getter, cfg_getter=None, guild=None):
    """Déclare `/taux-horaire` et `/planning`. Idempotent. Propriétaire uniquement."""
    from discord import app_commands
    import discord

    portee = {} if guild is None else {"guild": guild}
    tree = getattr(client, "tree", None)
    if tree is None:
        tree = app_commands.CommandTree(client)
        client.tree = tree
    deja_taux = tree.get_command("taux-horaire", guild=guild) is not None
    deja_planning = tree.get_command("planning", guild=guild) is not None
    if deja_taux and deja_planning:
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

    if not deja_taux:

        @tree.command(
            name="taux-horaire",
            description="Classement €/h net-net par niche (RAM DDR5 vs iPhone)",
            **portee,
        )
        @app_commands.default_permissions(administrator=True)
        async def taux_horaire(interaction: discord.Interaction):
            if not _autorise(interaction):
                await _refuser(interaction, "commande_taux_horaire")
                return
            from rentabilite_horaire import payload_horaire

            try:
                payload = payload_horaire(_root(), cfg=_cfg_garde())
                carte = embed_taux_horaire(payload)
            except Exception:
                await interaction.response.send_message(
                    "Rentabilité horaire indisponible pour le moment.", ephemeral=True
                )
                return
            await interaction.response.send_message(embed=carte, ephemeral=True)

    if not deja_planning:

        @tree.command(
            name="planning",
            description="Prochains créneaux optimaux de publication Vinted sur 48 h",
            **portee,
        )
        @app_commands.default_permissions(administrator=True)
        async def planning(interaction: discord.Interaction):
            if not _autorise(interaction):
                await _refuser(interaction, "commande_planning")
                return
            from calendrier_publication import payload_calendrier

            try:
                payload = payload_calendrier(_root(), cfg=_cfg_garde())
                carte = embed_planning(payload)
            except Exception:
                await interaction.response.send_message(
                    "Planning de publication indisponible pour le moment.", ephemeral=True
                )
                return
            await interaction.response.send_message(embed=carte, ephemeral=True)

    return tree
