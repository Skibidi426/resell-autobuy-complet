"""Annonces publiques en lecture seule. Pas de profil personnel, de transaction ni de clic."""

import asyncio
import logging
from chrome_local import Chrome
from dataclasses import dataclass
from collections import OrderedDict
import re
import time
from contextlib import suppress
from urllib.parse import urlsplit

from playwright.async_api import TimeoutError as Delai

import vinted

log = logging.getLogger("chasseur")
ASSETS = {
    "marketplace-web-assets.vinted.com",
    "static-assets.vinted.com",
    "images1.vinted.net",
}


def chemin_valide(chemin, numero):
    return bool(re.fullmatch(rf"/items/{numero}(?:-[^/?#]+)?/?", chemin))


def autorise(req, numero):
    u = urlsplit(req.url)
    if req.method != "GET" or u.scheme != "https" or req.redirected_from is not None:
        return False
    if u.netloc == "www.vinted.fr":
        if not chemin_valide(u.path, numero):
            return False
        if req.resource_type == "fetch":
            return bool(re.fullmatch(r"_rsc=[a-zA-Z0-9_-]{1,64}", u.query))
        return req.resource_type == "document" and not u.query
    return u.netloc in ASSETS and req.resource_type in {
        "script",
        "stylesheet",
        "font",
        "image",
    }


