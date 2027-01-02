"""Annonces du propriétaire sur Vinted : les lire 2 à 3 fois par jour, appliquer une modification validée.

Coupé par défaut, avec ``mes_annonces_active``. Seulement dans le Edge du projet (compte du propriétaire),
jamais dans le profil de recherche, jamais de 23 h à 7 h, et jamais en même temps qu'un autre accès à Vinted.

Un passage ouvre le profil du propriétaire et lit ce que la page charge elle-même. Une structure non reconnue
n'est jamais devinée. Premier captcha ou blocage : arrêt, 24 h de pause, alerte. ``dry_run`` lit sans rien modifier.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import time
from datetime import datetime
from pathlib import Path

import mes_annonces
from brouillon_vinted import _champ
from fichiers import ecrire_json, lire_json
from messagerie_vinted import Illisible, _charger, _cts, _encore_permis, _ident
from offre_vinted import ATTENTE_MS, Blocage, _bloquer, _centimes, _humain, _page, _seul, _verifier, en_pause
from reponses_vinted import Refus

LOG = logging.getLogger(__name__)
FICHIER = "mes_annonces_vinted.json"
SITE = "https://www.vinted.fr"
HEURES = (9, 14, 20)
RETARD_MAX_H = 2   # un passage manqué n'est pas rattrapé plus tard
PAGES_MAX = 3      # une soixantaine d'annonces
REDESCENDRE_S = 2.0
MODIFS_JOUR_MAX = 10
ECHECS_MAX = 2
_TACHE = {}


class Suspendu(Exception):
    """Le bot ou Vinted s'est mis en pause pendant que le passage attendait son tour."""


# ---------------------------------------------------------------- Cadence


def _etat(root, ts):
    from securite_vinted import FUSEAU

    try:
        e = lire_json(Path(root) / FICHIER)
    except (OSError, ValueError):
        e = {}
    e = e if isinstance(e, dict) else {}
    jour = datetime.fromtimestamp(ts, FUSEAU).strftime("%Y-%m-%d")
    if e.get("jour") != jour:
        e.update(jour=jour, modifs=0)
    for c in ("modifs", "echecs"):
        if type(e.get(c)) is not int:
            e[c] = 0
    return e


def _ecrire(root, e):
    ecrire_json(Path(root) / FICHIER, e, indent=1)


def creneau(root, cfg, maintenant=None):
    """Nom du passage à faire maintenant, ou '' s'il n'y en a pas."""
    from scraper_vinted import NUIT, lire_etat
    from securite_vinted import FUSEAU

    ts = time.time() if maintenant is None else maintenant
    if not mes_annonces.active(cfg) or any((Path(root) / n).exists() for n in ("STOP", "PAUSE")):
        return ""
    ici = datetime.fromtimestamp(ts, FUSEAU)
    if ici.hour in NUIT or lire_etat(root)["reprise_ts"] > ts or en_pause(root, ts):
        return ""
    prevues = [h for h in (cfg.get("mes_annonces_heures") or HEURES) if h <= ici.hour]
    if not prevues or ici.hour - max(prevues) >= RETARD_MAX_H:
        return ""
    nom = f"{ici:%Y-%m-%d} {max(prevues)}h"
    # Jamais à l'heure pile : un décalage différent chaque jour, le même pendant tout le créneau.
    if (ici.hour - max(prevues)) * 60 + ici.minute < random.Random(nom).randint(0, 40):
        return ""
    return "" if _etat(root, ts).get("creneau") == nom else nom


# ---------------------------------------------------------------- Lecture


