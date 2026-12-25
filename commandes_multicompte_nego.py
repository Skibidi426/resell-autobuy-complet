"""Commandes Discord owner-only : négociation et publication multi-comptes.

Chaque interaction passe par ``securite_discord.est_proprietaire_discord``.
Sans identifiant propriétaire configuré, le garde refuse tout le monde.
Aucun envoi Vinted, aucun secret.
"""
from __future__ import annotations

from typing import Any

from negociation_auto import MODELE_DEFAUT, repondre_negociation, resume_negociation
from publication_multicompte import resume_multicompte
from securite_discord import (
    REFUS_PROPRIETAIRE,
    brancher_arbre,
    cfg_pour_garde,
    est_proprietaire_discord,
    journal_refus_securite,
)


def _cfg_garde(owner_getter, cfg_getter=None) -> dict:
    owner = owner_getter() if callable(owner_getter) else owner_getter
    cfg = {}
    if cfg_getter is not None:
        cfg = cfg_getter() if callable(cfg_getter) else cfg_getter
        cfg = dict(cfg or {})
    return cfg_pour_garde(cfg, owner)


def _autorise(interaction, owner_getter, cfg_getter, action: str) -> bool:
    cfg = _cfg_garde(owner_getter, cfg_getter)
    uid = getattr(getattr(interaction, "user", None), "id", None)
    if est_proprietaire_discord(uid, cfg):
        return True
    journal_refus_securite(uid, action)
    return False


def embed_negociation_simuler(resultat: dict[str, Any]):
    from style_discord import _embed

    resultat = dict(resultat or {})
    decision = str(resultat.get("decision") or "—")
    prix = resultat.get("prix_propose")
    prix_txt = "—" if prix is None else f"{float(prix):.2f} €"
    lignes = [
        f"**Décision :** {decision}",
        f"**Prix proposé :** {prix_txt}",
        f"**Réponse :** {resultat.get('message') or '—'}",
        "**Expédition :** lendemain de la commande",
    ]
    if resultat.get("injection_bloquee") or decision == "hors_sujet":
        lignes.append("**Alerte :** tentative hors sujet ou injection bloquée.")
        statut = "URGENT_3DS_CAPTCHA"
    else:
        statut = "SYSTEME"
    return _embed(
        statut,
        "Négociation · simulation",
        "\n".join(lignes)[:1800],
        niche="negociation",
        footer_extra=f"modèle {resultat.get('modele') or MODELE_DEFAUT} · aucun envoi",
    )


def embed_negociation_statut(resume: dict[str, Any]):
    from style_discord import _embed

    resume = dict(resume or {})
    regles = dict(resume.get("regles") or {})
    lignes = [
        f"**Modèle :** {resume.get('modele') or regles.get('modele') or MODELE_DEFAUT}",
        f"**Mode :** {resume.get('mode') or regles.get('mode') or 'validation'}",
        "**Expédition :** lendemain de la commande",
        "**Bouclier anti-injection :** actif",
        f"**Négociations journalisées :** {int(resume.get('n') or 0)}",
        f"**Injections bloquées :** {int(resume.get('n_injections') or 0)}",
        f"**Offres dernière heure :** {int(resume.get('offres_derniere_heure') or 0)}",
        f"**Marge minimale :** {regles.get('marge_min_eur', 10)} €",
    ]
    return _embed(
        "SYSTEME",
        "Négociation · statut",
        "\n".join(lignes),
        niche="negociation",
        footer_extra="aucun envoi Vinted",
    )


def embed_multicompte_liste(resume: dict[str, Any]):
    from style_discord import _embed

    resume = dict(resume or {})
    comptes = list(resume.get("comptes") or [])
    if not comptes:
        corps = "Aucun compte de publication configuré."
    else:
        lignes = []
        for c in comptes[:15]:
            lignes.append(
                f"• `{c.get('alias')}` · {c.get('niche')} · {c.get('etat')} · "
                f"quota {c.get('quota_utilise', 0)}/{c.get('quota_journalier_max')} · "
                f"pause {c.get('pause_min_minutes')}–{c.get('pause_max_minutes')} min"
            )
        corps = "\n".join(lignes)
    corps += (
        f"\n\nComptes actifs : {int(resume.get('comptes_actifs') or 0)}"
        f" · publications du jour : {int(resume.get('publications_du_jour') or 0)}"
        f"/{int(resume.get('plafond_du_jour') or 0)}"
    )
    return _embed(
        "SYSTEME",
        "Multi-compte · liste",
        corps[:1800],
        niche="multicompte",
        footer_extra="profils Edge isolés · compte d'achat exclu",
    )


