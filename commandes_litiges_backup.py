"""Commandes Discord /litige et /backup, strictement owner-only.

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


def _octets(n):
    try:
        taille = int(n or 0)
    except (TypeError, ValueError):
        taille = 0
    if taille < 1024:
        return f"{taille} o"
    if taille < 1024 * 1024:
        return f"{taille / 1024:.1f} Ko".replace(".", ",")
    return f"{taille / (1024 * 1024):.2f} Mo".replace(".", ",")


def embed_litiges(resume):
    """Embed Discord des dossiers de preuve, incomplets et litiges ouverts."""
    import discord
    from style_discord import couleur, pied

    resume = resume or {}
    incomplets = list(resume.get("incomplets") or [])
    ouverts = list(resume.get("litiges_ouverts") or [])
    if ouverts:
        statut = "URGENT_3DS_CAPTCHA"
    elif incomplets:
        statut = "AUTOBUY_ALERTE"
    else:
        statut = "SUCCES_REVENTE"
    carte = discord.Embed(
        title="Bouclier litiges Vinted · dossiers de preuve",
        description=(
            f"{int(resume.get('nb') or 0)} dossier(s) · "
            f"{int(resume.get('nb_incomplets') or 0)} incomplet(s) · "
            f"{int(resume.get('nb_litiges_ouverts') or 0)} litige(s) ouvert(s)"
        ),
        color=couleur(statut),
    )
    lignes = []
    for dossier in (resume.get("dossiers") or [])[:8]:
        lignes.append(
            f"{dossier.get('titre') or 'Article'} · "
            f"{dossier.get('categorie') or ''} · "
            f"{int(dossier.get('score_completude') or 0)} % · "
            f"{dossier.get('statut') or ''}"
        )
    carte.add_field(
        name="Dossiers (extrait)",
        value=("\n".join(lignes) if lignes else "Aucun dossier de preuve.")[:1024],
        inline=False,
    )
    if incomplets:
        textes = []
        for dossier in incomplets[:6]:
            textes.append(
                f"⚠ {dossier.get('titre') or dossier.get('id')} · "
                f"{int(dossier.get('score_completude') or 0)} % · "
                f"{dossier.get('identifiant_materiel') or 'sans identifiant'}"
            )
        carte.add_field(
            name="Dossiers incomplets (< 100 %)",
            value="\n".join(textes)[:1024],
            inline=False,
        )
    else:
        carte.add_field(
            name="Dossiers incomplets (< 100 %)",
            value="Aucun dossier incomplet.",
            inline=False,
        )
    if ouverts:
        textes = []
        for dossier in ouverts[:6]:
            textes.append(
                f"⚠ {dossier.get('titre') or dossier.get('id')} · "
                f"commande {dossier.get('numero_commande') or '—'} · "
                f"suivi {dossier.get('numero_suivi') or '—'}"
            )
        carte.add_field(name="Litiges ouverts", value="\n".join(textes)[:1024], inline=False)
    else:
        carte.add_field(name="Litiges ouverts", value="Aucun litige ouvert.", inline=False)
    carte.set_footer(text=pied(extra="Owner-only · preuves locales"))
    return carte


def embed_backup(snapshot, liste=None):
    """Embed Discord de confirmation d'un snapshot SHA-256."""
    import discord
    from style_discord import couleur, pied

    snapshot = snapshot or {}
    liste = liste or {}
    ok = bool(snapshot.get("ok")) and bool((snapshot.get("integrite") or {}).get("ok", True))
    carte = discord.Embed(
        title="Sauvegarde CRM · snapshot SHA-256",
        description=(
            "Snapshot vérifié."
            if ok
            else "Snapshot créé, intégrité à contrôler."
        ),
        color=couleur("SUCCES_REVENTE" if ok else "URGENT_3DS_CAPTCHA"),
    )
    carte.add_field(name="Dossier", value=str(snapshot.get("nom") or "—")[:1024], inline=False)
    carte.add_field(
        name="Horodatage",
        value=str(snapshot.get("horodatage") or "—")[:1024],
        inline=True,
    )
    carte.add_field(
        name="Taille",
        value=_octets(snapshot.get("taille_totale")),
        inline=True,
    )
    carte.add_field(
        name="Fichiers",
        value=str(int(snapshot.get("nb_fichiers") or 0)),
        inline=True,
    )
    conserves = snapshot.get("snapshots_conserves")
    if conserves is None:
        conserves = liste.get("nb")
    carte.add_field(
        name="Sauvegardes conservées",
        value=str(int(conserves or 0)),
        inline=True,
    )
    carte.add_field(
        name="SQLite",
        value=str(snapshot.get("sqlite_integrity") or "—"),
        inline=True,
    )
    carte.set_footer(text=pied(extra="Owner-only · SHA-256 · hors secrets"))
    return carte


def enregistrer_commandes(client, owner_getter, root_getter, cfg_getter=None, guild=None):
    """Déclare `/litige` et `/backup`. Idempotent. Propriétaire uniquement."""
    from discord import app_commands
    import discord

    portee = {} if guild is None else {"guild": guild}
    tree = getattr(client, "tree", None)
    if tree is None:
        tree = app_commands.CommandTree(client)
        client.tree = tree
    deja_litige = tree.get_command("litige", guild=guild) is not None
    deja_backup = tree.get_command("backup", guild=guild) is not None
    if deja_litige and deja_backup:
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

    if not deja_litige:

        @tree.command(
            name="litige",
            description="Dossiers de preuve Vinted, incomplets et litiges ouverts",
            **portee,
        )
        @app_commands.default_permissions(administrator=True)
        async def litige(interaction: discord.Interaction):
            if not _autorise(interaction):
                await _refuser(interaction, "commande_litige")
                return
            from dossier_litige import payload_dossiers

            try:
                resume = payload_dossiers(_root(), cfg=_cfg_garde())
                carte = embed_litiges(resume)
            except Exception:
                await interaction.response.send_message(
                    "Dossiers litige indisponibles pour le moment.", ephemeral=True
                )
                return
            await interaction.response.send_message(embed=carte, ephemeral=True)

    if not deja_backup:

        @tree.command(
            name="backup",
            description="Snapshot SHA-256 vérifié du CRM (hors secrets)",
            **portee,
        )
        @app_commands.default_permissions(administrator=True)
        async def backup(interaction: discord.Interaction):
            if not _autorise(interaction):
                await _refuser(interaction, "commande_backup")
                return
            from backup_crm import lister_backups, payload_creer_backup

            try:
                snapshot = payload_creer_backup(_root(), cfg=_cfg_garde())
                liste = lister_backups(_root(), verifier=False)
                carte = embed_backup(snapshot, liste)
            except Exception:
                await interaction.response.send_message(
                    "Sauvegarde CRM indisponible pour le moment.", ephemeral=True
                )
                return
            await interaction.response.send_message(embed=carte, ephemeral=True)

    return tree