def lire_profil(donnees, maintenant=None):
    """(annonces en vente, numéros lus, nombre total) d'une page du profil."""
    liste = donnees.get("items") if isinstance(donnees, dict) else None
    if not isinstance(liste, list):
        raise Illisible("annonces")
    ts, annonces = time.time() if maintenant is None else maintenant, []
    for x in liste:
        if not isinstance(x, dict) or not _ident(x.get("id")):
            raise Illisible("annonce")
        if any(x.get(c) for c in ("is_closed", "is_hidden", "is_draft", "is_reserved")):
            continue  # vendue ou retirée : elle peut ne plus avoir de prix
        if not str(x.get("title") or "").strip() or not _cts(x.get("price")):
            raise Illisible("annonce")
        photos = x.get("photos") if isinstance(x.get("photos"), list) else []
        dates = [p["high_resolution"]["timestamp"] for p in photos if isinstance(p, dict) and isinstance(p.get("high_resolution"), dict)
                 and type(p["high_resolution"].get("timestamp")) is int and 1_400_000_000 < p["high_resolution"]["timestamp"] <= ts]
        annonces.append(dict(article=_ident(x["id"]), titre=str(x["title"]), prix_cts=_cts(x["price"]), vues=x.get("view_count"),
                             favoris=x.get("favourite_count"), depuis=min(dates) if dates else None, url=f"{SITE}/items/{_ident(x['id'])}"))
    pages = donnees.get("pagination") if isinstance(donnees.get("pagination"), dict) else {}
    total = pages.get("total_entries")
    return annonces, {_ident(x["id"]) for x in liste}, total if type(total) is int else len(liste)


async def _membre(page, attente_ms):
    """Numéro du propriétaire, lu dans l'en-tête de son compte connecté."""
    from edge_projet import session_connectee

    reponse = await page.goto(SITE, wait_until="domcontentloaded", timeout=30000)
    await _humain()
    fin = time.monotonic() + attente_ms / 1000
    while True:
        await _verifier(page, reponse)
        numeros = set(await page.evaluate("""() => [...document.querySelectorAll('header a[href*="/member/"]')]
          .map(a => (new URL(a.href).pathname.match(/^\\/member\\/(\\d+)/) || [])[1]).filter(Boolean)"""))
        if len(numeros) == 1:
            return numeros.pop()
        if time.monotonic() >= fin:
            break
        await asyncio.sleep(0.25)
    if not await session_connectee(page):
        raise Refus("Le compte Vinted n'est pas connecté dans le Edge du projet. Connecte-toi, puis réessaie.")
    raise Illisible("profil")


async def _page_suivante(page, motif, attente_ms):
    """Descend en bas du profil et rend la page d'annonces chargée, ou None.

    Sur un PC lent, la page peut ignorer un défilement fait trop tôt : on remonte et on redescend.
    """
    recues = []

    def garder(r):
        if re.search(motif, r.url):
            recues.append(r)

    page.on("response", garder)
    try:
        fin = time.monotonic() + attente_ms / 1000
        while not recues and time.monotonic() < fin:
            await page.mouse.wheel(0, -600)  # déjà en bas, la page ne verrait aucun mouvement
            await asyncio.sleep(0.3)
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            encore = min(fin, time.monotonic() + REDESCENDRE_S)
            while not recues and time.monotonic() < encore:
                await asyncio.sleep(0.1)
        if not recues:
            await _verifier(page)
            return None
        reponse = recues[0]
        if reponse.status in (403, 429):
            raise Blocage("vérification ou blocage demandé par Vinted")
        return json.loads(await reponse.text()) if reponse.status == 200 else None
    except Blocage:
        raise
    except Exception:
        await _verifier(page)
        return None
    finally:
        page.remove_listener("response", garder)


async def lire_annonces(page, membre="", attente_ms=ATTENTE_MS):
    """(numéro du propriétaire, annonces en vente, liste complète ?)."""
    membre = membre or await _membre(page, attente_ms)
    motif = rf"^https://www\.vinted\.fr/api/v2/wardrobe/{membre}/items(?:\?|$)"
    annonces, lus, total = lire_profil(await _charger(page, f"{SITE}/member/{membre}", motif, attente_ms))
    trouvees = {a["article"]: a for a in annonces}
    for _ in range(PAGES_MAX - 1):
        if len(lus) >= total:
            break
        await _humain()
        suite = await _page_suivante(page, motif, attente_ms)
        if suite is None:
            break
        annonces, numeros, _total = lire_profil(suite)
        if numeros <= lus:
            break
        lus |= numeros
        trouvees.update((a["article"], a) for a in annonces)
    return membre, list(trouvees.values()), len(lus) >= total


