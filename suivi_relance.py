"""Surveillance de la relance, en lecture seule.

    python suivi_relance.py              les 24 dernières heures
    python suivi_relance.py --heures 2

Lit les fichiers du bot et interroge le CRM local (127.0.0.1). N'ouvre ni Vinted ni Discord, n'écrit rien.
Chaque point est OK, VOIR (à regarder) ou KO. Code de sortie : 0 sans KO, 1 sinon.
La sortie peut être publiée : ni lien, ni titre d'annonce, ni numéro, ni chemin du PC.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import time
import tomllib
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta
from http.client import HTTPConnection, HTTPException
from pathlib import Path

import photos_vinted
import scraper_vinted
from fichiers import lire_json
from fiscalite_resell import FUSEAU
from verifier_reprise import lire_config

ROOT = Path(__file__).resolve().parent
SIGNAL_MAX_S = 180           # même limite que le CRM
SANS_RECHERCHE_MAX_S = 5400  # de jour, une recherche au moins toutes les 1 h 30, même au ralenti
ERREURS_SUITE_MAX = 3        # lectures Vinted ratées d'affilée
ERREURS_HEURE_MAX = 10       # en moyenne sur la période
JOURNAL_MAX = 5_000_000      # octets lus à la fin de chaque journal
LIGNE = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)(?:,\d+)? (.+)")
ALERTE = re.compile(r"Version (\d+), import . ping")
BLOCAGE = "Vinted demande une pause"
ARRET = "ARRÊT : "
NORMAL = re.compile(r"Client déconnecté|Version \d+,|logging in using static token|davey is not installed|PyNaCl"
                    r"|Shard ID \S+ has (?:connected|successfully RESUMED)|Point du matin|Second avis absent"
                    r"|Une veille surveille déjà|Commandes .* (?:publiées|synchronisées) *$")


def _propre(texte):
    """Message sans lien, chemin, adresse ni numéro, pour pouvoir le publier."""
    texte = re.sub(r"https?://\S+|\S+@\S+|\b[A-Za-z]:[\\/]\S*", "…", str(texte))
    return " ".join(re.sub(r"\d+", "#", texte).split())[:110]


def _heure(ts):
    return datetime.fromtimestamp(ts, FUSEAU).strftime("%d/%m %H:%M")


def _lire_base(chemin, requete, args=()):
    """Lignes de la base, sans jamais la créer ni la modifier."""
    with closing(sqlite3.connect(Path(chemin).resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        return db.execute(requete, args).fetchall()


def journal(dossier, debut, fin):
    """[(ts, message)] des deux journaux sur la période. Les suites d'une erreur, sans date, sont ignorées."""
    lignes = []
    for nom in ("erreurs.log", "discord.log"):
        try:
            with (Path(dossier) / nom).open("rb") as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - JOURNAL_MAX))
                texte = f.read().decode("utf-8", "replace")
        except FileNotFoundError:
            continue
        for m in map(LIGNE.fullmatch, texte.splitlines()):
            if m:
                ts = datetime.strptime(m[1], "%Y-%m-%d %H:%M:%S").timestamp()
                if debut <= ts <= fin:
                    lignes.append((ts, m[2]))
    return sorted(lignes)


def interroger_crm(port):
    """État du bot vu par le CRM local, ou None s'il ne répond pas."""
    connexion = HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        connexion.request("GET", "/api/mobile/statut")
        reponse = connexion.getresponse()
        objet = json.loads(reponse.read()) if reponse.status == 200 else None
        return objet if isinstance(objet, dict) else None
    except (OSError, HTTPException, ValueError):
        return None
    finally:
        connexion.close()


# ---------------------------------------------------------------- Un point par fonction : (niveau, nom, détail)


def reglages_surs(root, cfg):
    dry = cfg.get("dry_run") is True
    yield "OK" if dry else "KO", "dry_run", "true" if dry else "pas true"
    coupe = cfg.get("autocop") is False
    yield "OK" if coupe else "KO", "autocop", "coupé" if coupe else "pas coupé"
    for nom in ("simulation", "local"):
        try:
            etat = lire_json(Path(root) / nom / "autopilote.json")
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            etat = None
        if not isinstance(etat, dict):
            yield "KO", "autopilote", f"illisible dans {nom}"
            return
        if etat.get("arme") is True:
            yield "KO", "autopilote", f"armé dans {nom}"
            return
    yield "OK", "autopilote", "désarmé"


