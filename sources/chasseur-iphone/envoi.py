"""Envoyer une alerte sur Discord même si Internet coupe un instant.

Une annonce n'est signalée qu'une fois : un envoi raté serait une affaire perdue sans que personne le sache."""

import asyncio
import logging
import secrets

import aiohttp
import discord

log = logging.getLogger("chasseur")
PANNES = (aiohttp.ClientError, OSError, asyncio.TimeoutError, discord.DiscordServerError)
ATTENTES = (2, 10, 30, 120)  # secondes entre deux essais


def patienter(e) -> float | None:
    """Secondes demandées par Discord quand on envoie trop vite, None pour un vrai refus."""
    if isinstance(e, discord.RateLimited):
        return min(e.retry_after, 300)
    if e.status != 429:
        return None
    try:
        return min(float(e.response.headers.get("Retry-After", 0)), 300)
    except (AttributeError, ValueError):
        return 0


async def persister(faire, quoi: str):
    """Résultat de `await faire()`, réessayé pendant une panne. None si Discord refuse ou si la panne dure."""
    for attente in (*ATTENTES, None):
        try:
            return await faire()
        except PANNES as e:
            if attente is None:
                log.warning("%s impossible, même après %d essais : %s", quoi, len(ATTENTES) + 1, e)
                return None
            await asyncio.sleep(attente)
        except (discord.HTTPException, discord.RateLimited) as e:
            delai = patienter(e)
            if delai is None or attente is None:  # refus : MP fermés, salon supprimé, droits manquants
                log.warning("%s impossible : %s", quoi, e)
                return None
            await asyncio.sleep(max(attente, delai))


async def alerter(bot, abonnes, salon_id, message, salon_en_plus=None):
    """MP et salon en même temps : un envoi bloqué ne retarde pas les autres. `message()` rend les arguments de send()."""

    async def mp(user_id, nonce):
        user = bot.get_user(user_id) or await bot.fetch_user(user_id)
        return await user.send(**message(), nonce=nonce)

    async def salon(nonce):
        cible = bot.get_channel(salon_id) or await bot.fetch_channel(salon_id)
        return await cible.send(**message(), **(salon_en_plus or {}), nonce=nonce)

    # Même numéro à chaque essai : si le message était arrivé sans que Discord réponde, il ne part pas deux fois.
    envois = [persister(lambda u=u, n=secrets.randbits(63): mp(u, n), f"MP à {u}") for u in abonnes]
    if salon_id:
        envois.append(persister(lambda n=secrets.randbits(63): salon(n), "Alerte dans le salon"))
    return await asyncio.gather(*envois)


def lancer(boucle, travail, quoi: str):
    """Depuis le fil d'un scanner : une erreur imprévue laisse une trace au lieu de disparaître."""

    def fini(f):
        if not f.cancelled() and f.exception():
            log.error("%s : erreur imprévue", quoi, exc_info=f.exception())

    asyncio.run_coroutine_threadsafe(travail, boucle).add_done_callback(fini)