def lien(base, numero):
    """Prendre directement le chemin canonique pour éviter les redirections."""
    with base.cnx() as db:
        db.execute("PRAGMA busy_timeout=500")
        tables = {
            r[0]
            for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        for table in ("vet", "ram", "pc", "ssd", "annonces"):
            if table not in tables:
                continue
            row = db.execute(
                f"SELECT url FROM {table} WHERE id=?", (numero,)
            ).fetchone()
            if row and row[0]:
                u = urlsplit(row[0])
                if chemin_valide(u.path, numero):
                    return vinted.VINTED + u.path
    return vinted.url_annonce(numero)


# Les contrôles se font dans la page à chaque trame, sans aller-retour par le bot.
OBSERVER = r"""id => {
    if (location.origin !== "https://www.vinted.fr" ||
        !new RegExp("^/items/" + id + "(?:-[^/]+)?/?$").test(location.pathname)) return false;
    const b = document.querySelector('[data-testid="item-buy-button"]');
    if (!b) {
        const vendu = [...document.querySelectorAll('[class*="Cell__cell"]')].some(
            e => /^(Vendu|Réservé|Supprimé|Masqué)$/.test(e.textContent.trim()));
        if (vendu) return "indisponible";
        if (document.querySelector("iframe[src*='captcha-delivery']")) return "verification";
        return false;
    }
    const interne = (k) => b[Object.keys(b).find(n => n.startsWith(k))];
    if (typeof interne("__reactProps$")?.onClick !== "function") return false;
    let identifie = false;
    for (let f=interne("__reactFiber$"), i=0; f && i<50; i++, f=f.return) {
        const cible=f.memoizedProps?.itemId;
        if (cible != null) {
            if (String(cible)!==id) return false;
            identifie = true;
            break;
        }
    }
    if (!identifie) return false;
    if (!/^Acheter$/i.test(b.innerText.trim()) || b.matches(":disabled") ||
        b.closest('[inert],[aria-disabled="true"]') || !b.checkVisibility({opacityProperty:true,visibilityProperty:true}))
        return false;
    const r=b.getBoundingClientRect();
    if (r.width<=0 || r.height<=0 || !b.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)))
        return false;
    return "pret";
}"""


ACCUEIL = """<!doctype html><meta charset="utf-8"><title>AUTOBUY · Chrome</title>
<h1>AUTOBUY</h1><p>En attente d'une annonce. Fenêtre de lecture publique sans connexion.</p>"""


def recentes(base):
    with base.cnx() as db:
        tables = {
            r[0]
            for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        ids = {}
        for t in ("ram", "pc", "ssd", "annonces"):
            if t not in tables:
                continue
            for i, url, vu in db.execute(
                f"SELECT id,url,vu_le FROM {t} WHERE statut='alerte' AND vu_le>? ORDER BY vu_le DESC LIMIT 3",
                (time.time() - 3 * 3600,),
            ):
                if url:
                    ids[i] = (vu, i, url)
        return sorted(ids.values(), reverse=True)[:1]


@dataclass
class Fiche:
    numero: int
    depart: float
    page: object = None
    onglet: int = 0
    tache: asyncio.Task | None = None
    etat: str = "chargement"
    rapide: bool = False
    statut: int = 0


class Lecture:
    DUREE = 300
    MAX = 1

    def __init__(self, simulateur=None):
        self.occupe = False
        self.reprise = self.prochain = 0
        self.chrome = Chrome()
        self.accueil = None
        self.demarrage = asyncio.Lock()
        self.creation = asyncio.Lock()
        self.rythme = asyncio.Lock()
        self.cibles = {}
        self.fiches = OrderedDict()
        self.selection = None
        self.initiale = False

    async def fermer(self):
        for f in self.fiches.values():
            if f.tache and f.tache is not asyncio.current_task() and not f.tache.done():
                f.tache.cancel()
        self.fiches.clear()
        self.cibles.clear()
        await self.chrome.fermer()
        self.accueil = self.selection = None
        self.initiale = False

    async def fenetre(self):
        async with self.demarrage:
            if self.accueil and not self.accueil.is_closed():
                return
            page = await self.chrome.ouvrir(ACCUEIL)
            await self.chrome.contexte.route("**/*", lambda route: route.abort())
            await self.chrome.contexte.route_web_socket("**/*", lambda ws: ws.close())
            self.accueil = page
            self.cibles.clear()
            log.info("AUTOBUY Chrome prêt · fenêtre réduite Alt+Tab")

    async def chauffer(self, bot):
        try:
            await self.fenetre()
            for _, numero, url in await asyncio.to_thread(recentes, bot.base):
                self.precharger(bot, numero, url)
        except Exception:
            log.exception("AUTOBUY préparation de la fenêtre")

    def precharger(self, bot, numero, url):
        if getattr(bot, "achat", None):
            bot.achat.anticiper(bot, numero, url)
            return
        if (
            self.occupe
            or self.selection is not None
            or not bot.base.get("autobuy_prepare")
            or bot.bloque_jusqua > time.time()
            or time.monotonic() < self.reprise
            or not url
        ):
            return
        self.obtenir(bot, numero, url)

    def obtenir(self, bot, numero, url=None):
        f = self.fiches.get(numero)
        if f and (
            not f.tache.done()
            or (
                f.page
                and not f.page.is_closed()
                and f.etat in ("pret", "indisponible")
                and time.monotonic() - f.depart < self.DUREE
            )
        ):
            return f
        if f and f.page and not f.page.is_closed():
            asyncio.create_task(self.retirer(f.page))
        f = Fiche(numero, time.monotonic())
        self.fiches[numero] = f
        self.fiches.move_to_end(numero)
        f.tache = asyncio.create_task(self.charger(bot, f, url))
        return f

    async def retirer(self, page):
        if page is not self.accueil:
            with suppress(Exception):
                await page.close()

    async def selectionner(self, f):
        if f.page is not self.accueil or f.page.is_closed():
            raise RuntimeError("fiche fermée")
        await self.chrome.reduire()

    async def nouvel_onglet(self, f):
        async with self.creation:
            f.page = self.accueil
            if f.page in self.cibles:
                self.cibles[f.page] = f
                return
            page = f.page
            self.cibles[page] = f
            page.on("close", lambda *_: self.cibles.pop(page, None))

            def retour(rep):
                cible = self.cibles.get(page)
                if (
                    cible
                    and cible.etat == "chargement"
                    and rep.request.resource_type in ("document", "fetch")
                    and autorise(rep.request, cible.numero)
                ):
                    cible.statut = rep.status
                    if rep.status in (403, 429):
                        self.reprise = time.monotonic() + 1800

            page.on("response", retour)

            async def filtrer(route):
                cible = self.cibles.get(page)
                if (
                    cible
                    and autorise(route.request, cible.numero)
                    and (
                        cible.etat == "chargement"
                        or route.request.resource_type not in ("document", "fetch")
                    )
                ):
                    await route.continue_()
                else:
                    await route.abort()

            await f.page.route("**/*", filtrer)

    def reutiliser(self, f):
        # Une seule fenêtre réduite. L’onglet actif ne passe jamais au premier plan.
        if self.selection != f.numero and len(self.fiches) <= self.MAX:
            return False
        for numero, ancien in list(self.fiches.items()):
            if (
                numero in (self.selection, f.numero)
                or not ancien.tache.done()
                or ancien.etat not in ("pret", "indisponible")
                or not ancien.page
                or ancien.page.is_closed()
                or not chemin_valide(urlsplit(ancien.page.url).path, numero)
            ):
                continue
            self.fiches.pop(numero)
            f.page, f.onglet = ancien.page, ancien.onglet
            self.cibles[f.page] = f
            return True
        return False

    async def naviguer(self, f, url):
        # Laisser le site faire sa navigation normale vers la seule fiche demandée.
        # Ne jamais envoyer de formulaire ni appeler un point de terminaison d’achat.
        chemin = urlsplit(url).path
        if f.rapide:
            lance = await f.page.evaluate(
                """path => {
                if(location.origin !== 'https://www.vinted.fr' || !window.next?.router?.push) return false;
                window.next.router.push(path);
                return true;
            }""",
                chemin,
            )
            if lance:
                try:
                    signal = await f.page.wait_for_function(
                        OBSERVER, arg=str(f.numero), polling=20, timeout=4000
                    )
                    if f.statut in (403, 429):
                        return "verification"
                    return await signal.json_value()
                except Delai:
                    if f.statut in (403, 429) or time.monotonic() < self.reprise:
                        return "verification"
                    if f.statut in (404, 410):
                        return "indisponible"
                    if f.statut >= 400:
                        return "erreur"
            f.rapide = False
        r = await f.page.goto(url, wait_until="commit", timeout=14000)
        if not r or r.status in (403, 429):
            return "verification"
        if r.status in (404, 410):
            return "indisponible"
        if r.status != 200:
            return "erreur"
        signal = await f.page.wait_for_function(
            OBSERVER, arg=str(f.numero), polling=40, timeout=16000
        )
        return await signal.json_value()

    async def charger(self, bot, f, url):
        try:
            async with asyncio.timeout(60):
                await self.fenetre()
                if not url or not chemin_valide(urlsplit(url).path, f.numero):
                    url = await asyncio.to_thread(lien, bot.base, f.numero)
                url = vinted.VINTED + urlsplit(url).path
                async with self.rythme:
                    await asyncio.sleep(max(0, self.prochain - time.monotonic()))
                    if (
                        bot.bloque_jusqua > time.time()
                        or time.monotonic() < self.reprise
                    ):
                        f.etat = "pause"
                        return
                    if self.selection is not None and self.selection != f.numero:
                        f.etat = "pause"
                        return
                    if (
                        self.selection is None
                        and (await self.chrome.etat())["bounds"]["windowState"]
                        != "minimized"
                    ):
                        f.etat = "pause"
                        return
                    f.rapide = self.reutiliser(f)
                    if not f.rapide:
                        await self.nouvel_onglet(f)
                    self.prochain = time.monotonic() + 3
                    for numero, autre in list(self.fiches.items()):
                        if autre is not f and autre.tache.done():
                            self.fiches.pop(numero, None)
                    f.etat = await self.naviguer(f, url)
                if f.etat == "verification":
                    self.reprise = time.monotonic() + 1800
                if f.etat == "pret" and not self.initiale and self.selection is None:
                    self.initiale = True
                    await self.selectionner(f)
        except (Delai, TimeoutError):
            f.etat = "delai"
        except asyncio.CancelledError:
            f.etat = "annule"
            raise
        except Exception as e:
            f.etat = "erreur"
            log.warning("AUTOBUY lecture id=%d erreur=%s", f.numero, type(e).__name__)
        finally:
            if f.etat in ("erreur", "annule", "pause") and f.page:
                await self.retirer(f.page)
            log.info(
                "AUTOBUY chargement id=%d état=%s navigation=%s durée_ms=%.1f",
                f.numero,
                f.etat,
                "interne" if f.rapide else "complète",
                (time.monotonic() - f.depart) * 1000,
            )

    async def lancer(self, bot, numero, debut):
        if type(numero) is not int or not 0 < numero < 2**53:
            return "❌ Numéro d’annonce incorrect."
        if self.occupe or time.monotonic() < self.reprise:
            return "⏳ Lecture en cours ou en pause. Aucun second onglet ouvert."
        if bot.bloque_jusqua > time.time():
            return "⏸️ Pause Vinted en cours, lecture annulée."
        self.occupe = True
        try:
            await self.fenetre()
            self.selection = numero
            ancienne = self.fiches.get(numero)
            f = self.obtenir(bot, numero)
            mode = (
                "direct"
                if f is not ancienne
                else "préchargé"
                if f.tache.done()
                else "en cours"
            )
            self.fiches.move_to_end(numero)
            log.info("AUTOBUY réception id=%d mode=%s", numero, mode)
            await asyncio.shield(f.tache)
            if mode == "direct" and f.rapide:
                mode = "navigation interne"
            if f.etat == "indisponible":
                await self.selectionner(f)
            if f.etat == "pret":
                # La vérification ne dépend pas de la mise au premier plan de l’onglet.
                async with asyncio.timeout(10):

                    async def chronometrer(action):
                        t = time.perf_counter()
                        resultat = await action
                        return resultat, (time.perf_counter() - t) * 1000

                    (_, onglet_ms), (etat, bouton_ms) = await asyncio.gather(
                        chronometrer(self.selectionner(f)),
                        chronometrer(f.page.evaluate(OBSERVER, str(numero))),
                    )
                if etat != "pret":
                    f.etat = etat or "delai"
                else:
                    ms = (time.perf_counter() - debut) * 1000
                    age = time.monotonic() - f.depart
                    log.info(
                        "AUTOBUY prêt id=%d bot_ms=%.1f mode=%s âge_s=%.1f onglet_ms=%.1f bouton_ms=%.1f",
                        numero,
                        ms,
                        mode,
                        age,
                        onglet_ms,
                        bouton_ms,
                    )
                    return (
                        f"✅ **Acheter prêt** · {ms:.0f} ms depuis la réception par le bot · {mode}. "
                        f"**Alt+Tab → Chrome** · annonce {numero}. Fiche chargée il y a {age:.0f} s, "
                        "disponibilité non reconfirmée. Aucun clic, aucune réservation."
                    )
            return {
                "indisponible": "💨 Article vendu, réservé ou retiré.",
                "verification": "⏸️ Vinted demande une vérification. Mesures suspendues 30 min.",
                "pause": "⏸️ Pause de lecture Vinted.",
                "delai": "⚠️ Bouton Acheter non confirmé. Aucun clic.",
            }.get(f.etat, "⚠️ Annonce inaccessible. Aucun clic.")
        except Exception as e:
            log.warning("AUTOBUY id=%d erreur=%s", numero, type(e).__name__)
            return "⚠️ Impossible d’afficher la fiche. Aucun clic."
        finally:
            self.occupe = False
