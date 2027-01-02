"""Gestionnaire des annonces Vinted en vente : un rapport, des conseils, et un bouton par modification.

Désactivé par défaut (réglage ``mes_annonces_active``). Ce module range les relevés, compare les prix et
écrit le rapport. Il n'ouvre aucune page : lecture et modification sur Vinted sont branchées à part.

Rien ne change sans le clic du propriétaire sur « Appliquer ». Un prix ne descend jamais sous le minimum de
l'article (achat, frais, réparation et marge). Sans minimum connu, aucun prix n'est conseillé.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import sqlite3
import statistics
import time
from contextlib import closing
from pathlib import Path

import discord

from reponses_vinted import Refus, _euros, _normal, _simulation, minimum
from repricing_stock import JOURS_STAGNATION_DEFAUT, _baisse_pct
from securite_discord import garde_interaction

LOG = logging.getLogger(__name__)
FICHIER = "mes_annonces.sqlite"
REGLAGE = "mes_annonces_active"
JOUR = 86400
SIMILAIRES_MIN = 5        # en dessous, trop peu d'annonces pour comparer
PAUSE_BAISSE_J = 5        # jours entre deux baisses de prix de la même annonce
REMONTER_J = 21
VUES_FAIBLES_J = 3.0      # vues par jour sous lesquelles le titre attire peu
ACTIONS_MAX = 10
TITRE_MAX = 80
ENVOI_MAX_S = 15 * 60     # au-delà, le programme s'est arrêté pendant la modification
CARTE_MAX = 5600          # Discord refuse une carte de plus de 6000 caractères
GENRES = ("prix", "titre")  # modifications qui ont un bouton
_BOT = {}         # moteur en service, posé par brancher()
_EXPEDITEUR = {}  # fonction qui modifie vraiment l'annonce ; vide tant qu'elle n'est pas branchée
# Défaut lu dans une annonce comparable : son prix ne dit rien du prix d'un téléphone sain.
_SAINES = {("ecran", "parfait"), ("ecran", "raye"), ("batterie", "ok"), ("batterie", "inconnue"), ("chassis", "parfait"),
           ("chassis", "raye"), ("boite", "oui")}


class PlusTard(Refus):
    """Rien n'a changé et l'annonce n'a pas été touchée : le même bouton peut resservir."""


def active(cfg):
    return (cfg or {}).get(REGLAGE) is True


