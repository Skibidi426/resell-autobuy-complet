"""Point atelier du matin, envoyé en message privé au propriétaire s'il y a une alerte.

Une vérification par jour, à 08:30 heure de Paris par défaut. Sans alerte : aucun message.
Le jour est noté dans ``point_matin.json`` avant l'envoi : un redémarrage n'en renvoie pas un second.
Réglages facultatifs, lus au démarrage du bot : ``point_matin`` (vrai par défaut) et
``point_matin_heure`` (« HH:MM »).
Lecture seule sur le CRM. Aucun achat, aucun message à un vendeur.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import re
import time
from pathlib import Path

from fichiers import ecrire_json, lire_json
from recap_reparation import embed_point_matin, resume_atelier
from securite_discord import cfg_pour_garde, est_proprietaire_discord, id_proprietaire_discord
from stock_pieces import maintenant_paris

LOG = logging.getLogger("point_matin")

ETAT = "point_matin.json"
HEURE_DEFAUT = dt.time(8, 30)
RATTRAPAGE = dt.timedelta(hours=6)  # PC allumé en retard ; au-delà, on attend le lendemain
PASSAGE_S = 60
ESSAIS_MAX = 3
PAUSE_ESSAI_S = 600

_HEURES_SIGNALEES = set()


class NonEnvoye(Exception):
    """Échec certain avant l'envoi : réessayer ne peut pas créer de doublon."""


def actif(cfg) -> bool:
    valeur = (cfg or {}).get("point_matin", True)
    return str(valeur).strip().lower() not in ("false", "0", "non", "off")


def heure(cfg) -> dt.time:
    """Heure réglée ; 08:30 si elle manque ou ne se lit pas (signalé une fois)."""
    brut = (cfg or {}).get("point_matin_heure")
    if isinstance(brut, dt.time):
        return dt.time(brut.hour, brut.minute)
    if brut in (None, ""):
        return HEURE_DEFAUT
    trouve = re.fullmatch(r"([01]?\d|2[0-3])[:hH]([0-5]\d)", str(brut).strip())
    if trouve:
        return dt.time(int(trouve[1]), int(trouve[2]))
    if str(brut) not in _HEURES_SIGNALEES:
        _HEURES_SIGNALEES.add(str(brut))
        LOG.warning("point_matin_heure illisible : 08:30 utilisée")
    return HEURE_DEFAUT


def _lire_etat(chemin) -> dict:
    """{} si le fichier n'existe pas encore ; ValueError s'il est abîmé."""
    try:
        etat = lire_json(chemin)
    except FileNotFoundError:
        return {}
    if not isinstance(etat, dict) or not isinstance(etat.get("jour"), str):
        raise ValueError("état du point du matin illisible")
    return etat