def embed_multicompte_file(resume: dict[str, Any]):
    from style_discord import _embed

    resume = dict(resume or {})
    planning = [
        p
        for p in (resume.get("planning") or resume.get("file") or [])
        if p.get("statut") == "en_attente"
    ]
    prochain = resume.get("prochain_creneau") or {}
    if not planning:
        corps = "File d'attente vide."
    else:
        lignes = [
            f"Prochain créneau : {prochain.get('planifie_iso') or '—'}",
            "",
        ]
        for p in planning[:15]:
            lignes.append(
                f"• {p.get('planifie_iso') or '—'} · `{p.get('alias')}` · "
                f"{p.get('titre') or p.get('article_id')} · {p.get('prix')} €"
            )
        corps = "\n".join(lignes)
    return _embed(
        "SYSTEME",
        "Multi-compte · file anti-ban",
        corps[:1800],
        niche="multicompte",
        footer_extra="dry_run · aucun postage automatique",
    )


def enregistrer_commandes(client, owner_getter, root_getter, cfg_getter=None, guild=None):
    """Déclare `/negociation` et `/multicompte`, propriétaire uniquement."""
    from discord import app_commands
    import discord

    portee = {} if guild is None else {"guild": guild}
    tree = getattr(client, "tree", None)
    if tree is None:
        tree = app_commands.CommandTree(client)
        client.tree = tree
    if tree.get_command("negociation", guild=guild) is not None:
        return tree

    brancher_arbre(tree, lambda: _cfg_garde(owner_getter, cfg_getter))

    async def _refuser(interaction, action):
        await interaction.response.send_message(REFUS_PROPRIETAIRE, ephemeral=True)

    def _root():
        return root_getter() if callable(root_getter) else root_getter

    groupe_nego = app_commands.Group(
        name="negociation",
        description="Simulation et statut de la négociation automatique",
        default_permissions=discord.Permissions(administrator=True),
    )
    groupe_multi = app_commands.Group(
        name="multicompte",
        description="Comptes de publication et file anti-ban",
        default_permissions=discord.Permissions(administrator=True),
    )

    @groupe_nego.command(name="simuler", description="Simuler une réponse à un message acheteur")
    @app_commands.describe(
        prix_affiche="Prix affiché en euros",
        message="Message de l'acheteur",
        titre="Titre de l'annonce",
        cout_achat="Coût d'achat en euros",
        marge="Marge minimale autorisée, ou prix plancher si cout_achat est vide",
        prix_plancher="Prix plancher (coût + marge) si tu ne sépares pas les deux",
    )
    async def simuler(
        interaction: discord.Interaction,
        prix_affiche: str,
        message: str,
        titre: str = "Article",
        cout_achat: str = "",
        marge: str = "10",
        prix_plancher: str = "",
    ):
        if not _autorise(interaction, owner_getter, cfg_getter, "commande_negociation_simuler"):
            await _refuser(interaction, "commande_negociation_simuler")
            return
        cout = cout_achat
        marge_eff = marge or "10"
        if prix_plancher and not cout_achat:
            try:
                plancher = float(str(prix_plancher).replace(",", ".").replace("€", ""))
                marge_n = float(str(marge_eff).replace(",", ".").replace("€", "") or 0)
                cout = str(max(0.0, plancher - marge_n))
            except ValueError:
                await interaction.response.send_message("Prix plancher invalide.", ephemeral=True)
                return
        if not cout:
            cout = "0"
        try:
            resultat = repondre_negociation(
                _root(),
                dict(
                    titre=titre,
                    prix_affiche=prix_affiche,
                    cout_achat=cout,
                    marge_min_eur=marge_eff,
                    message_acheteur=message,
                ),
            )
        except ValueError as exc:
            await interaction.response.send_message(str(exc)[:200], ephemeral=True)
            return
        await interaction.response.send_message(
            embed=embed_negociation_simuler(resultat), ephemeral=True
        )

    @groupe_nego.command(name="statut", description="Règles actives de négociation")
    async def statut(interaction: discord.Interaction):
        if not _autorise(interaction, owner_getter, cfg_getter, "commande_negociation_statut"):
            await _refuser(interaction, "commande_negociation_statut")
            return
        resume = resume_negociation(_root())
        await interaction.response.send_message(
            embed=embed_negociation_statut(resume), ephemeral=True
        )

    @groupe_multi.command(name="liste", description="État des comptes de publication")
    async def liste(interaction: discord.Interaction):
        if not _autorise(interaction, owner_getter, cfg_getter, "commande_multicompte_liste"):
            await _refuser(interaction, "commande_multicompte_liste")
            return
        resume = resume_multicompte(_root())
        await interaction.response.send_message(
            embed=embed_multicompte_liste(resume), ephemeral=True
        )

    @groupe_multi.command(name="file", description="File d'attente anti-ban")
    async def file_cmd(interaction: discord.Interaction):
        if not _autorise(interaction, owner_getter, cfg_getter, "commande_multicompte_file"):
            await _refuser(interaction, "commande_multicompte_file")
            return
        resume = resume_multicompte(_root())
        await interaction.response.send_message(
            embed=embed_multicompte_file(resume), ephemeral=True
        )

    tree.add_command(groupe_nego, **portee)
    tree.add_command(groupe_multi, **portee)
    return tree
