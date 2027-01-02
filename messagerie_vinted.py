"""Messagerie Vinted du propriétaire : lit les nouveaux messages d'acheteurs, envoie une réponse validée.

Coupé par défaut, avec ``reponses_vinted_active``. Seulement dans le Edge du projet (compte du propriétaire),
jamais dans le profil de recherche. Très peu de pages : 8 passages par jour au plus, 3 conversations par
passage, rien de 23 h à 7 h, et jamais en même temps qu'une recherche.

La page charge elle-même ses conversations : on lit ces réponses, sans faire de requête de plus. Une
structure non reconnue n'est jamais devinée. Premier captcha ou blocage : arrêt, 24 h de pause, alerte.
``dry_run`` lit les messages mais n'envoie rien. Ouvrir une conversation la marque comme lue chez Vinted.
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

import offre_vinted
import reponses_vinted
from fichiers import ecrire_json, lire_json
from offre_vinted import ATTENTE_MS, Blocage, _bloquer, _cliquer, _humain, _page, _preparer_montant, _seul, _verifier, en_pause
from reponses_vinted import Change, Refus

LOG = logging.getLogger(__name__)
FICHIER = "messagerie_vinted.json"
BOITE = "https://www.vinted.fr/inbox"
PASSES_JOUR_MAX = 8
CONVERSATIONS_MAX = 3
ENVOIS_JOUR_MAX = 30
INTERVALLE_S = (80 * 60, 130 * 60)
ECHECS_MAX = 2  # structure illisible deux fois de suite : on prévient, une seule fois
_TACHE = {}


OUVRIR = "(du nouveau : ouvre la conversation sur Vinted)"
SANS_TEXTE = "(photo ou message sans texte : ouvre la conversation sur Vinted)"


class Illisible(Exception):
    """La page ne ressemble pas à ce qu'on attend : rien n'est enregistré."""


class MessagePerdu(Illisible):
    """Une conversation ouverte, donc marquée comme lue, mais illisible : on ne la reverra pas."""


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
        e.update(jour=jour, passes=0, envois=0)
    for c in ("passes", "envois", "prochaine_ts", "echecs"):
        if type(e.get(c)) not in (int, float):
            e[c] = 0
    return e


def _ecrire(root, e):
    ecrire_json(Path(root) / FICHIER, e, indent=1)


def due(root, cfg, maintenant=None):
    """Vrai s'il est temps d'ouvrir la messagerie."""
    from scraper_vinted import NUIT, lire_etat
    from securite_vinted import FUSEAU

    ts = time.time() if maintenant is None else maintenant
    if not reponses_vinted.active(cfg) or any((Path(root) / n).exists() for n in ("STOP", "PAUSE")):
        return False
    if datetime.fromtimestamp(ts, FUSEAU).hour in NUIT or lire_etat(root)["reprise_ts"] > ts or en_pause(root, ts):
        return False
    e = _etat(root, ts)
    return e["passes"] < PASSES_JOUR_MAX and e["prochaine_ts"] <= ts


# ---------------------------------------------------------------- Lecture


def _cts(v):
    """Centimes d'un prix de l'API : {"amount": "80.0"}, "80.0" ou 80."""
    v = v.get("amount") if isinstance(v, dict) else v
    m = re.fullmatch(r"\s*(\d{1,5})(?:[.,](\d{1,2})0*)?\s*", str(v if v is not None else ""))
    return int(m[1]) * 100 + int((m[2] or "0").ljust(2, "0")) if m else None


def _ident(v):
    return str(v) if re.fullmatch(r"\d{1,20}", str(v if v is not None else "")) else ""


def non_lues(donnees):
    """Identifiants des conversations non lues, la plus ancienne d'abord."""
    liste = donnees.get("conversations") if isinstance(donnees, dict) else None
    if not isinstance(liste, list) or not all(isinstance(c, dict) and _ident(c.get("id")) and type(c.get("unread")) is bool for c in liste):
        raise Illisible("liste des conversations")
    return [_ident(c["id"]) for c in reversed(liste) if c["unread"]]


