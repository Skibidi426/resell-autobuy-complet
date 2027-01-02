"""Bouton « Envoyer l'offre à X € » sous un avis NÉGOCIER de Claude, pour Vinted seulement.

Désactivé par défaut (réglage ``offre_vinted_active``). Rien ne part sans un clic du propriétaire sur
Discord. Une offre n'achète rien : si le vendeur accepte, c'est le propriétaire qui paie sur Vinted.

Garde-fous : une seule offre par annonce, 5 par jour, jamais plus que le prix conseillé par Claude ni que
le plafond de la niche, arrêt au premier captcha ou blocage (24 h, bot en pause, message au propriétaire).
``dry_run`` simule même après un clic, sans ouvrir de navigateur. Une offre dont l'envoi n'est pas
confirmé par la page reste « incertaine » et n'est jamais renvoyée.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import sqlite3
import time
from contextlib import asynccontextmanager, closing, nullcontext
from datetime import datetime
from pathlib import Path

import discord

import avis_claude
from securite_discord import garde_interaction

LOG = logging.getLogger(__name__)
FICHIER = "offres_vinted.sqlite"
REGLAGE = "offre_vinted_active"
OFFRES_JOUR_MAX = 5
PAUSE_BLOCAGE_S = 24 * 3600
ATTENTE_MS = 12000
COMPTEES = ("en_cours", "incertaine", "envoyee")  # états où une offre a pu partir
_BOT = {}  # moteur en service, posé par brancher()
_VERROU = asyncio.Lock()


class Refus(Exception):
    """Rien n'est parti. Le message dit pourquoi."""


class Blocage(Refus):
    """Captcha ou session bloquée : on s'arrête, sans contournement."""


def _euros(cts):
    return avis_claude._euros(cts / 100)


def active(cfg):
    return (cfg or {}).get(REGLAGE) is True


def _simulation(cfg):
    from achat import permitted

    return not permitted(cfg)


# ---------------------------------------------------------------- Registre


