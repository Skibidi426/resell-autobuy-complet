"""Sauvegarde atomique et vérifiée du CRM local.

Copie à chaud de ``crm.sqlite`` via ``sqlite3.Connection.backup()``,
fichiers JSON métier non sensibles, manifeste SHA-256, rotation des
snapshots. N'inclut jamais ``config.toml``, ``.env``, jetons, clés API,
cookies ni profils Edge. Fuseau Europe/Paris avec repli Windows sans tzdata.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

from securite_vinted import FUSEAU

DOSSIER_DEFAUT = "sauvegardes"
GARDER_DEFAUT = 10
MANIFESTE = "manifest.json"
SQLITE_NOM = "crm.sqlite"
JOURNAL_CHECKOUTS = "journal_checkouts.jsonl"

# Fichiers métier autorisés (liste blanche). Tout le reste est ignoré.
FICHIERS_JSON_METIER = (
    "regles_autocop.json",
    "quota_autocop_jour.json",
    "suivi_colis.json",
    "stock_pieces.json",
    "dossiers_litige.json",
    "journal_checkout.json",
    "journal_checkouts.jsonl",
    "compteurs_regles.json",
    "sante_systeme.json",
    "regles_negociation.json",
    "file_publications.json",
)

# Relatifs supplémentaires (sous-dossiers métier déjà utilisés par le CRM).
RELATIFS_JSON_METIER = (
    Path("simulation") / "suivi_colis.json",
    Path("simulation") / "stock_pieces.json",
    Path("simulation") / "dossiers_litige.json",
    Path("local") / "suivi_colis.json",
    Path("local") / "stock_pieces.json",
    Path("local") / "dossiers_litige.json",
    Path("simulation") / "fiscalite.json",
    Path("simulation") / "objectifs_resell.json",
    Path("simulation") / "diagnostics_iphone.json",
    Path("simulation") / "temps_lots.json",
    Path("local") / "fiscalite.json",
    Path("local") / "objectifs_resell.json",
    Path("local") / "diagnostics_iphone.json",
    Path("local") / "temps_lots.json",
)

INTERDITS_NOMS = frozenset(
    {
        "config.toml",
        ".env",
        "comptes_vinted.json",
        "reglages.json",
    }
)
INTERDITS_SUFFIXES = (".env", ".key", ".pem", ".p12")
INTERDITS_JETONS = (
    "token",
    "secret",
    "cookie",
    "password",
    "passwd",
    "credential",
    "apikey",
    "api_key",
    "authorization",
)
INTERDITS_DOSSIERS = frozenset(
    {
        "edge",
        "chrome",
        "profils_edge",
        "edge-recherche",
        ".git",
        "sources",
        "__pycache__",
    }
)

_VERROU = threading.Lock()


def maintenant_paris(maintenant=None):
    if maintenant is None:
        return datetime.now(FUSEAU)
    if isinstance(maintenant, datetime):
        if maintenant.tzinfo is None:
            return maintenant.replace(tzinfo=FUSEAU)
        return maintenant.astimezone(FUSEAU)
    try:
        ts = float(maintenant)
    except (TypeError, ValueError):
        return datetime.now(FUSEAU)
    if ts > 1e12:
        ts = ts / 1000.0
    return datetime.fromtimestamp(ts, FUSEAU)


def _iso(maintenant=None):
    return maintenant_paris(maintenant).isoformat()


def sha256_fichier(chemin, blocs=1024 * 1024):
    digest = hashlib.sha256()
    with open(chemin, "rb") as fh:
        while True:
            bloc = fh.read(blocs)
            if not bloc:
                break
            digest.update(bloc)
    return digest.hexdigest()


def _entier(valeur, defaut=0):
    """int() tolérant : tout ce qui ne se convertit pas vaut ``defaut``."""
    try:
        return int(valeur)
    except (TypeError, ValueError, OverflowError):
        return defaut


def _garder_valide(valeur, defaut=GARDER_DEFAUT):
    """Nombre de snapshots à conserver : un entier de 1 à 100, jamais un booléen."""
    if valeur is None:
        return defaut
    message = "garder doit être un entier entre 1 et 100"
    if isinstance(valeur, bool) or not isinstance(valeur, (int, str)):
        raise ValueError(message)
    try:
        n = int(str(valeur).strip())
    except ValueError:
        raise ValueError(message) from None
    if not 1 <= n <= 100:
        raise ValueError(message)
    return n


def _nom_interdit(nom):
    brut = str(nom or "")
    base = Path(brut).name
    bas = base.lower()
    if bas in INTERDITS_NOMS or base in INTERDITS_NOMS:
        return True
    if bas.startswith(".env"):
        return True
    if any(bas.endswith(suf) for suf in INTERDITS_SUFFIXES):
        return True
    if any(jeton in bas for jeton in INTERDITS_JETONS):
        return True
    return False


def _dossier_interdit(chemin):
    for part in Path(chemin).parts:
        if part.lower() in INTERDITS_DOSSIERS:
            return True
        if part.lower().startswith("playwright_"):
            return True
    return False


def est_fichier_autorise(chemin, racine=None):
    """True uniquement pour un fichier métier non sensible de la liste blanche."""
    chemin = Path(chemin)
    if _nom_interdit(chemin.name) or _dossier_interdit(chemin):
        return False
    if racine is not None:
        try:
            relatif = chemin.resolve().relative_to(Path(racine).resolve())
        except (OSError, ValueError):
            return False
        if _dossier_interdit(relatif) or _nom_interdit(relatif.name):
            return False
        posix = relatif.as_posix()
        if posix == SQLITE_NOM:
            return True
        if relatif.name in FICHIERS_JSON_METIER and len(relatif.parts) == 1:
            return True
        if Path(posix) in RELATIFS_JSON_METIER or relatif in RELATIFS_JSON_METIER:
            return True
        return False
    if chemin.name == SQLITE_NOM:
        return True
    return chemin.name in FICHIERS_JSON_METIER


def dossier_sauvegardes(root=None, dest=None):
    if dest:
        return Path(dest)
    if root is None:
        return Path(DOSSIER_DEFAUT)
    return Path(root) / DOSSIER_DEFAUT


def _candidats_sources(root):
    root = Path(root)
    vus = []
    sqlite = root / SQLITE_NOM
    if sqlite.is_file():
        vus.append(sqlite)
    for nom in FICHIERS_JSON_METIER:
        cible = root / nom
        if cible.is_file():
            vus.append(cible)
    for relatif in RELATIFS_JSON_METIER:
        cible = root / relatif
        if cible.is_file():
            vus.append(cible)
    # Déduplique en conservant l'ordre.
    uniques = []
    deja = set()
    for chemin in vus:
        cle = str(chemin.resolve()) if chemin.exists() else str(chemin)
        if cle in deja:
            continue
        deja.add(cle)
        uniques.append(chemin)
    return uniques


def _fermer_sqlite(*connexions):
    for db in connexions:
        if db is None:
            continue
        try:
            db.close()
        except Exception:
            pass


def copier_sqlite_atomique(source, destination):
    """Copie à chaud via backup() puis PRAGMA integrity_check. Ferme tout."""
    source = Path(source)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp = destination.with_name(destination.name + ".tmp")
    if tmp.exists():
        tmp.unlink()
    src = dst = None
    try:
        src = sqlite3.connect(str(source), timeout=10)
        dst = sqlite3.connect(str(tmp), timeout=10)
        src.backup(dst)
        dst.commit()
        ligne = dst.execute("PRAGMA integrity_check").fetchone()
        resultat = (ligne[0] if ligne else "") or ""
        if str(resultat).lower() != "ok":
            raise ValueError(f"Intégrité SQLite refusée : {resultat}")
    finally:
        _fermer_sqlite(dst, src)
    os.replace(tmp, destination)
    # Recontrôle sur le fichier final, connexion refermée ensuite.
    verif = None
    try:
        verif = sqlite3.connect(str(destination), timeout=10)
        ligne = verif.execute("PRAGMA integrity_check").fetchone()
        resultat = (ligne[0] if ligne else "") or ""
        if str(resultat).lower() != "ok":
            raise ValueError(f"Intégrité SQLite refusée : {resultat}")
        return "ok"
    finally:
        _fermer_sqlite(verif)


def _copier_fichier(source, destination):
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp = destination.with_name(destination.name + ".tmp")
    shutil.copy2(source, tmp)
    os.replace(tmp, destination)


def _relatif_dans_snapshot(source, root):
    source = Path(source)
    root = Path(root)
    try:
        return source.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return Path(source.name)


def _entree_manifeste(chemin, relatif):
    chemin = Path(chemin)
    return dict(
        nom=Path(relatif).as_posix(),
        taille=int(chemin.stat().st_size),
        sha256=sha256_fichier(chemin),
    )


def _lister_snapshots(dossier):
    dossier = Path(dossier)
    if not dossier.is_dir():
        return []
    snaps = []
    for enfant in dossier.iterdir():
        if not enfant.is_dir():
            continue
        if enfant.name.startswith("."):
            continue
        if (enfant / MANIFESTE).is_file():
            snaps.append(enfant)
    snaps.sort(key=lambda p: p.name)
    return snaps


def rotation_snapshots(dossier, garder=GARDER_DEFAUT):
    garder = max(1, int(garder or GARDER_DEFAUT))
    snaps = _lister_snapshots(dossier)
    trop = snaps[:-garder] if len(snaps) > garder else []
    for ancien in trop:
        # Renommé d'abord : un listeur ne voit jamais un dossier à moitié effacé,
        # et Windows refuse le renommage si un fichier y est encore ouvert.
        poubelle = ancien.with_name(".suppr-" + ancien.name)
        shutil.rmtree(poubelle, ignore_errors=True)
        try:
            os.replace(ancien, poubelle)
        except OSError:
            continue
        shutil.rmtree(poubelle, ignore_errors=True)
    return _lister_snapshots(dossier)


def verifier_snapshot(chemin):
    """Recalcule les SHA-256 et relance PRAGMA integrity_check."""
    chemin = Path(chemin)
    manifeste_path = chemin / MANIFESTE if chemin.is_dir() else chemin
    if manifeste_path.name != MANIFESTE:
        manifeste_path = chemin / MANIFESTE
    base = manifeste_path.parent
    erreurs = []
    fichiers = []
    if not manifeste_path.is_file():
        return dict(ok=False, erreurs=["manifeste absent"], fichiers=[], sqlite="absent")
    try:
        manifeste = json.loads(manifeste_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return dict(ok=False, erreurs=["manifeste illisible"], fichiers=[], sqlite="absent")
    # Manifeste vide, liste absente ou d'un autre type : rien à vérifier.
    if not isinstance(manifeste, dict) or (
        "fichiers" in manifeste and not isinstance(manifeste["fichiers"], list)
    ):
        return dict(ok=False, erreurs=["manifeste invalide"], fichiers=[], sqlite="absent")
    entrees = manifeste.get("fichiers") or []
    sqlite_statut = "absent"
    for entree in entrees:
        if not isinstance(entree, dict):
            erreurs.append("entrée manifeste invalide")
            continue
        nom = str(entree.get("nom") or "")
        if not nom or ".." in Path(nom).parts or _nom_interdit(Path(nom).name):
            erreurs.append(f"fichier interdit ou invalide : {nom}")
            continue
        cible = base / nom
        if not cible.is_file():
            erreurs.append(f"fichier manquant : {nom}")
            continue
        taille = int(cible.stat().st_size)
        digest = sha256_fichier(cible)
        ok_taille = taille == _entier(entree.get("taille"), -1)
        ok_hash = digest == str(entree.get("sha256") or "")
        if not ok_taille:
            erreurs.append(f"taille divergente : {nom}")
        if not ok_hash:
            erreurs.append(f"SHA-256 divergent : {nom}")
        fichiers.append(
            dict(nom=nom, taille=taille, sha256=digest, ok=ok_taille and ok_hash)
        )
        if Path(nom).name == SQLITE_NOM:
            db = None
            try:
                db = sqlite3.connect(str(cible), timeout=10)
                ligne = db.execute("PRAGMA integrity_check").fetchone()
                sqlite_statut = (ligne[0] if ligne else "") or "erreur"
            except sqlite3.Error as exc:
                sqlite_statut = f"erreur:{type(exc).__name__}"
            finally:
                _fermer_sqlite(db)
            if str(sqlite_statut).lower() != "ok":
                erreurs.append(f"PRAGMA integrity_check : {sqlite_statut}")
    # Un manifeste doit décrire quelque chose, et décrire exactement le dossier.
    if not fichiers:
        erreurs.append("manifeste sans fichiers")
    if _entier(manifeste.get("nb_fichiers"), -1) != len(fichiers):
        erreurs.append("nb_fichiers divergent du nombre de fichiers décrits")
    listes = {f["nom"] for f in fichiers}
    # Aucun secret ne doit apparaître dans le snapshot, aucun fichier ne doit
    # s'y glisser hors manifeste (annexes SQLite de session exceptées).
    for interdit in base.rglob("*"):
        if not interdit.is_file():
            continue
        if interdit.name == MANIFESTE:
            continue
        if _nom_interdit(interdit.name) or _dossier_interdit(interdit):
            erreurs.append(f"fichier sensible présent : {interdit.name}")
            continue
        relatif = interdit.relative_to(base).as_posix()
        if not interdit.name.lower().endswith(("-wal", "-shm", "-journal")) and relatif not in listes:
            erreurs.append(f"fichier hors manifeste : {relatif}")
    ok = not erreurs
    return dict(
        ok=ok,
        erreurs=erreurs,
        fichiers=fichiers,
        sqlite=sqlite_statut,
        horodatage=manifeste.get("horodatage") or "",
        fuseau=manifeste.get("fuseau") or "Europe/Paris",
        taille_totale=_entier(manifeste.get("taille_totale")),
        dossier=str(base),
        manifeste=manifeste,
    )


def creer_snapshot(
    root,
    dest=None,
    garder=GARDER_DEFAUT,
    maintenant=None,
    sources=None,
):
    """Crée un snapshot vérifié, puis applique la rotation."""
    root = Path(root)
    garder = _garder_valide(garder)
    dest_dir = dossier_sauvegardes(root, dest)
    dest_dir.mkdir(parents=True, exist_ok=True)
    quand = maintenant_paris(maintenant)
    stamp = quand.strftime("%Y%m%d-%H%M%S")
    nom = f"snapshot-{stamp}"
    final = dest_dir / nom
    suffixe = 1
    while final.exists():
        suffixe += 1
        final = dest_dir / f"{nom}-{suffixe}"
    tmp = dest_dir / f".tmp-{final.name}"
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    fichiers_src = list(sources) if sources is not None else _candidats_sources(root)
    copies = []
    sqlite_statut = "absent"
    try:
        for source in fichiers_src:
            source = Path(source)
            if not source.is_file():
                continue
            if not est_fichier_autorise(source, racine=root) and sources is None:
                continue
            if _nom_interdit(source.name) or _dossier_interdit(source):
                continue
            relatif = _relatif_dans_snapshot(source, root)
            if _nom_interdit(relatif.name) or ".." in relatif.parts:
                continue
            cible = tmp / relatif
            if source.name == SQLITE_NOM or source.suffix.lower() == ".sqlite":
                sqlite_statut = copier_sqlite_atomique(source, cible)
            elif source.name == JOURNAL_CHECKOUTS:
                # Le moteur peut ajouter une ligne pendant la copie : on ne garde
                # que les lignes complètes, la source n'est jamais modifiée.
                from lecture_checkouts import copier_lignes_completes

                copier_lignes_completes(source, cible)
            else:
                _copier_fichier(source, cible)
            copies.append((cible, relatif))
        if not copies:
            raise ValueError("Rien à sauvegarder : aucun fichier métier trouvé")
        entrees = [_entree_manifeste(chemin, relatif) for chemin, relatif in copies]
        taille_totale = sum(int(e["taille"]) for e in entrees)
        manifeste = dict(
            horodatage=_iso(quand),
            fuseau="Europe/Paris",
            sqlite_integrity=sqlite_statut,
            fichiers=entrees,
            taille_totale=taille_totale,
            nb_fichiers=len(entrees),
            exclus=[
                "config.toml",
                ".env",
                "tokens",
                "cles_api",
                "cookies",
                "profils_edge",
            ],
        )
        (tmp / MANIFESTE).write_text(
            json.dumps(manifeste, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(tmp, final)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        if final.exists() and not (final / MANIFESTE).is_file():
            shutil.rmtree(final, ignore_errors=True)
        raise
    controle = verifier_snapshot(final)
    if not controle.get("ok"):
        shutil.rmtree(final, ignore_errors=True)
        raise ValueError(
            "Snapshot refusé : " + "; ".join(controle.get("erreurs") or ["intégrité"])
        )
    restants = rotation_snapshots(dest_dir, garder=garder)
    return dict(
        ok=True,
        dossier=str(final),
        nom=final.name,
        horodatage=manifeste["horodatage"],
        fuseau="Europe/Paris",
        fichiers=entrees,
        nb_fichiers=len(entrees),
        taille_totale=taille_totale,
        sqlite_integrity=sqlite_statut,
        empreinte_sha256=empreinte_manifeste(final),
        integrite=controle,
        snapshots_conserves=len(restants),
        garder=int(garder or GARDER_DEFAUT),
        manifeste=manifeste,
    )


def empreinte_manifeste(chemin):
    """SHA-256 du manifeste : empreinte unique du snapshot (il liste chaque hash)."""
    cible = Path(chemin) / MANIFESTE
    try:
        return sha256_fichier(cible) if cible.is_file() else ""
    except OSError:
        return ""


def lister_backups(root=None, dest=None, verifier=True):
    dest_dir = dossier_sauvegardes(root, dest)
    snaps = []
    for chemin in reversed(_lister_snapshots(dest_dir)):
        fiche = dict(nom=chemin.name, dossier=str(chemin))
        manifeste_path = chemin / MANIFESTE
        try:
            manifeste = json.loads(manifeste_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            manifeste = {}
        if not isinstance(manifeste, dict):
            manifeste = {}
        fiche["horodatage"] = manifeste.get("horodatage") or ""
        fiche["taille_totale"] = _entier(manifeste.get("taille_totale"))
        fiche["nb_fichiers"] = _entier(manifeste.get("nb_fichiers"))
        fiche["fuseau"] = manifeste.get("fuseau") or "Europe/Paris"
        fiche["empreinte_sha256"] = empreinte_manifeste(chemin)
        if verifier:
            controle = verifier_snapshot(chemin)
            fiche["integrite_ok"] = bool(controle.get("ok"))
            fiche["sqlite"] = controle.get("sqlite")
            fiche["erreurs"] = list(controle.get("erreurs") or [])
        snaps.append(fiche)
    return dict(
        ok=True,
        snapshots=snaps,
        nb=len(snaps),
        dossier=str(dest_dir),
        fuseau="Europe/Paris",
    )


def payload_backups(root, cfg=None, dest=None):
    cfg = cfg or {}
    with _VERROU:
        payload = lister_backups(root, dest=dest, verifier=True)
    if root is not None:
        from lecture_checkouts import resume_journal

        # État du journal à sauvegarder, lu sans rien créer.
        payload["journal_checkouts"] = resume_journal(root)
    payload["dry_run"] = bool(cfg.get("dry_run", True))
    payload["source_annonces"] = str(cfg.get("source_annonces", "dossier"))
    payload["autocop"] = bool(cfg.get("autocop", False))
    return payload


def payload_creer_backup(root, cfg=None, dest=None, garder=GARDER_DEFAUT, data=None):
    cfg = cfg or {}
    data = data if isinstance(data, dict) else {}
    with _VERROU:
        snap = creer_snapshot(root, dest=dest, garder=_garder_valide(data.get("garder", garder)))
    snap["dry_run"] = bool(cfg.get("dry_run", True))
    snap["source_annonces"] = str(cfg.get("source_annonces", "dossier"))
    snap["autocop"] = bool(cfg.get("autocop", False))
    return snap