def en_marche(dossier, statut, ts):
    """Bot, CRM, Discord et recherche."""
    for nom in ("STOP", "PAUSE"):
        if (dossier / nom).exists():
            yield "KO", "bot", f"fichier {nom} présent"
    if statut is None:
        yield "KO", "CRM", "ne répond pas"
    else:
        yield "OK", "CRM", "répond"
        bot = statut.get("bot") if isinstance(statut.get("bot"), dict) else {}
        if bot.get("actif") is not True or bot.get("parent_actif") is False:
            yield "KO", "bot", "recherche ou programme principal arrêté"
        else:
            yield "OK", "bot", "en marche"
        if bot.get("dry_run") is not True:
            yield "KO", "bot", "ne tourne pas en mode alertes seulement"
    try:
        sante = {n: (str(s), float(h or 0), str(d or "")) for n, s, h, d in
                 _lire_base(dossier / "crm.sqlite", "SELECT composant, statut, heartbeat, detail FROM sante")}
    except (sqlite3.Error, TypeError, ValueError):
        yield "KO", "santé", "crm.sqlite absent ou illisible"
        return
    for composant, nom in (("discord", "Discord"), ("edge_recherche", "recherche Vinted")):
        etat, signal, detail = sante.get(composant, ("", 0.0, ""))
        # Une pause n'est écrite qu'une fois : son signal vieillit sans que rien ne soit arrêté.
        if etat == "pause" and composant == "edge_recherche":
            yield "OK", nom, _propre(detail) or "en pause"
        elif etat != "ok":
            yield "KO", nom, _propre(f"{etat or 'aucun signal'} {detail}")
        elif ts - signal > SIGNAL_MAX_S:
            yield "KO", nom, f"aucun signal depuis {_heure(signal)}"
        else:
            yield "OK", nom, "en marche"


def pages(dossier, debut, ts):
    """Pages lues, comparées aux quotas, puis pause en cours et âge de la dernière recherche."""
    chemin = dossier / scraper_vinted.FICHIER_ETAT
    try:
        if not isinstance(lire_json(chemin), dict):
            raise ValueError
    except FileNotFoundError:
        yield "VOIR", "pages", "aucune page lue pour l'instant"
        return
    except (OSError, ValueError):
        yield "KO", "pages", "état de la recherche illisible"
        return
    etat = scraper_vinted.lire_etat(dossier)
    parh = {h: int(n) for h, n in etat["pages_par_heure"].items() if re.fullmatch(r"\d{4}-\d\d-\d\d \d\d", h)}
    if etat["heure"]:
        parh[etat["heure"]] = max(parh.get(etat["heure"], 0), int(etat["pages_heure"]))
    jours = Counter()
    for h, n in parh.items():
        jours[h[:10]] += n
    if etat["jour"]:
        jours[etat["jour"]] = max(jours[etat["jour"]], int(etat["pages_jour"]))

    heure = datetime.fromtimestamp(ts, FUSEAU).strftime("%Y-%m-%d %H")
    hmax, jmax = scraper_vinted.PAGES_HEURE_MAX, scraper_vinted.PAGES_JOUR_MAX
    depuis = datetime.fromtimestamp(debut, FUSEAU).strftime("%Y-%m-%d %H")
    vues = {h: n for h, n in sorted(parh.items()) if depuis <= h <= heure and n}
    pire = max(vues.values(), default=0)
    yield ("KO" if pire > hmax else "OK", "pages par heure",
           f"{parh.get(heure, 0)} cette heure, {pire} au plus sur la période, limite {hmax}")
    concernes = {h[:10] for h in vues} | {heure[:10]}
    pire = max(jours[j] for j in concernes)
    yield ("KO" if pire > jmax else "OK", "pages par jour",
           f"{jours[heure[:10]]} aujourd'hui, {pire} au plus sur la période, limite {jmax}")
    nuit = sum(n for h, n in vues.items() if int(h[-2:]) in scraper_vinted.NUIT)
    if nuit:
        yield "KO", "pause de nuit", f"{nuit} page(s) lue(s) entre 23 h et 7 h"
    if vues:
        yield "", "détail", ", ".join(f"{h[8:10]}/{h[5:7]} {h[11:]} h : {n}" for h, n in vues.items())

    if etat["reprise_ts"] > ts:
        yield "KO", "pause", f"Vinted bloque jusqu'au {_heure(etat['reprise_ts'])} ({_propre(etat['motif'])})"
        return
    if etat["ralenti_ts"] > ts:
        yield "VOIR", "pause", f"terminée, recherche ralentie jusqu'au {_heure(etat['ralenti_ts'])}"
    if etat["erreurs"] >= ERREURS_SUITE_MAX:
        yield "KO", "lecture", f"{int(etat['erreurs'])} échecs d'affilée"
    for cle, maxi, nom in (("vides", scraper_vinted.VIDES_MAX, "recherches vides"),
                           ("illisibles", scraper_vinted.ILLISIBLES_MAX, "fiches illisibles")):
        if etat[cle] >= maxi:
            yield "KO", "lecture", f"{int(etat[cle])} {nom} d'affilée, la page Vinted a peut-être changé"

    if int(heure[-2:]) in scraper_vinted.NUIT:
        return
    derniere = max(etat["vues"].values(), default=0)
    matin = datetime.fromtimestamp(ts, FUSEAU).replace(hour=7, minute=0, second=0).timestamp()
    en_retard = ts - max(derniere, matin) > SANS_RECHERCHE_MAX_S
    yield ("KO" if en_retard else "OK", "dernière recherche", _heure(derniere) if derniere else "aucune")