async def verifier(root, cfg, maintenant, envoyer) -> str:
    """Un passage. ``envoyer(atelier)`` est une coroutine. Renvoie ce qui s'est passé.

    Le jour n'est rendu que si l'échec est certain (``NonEnvoye``, refus 4xx de Discord). Après une
    coupure, le message a pu partir : mieux vaut un point manqué qu'un doublon.
    """
    if not actif(cfg):
        return "inactif"
    paris, reglee = maintenant_paris(maintenant), heure(cfg)
    debut = paris.replace(hour=reglee.hour, minute=reglee.minute, second=0, microsecond=0)
    if not debut <= paris < debut + RATTRAPAGE:
        return "hors_horaire"
    root, instant, jour = Path(root), paris.timestamp(), paris.date().isoformat()
    chemin = root / ETAT
    try:
        etat = _lire_etat(chemin)
    except ValueError:
        # Rien ne dit si le message du jour est parti : pas d'envoi, et un fichier sain pour demain.
        ecrire_json(chemin, dict(jour=jour, statut="etat_illisible"))
        return "etat_illisible"
    essais = 0
    if etat.get("jour") == jour:
        if etat.get("statut") != "a_reessayer":
            return "deja"
        essais = int(etat.get("essais") or 0)
        if instant < float(etat.get("apres") or 0):
            return "attente"

    atelier = await asyncio.to_thread(resume_atelier, root, maintenant=instant)
    if atelier.get("alertes") is None:
        # Pas de base : rien à surveiller. Une base illisible n'est pas « aucune alerte » : on réessaie.
        return "lecture_impossible" if (root / "crm.sqlite").is_file() else "sans_base"
    try:
        from suivi_ventes import alertes_suivi

        atelier["alertes_ventes"] = await asyncio.to_thread(alertes_suivi, root, instant)
    except Exception:
        atelier["alertes_ventes"] = []
    if not atelier["alertes"]["nb"] and not atelier["alertes_ventes"]:
        ecrire_json(chemin, dict(jour=jour, statut="calme"))
        return "calme"

    essais += 1
    ecrire_json(chemin, dict(jour=jour, statut="reserve", essais=essais))
    try:
        await envoyer(atelier)
        statut = "envoye"
    except Exception as exc:
        code = getattr(exc, "status", None)
        refuse = isinstance(exc, NonEnvoye) or (type(code) is int and 400 <= code < 500)
        statut = "incertain" if not refuse else "a_reessayer" if essais < ESSAIS_MAX else "echec"
        LOG.warning("Point du matin non confirmé (%s) : %s", type(exc).__name__, statut)
    etat = dict(jour=jour, statut=statut, essais=essais)
    if statut == "a_reessayer":
        etat["apres"] = instant + PAUSE_ESSAI_S
    try:
        ecrire_json(chemin, etat)
    except OSError:
        pass  # le jour reste réservé
    return statut


def _valeur(source):
    return source() if callable(source) else source


async def boucle(root_getter, cfg_getter, envoyer, *, horloge=time.time, dormir=asyncio.sleep):
    """Un passage par minute jusqu'au fichier STOP. Une erreur n'arrête jamais le bot."""
    dernier = None
    while True:
        try:
            root = Path(_valeur(root_getter))
            if (root / "STOP").exists():
                return
            statut = await verifier(root, _valeur(cfg_getter) or {}, horloge(), envoyer)
        except Exception as exc:
            statut = f"erreur {type(exc).__name__}"
        if statut != dernier:
            LOG.info("Point du matin : %s", statut)
            dernier = statut
        await dormir(PASSAGE_S)


def expediteur(client, owner_getter, cfg_getter):
    """Coroutine qui envoie le point en message privé au propriétaire, et à lui seul."""

    async def envoyer(atelier):
        import discord

        try:
            cfg = cfg_pour_garde(_valeur(cfg_getter) or {}, _valeur(owner_getter))
            proprietaire = await client.fetch_user(id_proprietaire_discord(cfg))
            if not est_proprietaire_discord(proprietaire.id, cfg):
                raise NonEnvoye("destinataire inattendu")
            salon = await proprietaire.create_dm()
            carte = embed_point_matin(atelier)
        except Exception as exc:
            raise NonEnvoye(type(exc).__name__) from exc
        await salon.send(embed=carte, allowed_mentions=discord.AllowedMentions.none())

    return envoyer


def demarrer(client, owner_getter, root_getter, cfg_getter=None):
    """Lance la tâche une seule fois par client déjà connecté ; None si elle n'est pas lancée."""
    pret = getattr(client, "is_ready", None)
    if not callable(pret) or pret() is not True or not actif(_valeur(cfg_getter)):
        return None
    tache = getattr(client, "_point_matin", None)
    if tache is not None and not tache.done():
        return tache
    try:
        active = asyncio.get_running_loop()
    except RuntimeError:
        return None
    # Référence gardée sur le client : sans elle, asyncio peut abandonner la tâche.
    client._point_matin = active.create_task(
        boucle(root_getter, cfg_getter, expediteur(client, owner_getter, cfg_getter))
    )
    return client._point_matin