def _base(root):
    db = sqlite3.connect(Path(root) / FICHIER, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE IF NOT EXISTS offres(cle TEXT PRIMARY KEY, cts INTEGER, etat TEXT, jour TEXT, detail TEXT, maj_at REAL)")
    db.execute("CREATE TABLE IF NOT EXISTS nouvelles(cle TEXT PRIMARY KEY, annonce TEXT, titre TEXT, texte TEXT, cts INTEGER, cree_at REAL, "
               "signale INTEGER DEFAULT 0, essais INTEGER DEFAULT 0, maj_at REAL)")
    db.execute("CREATE TABLE IF NOT EXISTS pause(id INTEGER PRIMARY KEY CHECK(id=1), reprise_ts REAL)")
    return db


def _jour(ts):
    from securite_vinted import FUSEAU

    return datetime.fromtimestamp(ts, FUSEAU).strftime("%Y-%m-%d")


def etat(root, cle):
    """(état, montant en centimes) de l'offre déjà faite sur cette annonce, ou None."""
    if not (Path(root) / FICHIER).exists():
        return None
    with closing(_base(root)) as db:
        x = db.execute("SELECT etat, cts FROM offres WHERE cle=?", (cle,)).fetchone()
    return tuple(x) if x else None


def reserver(root, cle, cts, maintenant=None):
    """Prend la seule place de cette annonce. Refus si une offre a pu partir, ou si le quota est atteint."""
    ts = time.time() if maintenant is None else maintenant
    with closing(_base(root)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        pause = db.execute("SELECT reprise_ts FROM pause").fetchone()
        if pause and pause[0] > ts:
            raise Refus("Vinted a demandé une vérification il y a moins de 24 h. Aucune offre pour l'instant.")
        ancien = db.execute("SELECT etat, cts FROM offres WHERE cle=?", (cle,)).fetchone()
        if ancien and ancien["etat"] in COMPTEES:
            raise Refus("Une offre de " + _euros(ancien["cts"]) + (
                " est déjà partie pour cette annonce." if ancien["etat"] == "envoyee"
                else " est peut-être déjà partie pour cette annonce : vérifie dans tes messages Vinted."))
        faites = db.execute(f"SELECT COUNT(*) FROM offres WHERE jour=? AND etat IN ({','.join('?' * len(COMPTEES))})",
                            (_jour(ts), *COMPTEES)).fetchone()[0]
        if faites >= OFFRES_JOUR_MAX:
            raise Refus(f"{OFFRES_JOUR_MAX} offres déjà faites aujourd'hui : c'est le maximum. Réessaie demain.")
        db.execute("INSERT OR REPLACE INTO offres VALUES(?,?,'en_cours',?,'',?)", (cle, cts, _jour(ts), ts))


def noter(root, cle, nouvel_etat, detail="", maintenant=None):
    with closing(_base(root)) as db, db:
        db.execute("UPDATE offres SET etat=?, detail=?, maj_at=? WHERE cle=?",
                   (nouvel_etat, str(detail)[:300], time.time() if maintenant is None else maintenant, cle))


def _noter_simulation(root, cle, cts):
    """Visible dans le CRM. Ne prend pas la place de l'annonce et n'efface jamais une vraie offre."""
    ts = time.time()
    with closing(_base(root)) as db, db:
        db.execute(f"INSERT INTO offres VALUES(?,?,'simulee',?,'',?) ON CONFLICT(cle) DO UPDATE SET cts=excluded.cts, etat=excluded.etat, "
                   f"jour=excluded.jour, detail='', maj_at=excluded.maj_at WHERE offres.etat NOT IN ({','.join('?' * len(COMPTEES))})",
                   (cle, cts, _jour(ts), ts, *COMPTEES))


def recevoir(root, x, maintenant=None):
    """Range ce que la messagerie a lu dans une conversation où tu achètes. Renvoie True si c'est nouveau."""
    ts = time.time() if maintenant is None else maintenant
    with closing(_base(root)) as db, db:
        return db.execute("INSERT OR IGNORE INTO nouvelles(cle,annonce,titre,texte,cts,cree_at,maj_at) VALUES(?,?,?,?,?,?,?)",
                          (x["cle"], f"vinted:{x['article']}" if x["article"] else "", x["titre"], " ".join(x["texte"].split())[:2000],
                           x["offre_cts"], ts, ts)).rowcount == 1


def resume(root, limite=50):
    """Offres faites aux vendeurs, de la plus récente à la plus ancienne, avec la dernière réponse lue. Pour le CRM."""
    if not (Path(root) / FICHIER).exists():
        return []
    with closing(_base(root)) as db:
        offres = [dict(x) for x in db.execute("SELECT cle, cts, etat, detail, maj_at FROM offres ORDER BY maj_at DESC LIMIT ?",
                                              (max(1, min(int(limite), 200)),))]
        for x in offres:
            r = db.execute("SELECT texte, cts, cree_at FROM nouvelles WHERE annonce=? AND cree_at>=? ORDER BY cree_at DESC LIMIT 1",
                           (x["cle"], x["maj_at"])).fetchone()
            x["reponse"] = dict(r) if r and x["etat"] in COMPTEES else None
    fiches = {}
    if (Path(root) / avis_claude.FICHIER).exists():
        with closing(avis_claude._base(root)) as db:
            for x in offres:
                ligne = db.execute("SELECT donnees FROM avis WHERE cle=?", (x["cle"],)).fetchone()
                fiches[x["cle"]] = json.loads(ligne["donnees"]) if ligne else {}
    return [dict(x, titre=str(fiches.get(x["cle"], {}).get("titre") or "Annonce Vinted"), url=fiches.get(x["cle"], {}).get("url") or "") for x in offres]


def en_pause(root, maintenant=None):
    """Vrai pendant les 24 h qui suivent un captcha ou un blocage."""
    if not (Path(root) / FICHIER).exists():
        return False
    with closing(_base(root)) as db:
        x = db.execute("SELECT reprise_ts FROM pause").fetchone()
    return bool(x and x[0] > (time.time() if maintenant is None else maintenant))


def _bloquer(root, raison, quoi="Offre Vinted arrêtée"):
    """Captcha ou blocage : 24 h sans offre, bot en pause, message au propriétaire."""
    import reglages
    from vinted_searcher import alerter_blocage

    with closing(_base(root)) as db, db:
        db.execute("INSERT OR REPLACE INTO pause VALUES(1,?)", (time.time() + PAUSE_BLOCAGE_S,))
    reglages.pauser(root)
    alerter_blocage(f"{quoi} ({raison}). Bot en pause, aucune offre pendant 24 h. Aucun contournement.", root=root)


# ---------------------------------------------------------------- Décision


def _annonce(root, cle):
    """Annonce et rapport enregistrés, ou None."""
    if not (Path(root) / avis_claude.FICHIER).exists():
        return None
    with closing(avis_claude._base(root)) as db:
        x = db.execute("SELECT donnees, prix, rapport FROM avis WHERE cle=? AND etat IN ('redige','envoye','non_envoye')",
                       (cle,)).fetchone()
    return dict(json.loads(x["donnees"]), cle=cle, prix=x["prix"], avis=json.loads(x["rapport"])) if x else None


def montant(annonce):
    """Offre conseillée en centimes, ou None si cet avis n'en propose pas une qui ait un sens."""
    r = (annonce or {}).get("avis") or {}
    if not str((annonce or {}).get("cle") or "").startswith("vinted:") or r.get("avis") != "NÉGOCIER" or type(r.get("prix_cible")) not in (int, float) or not r["prix_cible"]:
        return None
    cts = round(r["prix_cible"] * 100)
    return cts if 0 < cts < annonce["prix"] else None


def _plafond(annonce, cfg):
    from searcher import plafond_article_centimes, plafond_iphone_centimes

    return plafond_iphone_centimes(cfg) if annonce.get("niche") == "iphone" else plafond_article_centimes(cfg)


def controler(root, cfg, cle, cts):
    """Annonce à négocier, ou Refus. Tout est relu au moment du clic."""
    from scraper_vinted import lire_etat

    if not active(cfg):
        raise Refus("Les offres Vinted sont désactivées dans les réglages.")
    if (Path(root) / "STOP").exists() or (Path(root) / "PAUSE").exists():
        raise Refus("Le bot est en pause ou arrêté : aucune offre ne part.")
    if lire_etat(root)["reprise_ts"] > time.time():
        raise Refus("Vinted nous a mis en pause : aucune offre avant la reprise.")
    x = _annonce(root, cle)
    if x is None or montant(x) != cts:
        raise Refus("Ce bouton est périmé : le prix conseillé a changé depuis.")
    if cts > _plafond(x, cfg):
        raise Refus(f"{_euros(cts)} dépasse ton plafond ({_euros(_plafond(x, cfg))}).")
    return x


# ---------------------------------------------------------------- Page Vinted

_OUVRIR = re.compile(r"^\s*(?:faire une offre|proposer un prix)\s*$", re.I)
_VALIDER = re.compile(r"^\s*(?:envoyer|proposer|faire|soumettre)\b.{0,30}$", re.I)
_PARTIE = re.compile(r"offre (?:a (?:bien )?été )?(?:envoyée|proposée)|(?:tu as|vous avez) (?:proposé|fait une offre)", re.I)


def _centimes(texte):
    m = re.search(r"(\d{1,5})(?:[.,](\d{1,2}))?", re.sub(r"[\s\u00a0\u202f]", "", str(texte or "")))
    return int(m[1]) * 100 + int((m[2] or "0").ljust(2, "0")) if m else None


async def _verifier(page, reponse=None):
    from vinted_searcher import ETAT_PAGE, page_bloquee

    if page_bloquee(await page.content(), getattr(reponse, "status", None)) or await page.evaluate(ETAT_PAGE) != "ok":
        raise Blocage("vérification ou blocage demandé par Vinted")


async def _seul(lieu, motif, quoi):
    """Le seul bouton visible et actif de ce nom. Aucun ou plusieurs : on ne devine pas."""
    visibles = [b for b in await lieu.get_by_role("button", name=motif).all() if await b.is_visible() and await b.is_enabled()]
    if len(visibles) != 1:
        raise Refus(f"{quoi} introuvable sur la page : rien n'est parti.")
    return visibles[0]


async def _confirmee(page):
    return bool(_PARTIE.search(await page.evaluate("document.body ? document.body.innerText : ''")))


async def _humain():
    await asyncio.sleep(random.uniform(0.8, 2.2))


async def deposer(page, annonce, cts, avant_envoi, attente_ms=ATTENTE_MS):
    """Fait l'offre sur la page. Renvoie True si Vinted la confirme, False si l'envoi est incertain.

    ``avant_envoi`` est appelé juste avant le clic final : à partir de là, on ne réessaie jamais.
    """
    from edge_projet import session_connectee
    from vinted_searcher import lire_fiche_html

    numero = re.escape(annonce["cle"].split(":")[1])
    if avis_claude.cle_annonce(annonce["url"]) != annonce["cle"]:
        raise Refus("Le lien de l'annonce n'est pas un lien Vinted : rien n'est parti.")
    reponse = await page.goto(annonce["url"], wait_until="domcontentloaded", timeout=30000)
    await _humain()
    await _verifier(page, reponse)
    if not re.search(rf"^https://www\.vinted\.fr/items/{numero}(?!\d)", page.url):
        raise Refus("La page ouverte n'est pas celle de l'annonce.")
    if not await session_connectee(page):
        raise Refus("Le compte Vinted n'est pas connecté dans le Edge du projet. Connecte-toi, puis réessaie.")
    if await _confirmee(page):
        raise Refus("Vinted affiche déjà une offre sur cette annonce : rien n'est parti.")
    fiche = lire_fiche_html(await page.content())
    if not fiche or not fiche["disponible"]:
        raise Refus("L'annonce n'est plus disponible.")
    if _centimes(fiche["prix"]) != annonce["prix"]:
        raise Refus(f"Le prix a changé : {fiche['prix']} € au lieu de {_euros(annonce['prix'])}.")

    valider = await _preparer_montant(page, await _seul(page, _OUVRIR, "Le bouton « Faire une offre »"), cts, attente_ms)
    return await _cliquer(page, valider, _confirmee, avant_envoi, attente_ms)


async def _preparer_montant(page, ouvrir, cts, attente_ms):
    """Ouvre la fenêtre de prix, écrit le montant et le relit. Renvoie le bouton d'envoi, pas encore cliqué."""
    await ouvrir.click()
    fenetre = page.get_by_role("dialog")
    try:
        await fenetre.first.wait_for(state="visible", timeout=attente_ms)
    except Exception:
        await _verifier(page)
        raise Refus("La fenêtre d'offre ne s'est pas ouverte.") from None
    await _verifier(page)
    fenetres = [f for f in await fenetre.all() if await f.is_visible()]
    champs = [c for c in await fenetres[0].locator("input:not([type=hidden]):not([type=radio]):not([type=checkbox])").all()
              if await c.is_visible()] if len(fenetres) == 1 else []
    if len(champs) != 1:
        raise Refus("Le champ du prix n'est pas reconnu : rien n'est parti.")
    await _humain()
    await champs[0].fill(f"{cts // 100},{cts % 100:02d}" if cts % 100 else str(cts // 100))
    await _humain()
    if _centimes(await champs[0].input_value()) != cts:
        raise Refus("Le montant affiché n'est pas le bon : rien n'est parti.")
    valider = await _seul(fenetres[0], _VALIDER, "Le bouton d'envoi")
    libelle = await valider.inner_text()
    if re.search(r"\d", libelle) and _centimes(re.search(r"\d.*", libelle)[0]) != cts:
        raise Refus("Le montant du bouton n'est pas le bon : rien n'est parti.")
    if re.search(r"acheter|payer|commander", libelle, re.I):
        raise Refus("Ce bouton paierait au lieu de proposer : rien n'est parti.")
    return valider


async def _cliquer(page, bouton, confirme, avant_envoi, attente_ms):
    """Le clic final. True si la page confirme, False si l'envoi est incertain."""
    avant_envoi()
    try:
        await bouton.click(timeout=attente_ms)
        fin = time.monotonic() + attente_ms / 1000
        while time.monotonic() < fin:
            await _verifier(page)
            if await confirme(page):
                return True
            await asyncio.sleep(0.25)
    except Blocage:
        raise
    except Exception as exc:
        LOG.warning("Envoi sur Vinted non confirmé (%s)", type(exc).__name__)
    return False


@asynccontextmanager
async def _page(moteur):
    """Onglet dans le Edge du projet : celui du moteur s'il est ouvert, sinon un Edge refermé ensuite."""
    import acces_vinted

    try:
        async with acces_vinted.attendre(moteur.root), _onglet(moteur) as page:
            yield page
    except acces_vinted.Occupe as exc:
        raise Refus(str(exc)) from None


@asynccontextmanager
async def _onglet(moteur):
    import edge_projet

    ouvert = getattr(moteur, "edge_ctx", None)
    if ouvert:
        page = await ouvert[1].new_page()
        try:
            yield page
        finally:
            await page.close()
        return
    try:
        pw, ctx, page = await edge_projet.ouvrir()
    except Exception as exc:
        raise Refus(f"Le Edge du projet ne s'ouvre pas ({type(exc).__name__}) : rien n'est parti.") from None
    try:
        yield page
    finally:
        await edge_projet.fermer(pw, ctx)


# ---------------------------------------------------------------- Clic


def _journal(root, annonce, cts, resultat, simulation, envoye):
    """Ligne du journal des négociations, lu par le CRM."""
    try:
        from negociation_auto import journaliser

        journaliser(root, dict(cote="achat", decision="offre", titre=str(annonce.get("titre") or "")[:200], url=annonce.get("url"),
                               prix_annonce=annonce["prix"] / 100, offre=cts / 100, message=resultat[:280],
                               simulation=simulation, source="bouton_offre"), envoye=envoye)
    except Exception as exc:
        LOG.warning("Offre absente du journal du CRM (%s)", type(exc).__name__)


async def envoyer(moteur, cle, cts, simulation_affichee=False, ouvrir=None):
    """Traite un clic déjà vérifié. Renvoie (texte pour le propriétaire, bouton à désactiver)."""
    root, cfg = moteur.root, moteur.cfg
    if _VERROU.locked():
        return "Une autre offre est en cours. Réessaie dans une minute.", False
    async with _VERROU:
        try:
            x = await asyncio.to_thread(controler, root, cfg, cle, cts)
            simulation = _simulation(cfg)
            if simulation_affichee and not simulation:
                raise Refus("Ce bouton était une simulation et le bot est passé en mode réel : rien n'est parti.")
            if simulation:
                texte = f"Simulation : j'aurais envoyé une offre de {_euros(cts)}. Rien n'est parti sur Vinted."
                await asyncio.to_thread(_noter_simulation, root, cle, cts)
                await asyncio.to_thread(_journal, root, x, cts, texte, True, False)
                return texte, True
            if getattr(moteur, "pending", None) or (getattr(moteur, "lock", None) and moteur.lock.locked()):
                raise Refus("Un achat est en cours dans Edge. Réessaie ensuite.")
            await asyncio.to_thread(reserver, root, cle, cts)
        except Refus as exc:
            return str(exc), False

        parti, bloque = [], False

        def avant_envoi():
            noter(root, cle, "incertaine", "clic final")
            parti.append(True)

        try:
            # Le verrou du moteur : jamais un achat et une offre en même temps dans Edge.
            async with getattr(moteur, "lock", None) or nullcontext(), (ouvrir or _page)(moteur) as page:
                confirme = await deposer(page, x, cts, avant_envoi)
            texte = (f"Offre de {_euros(cts)} envoyée au vendeur. S'il accepte, c'est toi qui paies sur Vinted."
                     if confirme else "")
        except Exception as exc:
            confirme = False
            if isinstance(exc, Blocage):
                bloque = True
                await asyncio.to_thread(_bloquer, root, str(exc))
            texte = str(exc) if isinstance(exc, Refus) else f"Offre interrompue ({type(exc).__name__}) : rien n'est parti."
            if not isinstance(exc, Refus):
                LOG.warning("Offre interrompue (%s)", type(exc).__name__)
        if parti and not confirme:
            texte = (f"Je ne sais pas si l'offre de {_euros(cts)} est partie. Regarde dans tes messages Vinted. "
                     "Je ne la renverrai pas.")
        await asyncio.to_thread(noter, root, cle, "envoyee" if confirme else "incertaine" if parti else "annulee", texte)
        await asyncio.to_thread(_journal, root, x, cts, texte, False, confirme)
        return texte, bool(parti) or bloque


class Bouton(discord.ui.DynamicItem[discord.ui.Button], template=r"offre:(?P<mode>[sr]):(?P<cle>vinted:\d{5,20}):(?P<cts>\d{2,7})"):
    """Bouton qui survit à un redémarrage : tout est relu dans l'identifiant puis en base."""

    def __init__(self, cle, cts, simulation, desactive=False):
        self.cle, self.cts, self.simulation = cle, int(cts), bool(simulation)
        nom = f"Envoyer l'offre à {_euros(self.cts)}" + (" · simulation" if self.simulation else "")
        super().__init__(discord.ui.Button(label=nom, style=discord.ButtonStyle.primary, disabled=desactive,
                                           custom_id=f"offre:{'s' if self.simulation else 'r'}:{cle}:{self.cts}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls(match["cle"], match["cts"], match["mode"] == "s")

    async def interaction_check(self, i):
        cfg = getattr(_BOT.get("moteur"), "cfg", None)
        return await garde_interaction(i, cfg, action="bouton_offre", owner_repli=(cfg or {}).get("proprietaire_id"))

    async def callback(self, i):
        if not await self.interaction_check(i):
            return
        await i.response.defer(ephemeral=True, thinking=True)
        moteur = _BOT.get("moteur")
        try:
            texte, fini = await envoyer(moteur, self.cle, self.cts, self.simulation)
        except Exception as exc:
            LOG.warning("Offre non traitée (%s)", type(exc).__name__)
            texte, fini = "Problème pendant l'offre. Regarde dans tes messages Vinted avant de recommencer.", True
        try:
            if fini and i.message is not None:
                vue = discord.ui.View(timeout=None)
                vue.add_item(Bouton(self.cle, self.cts, self.simulation, desactive=True))
                await i.message.edit(view=vue)
        except discord.HTTPException:
            pass
        await i.followup.send(texte, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


async def envoyer_mp(root, canal):
    """Prévient le propriétaire de ce que la messagerie a lu. Ouvrir la conversation l'a marquée comme lue chez Vinted."""
    from style_discord import _embed, _texte_ia

    if canal is None or not (Path(root) / FICHIER).exists():
        return 0
    with closing(_base(root)) as db:
        lignes = [dict(x) for x in db.execute("SELECT *, EXISTS(SELECT 1 FROM offres o WHERE o.cle=annonce AND o.maj_at<=cree_at "
                                              f"AND o.etat IN ({','.join('?' * len(COMPTEES))})) AS offre FROM nouvelles WHERE signale=0 AND cree_at>? "
                                              "AND maj_at<=?-MIN(300*essais,3600) ORDER BY cree_at LIMIT 3", (*COMPTEES, time.time() - 7 * 86400, time.time()))]
    n = 0
    for x in lignes:
        try:
            carte = _embed("REJET_INFO", "Du nouveau sur ton offre" if x["offre"] else "Nouveau message sur Vinted",
                           f"**{_texte_ia(x['titre'], 200)}**", footer_extra="Réponds toi-même dans tes messages Vinted")
            carte.add_field(name="Message", value=_texte_ia(x["texte"], 900) or "(texte masqué : ouvre la conversation sur Vinted)", inline=False)
            if x["cts"]:
                carte.add_field(name="Prix proposé par le vendeur", value=_euros(x["cts"]), inline=False)
            await canal.send(embed=carte, allowed_mentions=discord.AllowedMentions.none())
        except Exception as exc:
            LOG.warning("Réponse du vendeur non signalée (%s)", type(exc).__name__)
            sql = "UPDATE nouvelles SET essais=essais+1, maj_at=? WHERE cle=?"
        else:
            n += 1
            sql = "UPDATE nouvelles SET signale=1, maj_at=? WHERE cle=?"
        with closing(_base(root)) as db, db:
            db.execute(sql, (time.time(), x["cle"]))
    return n


def brancher(client, moteur):
    """Au démarrage du bot : les boutons déjà affichés dans Discord remarchent."""
    _BOT["moteur"] = moteur
    if (Path(getattr(moteur, "root", "")) / FICHIER).exists():
        with closing(_base(moteur.root)) as db, db:  # une offre coupée par un arrêt n'est jamais refaite
            db.execute("UPDATE offres SET etat='incertaine', detail=? WHERE etat='en_cours'",
                       ("Le programme s'est arrêté pendant l'offre. Vérifie dans tes messages Vinted.",))
    ajouter = getattr(client, "add_dynamic_items", None)
    if callable(ajouter):
        ajouter(Bouton)


def vue(root, annonce):
    """Bouton à joindre à l'avis, ou None (fonction coupée, pas NÉGOCIER, pas Vinted, offre déjà partie)."""
    moteur = _BOT.get("moteur")
    cfg = getattr(moteur, "cfg", None)
    cts = montant(annonce)
    if not active(cfg) or cts is None or Path(moteur.root) != Path(root) or cts > _plafond(annonce, cfg):
        return None
    deja = etat(root, annonce["cle"])
    if deja and deja[0] in COMPTEES:
        return None
    v = discord.ui.View(timeout=None)
    v.add_item(Bouton(annonce["cle"], cts, _simulation(cfg)))
    return v
