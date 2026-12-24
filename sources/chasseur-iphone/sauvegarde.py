"""
Sauvegarde du bot, sans le token ni les codes secrets :
- un ZIP daté avec le code, la base et le texte des brouillons (10 copies automatiques et 10 demandées à la main) ;
- les photos des brouillons, rangées une seule fois dans sauvegardes/photos pour ne pas remplir le disque.

    python sauvegarde.py "avant le tracker"
    python sauvegarde.py restaurer derniere "C:\\Users\\moi\\Desktop\\Copie du bot"

La restauration écrit toujours dans un dossier nouveau : elle ne remplace jamais les données en place.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
import zipfile
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath

ICI = Path(__file__).resolve().parent
DOSSIER = ICI / "sauvegardes"
BROUILLONS = ICI.parent / "Brouillons"
GARDER = 10  # copies automatiques d'un côté, copies demandées à la main de l'autre
GARDER_PHOTOS = 60 * 86400  # une photo que plus aucune copie ne cite reste encore 60 jours
MARGE = 300 * 1024**2  # place à laisser libre sur le disque
SECRETS = {"config.js", "config.toml", "token_discord"}
PHOTOS = {".jpg", ".jpeg", ".png", ".webp"}
MANIFESTE = "brouillons.json"
NOM = re.compile(r"\d{4}-\d\d-\d\d_\d\dh\d{2,4}(?:_[\w-]+)?\.zip")  # les nôtres : un autre fichier rangé là n'est jamais touché

log = logging.getLogger("sauvegarde")


class Abimee(Exception):
    """La copie ne correspond pas à ce qui devait être sauvegardé."""


def _code():
    noms = [f for motif in ("*.py", "*.md", "*.bat", "*.sh", "atelier*.*") for f in ICI.glob(motif)]
    noms += [ICI / n for n in ("modeles_atelier.json", "requirements.txt", "nego_scripts.json", "tri_regles.json", "tableau_modele.html", "config.exemple.toml", "icone_serveur.png")]
    noms += [f for f in (ICI / "recherche").glob("*") if f.suffix in (".md", ".json")]
    noms += (ICI / "style_vente").glob("*.png")
    noms += (ICI / "autobuy_extension").glob("*")
    return sorted({f for f in noms if f.is_file() and f.name not in SECRETS})


def _copies():
    """Nos copies, de la plus ancienne à la plus récente."""
    return sorted(p for p in DOSSIER.glob("*.zip") if NOM.fullmatch(p.name))


def _fichiers_brouillons(refuses: list):
    """Jamais un lien ni une jonction : ils pourraient mener à d'autres dossiers du PC. refuses : dossiers illisibles."""
    def refus(e):
        if not isinstance(e, FileNotFoundError):  # supprimé entre-temps : rien à copier
            refuses.append(Path(e.filename).relative_to(BROUILLONS).as_posix() + "/")

    def lien(p):
        return p.is_symlink() or p.is_junction()

    if not BROUILLONS.is_dir() or lien(BROUILLONS):
        return
    for racine, dossiers, fichiers in os.walk(BROUILLONS, onerror=refus):
        # « tmp… » : un brouillon en cours de création
        dossiers[:] = sorted(d for d in dossiers if not d.startswith("tmp") and not lien(Path(racine) / d))
        for nom in sorted(fichiers):
            p = Path(racine) / nom
            if not nom.endswith(".tmp") and not lien(p):
                yield p, p.relative_to(BROUILLONS).as_posix()


def _place(octets):
    if shutil.disk_usage(DOSSIER).free < octets + MARGE:
        raise OSError(f"Pas assez de place sur le disque pour la sauvegarde ({octets / 1e6:.0f} Mo à écrire)")


def _ranger(photo: Path) -> dict:
    """Copie la photo une seule fois, sous son empreinte."""
    contenu = photo.read_bytes()
    empreinte = hashlib.sha256(contenu).hexdigest()
    cible = DOSSIER / "photos" / (empreinte + photo.suffix.lower())
    # Relue en entier : une photo abîmée sur le disque peut garder la même taille.
    if not cible.is_file() or hashlib.sha256(cible.read_bytes()).hexdigest() != empreinte:
        _place(len(contenu))
        cible.parent.mkdir(exist_ok=True)
        tmp = cible.with_suffix(".partiel")
        try:
            tmp.write_bytes(contenu)
            tmp.replace(cible)
        finally:
            tmp.unlink(missing_ok=True)
    return {"photo": cible.name, "taille": len(contenu)}