async def passe(moteur, ouvrir=None, maintenant=None):
    """Un passage sur le profil, puis un nouveau rapport. Renvoie le nombre d'annonces en vente."""
    from vinted_searcher import alerter_blocage

    root, ts = moteur.root, time.time() if maintenant is None else maintenant
    nom = creneau(root, moteur.cfg, ts)
    if not nom or getattr(moteur, "pending", None) or moteur.lock.locked():
        return 0  # un achat passe avant
    e, alerte, gardees = _etat(root, ts), "", 0
    e["creneau"] = nom
    try:
        _ecrire(root, e)  # avant d'ouvrir : un passage raté compte aussi
        async with moteur.lock, (ouvrir or _page)(moteur) as page:
            try:
                await asyncio.to_thread(_encore_permis, root)
            except Refus as exc:
                raise Suspendu from exc
            e["membre"], annonces, complet = await lire_annonces(page, _ident(e.get("membre")))
        if not annonces and not complet:
            raise Illisible("annonces en vente")  # lecture partielle : rien ne dit que tout est vendu
        e["echecs"] = 0
        gardees = await asyncio.to_thread(mes_annonces.ranger, root, annonces, ts)
        if gardees or not annonces:  # plus rien en vente : le rapport le dit aussi
            await asyncio.to_thread(mes_annonces.preparer, root, ts)
        if not complet:
            LOG.warning("Profil Vinted lu en partie : %s annonces", gardees)
    except Blocage as exc:
        await asyncio.to_thread(_bloquer, root, str(exc), "Lecture de tes annonces arrêtée")
    except Suspendu:
        pass  # le bot s'est arrêté pendant l'attente : ce n'est pas un échec de lecture
    except Exception as exc:
        LOG.warning("Annonces Vinted non lues (%s)", type(exc).__name__)
        e["echecs"] += 1
        e.pop("membre", None)  # un autre compte est peut-être connecté : on le relira
        if e["echecs"] == ECHECS_MAX:
            alerte = str(exc) if not isinstance(exc, Illisible) else "La page a changé, je ne devine pas."
    finally:
        try:
            _ecrire(root, e)
            if alerte:
                await asyncio.to_thread(alerter_blocage, f"Je n'arrive pas à lire tes annonces Vinted. {alerte[:200]}", root)
        except Exception as exc:
            LOG.warning("Passage sur tes annonces mal terminé (%s)", type(exc).__name__)
    return gardees


def tourner(moteur):
    """Lance un passage en fond s'il est temps. Appelé par la boucle du bot, sans la ralentir."""
    tache = _TACHE.get("passe")
    if (tache is None or tache.done()) and creneau(moteur.root, moteur.cfg):
        _TACHE["passe"] = asyncio.create_task(passe(moteur))


# ---------------------------------------------------------------- Modification

_ENREGISTRER = re.compile(r"^\s*(?:enregistrer|sauvegarder|mettre à jour)(?: (?:les modifications|l['’]annonce))?\s*$", re.I)


def _meme(genre, lu, attendu):
    return _centimes(lu) == int(attendu) if genre == "prix" else " ".join(lu.split()) == " ".join(str(attendu).split())


