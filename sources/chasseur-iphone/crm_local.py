"""Application locale. L'accès reste sur la machine du propriétaire."""

import asyncio
import hashlib
import json
import logging
import re
import secrets
import sqlite3
import sys
import time
from decimal import InvalidOperation
from pathlib import Path

from aiohttp import web

import crm_conseil
import crm_corbeille
import crm_depenses
import crm_export
import crm_flux
import crm_lecture
import crm_stock
import expert_mobile
import sauvegarde

ROOT = Path(__file__).resolve().parent
PORT = 47726
URL = f"http://127.0.0.1:{PORT}"
CONTRAT = 3  # à augmenter avec atelier.js quand la page a besoin d'un serveur plus récent


def empreinte_code():
    """Empreinte des fichiers du projet chargés par ce service."""
    noms = {
        Path(m.__file__)
        for m in list(sys.modules.values())
        if getattr(m, "__file__", None) and Path(m.__file__).parent == ROOT
    }
    return {p: hashlib.sha256(p.read_bytes()).digest() for p in noms if p.exists()}


def code_change(depart):
    return any(
        not p.exists() or hashlib.sha256(p.read_bytes()).digest() != h
        for p, h in depart.items()
    )


log = logging.getLogger("crm")


def derniere_sauvegarde():
    return max((p.stat().st_mtime for p in sauvegarde.DOSSIER.glob("*.zip")), default=0)


def sauvegarder_si_besoin(base):
    """Une copie datée par jour, pour la vraie base seulement."""
    if Path(base.chemin).resolve() != (sauvegarde.ICI / "donnees.db").resolve():
        return False
    if time.time() - derniere_sauvegarde() < 20 * 3600:
        return False
    log.info("Sauvegarde du jour : %s", sauvegarde.sauvegarder("auto").name)
    return True


async def gardien(base, pause=3600):
    while True:
        try:
            await asyncio.to_thread(sauvegarder_si_besoin, base)
        except Exception:  # disque plein, fichier verrouillé : le CRM doit rester ouvert
            log.exception("Sauvegarde du jour impossible")
        await asyncio.sleep(pause)