def _copier_base(vers: Path):
    source, dest = sqlite3.connect(f"{(ICI / 'donnees.db').as_uri()}?mode=ro", uri=True), sqlite3.connect(vers)
    try:
        source.backup(dest)  # copie propre même pendant que le bot écrit
        dest.execute("DELETE FROM reglages WHERE cle LIKE '%sujet%'")  # codes secrets de l'alarme et de l'autobuy
        dest.commit()
        dest.execute("VACUUM")
    finally:
        source.close()
        dest.close()


def verifier(archive: Path) -> dict:
    """Relit toute l'archive. Rend le manifeste, ou lève Abimee."""
    try:
        with zipfile.ZipFile(archive) as z, tempfile.TemporaryDirectory() as tmp:
            if mauvais := z.testzip():
                raise Abimee(f"Fichier abîmé : {mauvais}")
            noms = set(z.namelist())
            with closing(sqlite3.connect(z.extract("donnees.db", tmp))) as db:
                etat = db.execute("PRAGMA integrity_check").fetchone()[0]
                tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if etat != "ok":
                raise Abimee(f"Base abîmée : {etat}")
            if not {"reglages", "suivi"} <= tables:  # un fichier vide passe pour une base saine
                raise Abimee("La base de la copie est vide")
            # les copies faites avant décembre 2026 n'ont pas les brouillons
            manifeste = json.loads(z.read(MANIFESTE)) if MANIFESTE in noms else {"fichiers": {}, "manquants": []}
    except (zipfile.BadZipFile, sqlite3.DatabaseError, KeyError, ValueError, EOFError) as e:
        raise Abimee(f"Archive illisible : {e}") from e
    saines = set()  # une même photo sert à plusieurs brouillons : relue une seule fois
    for nom, f in manifeste["fichiers"].items():
        if "photo" not in f:
            if f"Brouillons/{nom}" not in noms:
                raise Abimee(f"Brouillon absent de la copie : {nom}")
        else:
            p = DOSSIER / "photos" / Path(f["photo"]).name
            if not p.is_file() or p.stat().st_size != f["taille"]:
                raise Abimee(f"Photo absente de la copie : {nom}")
            if p.name not in saines and hashlib.sha256(p.read_bytes()).hexdigest() != p.stem:
                raise Abimee(f"Photo abîmée : {nom}")
            saines.add(p.name)
    return manifeste


def _photos_citees(copies) -> set | None:
    """Photos dont ces copies ont besoin, None si l'une d'elles est illisible."""
    citees = set()
    for p in copies:
        try:
            with zipfile.ZipFile(p) as z:
                if MANIFESTE in z.namelist():
                    citees |= {f["photo"] for f in json.loads(z.read(MANIFESTE))["fichiers"].values() if "photo" in f}
        except (OSError, ValueError, KeyError, zipfile.BadZipFile):
            return None
    return citees


def _faire_tourner():
    """Les copies automatiques ne chassent jamais celles demandées à la main."""
    toutes = _copies()
    citees = _photos_citees(toutes)
    auto = [p for p in toutes if p.stem.endswith("_auto")]
    for groupe in (auto, [p for p in toutes if p not in auto]):
        for vieux in groupe[:-GARDER]:
            try:
                vieux.unlink()
            except OSError:
                log.warning("Ancienne copie encore ouverte ailleurs : %s", vieux.name)
    if citees is None:
        return  # dans le doute, aucune photo n'est retirée
    # Le délai part du jour où la dernière copie qui la cite s'en va : tant qu'elle est citée, sa date est renouvelée.
    for photo in (DOSSIER / "photos").glob("*"):
        if photo.name in citees:
            os.utime(photo)
        elif time.time() - photo.stat().st_mtime > GARDER_PHOTOS:
            photo.unlink(missing_ok=True)


def _reserver(suffixe: str) -> tuple[Path, zipfile.ZipFile]:
    """Un nom que personne n'a, même pour deux copies dans la même seconde, en gardant l'ordre des dates."""
    quand = datetime.now()
    while True:
        cible = DOSSIER / f"{quand:%Y-%m-%d_%Hh%M%S}{suffixe}.zip"
        if not cible.exists():
            try:
                return cible, zipfile.ZipFile(cible.with_suffix(".partiel"), "x", zipfile.ZIP_DEFLATED)
            except FileExistsError:
                pass
        quand += timedelta(seconds=1)


