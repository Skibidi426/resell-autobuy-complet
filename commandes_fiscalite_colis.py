"""Commandes Discord /urssaf et /colis, strictement owner-only.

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


def embed_urssaf(resume):
    """Embed Discord du résumé URSSAF / net-net."""
    import discord
    from style_discord import couleur, pied

    resume = resume or {}
    acre = bool(resume.get("acre"))
    vl = bool(resume.get("versement_liberatoire"))
    taux_brut = resume.get("taux_cotisations")
    taux = float(0.0 if taux_brut is None else taux_brut) * 100.0
    plafond = resume.get("plafond_micro_bic") or {}
    tva = resume.get("seuil_franchise_tva") or {}
    desc = (
        f"Période **{resume.get('periode') or 'tout'}** · "
        f"{int(resume.get('nb_ventes') or 0)} vente(s) encaissée(s)\n"
        f"Régime micro-BIC achat-revente · cotisations **{taux:.1f} %**"
        + (" · ACRE" if acre else "")
        + (" · versement libératoire" if vl else "")
    )
    carte = discord.Embed(
        title="URSSAF · bénéfice net-net",
        description=desc[:4096],
        color=couleur("SUCCES_REVENTE"),
    )
    carte.add_field(name="CA encaissé", value=_euros(resume.get("ca_encaisse_eur")), inline=True)
    carte.add_field(
        name="Cotisations estimées",
        value=_euros(resume.get("cotisations_eur")),
        inline=True,
    )
    carte.add_field(
        name="Total URSSAF",
        value=_euros(resume.get("total_urssaf_eur")),
        inline=True,
    )
    carte.add_field(
        name="Bénéfice net-net",
        value=_euros(resume.get("benefice_net_net_eur")),
        inline=True,
    )
    carte.add_field(
        name="Marge nette réelle",
        value=f"{float(resume.get('marge_nette_pct') or 0.0):.2f} %".replace(".", ","),
        inline=True,
    )
    carte.add_field(
        name="Achats + pièces + frais",
        value=_euros(
            float(resume.get("cout_achat_eur") or 0)
            + float(resume.get("cout_pieces_eur") or 0)
            + float(resume.get("frais_port_emballage_eur") or 0)
        ),
        inline=True,
    )
    carte.add_field(
        name="Plafond micro-BIC " + f"{float(plafond.get('plafond_eur') or 0):,.0f} €".replace(",", " "),
        value=(
            f"{_euros(resume.get('ca_annuel_eur'))} · "
            f"{float(plafond.get('progression_pct') or 0):.1f} % · "
            f"reste {_euros(plafond.get('reste_eur'))}"
        )[:1024],
        inline=False,
    )
    carte.add_field(
        name="Franchise TVA 85 000 €",
        value=(
            f"{float(tva.get('progression_pct') or 0):.1f} % · "
            f"reste {_euros(tva.get('reste_eur'))}"
        )[:1024],
        inline=False,
    )
    niches = []
    for fiche in resume.get("par_niche") or []:
        if int(fiche.get("nb_ventes") or 0) <= 0:
            continue
        niches.append(
            f"{fiche.get('niche')} · {int(fiche.get('nb_ventes') or 0)} · "
            f"CA {_euros(fiche.get('ca_encaisse_eur'))} · "
            f"net {_euros(fiche.get('benefice_net_net_eur'))}"
        )
    if niches:
        carte.add_field(name="Par niche", value="\n".join(niches)[:1024], inline=False)
    carte.set_footer(text=pied(extra="Owner-only · simulation locale"))
    return carte


def embed_colis(suivi):
    """Embed Discord des colis actifs et des alertes retard."""
    import discord
    from style_discord import couleur, pied

    suivi = suivi or {}
    alertes = list(suivi.get("alertes") or [])
    statut_couleur = "URGENT_3DS_CAPTCHA" if alertes else "AUTOBUY_ALERTE"
    carte = discord.Embed(
        title="Suivi colis · transporteurs Vinted",
        description=(
            f"{int(suivi.get('nb_actifs') or 0)} colis actif(s) · "
            f"{int(suivi.get('nb_alertes') or 0)} alerte(s) retard"
        ),
        color=couleur(statut_couleur),
    )
    actifs = [
        c
        for c in (suivi.get("colis") or [])
        if c.get("actif")
        and c.get("statut") in ("en_transit", "disponible_relais", "depose", "etiquette_creee", "litige")
    ]
    lignes = []
    for colis in actifs[:8]:
        titre = colis.get("titre") or colis.get("numero") or "Colis"
        lignes.append(
            f"**{titre}** · {colis.get('sens')} · {colis.get('transporteur')} · "
            f"{colis.get('statut')}\n{colis.get('url_suivi') or colis.get('numero')}"
        )
    carte.add_field(
        name="En transit / en relais",
        value=("\n".join(lignes) if lignes else "Aucun colis actif.")[:1024],
        inline=False,
    )
    if alertes:
        textes = []
        for alerte in alertes[:6]:
            textes.append(
                f"⚠ {alerte.get('titre') or alerte.get('numero')} — {alerte.get('message')}"
            )
        carte.add_field(name="Alertes retard", value="\n".join(textes)[:1024], inline=False)
    else:
        carte.add_field(name="Alertes retard", value="Aucune alerte.", inline=False)
    carte.set_footer(text=pied(extra="Owner-only · suivi local"))
    return carte


def enregistrer_commandes(client, owner_getter, root_getter, cfg_getter=None, guild=None):
    """Déclare `/urssaf` et `/colis`. Idempotent. Propriétaire uniquement."""
    from discord import app_commands
    import discord

    portee = {} if guild is None else {"guild": guild}
    tree = getattr(client, "tree", None)
    if tree is None:
        tree = app_commands.CommandTree(client)
        client.tree = tree
    deja_urssaf = tree.get_command("urssaf", guild=guild) is not None
    deja_colis = tree.get_command("colis", guild=guild) is not None
    if deja_urssaf and deja_colis:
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

    if not deja_urssaf:

        @tree.command(
            name="urssaf",
            description="CA encaissé, cotisations URSSAF, bénéfice net-net et plafonds",
            **portee,
        )
        @app_commands.describe(
            periode="mois, trimestre, annee, tout, YYYY-MM, YYYY-Tn ou YYYY",
            acre="1 = indiquer le régime ACRE (le taux URSSAF reste configurable)",
            vl="1 = versement libératoire 1 %",
        )
        @app_commands.default_permissions(administrator=True)
        async def urssaf(
            interaction: discord.Interaction,
            periode: str = "annee",
            acre: int = 0,
            vl: int = 0,
        ):
            if not _autorise(interaction):
                await _refuser(interaction, "commande_urssaf")
                return
            from fiscalite_resell import payload_resume

            try:
                resume = payload_resume(
                    _root(),
                    query=dict(periode=periode or "annee", acre=acre, vl=vl),
                    cfg=_cfg_garde(),
                )
                carte = embed_urssaf(resume)
            except Exception:
                await interaction.response.send_message(
                    "Résumé URSSAF indisponible pour le moment.", ephemeral=True
                )
                return
            await interaction.response.send_message(embed=carte, ephemeral=True)

    if not deja_colis:

        @tree.command(
            name="colis",
            description="Colis en transit / en relais et alertes de retard",
            **portee,
        )
        @app_commands.default_permissions(administrator=True)
        async def colis(interaction: discord.Interaction):
            if not _autorise(interaction):
                await _refuser(interaction, "commande_colis")
                return
            from suivi_colis import payload_suivi

            try:
                suivi = payload_suivi(_root(), cfg=_cfg_garde())
                carte = embed_colis(suivi)
            except Exception:
                await interaction.response.send_message(
                    "Suivi colis indisponible pour le moment.", ephemeral=True
                )
                return
            await interaction.response.send_message(embed=carte, ephemeral=True)

    return tree
