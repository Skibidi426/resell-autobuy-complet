"""Import des événements du collecteur Leboncoin de Codex (dossier data/inbox_lbc).

Un fichier JSON par événement, écrit en .tmp puis renommé .json. Seuls les .json
sont lus. Traité -> traites/, refusé -> rejets/ (+ .raison.txt).
La décision finale vient du moteur central (searcher.ingest) ; Leboncoin reste
en achat manuel (verrou plateformes.verrouiller_leboncoin). Aucun accès réseau.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import sqlite3
import time
from datetime import datetime
from pathlib import Path

log = logging.getLogger("import_lbc")

PROJET = Path(__file__).resolve().parent
INBOX_DEFAUT = PROJET / "data" / "inbox_lbc"
PERIODE_S = 10.0
MAX_OCTETS = 256 * 1024
MAX_PAR_PASSE = 200
PING_CAPTCHA_MIN_S = 2 * 3600
TYPES = ("annonce", "retrait", "captcha", "reprise")
_DERNIER = {"t": 0.0}


class Rejet(ValueError):
    pass


def _table(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS inbox_lbc("
        "id TEXT PRIMARY KEY, prix_centimes INTEGER, rang INTEGER, url TEXT, "
        "disponible INTEGER, donnees TEXT, maj_ts REAL)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS inbox_lbc_etat("
        "id INTEGER PRIMARY KEY CHECK (id=1), captcha_ouvert INTEGER NOT NULL DEFAULT 0, "
        "dernier_ping_ts REAL NOT NULL DEFAULT 0, dernier_passage_ts REAL NOT NULL DEFAULT 0, "
        "traites INTEGER NOT NULL DEFAULT 0, rejets INTEGER NOT NULL DEFAULT 0)"
    )
    db.execute("INSERT OR IGNORE INTO inbox_lbc_etat(id) VALUES (1)")


def _db(root):
    from searcher import database

    return database(Path(root))


def _iso(valeur, champ):
    if valeur is None:
        return None
    if not isinstance(valeur, str):
        raise Rejet(f"{champ} doit être une date ISO 8601")
    try:
        d = datetime.fromisoformat(valeur.replace("Z", "+00:00"))
    except ValueError:
        raise Rejet(f"{champ} : date ISO 8601 invalide") from None
    if d.tzinfo is None:
        raise Rejet(f"{champ} : fuseau horaire manquant")
    return d.timestamp()


def _entier_ou_nul(valeur, champ, mini=0, maxi=10**7):
    if valeur is None:
        return None
    if isinstance(valeur, bool) or not isinstance(valeur, int) or not mini <= valeur <= maxi:
        raise Rejet(f"{champ} doit être un entier ou null")
    return valeur


def valider(ev):
    if not isinstance(ev, dict):
        raise Rejet("objet JSON attendu")
    if ev.get("schema") != 1:
        raise Rejet("schema inconnu (attendu 1)")
    typ = ev.get("type")
    if typ not in TYPES:
        raise Rejet("type inconnu")
    if typ in ("annonce", "retrait"):
        ident = ev.get("id")
        if isinstance(ident, bool) or not isinstance(ident, (str, int)) or not str(ident).strip():
            raise Rejet("id manquant")
        if not re.fullmatch(r"[0-9]{1,20}", str(ident).strip()):
            raise Rejet("id Leboncoin non numérique")
    if typ == "annonce":
        if ev.get("source", "leboncoin") != "leboncoin":
            raise Rejet("source autre que leboncoin")
        prix = ev.get("price_cents")
        if isinstance(prix, bool) or not isinstance(prix, int) or prix <= 0:
            raise Rejet("price_cents doit être un entier positif")
        if not isinstance(ev.get("title"), str) or not ev["title"].strip():
            raise Rejet("title manquant")
        from plateformes import canonical_leboncoin

        try:
            canonical_leboncoin(ev.get("url"))
        except (ValueError, TypeError):
            raise Rejet("url Leboncoin invalide") from None
        for champ in ("description", "model", "city"):
            if ev.get(champ) is not None and not isinstance(ev.get(champ), str):
                raise Rejet(f"{champ} doit être un texte ou null")
        _entier_ou_nul(ev.get("storage_gb"), "storage_gb", 1, 4096)
        _entier_ou_nul(ev.get("battery_pct"), "battery_pct", 0, 100)
        if ev.get("photos") is not None and not isinstance(ev["photos"], list):
            raise Rejet("photos doit être une liste")
        if ev.get("shipping") is not None and not isinstance(ev["shipping"], bool):
            raise Rejet("shipping doit être un booléen ou null")
        _iso(ev.get("published_at"), "published_at")
        _iso(ev.get("seen_at"), "seen_at")
        if ev.get("estimate") is not None and not isinstance(ev.get("estimate"), dict):
            raise Rejet("estimate doit être un objet ou null")
    return typ


def fiche(ev):
    """Événement annonce -> fiche JSON lue par searcher.ingest."""
    from plateformes import canonical_leboncoin, photos_leboncoin

    prix = ev["price_cents"]
    titre = ev["title"].strip()[:250]
    desc = (ev.get("description") or "").strip()
    texte = titre + " " + desc
    ajouts = []
    modele = (ev.get("model") or "").strip()
    if modele and modele.lower() not in texte.lower():
        ajouts.append(modele)
    stock = ev.get("storage_gb")
    if stock and not re.search(rf"\b{stock}\s*(go|gb)\b", texte, re.I):
        ajouts.append(f"{stock} Go")
    batt = ev.get("battery_pct")
    if batt is not None and not re.search(r"batterie|battery|\bbatt\b|%", texte, re.I):
        ajouts.append(f"Batterie {batt} %")
    if ajouts:
        desc = (desc + "\n" if desc else "") + " · ".join(ajouts)
    payload = {
        "url": canonical_leboncoin(ev["url"]),
        "plateforme": "leboncoin",
        "titre": titre,
        "description": (desc or "Description à lire sur le site.")[:5000],
        "disponible": True,
        "prix": f"{prix // 100}.{prix % 100:02d}",
        "source_collecte": "chatgpt_lbc" if ev.get("source_collecte") == "chatgpt_lbc" else "codex_inbox_lbc",
        "id_leboncoin": str(ev["id"]).strip(),
    }
    if ev.get("city"):
        payload["localisation"] = str(ev["city"])[:120]
    photos = photos_leboncoin([p for p in (ev.get("photos") or []) if isinstance(p, str)])
    payload["photo"] = photos[0] if photos else ""
    if photos:
        payload["photos"] = photos
        payload["photo_urls"] = photos
    if isinstance(ev.get("estimate"), dict):
        payload["estimation_collecteur"] = ev["estimate"]  # information seulement
    return payload


def rang_verdict(item):
    """0 rejeté < 1 revue < 2 bonne affaire < 3 pépite."""
    if not isinstance(item, dict):
        return 0
    rent = item.get("rentabilite") if isinstance(item.get("rentabilite"), dict) else {}
    if item.get("motif") or rent.get("statut") == "rejet":
        return 0
    if rent.get("pepite"):
        return 3
    if rent.get("statut") == "confirmee":
        return 2
    return 1


def _dernier_item(root, url):
    with _db(root) as db:
        ligne = db.execute(
            "SELECT data FROM events WHERE url=? ORDER BY id DESC LIMIT 1", (url,)
        ).fetchone()
    try:
        return json.loads(ligne[0]) if ligne else None
    except ValueError:
        return None


def _evaluer(root, cfg, payload):
    from searcher import ingest

    ingest(Path(root), payload, dict(cfg or {}, _root=str(root)))
    return _dernier_item(root, payload["url"])


def _lire_fiche(root, ident):
    with _db(root) as db:
        _table(db)
        return db.execute(
            "SELECT prix_centimes, rang, url, disponible, donnees FROM inbox_lbc WHERE id=?", (ident,)
        ).fetchone()


def _ecrire_fiche(root, ident, prix, rang, url, disponible, donnees):
    with _db(root) as db:
        _table(db)
        db.execute(
            "INSERT INTO inbox_lbc(id,prix_centimes,rang,url,disponible,donnees,maj_ts) VALUES(?,?,?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET prix_centimes=excluded.prix_centimes, rang=excluded.rang, "
            "url=excluded.url, disponible=excluded.disponible, donnees=excluded.donnees, maj_ts=excluded.maj_ts",
            (ident, prix, rang, url, int(disponible), json.dumps(donnees, ensure_ascii=False), time.time()),
        )


def traiter_annonce(root, cfg, ev):
    ident = str(ev["id"]).strip()
    prix = ev["price_cents"]
    payload = fiche(ev)
    ancien = _lire_fiche(root, ident)
    if ancien is None:
        item = _evaluer(root, cfg, payload)
        _ecrire_fiche(root, ident, prix, rang_verdict(item), payload["url"], True, ev)
        return "nouvelle"
    ancien_prix, ancien_rang = ancien[0], ancien[1] or 0
    if ancien_prix is not None and prix < ancien_prix:
        # Baisse de prix : réévaluation. Re-ping seulement si le verdict s'améliore.
        # D'abord en silence, puis une alerte seulement si le verdict s'améliore.
        item = _evaluer(root, cfg, dict(payload, import_sans_alerte=True, maj_silencieuse=time.time_ns()))
        rang = rang_verdict(item)
        if rang > ancien_rang:
            _evaluer(root, cfg, dict(payload, maj_alerte=time.time_ns()))
        else:
            rang = ancien_rang
        _ecrire_fiche(root, ident, prix, rang, payload["url"], True, ev)
        return "baisse"
    # Même prix, hausse ou retour après retrait : mise à jour sans nouvelle alerte.
    item = _evaluer(root, cfg, dict(payload, import_sans_alerte=True, maj_silencieuse=time.time_ns()))
    _ecrire_fiche(root, ident, prix, rang_verdict(item), payload["url"], True, ev)
    return "mise_a_jour"


def traiter_retrait(root, cfg, ev):
    ident = str(ev["id"]).strip()
    ancien = _lire_fiche(root, ident)
    if ancien is None:
        return "retrait_inconnu"
    prix, rang, url, _dispo, donnees = ancien
    try:
        source = json.loads(donnees) if donnees else {}
        base = fiche(source)
    except (ValueError, Rejet, KeyError, TypeError):
        source = ev
        p = prix or 0
        base = {"url": url, "titre": "Annonce Leboncoin", "description": "Retirée",
                "prix": f"{p // 100}.{p % 100:02d}", "plateforme": "leboncoin"}
    base.update(disponible=False, import_sans_alerte=True, maj_silencieuse=time.time_ns())
    _evaluer(root, cfg, base)
    _ecrire_fiche(root, ident, prix, rang, url, False, source)
    return "retrait"


def _etat(root):
    with _db(root) as db:
        _table(db)
        return db.execute(
            "SELECT captcha_ouvert, dernier_ping_ts FROM inbox_lbc_etat WHERE id=1"
        ).fetchone()


def traiter_captcha(root, ev, maintenant=None):
    maintenant = time.time() if maintenant is None else maintenant
    ouvert, dernier = _etat(root)
    ping = (not ouvert) or (maintenant - float(dernier or 0) >= PING_CAPTCHA_MIN_S)
    if ping:
        from vinted_searcher import deposer_alerte_ipc

        deposer_alerte_ipc(
            root,
            "Leboncoin (collecteur Codex) · CAPTCHA à résoudre sur le PC. "
            "La collecte Leboncoin reprend ensuite toute seule.",
        )
    with _db(root) as db:
        _table(db)
        db.execute(
            "UPDATE inbox_lbc_etat SET captcha_ouvert=1, dernier_ping_ts=? WHERE id=1",
            (maintenant if ping else dernier,),
        )
    try:
        import crm

        crm.noter_sante(root, "leboncoin", statut="pause",
                        detail="captcha collecteur Codex · en attente de résolution")
    except Exception:
        pass
    return "captcha_ping" if ping else "captcha_sans_ping"


def traiter_reprise(root, ev):
    with _db(root) as db:
        _table(db)
        db.execute("UPDATE inbox_lbc_etat SET captcha_ouvert=0 WHERE id=1")
    try:
        import crm

        crm.noter_sante(root, "leboncoin", statut="ok", detail="collecteur Codex · reprise")
    except Exception:
        pass
    return "reprise"


def _deplacer(chemin, dossier, raison=None):
    dossier.mkdir(parents=True, exist_ok=True)
    dest = dossier / chemin.name
    if dest.exists():
        dest = dossier / f"{chemin.stem}_{time.time_ns()}{chemin.suffix}"
    shutil.move(str(chemin), str(dest))
    if raison:
        dest.with_suffix(dest.suffix + ".raison.txt").write_text(str(raison)[:500], encoding="utf-8")
    return dest


def traiter_fichier(root, cfg, chemin):
    chemin = Path(chemin)
    try:
        if chemin.stat().st_size > MAX_OCTETS:
            raise Rejet("fichier trop grand")
        try:
            ev = json.loads(chemin.read_text("utf-8-sig"))
        except (ValueError, UnicodeDecodeError):
            raise Rejet("JSON illisible") from None
        typ = valider(ev)
        if typ == "annonce":
            res = traiter_annonce(root, cfg, ev)
        elif typ == "retrait":
            res = traiter_retrait(root, cfg, ev)
        elif typ == "captcha":
            res = traiter_captcha(root, ev)
        else:
            res = traiter_reprise(root, ev)
    except Rejet as exc:
        _deplacer(chemin, chemin.parent / "rejets", str(exc))
        return "rejet"
    except (sqlite3.Error, OSError):
        raise  # base occupée : nouvel essai au prochain passage, fichier laissé en place
    except Exception as exc:
        log.exception("Import Leboncoin impossible")
        _deplacer(chemin, chemin.parent / "rejets", f"erreur interne {type(exc).__name__}")
        return "rejet"
    _deplacer(chemin, chemin.parent / "traites")
    return res


def passe(root, cfg, inbox=None):
    inbox = Path(inbox or INBOX_DEFAUT)
    inbox.mkdir(parents=True, exist_ok=True)
    (inbox / "traites").mkdir(exist_ok=True)
    (inbox / "rejets").mkdir(exist_ok=True)
    resultats = []
    fichiers = sorted(p for p in inbox.glob("*.json") if p.is_file())[:MAX_PAR_PASSE]
    for f in fichiers:
        try:
            resultats.append((f.name, traiter_fichier(root, cfg, f)))
        except (sqlite3.Error, OSError) as exc:
            log.warning("Import Leboncoin reporté (%s)", type(exc).__name__)
            break
    try:
        with _db(root) as db:
            _table(db)
            db.execute(
                "UPDATE inbox_lbc_etat SET dernier_passage_ts=?, traites=traites+?, rejets=rejets+? WHERE id=1",
                (time.time(), sum(r != "rejet" for _, r in resultats), sum(r == "rejet" for _, r in resultats)),
            )
    except sqlite3.Error:
        pass
    try:
        import passerelle_chatgpt_lbc

        passerelle_chatgpt_lbc.importer_dossier_chatgpt(root, cfg)
    except Exception:
        pass
    return resultats


def passe_periodique(root, cfg, inbox=None, periode=PERIODE_S):
    """Appelé par la boucle du service ; ne fait rien plus d'une fois par période."""
    maintenant = time.monotonic()
    if maintenant - _DERNIER["t"] < periode:
        return None
    _DERNIER["t"] = maintenant
    return passe(root, cfg, inbox)