def photos(dossier, cfg, ts):
    e = photos_vinted.compteurs(dossier, ts)
    hmax, jmax = photos_vinted.PHOTOS_HEURE_MAX, photos_vinted.PHOTOS_JOUR_MAX
    detail = (("activées" if photos_vinted.active(cfg) else "coupées")
              + f", {e['photos_heure']} cette heure sur {hmax}, {e['photos_jour']} aujourd'hui sur {jmax}")
    if e["photos_heure"] > hmax or e["photos_jour"] > jmax:
        return "KO", "photos", detail
    demandees = not photos_vinted.active(cfg) and e["photos_jour"]
    return "VOIR" if demandees else "OK", "photos", detail


def blocages(dossier, lignes, debut, ts):
    """Blocages écrits dans le journal, et ceux que le bot a signalés au CRM ou à la surveillance."""
    journalises = [t for t, m in lignes if m.startswith(BLOCAGE)]
    signales = Counter()
    try:
        for a in lire_json(dossier / "sante_systeme.json").get("dernieres_alertes") or []:
            if debut <= float(a.get("ts") or 0) <= ts:
                signales[_propre(a.get("type") or "inconnu")] += 1
    except FileNotFoundError:
        pass
    except (OSError, ValueError, TypeError, AttributeError):
        yield "VOIR", "surveillance", "sante_systeme.json illisible"
    if journalises or signales:
        detail = f"{len(journalises)} dans le journal"
        if journalises:
            detail += f", le dernier le {_heure(journalises[-1])}"
        yield "KO", "blocages", detail + "".join(f", {n} {t}" for t, n in signales.most_common())
    else:
        yield "OK", "blocages", "aucun"
    try:
        techniques = _lire_base(dossier / "crm.sqlite",
                                "SELECT type, COUNT(*) FROM alertes_crm WHERE ts BETWEEN ? AND ? GROUP BY type", (debut, ts))
    except sqlite3.Error:
        return  # base absente ou illisible : déjà signalé avec la santé
    if techniques:
        yield "VOIR", "messages du bot", ", ".join(f"{n} {_propre(t)}" for t, n in techniques)


def _type_alerte(annonce, rent):
    from alerte_fonctionne import libelle
    from moteur_rentabilite import est_iphone

    if libelle(rent):
        return libelle(rent)
    if est_iphone(annonce):
        return "iPhone à réparer"
    return "RAM, capacité à vérifier" if annonce.get("capacite_a_verifier") else "RAM"


