"""Routes HTTP dédiées au flux Leboncoin (veille ChatGPT, import, aperçu Discord)."""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path
from urllib.parse import urlparse

MAX_IMPORT_OCTETS = 512 * 1024

_MODELES_COUVERTS = [
    "iPhone 11",
    "iPhone 12",
    "iPhone 13",
    "iPhone 13 Pro",
    "iPhone 14",
    "iPhone 14 Pro",
    "iPhone 15",
    "iPhone 15 Pro",
]

_MESSAGE_INDISPONIBLE = "Module chatgpt_lbc indisponible"


def _import_chatgpt_lbc():
    try:
        import chatgpt_lbc
    except ImportError:
        return None
    return chatgpt_lbc


def _est_leboncoin(annonce) -> bool:
    if not isinstance(annonce, dict):
        return False
    plateforme = str(annonce.get("plateforme") or "").strip().lower()
    source = str(annonce.get("source_collecte") or "").strip().lower()
    if plateforme == "leboncoin" or source == "chatgpt_lbc":
        return True
    if plateforme == "vinted":
        return False
    url = str(annonce.get("url") or "").strip()
    hote = (urlparse(url).hostname or "").lower()
    return hote == "leboncoin.fr" or hote.endswith(".leboncoin.fr")


def _lire_sqlite_fallback(racine):
    """Lit les dernières annonces Leboncoin et l'état inbox sans chatgpt_lbc."""
    dernieres_annonces = []
    inbox = {
        "en_attente": 0,
        "traites": 0,
        "rejets": 0,
        "captcha_ouvert": False,
        "dernier_passage_ts": None,
    }
    db_path = Path(racine) / "ram.sqlite"
    if not db_path.exists():
        return dernieres_annonces, inbox

    try:
        db = sqlite3.connect(str(db_path))
    except sqlite3.Error:
        return dernieres_annonces, inbox

    try:
        try:
            lignes = db.execute(
                "SELECT data FROM events ORDER BY id DESC LIMIT 100"
            ).fetchall()
        except sqlite3.Error:
            lignes = []
        for (brut,) in lignes:
            try:
                annonce = json.loads(brut)
            except (TypeError, ValueError):
                continue
            if _est_leboncoin(annonce):
                dernieres_annonces.append(annonce)

        try:
            valeur = db.execute("SELECT COUNT(*) FROM inbox_lbc").fetchone()
            if valeur is not None and valeur[0] is not None:
                inbox["en_attente"] = int(valeur[0])
        except sqlite3.Error:
            pass

        try:
            etat = db.execute(
                "SELECT captcha_ouvert, dernier_passage_ts, traites, rejets "
                "FROM inbox_lbc_etat ORDER BY id DESC LIMIT 1"
            ).fetchone()
        except sqlite3.Error:
            etat = None
        if etat is not None:
            captcha, dernier_ts, traites, rejets = etat
            inbox["captcha_ouvert"] = bool(captcha)
            inbox["dernier_passage_ts"] = dernier_ts
            inbox["traites"] = int(traites or 0)
            inbox["rejets"] = int(rejets or 0)
    finally:
        db.close()

    return dernieres_annonces, inbox


def _statut_fallback(handler, racine):
    cfg = getattr(handler.server, "cfg", None) or {}
    dernieres_annonces, inbox = _lire_sqlite_fallback(racine)
    return {
        "leboncoin_actif": bool(cfg.get("leboncoin_actif", False)),
        "collecteur_direct": True,
        "inbox": inbox,
        "dernieres_annonces": dernieres_annonces,
    }


def _prompt_fallback(handler):
    cfg = getattr(handler.server, "cfg", None) or {}
    try:
        marge = float(cfg.get("marge_min_eur", 50))
    except (TypeError, ValueError):
        marge = 50.0
    marge_txt = f"{marge:g}"
    modeles = list(_MODELES_COUVERTS)
    prompt = (
        "Tu es un assistant de veille pour Leboncoin. "
        f"Recherche des annonces d'iPhone avec une marge nette minimale de {marge_txt} €. "
        "Modèles couverts : " + ", ".join(modeles) + ". "
        "Rappel : Leboncoin est en achat manuel uniquement, aucun achat automatique "
        "n'est effectué par le bot. Indique le lien, le prix, la réparation, "
        "la revente et la marge nette estimée pour chaque annonce."
    )
    return {
        "prompt": prompt,
        "marge_min_eur": marge,
        "modeles_couverts": modeles,
    }


def gerer_get(handler, chemin, racine) -> bool:
    """Traite les GET Leboncoin ; renvoie True si la route est prise en charge."""
    if chemin == "/api/leboncoin/statut":
        module = _import_chatgpt_lbc()
        from veille_watchdog import statut

        bilan = (_statut_fallback(handler, racine) if module is None
                 else module.statut_veille_leboncoin(racine, handler.server.cfg))
        payload_statut = {**bilan, **statut(racine)}
        try:
            import scraper_leboncoin
            payload_statut["scraper_leboncoin"] = scraper_leboncoin.statut_scraper(
                racine, getattr(handler.server, "cfg", None) or {}
            )
        except Exception:
            pass
        handler.reply(payload_statut)
        return True

    if chemin == "/api/leboncoin/prompt":
        module = _import_chatgpt_lbc()
        if module is None:
            handler.reply(_prompt_fallback(handler))
            return True
        cfg_prompt = dict(getattr(handler.server, "cfg", None) or {})
        cfg_prompt.setdefault("_root", racine)
        handler.reply(module.generer_prompt_veille_chatgpt(cfg_prompt))
        return True

    return False


