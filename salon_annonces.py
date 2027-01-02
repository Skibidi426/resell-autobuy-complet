"""Copie des pépites Vinted dans le salon privé choisi (réglage ``canal_discord``).

L'alerte en MP, la seule à porter le bouton AUTOBUY, ne change pas : ici, aucun bouton.
Le salon doit être le seul de ce nom (ou de cet identifiant), sur ton serveur et privé.
Sinon rien n'est publié et l'annonce reste dans ton MP.
"""
from __future__ import annotations

import asyncio
import logging
import sqlite3
from contextlib import closing
from pathlib import Path

import discord

import avis_claude
from alerte_fonctionne import LIBELLE, est_fonctionne
from plateformes import est_url_vinted

LOG = logging.getLogger(__name__)
_TACHES = set()  # garde les envois en cours jusqu'à leur fin


def salon(client, cfg):
    """Le salon réglé, ou None s'il est absent, en double ou pas privé."""
    nom = str(cfg.get("canal_discord") or "").strip().lstrip("#").lower()
    owner = cfg.get("proprietaire_id")
    if not nom or not owner or client is None:
        return None
    try:
        from salons_pilote import prive

        trouves = [c for g in client.guilds if g.owner_id == int(owner) for c in g.text_channels
                   if nom in (str(c.id), str(c.name).lower())]
        return trouves[0] if len(trouves) == 1 and prive(trouves[0], int(owner)) else None
    except Exception as exc:
        LOG.warning("Salon des annonces illisible (%s)", type(exc).__name__)
        return None


def carte(x, rent=None):
    """Lien, photo, prix, marge et verdict. Le texte du vendeur ne met ni lien ni mention."""
    from embed_alerte_iphone import _photo
    from style_discord import _embed, _texte_ia

    rent = rent if isinstance(rent, dict) else {}
    marge = rent.get("profit") if rent.get("profit") is not None else x.get("marge_nette")
    a_verifier = x.get("capacite_a_verifier")
    if a_verifier:
        verdict = f"Capacité à vérifier : « {_texte_ia(a_verifier, 20)} » écrit sans « Go »"
    elif est_fonctionne(rent):
        verdict = LIBELLE + (" · prix suspect" if rent.get("suspect") else "")
    elif x.get("est_pepite_reparation"):
        verdict = "PÉPITE réparation"
    elif rent.get("pepite"):
        verdict = "PÉPITE"
    else:
        verdict = _texte_ia(x.get("score_affaire"), 100) or "Bonne affaire"
    e = _embed("AUTOBUY_ALERTE", _texte_ia(x.get("titre"), 250) or "Annonce Vinted", niche=x.get("niche") or "ddr5",
               url=x["url"], footer_extra="Achat manuel · aucun paiement par le bot" if a_verifier or est_fonctionne(rent)
               else "Le bouton AUTOBUY reste dans ton MP")
    baisse = f" (baisse de {x['baisse_pct']:.0f} %)" if x.get("baisse_pct") else ""
    e.add_field(name="Prix", value=avis_claude._euros(x["prix"] / 100) + baisse, inline=True)
    e.add_field(name="Marge nette", value=avis_claude._euros(float(marge)) if marge is not None else "inconnue",
                inline=True)
    e.add_field(name="Verdict", value=verdict, inline=True)
    etat = _texte_ia(x.get("etat_vinted"), 40)
    if etat:
        e.add_field(name="État Vinted", value=etat, inline=True)
    etiquettes = _texte_ia(avis_claude.etiquettes(x), 400)
    if etiquettes:
        e.add_field(name="Étiquettes", value=etiquettes, inline=False)
    if _photo(x):
        e.set_image(url=_photo(x))
    return e


def _base(root):
    db = sqlite3.connect(Path(root) / avis_claude.FICHIER, timeout=10)
    db.execute("CREATE TABLE IF NOT EXISTS salon(cle TEXT PRIMARY KEY, prix INTEGER)")
    return db


def _reserver(root, cle, prix):
    """Vrai une seule fois par annonce, même après un redémarrage ; de nouveau si le prix baisse."""
    with closing(_base(root)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        ancien = db.execute("SELECT prix FROM salon WHERE cle=?", (cle,)).fetchone()
        if ancien and prix >= ancien[0]:
            return False
        db.execute("INSERT OR REPLACE INTO salon VALUES(?,?)", (cle, prix))
    return True


def _liberer(root, cle):
    with closing(_base(root)) as db, db:
        db.execute("DELETE FROM salon WHERE cle=?", (cle,))


async def publier(canal, root, x, rent=None):
    """Publie une fois. Renvoie le message, ou None (déjà publié, annonce incomplète, Discord en panne)."""
    cle, prix = avis_claude.cle_annonce(x.get("url")), x.get("prix")
    if not cle or type(prix) is not int or prix <= 0:
        return None
    try:
        if not await asyncio.to_thread(_reserver, root, cle, prix):
            return None
        try:
            return await canal.send(embed=carte(x, rent), allowed_mentions=discord.AllowedMentions.none())
        except Exception:
            await asyncio.to_thread(_liberer, root, cle)
            raise
    except Exception as exc:
        LOG.warning("Annonce non publiée dans le salon (%s)", type(exc).__name__)
        return None


async def suivre(engine, mp, message, x, rent=None):
    """Après l'alerte en MP : copie au salon, puis mise en file pour l'avis de Claude.

    Avec un salon, tout se fait à part : l'achat automatique n'attend jamais cet envoi.
    L'avis répond au message du salon quand il est parti, sinon à celui du MP.
    """
    canal = None
    if est_url_vinted(x.get("url")):
        canal = salon(getattr(engine, "client_discord", None), engine.cfg)

    async def ranger(x):
        try:
            copie = await publier(canal, engine.root, x, rent) if canal is not None else None
            lieu, envoi = (canal, copie) if copie is not None else (mp, message)
            ids = getattr(lieu, "id", None), getattr(envoi, "id", None)
            await asyncio.to_thread(avis_claude.proposer, engine.root, x, canal_id=ids[0], message_id=ids[1])
            if all(type(v) is int for v in ids):  # annonce déjà rangée par le scraper, sans message
                await asyncio.to_thread(avis_claude.noter_message, engine.root, x.get("url"), *ids)
        except Exception as exc:
            LOG.warning("Annonce non proposée à la relecture (%s)", type(exc).__name__)

    if canal is None:
        await ranger(dict(x))
        return
    tache = asyncio.create_task(ranger(dict(x)))
    _TACHES.add(tache)
    tache.add_done_callback(_TACHES.discard)