def alertes(dossier, lignes):
    """Annonces envoyées sur Discord, par type."""
    from avis_claude import FICHIER, cle_annonce

    ids = [int(m[1]) for m in (ALERTE.match(t) for _, t in lignes) if m]
    if not ids:
        return "OK", "alertes", "aucune"
    types, pepites = Counter(), 0
    for ident in ids:
        annonce = {}
        try:
            (brut,), = _lire_base(dossier / "ram.sqlite", "SELECT data FROM events WHERE id=?", (ident,))
            annonce = json.loads(brut)
            # La fiche rangée pour l'avis de Claude garde le calcul de rentabilité.
            (brut,), = _lire_base(dossier / FICHIER, "SELECT donnees FROM avis WHERE cle=?", (cle_annonce(annonce.get("url")),))
            annonce = {**annonce, **json.loads(brut)}
        except (sqlite3.Error, ValueError, TypeError, AttributeError):
            pass
        if not isinstance(annonce, dict) or not annonce:
            types["type inconnu"] += 1
            continue
        rent = annonce.get("rentabilite")
        types[_type_alerte(annonce, rent)] += 1
        pepites += bool(isinstance(rent, dict) and rent.get("pepite"))
    detail = f"{len(ids)} : " + ", ".join(f"{n} {t}" for t, n in types.most_common())
    return "OK", "alertes", detail + (f", dont {pepites} pépite(s)" if pepites else "")


def erreurs(lignes, heures):
    """Arrêts et erreurs du journal, regroupés."""
    arrets = [(t, m[len(ARRET):]) for t, m in lignes if m.startswith(ARRET)]
    if arrets:
        yield "VOIR", "arrêts", f"{len(arrets)}, le dernier le {_heure(arrets[-1][0])} ({_propre(arrets[-1][1])})"
    groupes = Counter(_propre(m) for _, m in lignes if not m.startswith((ARRET, BLOCAGE)) and not NORMAL.match(m))
    total = sum(groupes.values())
    if not total:
        yield "OK", "erreurs", "aucune"
        return
    yield ("KO" if total > ERREURS_HEURE_MAX * max(1, heures) else "VOIR", "erreurs", str(total))
    for texte, n in groupes.most_common(5):
        yield "", f"{n} fois", texte


def suivre(root, heures=24, ts=None, crm=interroger_crm):
    """Tous les points, dans l'ordre d'affichage."""
    root, ts = Path(root), time.time() if ts is None else ts
    try:
        cfg = lire_config(root)
    except (OSError, ValueError, tomllib.TOMLDecodeError) as exc:
        return [("KO", "configuration", f"illisible ({type(exc).__name__})")]
    dossier = root / ("simulation" if cfg.get("dry_run") is True else "local")
    debut = ts - timedelta(hours=heures).total_seconds()
    lignes = journal(dossier, debut, ts)
    return [*reglages_surs(root, cfg),
            *en_marche(dossier, crm(int(cfg.get("port") or 47832)), ts),
            *pages(dossier, debut, ts),
            photos(dossier, cfg, ts),
            *blocages(dossier, lignes, debut, ts),
            alertes(dossier, lignes),
            *erreurs(lignes, heures)]


def _heures(texte):
    n = float(texte)
    if not 0 < n <= 48:
        raise argparse.ArgumentTypeError("entre 0 et 48")
    return n


def main(argv=None, **options):
    p = argparse.ArgumentParser(description="Surveille la relance, en lecture seule.")
    p.add_argument("--heures", type=_heures, default=24, help="période à résumer, 48 au plus (24 par défaut)")
    p.add_argument("--root", default=str(ROOT))
    args = p.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # console Windows
    points = suivre(args.root, args.heures, **options)
    print(f"Suivi du {_heure(options.get('ts') or time.time())}, {args.heures:g} dernière(s) heure(s)")
    for niveau, nom, detail in points:
        print(f"{niveau:<4}  {nom} : {detail}")
    ko = sum(niveau == "KO" for niveau, *_ in points)
    print("Bilan : " + (f"KO ({ko} point(s))" if ko else "OK"))
    return 1 if ko else 0


if __name__ == "__main__":
    sys.exit(main())
