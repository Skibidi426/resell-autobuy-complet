"""Déménagement du projet vers un nouveau PC : exporter, importer, vérifier.

Aucun réseau, aucun secret : le jeton Discord et les clés restent dans le coffre
Windows, les sessions Vinted et Leboncoin dans les profils Edge. Rien de tout
cela n'est copié. Mode d'emploi : MIGRATION-PC.md.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from contextlib import closing
from datetime import datetime
from pathlib import Path, PurePosixPath

from backup_crm import (INTERDITS_JETONS, INTERDITS_SUFFIXES, MANIFESTE,
                        copier_sqlite_atomique, sha256_fichier)
from fichiers import ecrire_json, lire_json
from veille_watchdog import instance

PROJET = Path(__file__).resolve().parent
# « simulation » : c'est là que le CRM range stock, offres et comptes en mode alertes.
DOSSIERS = ("local", "simulation")
FICHIERS_RACINE = ("config.toml", "reglages.json", "ia_reglages.json")
BASES = (".sqlite", ".sqlite3", ".db")
EXTENSIONS = BASES + (".json", ".jsonl", ".jpg", ".jpeg", ".png", ".webp")
# États de fonctionnement (battements, surveillance, sessions) : propres à l'ancien PC.
# scraper_vinted_etat.json voyage : une pause demandée par Vinted vaut aussi sur le nouveau PC.
ETATS = {"services-v1.json", "sante_systeme.json", "veille_watchdog.json", "lbc_scraper_etat.json",
         "chatgpt_gratuit_etat.json"}
DOSSIERS_EXCLUS = ("edge", "chrome", "profil", "playwright_", "inbox", "entree", "logs", ".", "__pycache__")
ESPACE_MINIMUM_GO = 5
DONNEES_EN_PLACE = 3  # code de sortie : relancer avec --remplacer

A_RESSAISIR = """
À refaire à la main sur le nouveau PC (jamais dans l'export) :
  1. Jeton du bot Discord (coffre Windows) : Configurer-Discord.bat.
  2. Vinted, seulement pour les achats automatiques : connexion par e-mail et
     mot de passe dans la fenêtre Edge du projet.
  3. Leboncoin : ouvrir Edge-Leboncoin et refaire ce que le site demande.
  4. Si tu t'en servais : clé OpenAI ou Anthropic (coffre Windows ou variable
     d'environnement), connexion ChatGPT dans Edge-ChatGPT, connexion Grok.
  5. Si tu les avais : les variables Windows DISCORD_OWNER_ID,
     RESELL_ALERTE_DISCORD, NEGOCIATION_API_KEY et OLLAMA_URL.
  6. Accès à distance au CRM : un nouveau jeton est créé tout seul."""


class Refus(Exception):
    code = 1


class DejaDesDonnees(Refus):
    code = DONNEES_EN_PLACE


def autorise(nom):
    """Vrai si ce chemin relatif (avec des « / ») peut voyager d'un PC à l'autre."""
    if nom in FICHIERS_RACINE:
        return True
    parts = nom.split("/")
    if len(parts) < 2 or parts[0] not in DOSSIERS:
        return False
    if any(p in ("", "..") or p.rstrip(". ") != p or "\\" in p or ":" in p for p in parts):
        return False
    if any(p.lower().startswith(DOSSIERS_EXCLUS) for p in parts[1:-1]):
        return False
    bas = parts[-1].lower()
    return (bas.endswith(EXTENSIONS) and not bas.startswith(".env") and bas not in ETATS
            and not bas.endswith(INTERDITS_SUFFIXES)
            and not any(mot in bas for mot in INTERDITS_JETONS + ("jeton",)))


def _lien(chemin):
    """Lien ou jonction Windows : on ne suit pas, la cible est hors du projet."""
    return chemin.is_symlink() or getattr(chemin, "is_junction", bool)()


def lister(racine):
    """Fichiers de données présents dans ce dossier de projet."""
    noms = [n for n in FICHIERS_RACINE if (racine / n).is_file()]
    for dossier in DOSSIERS:
        for ici, sous, fichiers in os.walk(racine / dossier):
            # Un profil de navigateur se reconnaît aussi à son « Local State ».
            sous[:] = [d for d in sous if not (Path(ici) / d / "Local State").is_file()
                       and not _lien(Path(ici) / d)]
            for fichier in fichiers:
                chemin = Path(ici) / fichier
                nom = chemin.relative_to(racine).as_posix()
                if autorise(nom) and not chemin.is_symlink():
                    noms.append(nom)
    return sorted(noms)


def port_occupe(port):
    """Essaie de réserver le port, sans jamais se connecter au service."""
    with socket.socket() as essai:
        exclusif = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if exclusif is not None:
            essai.setsockopt(socket.SOL_SOCKET, exclusif, 1)
        try:
            essai.bind(("127.0.0.1", port))
        except OSError:
            return True
    return False


def refuser_si_actif(racine):
    """Les services gardent un fichier .lock verrouillé ; le tableau garde son port."""
    verrous = list(racine.glob("*.lock")) + list(racine.glob(".*.lock"))
    for dossier in DOSSIERS:
        verrous += (racine / dossier).rglob("*.lock")
    actif = False
    for verrou in set(verrous):
        with instance(verrou) as libre:
            actif = actif or not libre
    try:
        port = int(tomllib.loads((racine / "config.toml").read_text("utf-8-sig")).get("port", 47832))
    except (OSError, ValueError, TypeError):
        port = 47832
    if actif or port_occupe(port):
        raise Refus("Le CRM ou un bot tourne encore. Ferme Resell, lance Arreter-Resell.bat et "
                    "Arreter-Panneaux.bat. Si la veille continue, crée un fichier vide veille.stop "
                    "dans simulation (et local), attends une minute, puis recommence.")


def verifier_zip(chemin):
    """Relit tout le zip. Renvoie les noms si le manifeste et les empreintes concordent."""
    try:
        with zipfile.ZipFile(chemin) as z:
            presents = z.namelist()
            manifeste = json.loads(z.read(MANIFESTE).decode("utf-8"))
            attendus = {e["nom"]: e["sha256"] for e in manifeste["fichiers"]}
            if len({n.lower() for n in presents}) != len(presents):
                raise Refus("Export refusé : fichier en double.")
            if set(presents) != set(attendus) | {MANIFESTE} or not attendus:
                raise Refus("Export refusé : fichier manquant ou inattendu.")
            for nom, empreinte in attendus.items():
                if not autorise(nom):
                    raise Refus(f"Export refusé : chemin interdit ({nom!r}).")
                with z.open(nom) as source, tempfile.TemporaryFile() as copie:
                    shutil.copyfileobj(source, copie)
                    copie.seek(0)
                    if _sha256(copie) != empreinte:
                        raise Refus(f"Export refusé : fichier modifié ({nom}).")
    except Refus:
        raise
    except Exception as exc:  # zip tronqué, manifeste absent ou abîmé
        raise Refus(f"Export illisible ou abîmé ({type(exc).__name__}). Refais l'export.") from None
    return sorted(attendus)


def _sha256(flux):
    return hashlib.file_digest(flux, "sha256").hexdigest()


def exporter(destination, racine=PROJET):
    racine, destination = Path(racine).resolve(), Path(destination).resolve()
    if destination.is_relative_to(racine) or destination.is_relative_to(PROJET):
        raise Refus("Choisis un dossier en dehors du projet (clé USB par exemple) : le dépôt est public.")
    if not (racine / "config.toml").is_file():
        raise Refus(f"config.toml introuvable : {racine} n'est pas un dossier du projet.")
    refuser_si_actif(racine)
    noms = lister(racine)
    destination.mkdir(parents=True, exist_ok=True)
    final = destination / f"resell-donnees-{racine.name}-{datetime.now():%Y%m%d-%H%M%S}.zip"
    partiel = final.with_suffix(".tmp")
    try:
        with tempfile.TemporaryDirectory() as travail, zipfile.ZipFile(partiel, "w", zipfile.ZIP_DEFLATED) as z:
            entrees = []
            for nom in noms:
                copie = Path(travail) / "copie"
                try:
                    if nom.lower().endswith(BASES):
                        copier_sqlite_atomique(racine / nom, copie)
                    else:
                        shutil.copyfile(racine / nom, copie)
                except (sqlite3.Error, ValueError):
                    raise Refus(f"Base abîmée ou occupée : {nom}. Rien n'a été exporté.") from None
                entrees.append(dict(nom=nom, taille=copie.stat().st_size, sha256=sha256_fichier(copie)))
                z.write(copie, nom)
                copie.unlink()
            z.writestr(MANIFESTE, json.dumps(dict(format=1, fichiers=entrees), ensure_ascii=False))
        verifier_zip(partiel)
        partiel.replace(final)
    finally:
        partiel.unlink(missing_ok=True)
    return final, noms


def _forcer_alertes(etape):
    """Avant la mise en place : simulation partout, pilote désarmé, fichiers STOP."""
    try:
        for dossier in ("", *DOSSIERS):
            chemin = etape / dossier / "reglages.json"
            if chemin.is_file() or not dossier:
                donnees = lire_json(chemin) if chemin.is_file() else {}
                ecrire_json(chemin, {**donnees, "dry_run": True}, indent=2)
        (etape / "local").mkdir(exist_ok=True)
        for dossier in DOSSIERS:
            chemin = etape / dossier / "autopilote.json"
            if chemin.is_file() or dossier == "local":
                donnees = lire_json(chemin) if chemin.is_file() else {}
                ecrire_json(chemin, {**donnees, "arme": False}, indent=1)
            if (etape / dossier).is_dir():
                (etape / dossier / "STOP").touch()
    except (ValueError, TypeError):
        raise Refus("reglages.json ou autopilote.json abîmé dans l'export : rien n'a été importé.") from None


def _config_en_simulation(chemin):
    """dry_run = true dans config.toml, sans changer une autre ligne."""
    try:
        texte = chemin.read_bytes().decode("utf-8-sig")
        if tomllib.loads(texte).get("dry_run") is True:
            return
        bloc = re.search(r"(?m)^[ \t]*\[", texte)  # la clé générale est avant le premier [bloc]
        tete, suite = (texte[:bloc.start()], texte[bloc.start():]) if bloc else (texte, "")
        tete, n = re.subn(r"(?m)^([ \t]*dry_run[ \t]*=[ \t]*)[^\s#]+", r"\g<1>true", tete, count=1)
        texte = ("" if n else "dry_run = true\n") + tete + suite
        if tomllib.loads(texte).get("dry_run") is not True:
            raise ValueError
    except ValueError:
        raise Refus("config.toml illisible dans l'export : rien n'a été importé.") from None
    chemin.write_bytes(texte.encode("utf-8"))


def _meme_texte(a, b):
    return a.read_bytes().replace(b"\r\n", b"\n") == b.read_bytes().replace(b"\r\n", b"\n")


def importer(archive, racine=PROJET, remplacer=False):
    """Renvoie (noms restaurés, dossier des anciennes données ou None)."""
    racine = Path(racine).resolve()
    if not (racine / "config.toml").is_file():
        raise Refus(f"config.toml introuvable : {racine} n'est pas un dossier du projet.")
    noms = verifier_zip(archive)
    refuser_si_actif(racine)
    coffre = racine / "sauvegardes"  # ignoré par git
    coffre.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=coffre, prefix=".import-") as travail:
        etape = Path(travail)
        with zipfile.ZipFile(archive) as z:
            for nom in noms:
                cible = etape.joinpath(*PurePosixPath(nom).parts)
                cible.parent.mkdir(parents=True, exist_ok=True)
                with z.open(nom) as source, cible.open("wb") as sortie:
                    shutil.copyfileobj(source, sortie)
        if "config.toml" in noms:
            _config_en_simulation(etape / "config.toml")
        # config.toml vient aussi du dépôt : identique, on n'y touche pas.
        if "config.toml" in noms and _meme_texte(etape / "config.toml", racine / "config.toml"):
            (etape / "config.toml").unlink()
        anciens = [n for n in lister(racine) if n != "config.toml" or (etape / n).is_file()]
        if anciens and not remplacer:
            raise DejaDesDonnees(f"Il y a déjà des données ici ({len(anciens)} fichier(s)). Rien n'a été "
                                 "changé. Relance avec --remplacer : les anciennes seront mises de côté.")
        _forcer_alertes(etape)
        ancien = None
        if anciens:
            ancien = Path(tempfile.mkdtemp(dir=coffre, prefix=f"avant-import-{datetime.now():%Y%m%d-%H%M%S}-"))
            for nom in anciens:
                # Les annexes SQLite partent avec leur base, sinon elles abîmeraient la nouvelle.
                for suffixe in ("", "-wal", "-shm", "-journal"):
                    source = racine / (nom + suffixe)
                    if source.is_file():
                        (ancien / nom).parent.mkdir(parents=True, exist_ok=True)
                        source.replace(ancien / (nom + suffixe))
        # Les STOP d'abord : rien ne doit démarrer sur des données à moitié posées.
        a_poser = sorted((p for p in etape.rglob("*") if p.is_file()), key=lambda p: p.name != "STOP")
        for source in a_poser:
            cible = racine / source.relative_to(etape)
            cible.parent.mkdir(parents=True, exist_ok=True)
            source.replace(cible)
    return noms, ancien


def modules_requis(racine):
    fichier = racine / "requirements.txt"
    if not fichier.is_file():
        fichier = PROJET / "requirements.txt"
    alias = {"discord.py": "discord", "pillow": "PIL"}
    modules = []
    for ligne in fichier.read_text("utf-8").splitlines():
        nom = ligne.split("#")[0].split(";")[0]
        for signe in "<>=!~[":
            nom = nom.split(signe)[0]
        nom = nom.strip()
        if nom and not ("win32" in ligne and sys.platform != "win32"):
            modules.append(alias.get(nom.lower(), nom))
    return modules


def _manquants(python, modules):
    if Path(python) == Path(sys.executable):
        return [m for m in modules if importlib.util.find_spec(m) is None]
    code = "import importlib.util,sys;print(*[m for m in sys.argv[1:] if not importlib.util.find_spec(m)])"
    try:
        return subprocess.run([str(python), "-c", code, *modules], capture_output=True, text=True,
                              timeout=60, check=True).stdout.split()
    except (OSError, subprocess.SubprocessError):
        return modules


def _edge_installe():
    return any(os.environ.get(v) and (Path(os.environ[v]) / "Microsoft/Edge/Application/msedge.exe").is_file()
               for v in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"))


def _demarrage_auto():
    dossier = Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs/Startup"
    return bool(os.environ.get("APPDATA")) and any("resell" in p.name.lower() for p in dossier.glob("*"))


def _alertes_seules(racine):
    try:
        cfg = tomllib.loads((racine / "config.toml").read_text("utf-8-sig"))
        overlay = racine / "reglages.json"
        if overlay.is_file():
            cfg.update(lire_json(overlay))
        if cfg.get("dry_run") is not True:
            return False
        for dossier in DOSSIERS:
            reglages, pilote = racine / dossier / "reglages.json", racine / dossier / "autopilote.json"
            if reglages.is_file() and lire_json(reglages).get("dry_run", True) is not True:
                return False
            if pilote.is_file() and lire_json(pilote).get("arme", False) is not False:
                return False
    except (OSError, ValueError, TypeError, AttributeError):
        return False
    return True


def _base_saine(chemin):
    try:
        with closing(sqlite3.connect(chemin.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            return db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    except sqlite3.Error:
        return False


def verifier(racine=PROJET):
    """Lecture seule, sans réseau. Liste de (bon, texte)."""
    racine = Path(racine).resolve()
    modules = modules_requis(racine)
    venv = racine / ".venv" / "Scripts" / "python.exe"
    points = [(sys.version_info >= (3, 11), f"Python {sys.version.split()[0]} (3.13 conseillé)")]
    manquants = _manquants(sys.executable, modules)
    points.append((not manquants, "Modules du Python courant" +
                   (f" : il manque {', '.join(manquants)}" if manquants else "")))
    points.append((venv.is_file(), "Dossier .venv"))
    if venv.is_file():
        manquants = _manquants(venv, modules)
        points.append((not manquants, "Modules de .venv" +
                       (f" : il manque {', '.join(manquants)}" if manquants else "")))
    points.append((_edge_installe(), "Microsoft Edge installé"))
    bases = [n for n in lister(racine) if n.lower().endswith(BASES)]
    abimees = [n for n in bases if not _base_saine(racine / n)]
    points.append((bool(bases) and not abimees, f"Bases de données ({len(bases)} trouvée(s))" +
                   (f", illisibles : {', '.join(abimees)}" if abimees else "")))
    libre = shutil.disk_usage(racine).free / 1e9
    points.append((libre >= ESPACE_MINIMUM_GO, f"Espace disque libre : {libre:.0f} Go"))
    points.append((_alertes_seules(racine), "Mode alertes seules (simulation, pilote désarmé)"))
    points.append((_demarrage_auto(), "Démarrage automatique avec Windows"))
    return points


def main(argv=None):
    parseur = argparse.ArgumentParser(description="Déménager le projet vers un nouveau PC.")
    commandes = parseur.add_subparsers(dest="commande", required=True)
    e = commandes.add_parser("exporter")
    e.add_argument("--destination", required=True)
    i = commandes.add_parser("importer")
    i.add_argument("zip")
    i.add_argument("--remplacer", action="store_true")
    v = commandes.add_parser("verifier")
    for sous in (e, i, v):
        sous.add_argument("--racine", default=PROJET)
    args = parseur.parse_args(argv)
    try:
        if args.commande == "exporter":
            final, noms = exporter(args.destination, args.racine)
            print(f"Export vérifié : {final} ({len(noms)} fichier(s)).")
            print("Ce fichier contient tes données : garde-le pour toi.")
            print(A_RESSAISIR)
        elif args.commande == "importer":
            noms, ancien = importer(args.zip, args.racine, args.remplacer)
            print(f"{len(noms)} fichier(s) vérifiés et importés. Mode alertes seules, fichier STOP posé.")
            if ancien:
                print(f"Anciennes données mises de côté dans {ancien}")
            print(A_RESSAISIR)
        else:
            points = verifier(args.racine)
            for bon, texte in points:
                print(f"{'OK      ' if bon else 'À FAIRE '} {texte}")
            return 0 if all(bon for bon, _ in points) else 1
    except Refus as exc:
        print(exc)
        return exc.code
    except OSError as exc:
        print(f"Windows a refusé une opération ({type(exc).__name__} : {exc}).")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
