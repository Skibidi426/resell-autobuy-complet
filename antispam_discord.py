"""Anti-spam des notifications Discord. Les alertes critiques passent toujours."""
from __future__ import annotations

import time

CRITIQUE = ("achat", "paiement", "action requise", "urgence", "3ds", "captcha")


class AntiSpam:
    def __init__(self, max_par_minute=5):
        self.max_par_minute = max(0, int(max_par_minute))
        self.envois = []
        self.groupes = {}

    def _critique(self, texte, critique=False):
        if critique:
            return True
        bas = str(texte or "").lower()
        return any(m in bas for m in CRITIQUE)

    def proposer(self, texte, cle=None, critique=False, maintenant=None):
        """Retourne (envoyer_immediat, resume_ou_none). Aucun message critique n'est perdu."""
        maintenant = time.time() if maintenant is None else maintenant
        if self._critique(texte, critique):
            return True, None
        self.envois = [t for t in self.envois if maintenant - t < 60]
        cle = cle or "annonce"
        if len(self.envois) < self.max_par_minute:
            self.envois.append(maintenant)
            return True, None
        self.groupes.setdefault(cle, []).append(str(texte))
        return False, None

    def vider_resume(self):
        if not self.groupes:
            return None
        morceaux = []
        for cle, items in self.groupes.items():
            morceaux.append(f"{len(items)} alerte(s) {cle} regroupée(s)")
        self.groupes = {}
        return "Résumé anti-spam : " + " · ".join(morceaux)