def application(base, proprio, port=PORT, demo=False):
    if not proprio:
        raise ValueError("Propriétaire absent")
    crm_stock.preparer(base)
    depart = empreinte_code()
    cle = secrets.token_urlsafe(32)
    adresse = f"127.0.0.1:{port}"

    @web.middleware
    async def proteger(request, handler):
        accueil = (
            request.path == "/"
            and request.method == "GET"
            and request.headers.get("Sec-Fetch-Mode") == "navigate"
        )
        if (
            request.host != adresse
            or not accueil
            and request.headers.get("Sec-Fetch-Site", "none")
            not in ("same-origin", "none")
        ):
            raise web.HTTPForbidden()
        if request.method == "POST" and (
            request.headers.get("Origin") != "http://" + adresse
            or request.headers.get("X-Atelier") != cle
            or request.content_type != "application/json"
        ):
            raise web.HTTPForbidden()
        try:
            reponse = await handler(request)
        except (ValueError, TypeError, InvalidOperation) as exc:
            reponse = web.json_response({"erreur": str(exc)[:160]}, status=400)
        except (OverflowError, sqlite3.ProgrammingError):  # nombre démesuré ou objet à la place d'un texte
            reponse = web.json_response({"erreur": "Donnée invalide"}, status=400)
        except web.HTTPException:
            raise
        except Exception:
            log.exception("Erreur du CRM sur %s", request.path)
            reponse = web.json_response(
                {"erreur": "Erreur du programme. Rien n’a été enregistré."}, status=500
            )
        reponse.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Frame-Options": "DENY",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'",
            }
        )
        return reponse

    app = web.Application(middlewares=[proteger], client_max_size=25 * 1024**2)

    async def sauvegardes(app):
        tache = asyncio.create_task(gardien(base))
        yield
        tache.cancel()
        await asyncio.gather(tache, return_exceptions=True)

    app.cleanup_ctx.append(sauvegardes)

    async def page(request):
        nom = request.path[1:] or "atelier.html"
        return web.Response(
            body=(ROOT / nom).read_bytes(),
            content_type={
                "html": "text/html",
                "css": "text/css",
                "js": "text/javascript",
            }[nom.split(".")[-1]],
            charset="utf-8",
        )

    def tout():
        offres = expert_mobile.ecrans()
        with base.cnx() as db:
            corbeille = crm_corbeille.liste(db, proprio)
            depenses = crm_depenses.liste(db, proprio)
        fiches = crm_stock.liste(base, proprio)
        return {
            "corbeille": corbeille,
            "depenses": depenses,
            "sauvegarde": derniere_sauvegarde(),
            "cles": cle,
            "contrat": CONTRAT,
            "demo": demo,
            "perime": code_change(depart),
            **crm_flux.donnees(base, proprio),
            "fiches": fiches,
            "annees": crm_export.annees(fiches, depenses),
            "etapes": crm_stock.STATUTS,
            "controles": crm_conseil.catalogue_controles(),
            "pieces": crm_conseil.PIECES,
            "reglages": expert_mobile.reglages(base),
            "modeles": list(expert_mobile.catalogue(base, offres).values()),
            "ecrans": offres,
        }

    async def cote(request):
        q = request.query
        go = q.get("stockage")
        if go and (not go.isascii() or not go.isdecimal() or len(go)>5 or not 0 < int(go) <= 65536):
            raise ValueError("Stockage en Go attendu")
        prix, source = await asyncio.to_thread(
            expert_mobile.cote, base, q.get("modele", "")[:120], q.get("stockage")
        )
        return web.json_response({"cible": prix, "source": source})

    async def historique(request):
        return web.json_response(
            await asyncio.to_thread(
                crm_flux.historique, base, proprio, request.query.get("ref", "")[:80]
            )
        )

    async def conseil(request):
        d = await request.json()
        if not isinstance(d, dict):
            raise TypeError("Fiche attendue")
        return web.json_response(crm_conseil.conseil(d))

    async def lire(request):
        d = await request.json()
        if not isinstance(d, dict):
            raise TypeError("Annonce attendue")
        return web.json_response(
            await asyncio.to_thread(crm_lecture.lire, base, d.get("texte"))
        )

    async def annonce(request):
        d = await request.json()
        ident = str(d.get("id", "")) if isinstance(d, dict) else ""
        ref = await asyncio.to_thread(
            crm_conseil.creer_brouillon, base, proprio, ident
        )
        return web.json_response({"ref": ref})

    async def regler(request):
        d = await request.json()
        if not isinstance(d, dict):
            raise TypeError("Réglages attendus")
        r = await asyncio.to_thread(expert_mobile.regler, base, d)
        n = 0
        if d.get("appliquer"):
            n = await asyncio.to_thread(
                crm_stock.appliquer_taux, base, proprio, r["taux"]
            )
        return web.json_response({"ok": True, "fiches": n})

    async def donnees(request):
        return web.json_response(await asyncio.to_thread(tout))

    async def enregistrer(request):
        d = await request.json()
        if not isinstance(d, dict):
            raise TypeError("Fiche attendue")
        ident = await asyncio.to_thread(crm_stock.sauver, base, proprio, d)
        return web.json_response({"id": ident})

    async def lot(request):
        data = await request.json()
        if (
            not isinstance(data, dict)
            or not {"id", "avant", "n", "prix"} <= data.keys()
        ):
            raise ValueError("Lot invalide")
        await asyncio.to_thread(crm_stock.vendre_lot, base, proprio, data)
        return web.json_response({"ok": True})

    async def photo(request):
        with base.cnx() as db:
            row = db.execute(
                "SELECT mime,contenu FROM crm_photo WHERE id=? AND proprietaire=?",
                (int(request.match_info["id"]), proprio),
            ).fetchone()
        if not row:
            raise web.HTTPNotFound()
        return web.Response(body=row[1], content_type=row[0])

    async def icone(_):
        """Icône de l'onglet : le logo de la page, sans fichier de plus."""
        dessin = re.search(r"<svg.*?</svg>", (ROOT / "atelier.html").read_text(encoding="utf-8"), re.S)[0]
        return web.Response(text=dessin.replace("<svg", '<svg xmlns="http://www.w3.org/2000/svg"', 1), content_type="image/svg+xml")

    app.router.add_get("/favicon.ico", icone)
    app.router.add_get("/photo/{id}", photo)
    app.router.add_post("/lot", lot)
    for chemin in ("/", "/atelier.css", "/atelier.js", "/atelier_flux.js"):
        app.router.add_get(chemin, page)

    async def annonces(request):
        return web.json_response(
            await asyncio.to_thread(crm_flux.archives, base, dict(request.query))
        )

    async def fichier(request):
        ref = request.match_info["ref"]
        nom = request.match_info["nom"]
        try:
            p = crm_flux.chemin(ref, nom)
            if nom == "brouillon.json":
                texte = p.read_text(encoding="utf-8")
                return web.json_response(
                    dict(json.loads(texte), revision=crm_flux.revision(texte))
                )
            if not p.is_file():
                raise web.HTTPNotFound()
            return web.FileResponse(p)
        except (IndexError, FileNotFoundError):
            raise web.HTTPNotFound() from None

    async def redaction(request):
        d = await request.json()
        if not isinstance(d, dict):
            raise TypeError("Brouillon attendu")
        crm_flux.modifier_brouillon(request.match_info["ref"], d)
        return web.json_response({"ok": True})

    app.router.add_get("/archives", annonces)
    app.router.add_get("/brouillon/{ref}/{nom}", fichier)
    app.router.add_post("/brouillon/{ref}", redaction)
    app.router.add_get("/donnees", donnees)
    app.router.add_get("/cote", cote)
    app.router.add_get("/historique", historique)
    app.router.add_post("/reglages", regler)
    app.router.add_post("/conseil", conseil)
    app.router.add_post("/annonce", annonce)
    app.router.add_post("/lire", lire)

    async def supprimer(request):
        d = await request.json()
        if not isinstance(d, dict) or not {"version", "id"} <= d.keys():
            raise ValueError("Fiche invalide")
        await asyncio.to_thread(crm_stock.supprimer, base, proprio, d)
        return web.json_response({"ok": True})

    async def restaurer(request):
        d = await request.json()
        ident = d.get("id") if isinstance(d, dict) else None
        if type(ident) is not int:
            raise TypeError("Fiche attendue")
        ref = await asyncio.to_thread(crm_corbeille.restaurer, base, proprio, ident)
        return web.json_response({"id": ref})

    async def depense(request):
        d = await request.json()
        if not isinstance(d, dict):
            raise TypeError("Dépense attendue")
        if "id" in d:
            await asyncio.to_thread(
                crm_depenses.basculer, base, proprio, d["id"], d.get("garder") is True
            )
            return web.json_response({"ok": True})
        ident = await asyncio.to_thread(crm_depenses.ajouter, base, proprio, d)
        return web.json_response({"id": ident})

    async def livre(request):
        sens, annee = request.query.get("sens", ""), request.query.get("annee", "")
        contenu = await asyncio.to_thread(crm_export.livre, base, proprio, sens, annee)
        return web.Response(
            text=contenu,
            content_type="text/csv",
            charset="utf-8",
            headers={"Content-Disposition": f'attachment; filename="{sens}-{annee}.csv"'},
        )

    app.router.add_get("/livre", livre)
    app.router.add_post("/depense", depense)
    app.router.add_post("/restaurer", restaurer)
    app.router.add_post("/supprimer", supprimer)
    app.router.add_post("/fiche", enregistrer)
    return app


async def demarrer(bot):
    if getattr(bot, "crm_runner", None):
        return
    serveur = web.AppRunner(application(bot.base, bot.proprietaire_id), access_log=None)
    await serveur.setup()
    try:
        await web.TCPSite(serveur, "127.0.0.1", PORT).start()
    except OSError:
        await serveur.cleanup()
        raise
    bot.crm_runner = serveur
    # crm_seul.py en a besoin pour rouvrir le même stock sans Discord.
    bot.base.interne("crm_proprietaire", int(bot.proprietaire_id))
    logging.getLogger("brouillons").info("CRM %s", URL)
