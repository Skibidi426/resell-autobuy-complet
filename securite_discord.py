"""Garde Discord owner-only. Aucun secret n'est lu ni écrit ici.

Le propriétaire est résolu, dans l'ordre :
1. ``proprietaire_discord_id`` (config / réglages)
2. ``proprietaire_id`` (découvert au démarrage depuis l'application Discord)
3. variable d'environnement ``DISCORD_OWNER_ID``

Sans identifiant valide, le garde refuse tout le monde (fail-closed).
"""
from __future__ import annotations

import logging
import os
from typing import Any

LOG = logging.getLogger("securite_discord")

REFUS_PROPRIETAIRE = "Accès refusé : seul le propriétaire du bot peut interagir."

# Journal d'audit en mémoire (tests) + logging. Jamais de jeton.
AUDIT_REFUS: list[dict[str, Any]] = []


def _entier_positif(valeur) -> int | None:
    if valeur in (None, "", False):
        return None
    try:
        n = int(str(valeur).strip())
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def id_proprietaire_discord(config=None) -> int | None:
    """Identifiant Discord du propriétaire, ou None si aucun n'est configuré."""
    if not isinstance(config, dict) and config not in (None, "", 0, "0"):
        direct = _entier_positif(config)
        if direct is not None:
            return direct
    cfg = config if isinstance(config, dict) else {}
    for cle in ("proprietaire_discord_id", "proprietaire_id"):
        trouve = _entier_positif(cfg.get(cle))
        if trouve is not None:
            return trouve
    return _entier_positif(os.environ.get("DISCORD_OWNER_ID"))


def cfg_pour_garde(config=None, owner_repli=None) -> dict:
    """Copie de config utilisable par le garde.

    Si aucun propriétaire n'est encore dans la config (valeur 0 au repos),
    le propriétaire déjà vérifié du salon / de l'application sert de repli.
    Sans aucun identifiant, le dictionnaire reste vide : fail-closed.
    """
    cfg = dict(config) if isinstance(config, dict) else {}
    if id_proprietaire_discord(cfg) is None:
        repli = _entier_positif(owner_repli)
        if repli is not None:
            cfg["proprietaire_id"] = repli
    return cfg


def est_proprietaire_discord(user_id, config) -> bool:
    """True uniquement si ``user_id`` est le propriétaire configuré.

    Fail-closed : propriétaire absent, nul ou illisible → False.
    """
    owner = id_proprietaire_discord(config)
    uid = _entier_positif(user_id)
    if owner is None or uid is None:
        return False
    return uid == owner


def etat_verrouillage(config=None) -> dict:
    """Statut lecture seule du verrou owner-only. N'expose jamais l'identifiant."""
    cfg = config if isinstance(config, dict) else {}
    source = "aucune"
    if any(_entier_positif(cfg.get(c)) is not None for c in ("proprietaire_discord_id", "proprietaire_id")):
        source = "config"
    elif _entier_positif(os.environ.get("DISCORD_OWNER_ID")) is not None:
        source = "env"
    return dict(
        owner_only=True,
        verrouille=True,
        fail_closed=True,
        proprietaire_configure=source != "aucune",
        source_proprietaire=source,
        refus_session=len(AUDIT_REFUS),
        message_refus=REFUS_PROPRIETAIRE,
    )


def journal_refus_securite(user_id, action, detail="") -> dict:
    """Trace un refus owner-only. Aucun secret n'est journalisé."""
    evenement = dict(
        user_id=user_id,
        action=str(action or "interaction"),
        detail=str(detail or "")[:200],
        refus=REFUS_PROPRIETAIRE,
    )
    AUDIT_REFUS.append(evenement)
    LOG.warning(
        "AUDIT SECURITE refus user_id=%s action=%s detail=%s",
        user_id,
        evenement["action"],
        evenement["detail"],
    )
    return evenement


def vider_audit() -> None:
    AUDIT_REFUS.clear()


async def repondre_refus(interaction, *, ephemeral=True) -> None:
    """Réponse éphémère de refus. N'exécute aucune action métier."""
    kwargs = dict(content=REFUS_PROPRIETAIRE, ephemeral=ephemeral)
    try:
        reponse = getattr(interaction, "response", None)
        if reponse is not None and not reponse.is_done():
            await reponse.send_message(**kwargs)
            return
    except Exception:
        pass
    try:
        followup = getattr(interaction, "followup", None)
        if followup is not None:
            await followup.send(**kwargs)
    except Exception:
        LOG.warning("Refus propriétaire non remis à Discord")


async def garde_interaction(interaction, config, action="interaction", owner_repli=None) -> bool:
    """True si l'interaction vient du propriétaire. Sinon refus + audit."""
    cfg = cfg_pour_garde(config, owner_repli)
    user = getattr(interaction, "user", None)
    uid = getattr(user, "id", None)
    if est_proprietaire_discord(uid, cfg):
        return True
    journal_refus_securite(uid, action)
    await repondre_refus(interaction)
    return False


def brancher_arbre(tree, config_getter, owner_repli_getter=None):
    """Check global owner-only sur le CommandTree. Idempotent."""
    if tree is None or getattr(tree, "_garde_proprietaire", False):
        return tree
    tree._garde_proprietaire = True

    async def _check(interaction):
        cfg = config_getter() if callable(config_getter) else config_getter
        repli = None
        if callable(owner_repli_getter):
            repli = owner_repli_getter()
        elif owner_repli_getter is not None:
            repli = owner_repli_getter
        return await garde_interaction(
            interaction, cfg, action="slash", owner_repli=repli
        )

    tree.interaction_check = _check
    return tree


async def garde_message(message, config, action="message", owner_repli=None) -> bool:
    """True si le message vient du propriétaire. Sinon refus + audit.

    Les messages du bot lui-même sont ignorés (pas un refus).
    """
    auteur = getattr(message, "author", None)
    if getattr(auteur, "bot", False):
        return False
    cfg = cfg_pour_garde(config, owner_repli)
    uid = getattr(auteur, "id", None)
    if est_proprietaire_discord(uid, cfg):
        return True
    journal_refus_securite(uid, action)
    salon = getattr(message, "channel", None)
    if salon is not None and hasattr(salon, "send"):
        try:
            await salon.send(REFUS_PROPRIETAIRE)
        except Exception:
            LOG.warning("Refus propriétaire non remis sur le salon")
    return False