def _base(root):
    db = sqlite3.connect(Path(root) / FICHIER, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE IF NOT EXISTS releves(article TEXT, ts REAL, titre TEXT, prix_cts INTEGER, vues INTEGER, favoris INTEGER, "
               "depuis REAL, url TEXT, PRIMARY KEY(article, ts))")
    db.execute("CREATE TABLE IF NOT EXISTS passages(ts REAL PRIMARY KEY)")
    db.execute("CREATE TABLE IF NOT EXISTS rapports(id INTEGER PRIMARY KEY, ts REAL, contenu TEXT, etat TEXT, essais INTEGER DEFAULT 0, "
               "message_id INTEGER, maj_at REAL)")
    db.execute("CREATE TABLE IF NOT EXISTS actions(id INTEGER PRIMARY KEY, rapport INTEGER, article TEXT, titre TEXT, genre TEXT, avant TEXT, "
               "apres TEXT, raison TEXT, etat TEXT, resultat TEXT, cree_at REAL, maj_at REAL)")
    return db


# ---------------------------------------------------------------- Relevés


def _entier(v, maxi=10_000_000):
    return v if type(v) is int and 0 <= v <= maxi else None


def ranger(root, annonces, maintenant=None):
    """Enregistre un relevé des annonces en vente. Renvoie le nombre d'annonces gardées.

    Un relevé vide compte : tout est vendu ou retiré. Un relevé dont aucune ligne n'est lisible ne compte pas.
    """
    annonces = list(annonces)
    ts = time.time() if maintenant is None else maintenant
    lignes = []
    for a in annonces:
        article, prix = str(a.get("article") or ""), _entier(a.get("prix_cts"))
        if not article.isdigit() or not prix or not str(a.get("titre") or "").strip():
            continue
        depuis = a.get("depuis")
        lignes.append((article, ts, str(a["titre"])[:200], prix, _entier(a.get("vues")), _entier(a.get("favoris")),
                       float(depuis) if isinstance(depuis, (int, float)) and 0 < depuis <= ts else None, str(a.get("url") or "")[:300]))
    if annonces and not lignes:
        return 0
    with closing(_base(root)) as db, db:
        db.execute("INSERT OR REPLACE INTO passages VALUES(?)", (ts,))
        db.executemany("INSERT OR REPLACE INTO releves VALUES(?,?,?,?,?,?,?,?)", lignes)
        for table in ("releves", "passages"):
            db.execute(f"DELETE FROM {table} WHERE ts<?", (ts - 120 * JOUR,))
    return len(lignes)


def en_vente(root):
    """Annonces du dernier relevé, avec leur premier passage et leur dernier changement de prix."""
    if not (Path(root) / FICHIER).exists():
        return []
    with closing(_base(root)) as db:
        derniers = [dict(r) for r in db.execute("SELECT * FROM releves WHERE ts=(SELECT MAX(ts) FROM passages) ORDER BY article")]
        for a in derniers:
            a["premier_ts"] = db.execute("SELECT MIN(ts) FROM releves WHERE article=?", (a["article"],)).fetchone()[0]
            a["prix_change_ts"] = db.execute("SELECT MIN(ts) FROM releves WHERE article=? AND ts>COALESCE((SELECT MAX(ts) FROM releves "
                                             "WHERE article=? AND prix_cts<>?), 0)", (a["article"], a["article"], a["prix_cts"])).fetchone()[0]
    return derniers


def offres_recues(root, article, depuis=0):
    """(nombre, meilleure offre) lues par l'assistant de réponse."""
    from reponses_vinted import FICHIER as RECUS, _base as base_recus

    if not (Path(root) / RECUS).exists():
        return 0, None
    with closing(base_recus(root)) as db:
        return tuple(db.execute("SELECT COUNT(DISTINCT conversation||':'||offre_cts), MAX(offre_cts) FROM recus WHERE article=? AND genre='offre' AND cree_at>=?",
                                (str(article), depuis)).fetchone())


# ---------------------------------------------------------------- Comparaison


def _etiquettes(root):
    """clé d'annonce -> {(étiquette, valeur)} déjà enregistrées, en lecture seule."""
    from etiquettes_annonce import FICHIER as BASE, _tables

    toutes = {}
    for _, r in _tables(Path(root) / BASE, "etiquettes_annonce"):
        toutes.setdefault(r["cle"], set()).add((r["etiquette"], r["valeur"]))
    return toutes


def marche(root, maintenant=None):
    """{(modèle, Go): [prix]} des annonces sans défaut vues depuis 30 jours. Une annonce compte une fois."""
    from argus_vinted import JOURS_COTE, _lire_flux
    from avis_claude import cle_annonce
    from filtre_iphone import defauts_reparables, detecter_modele, detecter_stockage, red_flags

    debut = (time.time() if maintenant is None else maintenant) - JOURS_COTE * JOUR
    etiquettes, vus, prix = _etiquettes(root), set(), {}
    for r in _lire_flux(root, 5000):
        titre, cle = r.get("titre") or "", cle_annonce(r.get("url"))
        if not cle or cle in vus or not r.get("prix_cts") or (r.get("ts") or 0) < debut:
            continue
        vus.add(cle)
        modele = detecter_modele(titre)
        defauts = {e for e in etiquettes.get(cle, ()) if e[0] not in ("modele", "stockage")} - _SAINES
        if modele and not defauts and not red_flags(titre) and not defauts_reparables(titre):
            prix.setdefault((modele, detecter_stockage(titre)), []).append(r["prix_cts"])
    return prix


def similaires(vus, titre):
    """(médiane en centimes, nombre) des annonces du même modèle et du même stockage."""
    from filtre_iphone import detecter_modele, detecter_stockage

    cle = (detecter_modele(titre), detecter_stockage(titre))
    liste = vus.get(cle, []) if all(cle) else []  # sans stockage connu, les prix ne se comparent pas
    return (round(statistics.median(liste)), len(liste)) if len(liste) >= SIMILAIRES_MIN else (None, len(liste))


# ---------------------------------------------------------------- Conseils


def titre_conseille(root, article, titre):
    """Titre de l'annonce préparée dans l'atelier, s'il dit quelque chose de plus sans rien perdre."""
    from atelier_crm import annonce_complete
    from reponses_vinted import article_du_crm

    try:
        propose = str(annonce_complete(root, article_du_crm(root, article, titre)[0]["id"])["vinted"]["titre"]).strip()
    except Exception:
        return ""
    avant, apres = (set(re.findall(r"\w+", _normal(t))) for t in (titre, propose))
    return propose if 5 <= len(propose) <= TITRE_MAX and avant < apres else ""


def analyser(root, a, vus, maintenant=None):
    """Chiffres et conseils pour une annonce. Ne modifie rien."""
    ts = time.time() if maintenant is None else maintenant
    age = max(0.0, ts - (a["depuis"] or a["premier_ts"])) / JOUR
    stable = max(0.0, ts - (a["prix_change_ts"] or a["premier_ts"])) / JOUR if a["prix_change_ts"] != a["premier_ts"] else age
    mini, motif = minimum(root, a["article"], a["titre"])
    mediane, nombre = similaires(vus, a["titre"])
    n_offres, meilleure = offres_recues(root, a["article"], a["depuis"] or a["premier_ts"])
    x = dict(article=a["article"], titre=a["titre"], url=a["url"], prix_cts=a["prix_cts"], vues=a["vues"], favoris=a["favoris"], jours=int(age),
             offres=n_offres, meilleure_offre_cts=meilleure, minimum_cts=mini, minimum_motif=motif, similaires_cts=mediane, similaires_n=nombre,
             conseils=[], actions=[])
    prix = a["prix_cts"]
    if age > JOURS_STAGNATION_DEFAUT and stable >= PAUSE_BAISSE_J:
        cible, raison = prix * (1 - _baisse_pct(age, JOURS_STAGNATION_DEFAUT) / 100), f"en vente depuis {int(age)} jours"
        if mediane and mediane < prix:
            raison += f", les {nombre} annonces similaires sont à {_euros(mediane)}"
        if mini is None:
            x["conseils"].append(f"Prix à revoir, mais ton minimum est inconnu ({motif}).")
        else:
            cible = max(mini, int(cible // 100) * 100)
            if prix - cible >= 100:
                x["actions"].append(dict(genre="prix", avant=prix, apres=cible, raison=raison))
            else:
                x["conseils"].append("Déjà à ton prix minimum : je ne conseille pas de baisse.")
    if meilleure and mini is not None and mini <= meilleure < prix:
        x["conseils"].append(f"Une offre à {_euros(meilleure)} couvre déjà ton minimum.")
    if age >= 3 and a["vues"] is not None:
        if a["vues"] / age < VUES_FAIBLES_J:
            titre = titre_conseille(root, a["article"], a["titre"])
            if titre:
                x["actions"].append(dict(genre="titre", avant=a["titre"], apres=titre, raison="peu de vues, titre plus précis"))
            x["conseils"].append("Peu de vues : change la photo de couverture dans le Studio Revente.")
        elif a["vues"] >= 40 and a["favoris"] is not None and a["favoris"] / a["vues"] < 0.02:
            x["conseils"].append("Beaucoup de vues, peu de favoris : photo ou prix à revoir.")
    if age >= REMONTER_J:
        x["conseils"].append("À remonter : en ligne depuis longtemps, elle est loin dans les résultats.")
    # En priorité : ce qui dort depuis longtemps et bloque le plus d'argent.
    x["priorite"] = round(age * (1 + (mini or prix) / 10000), 2)
    return x


def preparer(root, maintenant=None):
    """Nouveau rapport à partir du dernier relevé. Les boutons des rapports précédents ne marchent plus.

    Plus rien en vente : un seul rapport vide, visible dans le CRM, sans message privé.
    """
    ts = time.time() if maintenant is None else maintenant
    annonces = en_vente(root)
    if not annonces and not any(r["annonces"] for r in rapports(root, 1)):
        return None
    vus = marche(root, ts) if annonces else {}
    fiches, places = sorted((analyser(root, a, vus, ts) for a in annonces), key=lambda x: -x["priorite"]), ACTIONS_MAX
    for x in fiches:  # jamais un conseil de modification sans son bouton
        x["actions"] = x["actions"][:places]
        places -= len(x["actions"])
    with closing(_base(root)) as db, db:
        db.execute("UPDATE actions SET etat='incertain', resultat=?, maj_at=? WHERE etat='envoi' AND maj_at<?",
                   ("Le programme s'est arrêté pendant la modification. Vérifie ton annonce sur Vinted.", ts, ts - ENVOI_MAX_S))
        db.execute("UPDATE actions SET etat='perime', maj_at=? WHERE etat='attend'", (ts,))
        db.execute("UPDATE rapports SET etat='perime', maj_at=? WHERE etat='pret'", (ts,))
        ident = db.execute("INSERT INTO rapports(ts,contenu,etat,maj_at) VALUES(?,?,?,?)",
                           (ts, json.dumps(fiches, ensure_ascii=False), "pret" if fiches else "vide", ts)).lastrowid
        actions = [(ident, x["article"], x["titre"], c["genre"], str(c["avant"]), str(c["apres"]), c["raison"], ts, ts)
                   for x in fiches for c in x["actions"]]
        db.executemany("INSERT INTO actions(rapport,article,titre,genre,avant,apres,raison,etat,cree_at,maj_at) VALUES(?,?,?,?,?,?,?,'attend',?,?)", actions)
    return ident


def rapports(root, limite=10):
    """Historique pour le CRM : rapports du plus récent au plus ancien, avec leurs modifications."""
    if not (Path(root) / FICHIER).exists():
        return []
    with closing(_base(root)) as db:
        liste = [dict(r) for r in db.execute("SELECT id, ts, contenu, etat, essais, maj_at FROM rapports ORDER BY id DESC LIMIT ?", (max(1, min(int(limite), 50)),))]
        for r in liste:
            r["annonces"] = json.loads(r.pop("contenu"))
            r["actions"] = [dict(x) for x in db.execute("SELECT * FROM actions WHERE rapport=? ORDER BY id", (r["id"],))]
    return liste


# ---------------------------------------------------------------- Discord


def _change(a):
    return f"{_euros(int(a['avant']))} → {_euros(int(a['apres']))}" if a["genre"] == "prix" else f"titre « {a['apres']} »"


def embed(r):
    from style_discord import _embed, _texte_ia

    fiches = r["annonces"]
    carte = _embed("REJET_INFO", "Tes annonces en vente", f"{len(fiches)} en ligne. À vendre en priorité : "
                   + ", ".join(f"**{_texte_ia(x['titre'], 60)}**" for x in fiches[:3]), footer_extra="Rien ne change sans ton clic sur Appliquer")
    montrees = 0
    for x in fiches[:12]:
        chiffres = [_euros(x["prix_cts"]), f"{x['jours']} j"]
        chiffres += [f"{x[c]} {c}" for c in ("vues", "favoris") if x[c] is not None]
        if x["offres"]:
            chiffres.append(f"{x['offres']} offre{'s' if x['offres'] > 1 else ''}")
        lignes = [" · ".join(chiffres)]
        if x["similaires_cts"]:
            lignes.append(f"Similaires : {_euros(x['similaires_cts'])} ({x['similaires_n']} annonces)")
        lignes += [f"→ {_texte_ia(_change(dict(c, avant=str(c['avant']), apres=str(c['apres']))), 120)} : {c['raison']}" for c in x["actions"]]
        lignes += [f"→ {c}" for c in x["conseils"]]
        nom, texte = _texte_ia(x["titre"], 100) or "Annonce", "\n".join(lignes)[:1000]
        if len(carte) + len(nom) + len(texte) > CARTE_MAX:
            break
        carte.add_field(name=nom, value=texte, inline=False)
        montrees += 1
    reste = len(fiches) - montrees
    if reste:
        carte.add_field(name="Et aussi", value=f"{reste} autre{'s' if reste > 1 else ''} annonce{'s' if reste > 1 else ''}, dans le CRM.", inline=False)
    return carte


def vue(actions, simulation):
    v = discord.ui.View(timeout=None)
    for a in actions:
        v.add_item(Bouton(a["id"], simulation, _etiquette(a), a["etat"] != "attend"))
    return v if actions else None


def _etiquette(a):
    return f"Appliquer : {' '.join(str(a['titre']).split())[:28]} · " + (_change(a) if a["genre"] == "prix" else "titre")


async def envoyer_mp(client, root, canal):
    """Envoie le rapport prêt. Appelé par la boucle du bot."""
    moteur = _BOT.get("moteur")
    cfg = getattr(moteur, "cfg", None)
    if not active(cfg) or canal is None or Path(moteur.root) != Path(root):
        return 0
    prets = [r for r in await asyncio.to_thread(rapports, root, 1) if r["etat"] == "pret" and r["maj_at"] <= time.time() - min(300 * r["essais"], 3600)]
    for r in prets:
        options = dict(embed=embed(r), allowed_mentions=discord.AllowedMentions.none())
        boutons = vue(r["actions"], _simulation(cfg))
        if boutons is not None:
            options["view"] = boutons
        with closing(_base(root)) as db, db:  # noté avant l'envoi : un rapport perdu vaut mieux qu'un rapport en double
            db.execute("UPDATE rapports SET etat='envoye', maj_at=? WHERE id=?", (time.time(), r["id"]))
        try:
            message = getattr(await canal.send(**options), "id", None)
            sql, args = "UPDATE rapports SET message_id=?, maj_at=? WHERE id=?", (message, time.time(), r["id"])
        except Exception as exc:
            LOG.warning("Rapport des annonces non envoyé (%s)", type(exc).__name__)
            # On réessaie, de plus en plus rarement, jusqu'au prochain rapport.
            sql, args = "UPDATE rapports SET essais=essais+1, maj_at=?, etat='pret' WHERE id=? AND etat='envoye'", (time.time(), r["id"])
        with closing(_base(root)) as db, db:
            db.execute(sql, args)
    return len(prets)


def _journal(root, a, resultat, *, simulation, fait):
    """La modification apparaît dans le journal du CRM."""
    try:
        from negociation_auto import journaliser

        journaliser(root, dict(cote="annonce", decision=f"modifier_{a['genre']}", titre=a["titre"], message=resultat[:280], source="mes_annonces",
                               prix_annonce=int(a["avant"]) / 100 if a["genre"] == "prix" else None,
                               prix_propose=int(a["apres"]) / 100 if a["genre"] == "prix" else None, simulation=simulation), envoye=fait)
    except Exception as exc:
        LOG.warning("Modification absente du journal du CRM (%s)", type(exc).__name__)


def _passer(root, ident, avant, apres, resultat=""):
    with closing(_base(root)) as db, db:
        return db.execute("UPDATE actions SET etat=?, resultat=?, maj_at=? WHERE id=? AND etat=?",
                          (apres, str(resultat)[:300], time.time(), int(ident), avant)).rowcount == 1


def _rendre(root, ident):
    """Remet le bouton en service, sauf si un rapport plus récent l'a remplacé."""
    with closing(_base(root)) as db, db:
        db.execute("UPDATE actions SET etat=CASE WHEN rapport=(SELECT MAX(id) FROM rapports) THEN 'attend' ELSE 'perime' END, maj_at=? "
                   "WHERE id=? AND etat='envoi'", (time.time(), int(ident)))


def _controler(root, cfg, ident, simulation_affichee):
    from offre_vinted import en_pause
    from scraper_vinted import lire_etat

    if not active(cfg):
        raise Refus("Le gestionnaire d'annonces est désactivé dans les réglages.")
    if (Path(root) / "STOP").exists() or (Path(root) / "PAUSE").exists():
        raise Refus("Le bot est en pause ou arrêté : rien ne change.")
    with closing(_base(root)) as db:
        a = db.execute("SELECT * FROM actions WHERE id=?", (int(ident),)).fetchone()
    if a is None or a["etat"] != "attend":
        raise Refus({"fait": "C'est déjà fait.", "envoi": "Modification en cours.", "simule": "Déjà simulé : rien n'a changé.",
                     "incertain": "Cette modification est peut-être déjà faite : vérifie ton annonce sur Vinted."}.get(
                         a["etat"] if a else "", "Ce bouton est périmé : regarde le dernier rapport."))
    a = dict(a)
    if a["genre"] == "prix":
        mini, motif = minimum(root, a["article"], a["titre"])
        if mini is None:
            raise Refus(f"Ton minimum est inconnu ({motif}) : je ne baisse pas le prix.")
        if not mini <= int(a["apres"]) < int(a["avant"]):
            raise Refus(f"{_euros(int(a['apres']))} est sous ton minimum pour cet article ({_euros(mini)}).")
    simulation = _simulation(cfg)
    if simulation_affichee and not simulation:
        raise Refus("Ce bouton était une simulation et le bot est passé en mode réel : rien n'a changé.")
    if not simulation:
        if lire_etat(root)["reprise_ts"] > time.time() or en_pause(root):
            raise Refus("Vinted nous a mis en pause : rien ne change avant la reprise.")
        if not _EXPEDITEUR:
            raise Refus("La modification réelle n'est pas encore branchée : rien n'a changé.")
    return a, simulation


async def appliquer(moteur, ident, simulation_affichee=False):
    """Traite un clic déjà vérifié. Renvoie le texte pour le propriétaire."""
    root = moteur.root
    try:
        a, simulation = await asyncio.to_thread(_controler, root, moteur.cfg, ident, simulation_affichee)
        if not await asyncio.to_thread(_passer, root, ident, "attend", "simule" if simulation else "envoi"):
            raise Refus("Cette modification est déjà traitée.")
    except Refus as exc:
        return str(exc)
    if simulation:
        texte = f"Simulation : {_change(a)}. Rien n'a changé sur Vinted."
        await asyncio.to_thread(lambda: _journal(root, a, texte, simulation=True, fait=False))
        return texte
    try:
        etat = "fait" if await _EXPEDITEUR["appliquer"](moteur, a) else "incertain"
        texte = f"C'est fait : {_change(a)}." if etat == "fait" else "Je ne sais pas si c'est enregistré. Vérifie ton annonce sur Vinted. Je ne recommence pas."
    except PlusTard as exc:
        await asyncio.to_thread(_rendre, root, ident)
        return str(exc)
    except Refus as exc:  # rien n'a changé ; le prochain rapport reproposera, ce bouton ne relance rien
        etat, texte = "refuse", f"{exc} Je te le repropose au prochain rapport si c'est toujours utile."
    except Exception as exc:
        LOG.warning("Modification interrompue (%s)", type(exc).__name__)
        etat, texte = "incertain", "Problème pendant la modification. Vérifie ton annonce sur Vinted."
    await asyncio.to_thread(_passer, root, ident, "envoi", etat, texte)
    await asyncio.to_thread(lambda: _journal(root, a, texte, simulation=False, fait=etat == "fait"))
    return texte


class Bouton(discord.ui.DynamicItem[discord.ui.Button], template=r"ann:(?P<mode>[sr]):(?P<id>\d{1,12})"):
    """Appliquer une modification. Survit à un redémarrage : tout est relu en base."""

    def __init__(self, ident, simulation, nom="Appliquer", desactive=False):
        self.ident, self.simulation = int(ident), bool(simulation)
        super().__init__(discord.ui.Button(label=(nom + (" · simulation" if simulation else ""))[:80], style=discord.ButtonStyle.primary,
                                           disabled=desactive, custom_id=f"ann:{'s' if simulation else 'r'}:{ident}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls(match["id"], match["mode"] == "s")

    async def interaction_check(self, i):
        cfg = getattr(_BOT.get("moteur"), "cfg", None)
        return await garde_interaction(i, cfg, action="mes_annonces", owner_repli=(cfg or {}).get("proprietaire_id"))

    async def callback(self, i):
        if not await self.interaction_check(i):
            return
        await i.response.defer(ephemeral=True, thinking=True)
        moteur = _BOT.get("moteur")
        try:
            texte = await appliquer(moteur, self.ident, self.simulation)
        except Exception as exc:
            LOG.warning("Bouton Appliquer en panne (%s)", type(exc).__name__)
            texte = "Problème pendant la modification. Vérifie ton annonce sur Vinted. Je ne recommence pas."
        try:
            r = next((r for r in await asyncio.to_thread(rapports, moteur.root, 50) if any(a["id"] == self.ident for a in r["actions"])), None)
            if r and i.message is not None:
                await i.message.edit(view=vue(r["actions"], self.simulation))
        except discord.HTTPException:
            pass
        await i.followup.send(texte, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


def brancher(client, moteur):
    """Au démarrage du bot : les boutons déjà affichés dans Discord remarchent."""
    _BOT["moteur"] = moteur
    ajouter = getattr(client, "add_dynamic_items", None)
    if callable(ajouter):
        ajouter(Bouton)