def _information(c, t):
    """Conversation où tu achètes, ou message de Vinted : rien à répondre ici, mais tu dois le savoir.

    Vinted vient de la marquer comme lue. Ce qui n'est pas reconnu n'est pas deviné : on dit seulement d'aller voir.
    """
    autre = c.get("opposite_user") if isinstance(c.get("opposite_user"), dict) else {}
    vendeur, lus = _ident(autre.get("id")), []
    messages = [m for m in c.get("messages") or [] if isinstance(m, dict)] if isinstance(c.get("messages"), list) else []
    for m in messages:
        corps = m.get("entity") if isinstance(m.get("entity"), dict) else {}
        ident = _ident(m.get("id") or corps.get("id"))
        if ident:
            lus.append((int(ident), m.get("entity_type"), corps))
    texte, cts = [], None
    for _, genre, corps in sorted(lus, key=lambda x: x[0], reverse=True):
        if not vendeur or _ident(corps.get("user_id")) != vendeur or genre not in ("message", "offer_request_message"):
            break
        texte.insert(0, str(corps.get("body") or "").strip())
        if genre == "offer_request_message" and cts is None:
            cts = _cts(corps.get("price"))
    numero = max(x[0] for x in lus) if lus else f"n{len(messages)}"
    return dict(cle=f"{_ident(c['id'])}:{numero}", conversation=_ident(c["id"]), article=_ident(t.get("item_id")),
                titre=str(t.get("item_title") or "Message Vinted")[:200], affiche_cts=_cts(t.get("item_price")),
                texte=" ".join(x for x in texte if x) or OUVRIR, genre="info", offre_cts=cts)


def lire_conversation(donnees):
    """Ce que l'acheteur a écrit depuis ta dernière réponse, prêt pour ``reponses_vinted.recevoir``, ou None.

    Une offre suivie d'un « c'est possible ? » reste une offre : on y répond avec les boutons de l'offre.
    """
    c = donnees.get("conversation") if isinstance(donnees, dict) else None
    if not isinstance(c, dict) or not _ident(c.get("id")):
        raise Illisible("conversation")
    t, autre, messages = c.get("transaction"), c.get("opposite_user"), c.get("messages")
    if not isinstance(t, dict) or t.get("current_user_side") == "buyer":
        return _information(c, t if isinstance(t, dict) else {})
    if t.get("current_user_side") not in ("seller", "buyer") or not isinstance(autre, dict) or not _ident(autre.get("id")) or not isinstance(messages, list):
        raise Illisible("conversation")
    lus = []
    for m in messages:
        corps = m.get("entity") if isinstance(m, dict) else None
        if m.get("entity_type") in ("message", "offer_request_message") if isinstance(m, dict) else False:
            if not isinstance(corps, dict) or not _ident(m.get("id") or corps.get("id")) or not _ident(corps.get("user_id")):
                raise Illisible("message")
            lus.append((int(_ident(m.get("id") or corps.get("id"))), m["entity_type"], corps))
    if not lus:
        return None
    suite = []
    for x in sorted(lus, key=lambda x: x[0], reverse=True):
        if _ident(x[2]["user_id"]) != _ident(autre["id"]):
            break
        suite.insert(0, x)
    if not suite:
        return None  # le propriétaire a déjà répondu
    offres = [corps for _, genre, corps in suite if genre == "offer_request_message"]
    textes = [str(corps.get("body") or "").strip() for _, genre, corps in suite if genre == "message"]
    texte = " ".join(t for t in textes if t) or (SANS_TEXTE if textes else "")
    x = dict(cle=f"{_ident(c['id'])}:{suite[-1][0]}", conversation=_ident(c["id"]), article=_ident(t.get("item_id")), titre=str(t.get("item_title") or "")[:200],
             affiche_cts=_cts(t.get("item_price")), texte=texte, genre="message", offre_cts=None)
    if offres:
        x.update(genre="offre", offre_cts=_cts(offres[-1].get("price")))
        if not x["offre_cts"]:
            raise Illisible("montant de l'offre")
    return x


async def _charger(page, url, motif, attente_ms):
    """Ouvre la page et rend la réponse JSON qu'elle a chargée elle-même."""
    from edge_projet import session_connectee

    recues = []

    def garder(r):
        if re.search(motif, r.url):
            recues.append(r)

    page.on("response", garder)
    try:
        reponse = await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        await _humain()
        fin = time.monotonic() + attente_ms / 1000
        while not recues and time.monotonic() < fin:
            await _verifier(page, reponse)
            await asyncio.sleep(0.25)
        await _verifier(page, reponse)
    finally:
        page.remove_listener("response", garder)
    if any(r.status in (403, 429) for r in recues):
        raise Blocage("vérification ou blocage demandé par Vinted")
    if not await session_connectee(page) or any(r.status == 401 for r in recues):
        raise Refus("Le compte Vinted n'est pas connecté dans le Edge du projet. Connecte-toi, puis réessaie.")
    for r in reversed(recues):
        if r.status == 200:
            try:
                return json.loads(await r.text())
            except Exception:
                break
    raise Illisible("aucune donnée reçue")


async def _conversation(page, ident, attente_ms):
    return lire_conversation(await _charger(page, f"{BOITE}/{ident}", rf"^https://www\.vinted\.fr/api/v2/conversations/{ident}(?:\?|$)", attente_ms))