def _lire_json(corps):
    """Renvoie (données, erreur) ; erreur est None en cas de succès."""
    if isinstance(corps, dict):
        return corps, None
    if isinstance(corps, (bytes, bytearray)):
        if len(corps) > MAX_IMPORT_OCTETS:
            return None, "Corps trop volumineux (max 512 Ko)"
        try:
            corps = bytes(corps).decode("utf-8")
        except UnicodeDecodeError:
            return None, "Corps JSON invalide"
    if isinstance(corps, str):
        if len(corps.encode("utf-8")) > MAX_IMPORT_OCTETS:
            return None, "Corps trop volumineux (max 512 Ko)"
        try:
            data = json.loads(corps)
        except (TypeError, ValueError):
            return None, "Corps JSON invalide"
        if not isinstance(data, dict):
            return None, "Objet JSON attendu"
        return data, None
    return None, "Objet JSON attendu"


def _extraire_texte_import(data):
    if not isinstance(data, dict):
        return None, "Objet JSON attendu"

    if "texte" in data:
        texte = data.get("texte")
        if not isinstance(texte, str) or not texte.strip():
            return None, "Champ texte invalide"
        if len(texte.encode("utf-8")) > MAX_IMPORT_OCTETS:
            return None, "Corps trop volumineux (max 512 Ko)"
        return texte, None

    if "annonces" in data:
        annonces = data.get("annonces")
        if not isinstance(annonces, list) or not annonces:
            return None, "Champ annonces invalide (liste non vide attendue)"
        texte = json.dumps(annonces, ensure_ascii=False)
        if len(texte.encode("utf-8")) > MAX_IMPORT_OCTETS:
            return None, "Corps trop volumineux (max 512 Ko)"
        return texte, None

    return None, "Champ texte ou annonces requis"


def _extraire_annonce(data):
    if not isinstance(data, dict) or not data:
        return None
    if "annonce" in data:
        annonce = data.get("annonce")
        if not isinstance(annonce, dict) or not annonce:
            return None
        return annonce
    return data


def _embed_en_dict(resultat):
    if isinstance(resultat, dict):
        return resultat
    to_dict = getattr(resultat, "to_dict", None)
    if callable(to_dict):
        return to_dict()
    return resultat


_verrou_connexion_lbc = threading.Lock()


def _lancer_connexion_lbc(server, racine) -> dict:
    """Ouvre le profil persistant Edge-Leboncoin pour connexion manuelle (non bloquant)."""
    with _verrou_connexion_lbc:
        proc = getattr(server, "connexion_lbc", None)
        code = proc.poll() if proc is not None else None
        en_cours = proc is not None and code is None
        if not en_cours:
            script = Path(__file__).resolve().with_name("scraper_leboncoin.py")
            server.connexion_lbc = subprocess.Popen(
                [sys.executable, str(script), "--connexion", "--root", str(Path(racine).resolve())],
                cwd=script.parent,
            )
            en_cours, code = True, None
        return {"connexion_en_cours": en_cours, "code_connexion": code, "profil": "Edge-Leboncoin"}


def gerer_post(handler, chemin, corps, racine) -> bool:
    """Traite les POST Leboncoin ; renvoie True si la route est prise en charge."""
    if chemin == "/api/leboncoin/connexion":
        try:
            etat = _lancer_connexion_lbc(handler.server, racine)
        except OSError:
            handler.reply({"error": "Impossible d'ouvrir Edge-Leboncoin"}, 503)
        else:
            handler.reply(etat, 202)
        return True
    if chemin not in ("/api/leboncoin/import", "/api/leboncoin/apercu-embed"):
        return False

    data, erreur = _lire_json(corps)
    if erreur:
        handler.reply({"error": erreur}, 400)
        return True

    if chemin == "/api/leboncoin/import":
        texte, erreur = _extraire_texte_import(data)
        if erreur:
            handler.reply({"error": erreur}, 400)
            return True
        module = _import_chatgpt_lbc()
        if module is None:
            handler.reply(
                {"ok": False, "disponible": False, "error": _MESSAGE_INDISPONIBLE},
                503,
            )
            return True
        try:
            resultat = module.importer_depuis_texte(racine, handler.server.cfg, texte)
        except ValueError as exc:
            handler.reply({"error": str(exc)}, 400)
            return True
        handler.reply(resultat)
        return True

    annonce = _extraire_annonce(data)
    if annonce is None:
        handler.reply({"error": "Objet JSON attendu"}, 400)
        return True
    try:
        import embed_alerte_iphone
    except ImportError:
        handler.reply(
            {"ok": False, "disponible": False,
             "error": "Module embed_alerte_iphone indisponible"},
            503,
        )
        return True
    try:
        resultat = embed_alerte_iphone.embed(annonce, racine)
    except ModuleNotFoundError as exc:
        if exc.name != "discord":
            raise
        resultat = embed_alerte_iphone.construire(annonce, root=racine)
    handler.reply(_embed_en_dict(resultat))
    return True
