"""Simulation AUTOBUY strictement locale. Aucun profil utilisateur ni adresse distante."""
import asyncio
import logging
import math
import time
from contextlib import suppress

from playwright.async_api import async_playwright

log = logging.getLogger("chasseur")
PAGE = """<!doctype html><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'none'; form-action 'none'; base-uri 'none'">
<h1></h1><span></span><button type="button" disabled>Acheter (simulation)</button><output></output>"""
ESSAI = """({id, titre, prix}) => {
    if (location.href !== 'about:blank') throw Error('Page inattendue');
    const b = document.querySelector('button'), sortie = document.querySelector('output');
    document.querySelector('h1').textContent = titre;
    document.querySelector('span').textContent = prix + ' €';
    sortie.textContent = '';
    b.dataset.article = id;
    b.disabled = false;
    b.onclick = () => {
        b.disabled = true;
        sortie.textContent = b.dataset.article;
    };
    b.click();
    return sortie.textContent;
}"""


def fiche(base, identifiant):
    if identifiant == 0:
        return "Test de liaison", 1.0
    with base.cnx() as db:
        db.execute("PRAGMA busy_timeout=500")
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in ("ram", "pc", "ssd", "vet", "annonces"):
            if table not in tables:
                continue
            ligne = db.execute(f"SELECT titre,prix,statut FROM {table} WHERE id=?", (identifiant,)).fetchone()
            if ligne:
                titre, prix, statut = ligne
                if statut in {"achete", "expire", "ignore", "hors_periode", "releve"}:
                    return None
                if prix and math.isfinite(float(prix)) and float(prix) > 0:
                    return str(titre or "")[:200], float(prix)
    return None


class Simulateur:
    def __init__(self):
        self.pilote = self.navigateur = self.page = None
        self.verrou = asyncio.Lock()
        self.en_cours = set()
        self.recents = {}

    async def preparer(self):
        if self.page and not self.page.is_closed() and self.navigateur.is_connected():
            return
        await self.fermer()
        self.pilote = await async_playwright().start()
        self.navigateur = await self.pilote.chromium.launch(channel="chrome", headless=True, timeout=25000)
        contexte = await self.navigateur.new_context(offline=True, service_workers="block")
        await contexte.route("**/*", lambda route: route.abort())
        self.page = await contexte.new_page()
        await self.page.set_content(PAGE)

    async def chauffer(self):
        async with self.verrou:
            try:
                await asyncio.wait_for(self.preparer(), 30)
                log.info("AUTOBUY simulation prête (Chrome hors ligne) · lecture publique disponible sur demande")
            except Exception:
                log.exception("Simulation indisponible au démarrage")
                await self.fermer()

    async def fermer(self):
        with suppress(Exception):
            if self.navigateur:
                await self.navigateur.close()
        with suppress(Exception):
            if self.pilote:
                await self.pilote.stop()
        self.page = self.navigateur = self.pilote = None

    async def lancer(self, base, identifiant):
        debut = time.perf_counter()
        if type(identifiant) is not int or not 0 <= identifiant < 2**63:
            return "❌ Simulation refusée, numéro invalide."
        self.recents = {i: t for i, t in self.recents.items() if debut - t < 3}
        if identifiant in self.en_cours or identifiant in self.recents:
            return "⏳ Simulation déjà lancée pour cette annonce. Aucun achat."
        self.en_cours.add(identifiant)
        try:
            article = await asyncio.to_thread(fiche, base, identifiant)
            if not article:
                return "⚠️ Simulation arrêtée. Annonce absente, écartée ou prix inconnu dans la base locale."
            titre, prix = article
            async with self.verrou:
                try:
                    async with asyncio.timeout(30):
                        await self.preparer()
                        resultat = await self.page.evaluate(ESSAI, dict(id=str(identifiant), titre=titre, prix=prix))
                        if resultat != str(identifiant):
                            raise RuntimeError("Annonce incorrecte")
                except Exception:
                    await self.fermer()
                    raise
            fin = time.perf_counter()
            if identifiant:
                self.recents[identifiant] = fin
            ms = (fin - debut) * 1000
            log.info("AUTOBUY simulation locale id=%d durée=%.1f ms", identifiant, ms)
            sujet = f"Annonce {identifiant} · {prix:.2f} € en mémoire" if identifiant else "Fiche fictive"
            return (f"✅ **Simulation sur PC** · {ms:.1f} ms · {sujet}. "
                    "Clic fictif hors ligne. Aucune réservation, aucun achat.")
        except Exception:
            log.exception("Échec simulation id=%d", identifiant)
            return "❌ Simulation impossible. Vérifie Chrome et bot.log sur le PC. Aucun achat."
        finally:
            self.en_cours.discard(identifiant)