async def lire_boite(page, attente_ms=ATTENTE_MS):
    """Nouveaux messages d'acheteurs, un par un. Ouvre la liste, puis trois conversations au plus.

    Chaque conversation ouverte est marquée comme lue chez Vinted : on rend son message tout de suite,
    pour qu'un problème sur la suivante ne le fasse pas perdre.
    """
    a_lire = non_lues(await _charger(page, BOITE, r"^https://www\.vinted\.fr/api/v2/inbox(?:\?|$)", attente_ms))
    perdu = None
    for ident in a_lire[:CONVERSATIONS_MAX]:
        await _humain()
        try:
            x = await _conversation(page, ident, attente_ms)
        except Illisible as exc:
            perdu = exc
            continue
        if x:
            yield x
    if perdu:
        raise MessagePerdu(str(perdu))


async def passe(moteur, ouvrir=None, maintenant=None):
    """Un passage dans la messagerie. Renvoie le nombre de nouveaux messages rangés."""
    from vinted_searcher import alerter_blocage

    root, ts = moteur.root, time.time() if maintenant is None else maintenant
    if getattr(moteur, "pending", None) or moteur.lock.locked():
        return 0  # un achat passe avant
    e = _etat(root, ts)
    e.update(passes=e["passes"] + 1, prochaine_ts=ts + random.uniform(*INTERVALLE_S))
    alerte, n = "", 0
    try:
        _ecrire(root, e)  # avant d'ouvrir : une passe ratée compte aussi
        async with moteur.lock, (ouvrir or _page)(moteur) as page:
            async for x in lire_boite(page):
                ranger = offre_vinted.recevoir if x["genre"] == "info" else reponses_vinted.recevoir
                n += await asyncio.to_thread(ranger, root, x)
        e["echecs"] = 0
    except Blocage as exc:
        await asyncio.to_thread(_bloquer, root, str(exc), "Messagerie Vinted arrêtée")
    except Exception as exc:
        LOG.warning("Messagerie Vinted non lue (%s)", type(exc).__name__)
        e["echecs"] += 1
        if isinstance(exc, MessagePerdu):
            alerte = "Un acheteur t'a écrit et je n'ai pas pu lire son message."
        elif e["echecs"] == ECHECS_MAX:
            alerte = str(exc) if not isinstance(exc, Illisible) else "La page a changé, je ne devine pas."
    finally:
        try:
            _ecrire(root, e)
            if alerte:
                await asyncio.to_thread(alerter_blocage, f"Je n'arrive pas à lire tes messages Vinted. {alerte[:200]} Regarde-les toi-même.", root)
        except Exception as exc:
            LOG.warning("Passage dans la messagerie mal terminé (%s)", type(exc).__name__)
    return n


def tourner(moteur):
    """Lance un passage en fond s'il est temps. Appelé par la boucle du bot, sans la ralentir."""
    tache = _TACHE.get("passe")
    if (tache is None or tache.done()) and due(moteur.root, moteur.cfg):
        _TACHE["passe"] = asyncio.create_task(passe(moteur))


# ---------------------------------------------------------------- Envoi

_ENVOYER = re.compile(r"^\s*envoyer(?: (?:un|le) message)?\s*$", re.I)
_ACCEPTER = re.compile(r"^\s*(?:accepter|confirmer)(?: l['’]offre)?\s*$", re.I)
_CONTRE = re.compile(r"^\s*(?:faire une contre-?\s?offre|contre-?\s?offre|proposer un autre prix|faire une offre)\s*$", re.I)
_ACCEPTEE = re.compile(r"offre acceptée|(?:tu as|vous avez) accepté", re.I)
_PROPOSEE = re.compile(r"offre (?:a (?:bien )?été )?(?:envoyée|proposée)|(?:tu as|vous avez) (?:proposé|fait une (?:contre-?\s?)?offre)", re.I)


async def _compte(page, motif):
    """Nombre de fois où la page affiche ce texte, sans compter la zone de saisie."""
    texte = await page.evaluate("""() => {const c=document.body.cloneNode(true);
      c.querySelectorAll('textarea,[contenteditable="true"],script,style').forEach(e=>e.remove()); return c.textContent}""")
    texte = " ".join(texte.split())
    return len(motif.findall(texte)) if isinstance(motif, re.Pattern) else texte.count(" ".join(motif.split()))