def sauvegarder(motif: str = "") -> Path:
    DOSSIER.mkdir(exist_ok=True)
    nom = re.sub(r"[^\w-]+", "_", motif.lower()).strip("_")[:40]
    _place((ICI / "donnees.db").stat().st_size)
    fichiers, manquants = {}, []
    cible, archive = _reserver("_" + nom if nom else "")
    partiel = cible.with_suffix(".partiel")
    try:
        with archive as z, tempfile.TemporaryDirectory() as tmp:
            for f in _code():
                z.write(f, f.relative_to(ICI).as_posix())
            copie = Path(tmp) / "donnees.db"
            _copier_base(copie)
            z.write(copie, "donnees.db")
            for p, relatif in _fichiers_brouillons(manquants):
                try:
                    if p.suffix.lower() in PHOTOS:
                        fichiers[relatif] = _ranger(p)
                    else:
                        contenu = p.read_bytes()
                        z.writestr(f"Brouillons/{relatif}", contenu)
                        fichiers[relatif] = {"taille": len(contenu)}
                except FileNotFoundError:  # supprimé entre-temps : rien à copier
                    continue
                except PermissionError:  # ouvert ailleurs
                    manquants.append(relatif)
            z.writestr(MANIFESTE, json.dumps({"fichiers": fichiers, "manquants": manquants}, ensure_ascii=False, indent=1))
        verifier(partiel)
        partiel.replace(cible)
    finally:
        partiel.unlink(missing_ok=True)
    if manquants:
        log.warning("%d fichier(s) de brouillon non copiés, ouverts ailleurs : %s", len(manquants), ", ".join(manquants[:5]))
    _faire_tourner()
    return cible


def _chemin_sur(nom: str) -> PurePosixPath:
    p = PurePosixPath(nom)
    if not p.parts or p.is_absolute() or ".." in p.parts or re.search(r'[\\:*?"<>|\x00-\x1f]', nom):
        raise Abimee(f"Chemin refusé dans la copie : {nom[:80]}")
    return p


def restaurer(archive: Path, vers: Path, partiel: bool = False) -> Path:
    """Recrée le projet dans un dossier NOUVEAU : code et base dans chasseur-iphone, annonces dans Brouillons.

    partiel : accepter une copie à laquelle il manquait déjà des fichiers le jour où elle a été faite."""
    archive, vers = Path(archive), Path(vers)
    if vers.exists():
        raise FileExistsError(f"Le dossier existe déjà, choisis un nouveau nom : {vers}")
    manifeste = verifier(archive)
    if (absents := manifeste.get("manquants")) and not partiel:
        raise Abimee(f"Copie incomplète, {len(absents)} élément(s) manquant(s) ce jour-là : {', '.join(absents[:5])}. "
                     "Choisis une autre copie, ou ajoute le mot partiel à la fin pour reprendre le reste")
    vers.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=vers.parent, prefix="restauration-") as tmp:
        travail = Path(tmp) / "projet"
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                nom = _chemin_sur(info.filename)
                if info.is_dir() or info.filename == MANIFESTE:
                    continue
                cible = travail / nom if nom.parts[0] == "Brouillons" else travail / "chasseur-iphone" / nom
                cible.parent.mkdir(parents=True, exist_ok=True)
                cible.write_bytes(z.read(info))
        for nom, f in manifeste["fichiers"].items():
            if "photo" in f:
                contenu = (DOSSIER / "photos" / Path(f["photo"]).name).read_bytes()
                if hashlib.sha256(contenu).hexdigest() != Path(f["photo"]).stem:
                    raise Abimee(f"Photo abîmée : {nom}")
                cible = travail / "Brouillons" / _chemin_sur(nom)
                cible.parent.mkdir(parents=True, exist_ok=True)
                cible.write_bytes(contenu)
        travail.rename(vers)
    return vers


def derniere() -> Path:
    copies = _copies()
    if not copies:
        raise FileNotFoundError("Aucune sauvegarde trouvée")
    return copies[-1]


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    try:
        if sys.argv[1:2] == ["restaurer"] and (len(sys.argv) == 4 or sys.argv[4:] == ["partiel"]):
            source = derniere() if sys.argv[2] == "derniere" else Path(sys.argv[2])
            print("Copie recréée dans", restaurer(source, Path(sys.argv[3]), len(sys.argv) == 5))
            print("Les codes secrets n'y sont pas : copie config.toml et autobuy_extension/config.js depuis l'ancien dossier.")
        elif sys.argv[1:2] == ["restaurer"]:
            sys.exit('Écris : python sauvegarde.py restaurer derniere "dossier nouveau"')
        else:
            c = sauvegarder(" ".join(sys.argv[1:]))
            print(c.name, f"{c.stat().st_size / 1e6:.1f} Mo")
    except (OSError, Abimee, sqlite3.Error) as e:
        sys.exit(f"Échec, rien n'a été remplacé : {e}")