async def modifier(page, a, avant_envoi, attente_ms=ATTENTE_MS):
    """Change le prix ou le titre d'une annonce. True si Vinted l'affiche, False si c'est incertain."""
    from edge_projet import session_connectee

    if a["genre"] not in mes_annonces.GENRES or not _ident(a["article"]):
        raise Refus("Cette modification n'est pas prévue : rien n'a changé.")
    fiche = f"{SITE}/items/{a['article']}"
    reponse = await page.goto(f"{fiche}/edit", wait_until="domcontentloaded", timeout=30000)
    await _humain()
    await _verifier(page, reponse)
    if not await session_connectee(page):
        raise mes_annonces.PlusTard("Le compte Vinted n'est pas connecté dans le Edge du projet. Connecte-toi, puis reclique.")

    def adresse():
        return re.split(r"[?#]", page.url)[0].rstrip("/")

    if adresse() != f"{fiche}/edit":
        raise Refus("La page ouverte n'est pas celle de l'annonce : rien n'a changé.")
    fin = time.monotonic() + attente_ms / 1000
    while (champ := await _champ(page, a["genre"])) is None or not (await champ.input_value()).strip():
        await _verifier(page)
        if time.monotonic() >= fin:
            raise Refus("Le champ à modifier n'est pas reconnu : rien n'a changé.")
        await asyncio.sleep(0.25)
    if not _meme(a["genre"], await champ.input_value(), a["avant"]):
        raise Refus("L'annonce a changé depuis le rapport : rien n'a été touché.")
    cts = int(a["apres"]) if a["genre"] == "prix" else 0
    await champ.fill((f"{cts // 100},{cts % 100:02d}" if cts % 100 else str(cts // 100)) if cts else a["apres"])
    await _humain()
    if not _meme(a["genre"], await champ.input_value(), a["apres"]):
        raise Refus("La valeur écrite n'est pas la bonne : rien n'a changé.")
    bouton = await _seul(page, _ENREGISTRER, "Le bouton « Enregistrer »")

    avant_envoi()
    try:
        await bouton.click(timeout=attente_ms)
    except Exception as exc:
        LOG.warning("Clic d'enregistrement non confirmé (%s)", type(exc).__name__)
    fin = time.monotonic() + attente_ms / 1000
    while time.monotonic() < fin:
        try:
            await _verifier(page)
            if re.fullmatch(re.escape(fiche) + r"(?:-[^/]*)?", adresse()):
                texte = await page.evaluate("document.body ? document.body.innerText : ''")
                if a["genre"] == "titre" and " ".join(a["apres"].split()) in " ".join(texte.split()):
                    return True
                prix = {_centimes(p) for p in re.findall(r"\d[\d\s]*(?:[.,]\d{1,2})?\s*€", texte)}
                if a["genre"] == "prix" and cts in prix and int(a["avant"]) not in prix:
                    return True
        except Blocage:
            raise
        except Exception:
            pass  # la page change pendant la lecture : on relit
        await asyncio.sleep(0.25)
    return False


async def appliquer(moteur, a, ouvrir=None):
    """Appelé par ``mes_annonces`` après le clic du propriétaire, jamais en ``dry_run``.

    Lève Refus si rien n'a changé, PlusTard si l'annonce n'a même pas été ouverte ; renvoie False dès qu'un doute existe.
    """
    from achat import permitted

    root, parti, ouverte = moteur.root, [], []
    if not permitted(moteur.cfg):
        raise Refus("Le bot est en simulation : rien n'a changé.")
    if getattr(moteur, "pending", None) or moteur.lock.locked():
        raise mes_annonces.PlusTard("Edge est déjà occupé. Reclique dans une minute.")
    if _etat(root, time.time())["modifs"] >= MODIFS_JOUR_MAX:
        raise Refus(f"{MODIFS_JOUR_MAX} modifications déjà faites aujourd'hui : c'est le maximum.")

    def avant_envoi():
        frais = _etat(root, time.time())
        frais["modifs"] += 1
        _ecrire(root, frais)  # compté avant le clic ; si l'écriture échoue, on ne clique pas
        parti.append(True)

    try:
        async with moteur.lock, (ouvrir or _page)(moteur) as page:
            await asyncio.to_thread(_encore_permis, root)
            ouverte.append(True)
            return await modifier(page, a, avant_envoi)
    except Exception as exc:
        if isinstance(exc, Blocage):
            await asyncio.to_thread(_bloquer, root, str(exc), "Modification de ton annonce arrêtée")
            exc = Refus("Vinted demande une vérification ou nous bloque : rien n'a changé.")
        if parti:
            LOG.warning("Modification incertaine (%s)", type(exc).__name__)
            return False
        if isinstance(exc, mes_annonces.PlusTard):
            raise
        raise (Refus if ouverte else mes_annonces.PlusTard)(str(exc) if str(exc) and type(exc).__module__ in ("offre_vinted", "reponses_vinted")
                    else f"Modification interrompue ({type(exc).__name__}) : rien n'a changé.") from None


def brancher():
    mes_annonces._EXPEDITEUR["appliquer"] = appliquer