async def repondre(page, x, avant_envoi, attente_ms=ATTENTE_MS):
    """Envoie la réponse validée dans la conversation. True si Vinted l'affiche, False si c'est incertain."""
    p = x["proposition"]
    try:
        actuel = await _conversation(page, x["conversation"], attente_ms)
    except Illisible:
        raise Refus("La conversation n'est pas lisible : rien n'est parti.") from None
    if actuel and actuel["genre"] == "info":
        actuel = None  # ce n'est plus une vente : rien à répondre
    if actuel is None or actuel["cle"] != x["cle"] or any(actuel[c] != x.get(c) for c in ("offre_cts", "affiche_cts")):
        raise Change("La conversation a changé depuis : rien n'est parti.", actuel)
    if re.split(r"[?#]", page.url)[0].rstrip("/") != f"{BOITE}/{x['conversation']}":
        raise Refus("La page ouverte n'est pas cette conversation : rien n'est parti.")

    if p["action"] == "texte":
        zones = [z for z in await page.locator('textarea,[contenteditable="true"][role="textbox"]').all() if await z.is_visible()]
        if len(zones) != 1:
            raise Refus("La zone de message n'est pas reconnue : rien n'est parti.")
        await zones[0].fill(p["texte"])
        await _humain()
        ecrit = await zones[0].evaluate("e => e.value ?? e.innerText")
        if " ".join(ecrit.split()) != " ".join(p["texte"].split()):
            raise Refus("Le texte écrit n'est pas le bon : rien n'est parti.")
        bouton, signe = await _seul(page, _ENVOYER, "Le bouton « Envoyer »"), p["texte"]
    elif p["action"] == "contre_offre":
        bouton = await _preparer_montant(page, await _seul(page, _CONTRE, "Le bouton de contre-offre"), p["cts"], attente_ms)
        signe = _PROPOSEE
    else:
        bouton, signe = await _seul(page, _ACCEPTER, "Le bouton « Accepter »"), _ACCEPTEE
    avant = await _compte(page, signe)
    confirme_deja = []

    async def confirme(pg):
        if p["action"] == "accepter" and not confirme_deja:  # Vinted peut demander une confirmation, une seule fois
            fenetres = [f for f in await pg.get_by_role("dialog").all() if await f.is_visible()]
            if len(fenetres) == 1:
                confirme_deja.append(True)
                await (await _seul(fenetres[0], _ACCEPTER, "La confirmation")).click()
        return await _compte(pg, signe) > avant

    return await _cliquer(page, bouton, confirme, avant_envoi, attente_ms)


def _encore_permis(root):
    """Attendre son tour peut prendre trois minutes : on revérifie que rien ne s'est arrêté entre-temps."""
    from scraper_vinted import lire_etat

    if (Path(root) / "STOP").exists() or (Path(root) / "PAUSE").exists():
        raise Refus("Le bot est en pause ou arrêté : rien n'est parti.")
    if en_pause(root) or lire_etat(root)["reprise_ts"] > time.time():
        raise Refus("Vinted nous a mis en pause : rien n'est parti.")


async def envoyer(moteur, x, ouvrir=None):
    """Appelé par ``reponses_vinted`` après le clic du propriétaire, jamais en ``dry_run``.

    Lève Refus si rien n'est parti ; renvoie False dès qu'un doute existe.
    """
    from achat import permitted

    root, parti = moteur.root, []
    if not permitted(moteur.cfg):
        raise Refus("Le bot est en simulation : rien n'est parti.")
    if getattr(moteur, "pending", None) or moteur.lock.locked():
        raise Refus("Edge est déjà occupé. Réessaie dans une minute.")
    e = _etat(root, time.time())
    if e["envois"] >= ENVOIS_JOUR_MAX:
        raise Refus(f"{ENVOIS_JOUR_MAX} réponses déjà envoyées aujourd'hui : c'est le maximum.")

    def avant_envoi():
        frais = _etat(root, time.time())
        frais["envois"] += 1
        _ecrire(root, frais)  # compté avant le clic ; si l'écriture échoue, on ne clique pas
        parti.append(True)

    try:
        async with moteur.lock, (ouvrir or _page)(moteur) as page:
            await asyncio.to_thread(_encore_permis, root)
            return await repondre(page, x, avant_envoi)
    except Exception as exc:
        if isinstance(exc, Blocage):
            await asyncio.to_thread(_bloquer, root, str(exc), "Réponse Vinted arrêtée")
        if isinstance(exc, Change) and not parti:
            raise
        if parti:
            LOG.warning("Réponse Vinted incertaine (%s)", type(exc).__name__)
            return False
        raise Refus(str(exc) if str(exc) and type(exc).__module__ in ("offre_vinted", "reponses_vinted")
                    else f"Envoi interrompu ({type(exc).__name__}) : rien n'est parti.") from None


def brancher():
    reponses_vinted._EXPEDITEUR["envoyer"] = envoyer
