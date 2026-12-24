"""Second avis IA envoyé après une alerte. Information seulement.

L'alerte et l'achat n'attendent jamais l'IA : l'appel part dans un fil à part,
une fois l'alerte déjà reçue. Une panne ou une lenteur ne se voit que dans le journal.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import deque

import discord

from connecteur_ia import annonce_ambigue, second_avis_ia
from style_discord import embed_second_avis

LOG = logging.getLogger(__name__)
EN_COURS_MAX = 2
PAR_HEURE_MAX = 20


class SecondAvis:
    def __init__(self):
        self.taches = set()
        self.departs = deque()

    def planifier(self, cfg, canal, annonce):
        """Lance l'avis en arrière-plan. Renvoie la tâche, ou None si inutile."""
        if not cfg.get("ia_active") or not annonce_ambigue(annonce):
            return None
        maintenant = time.monotonic()
        while self.departs and maintenant - self.departs[0] > 3600:
            self.departs.popleft()
        if len(self.taches) >= EN_COURS_MAX or len(self.departs) >= PAR_HEURE_MAX:
            return None
        self.departs.append(maintenant)
        tache = asyncio.create_task(self._envoyer(dict(cfg), canal, dict(annonce)))
        self.taches.add(tache)
        tache.add_done_callback(self.taches.discard)
        return tache

    async def _envoyer(self, cfg, canal, annonce):
        try:
            avis = await asyncio.to_thread(second_avis_ia, annonce, "autobuy", cfg)
            if not avis["ia"]:
                LOG.info("Second avis absent : %s", avis["avis"])
                return
            await canal.send(
                embed=embed_second_avis(annonce, avis),
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except Exception as exc:
            LOG.warning("Second avis non envoyé (%s)", type(exc).__name__)
