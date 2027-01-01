"""Passerelle automatique ChatGPT Plus (tâche planifiée) -> CRM Resell + Discord.

Trois points d'entrée automatiques côté PC (zéro secret, zéro autobuy Leboncoin) :
1. Réception Discord propriétaire uniquement (MP au bot ou salon dédié) : texte collé ou pièce jointe .json/.txt/.md.
2. Dossier surveillé inbox_chatgpt_lbc/ : tout fichier .json/.txt/.md déposé (ex. via règle e-mail / raccourci) est importé puis archivé.
3. Import direct depuis l'onglet CRM « Veille Leboncoin & Import ChatGPT ».
"""
from __future__ import annotations

import logging
import re
import shutil
import sqlite3
import time
from datetime import datetime
from pathlib import Path

import chatgpt_lbc
import import_lbc
from fichiers import ecrire_json, lire_json
from securite_discord import cfg_pour_garde, est_proprietaire_discord

LOG = logging.getLogger("resell.passerelle_chatgpt_lbc")

DOSSIER_INBOX_NOM = "inbox_chatgpt_lbc"
EXTENSIONS_AUTORISEES = {".json", ".txt", ".md"}
SALONS_AUTORISES = {"veille-chatgpt-lbc", "veille-leboncoin", "chatgpt-lbc"}
MAX_FICHIERS_PAR_PASSE = 20
FICHIER_ETAT_IMPORT = "chatgpt_lbc_imports_etat.json"
FICHIER_JOURNAL_IMPORT = "chatgpt_lbc_imports.log"
DELAI_REPRISE_BASE_S = 30.0
DELAI_REPRISE_MAX_S = 600.0
MAX_RAISON = 300
_RE_LIEN_LBC = re.compile(r"https?://(?:www\.)?leboncoin\.fr/(?:ad/)?[a-z0-9_-]+/[0-9]+", re.I)
_RE_PREFIXE = re.compile(r"^\s*(?:!lbc|/lbc)\b", re.I)


def est_message_chatgpt_lbc(texte: str) -> bool:
    """Détermine si un message texte contient un export ChatGPT × Leboncoin à importer."""
    if not isinstance(texte, str):
        return False
    brut = texte.strip()
    if not brut:
        return False
    if _RE_PREFIXE.match(brut):
        return True
    if _RE_LIEN_LBC.search(brut):
        return True
    bas = brut.lower()
    if '"annonces"' in bas and "leboncoin.fr" in bas:
        return True
    return False


def _nettoyer_prefixe(texte: str) -> str:
    return _RE_PREFIXE.sub("", texte, count=1).strip()


def chemin_etat_import(root) -> Path:
    return Path(root) / FICHIER_ETAT_IMPORT


def chemin_journal_import(root) -> Path:
    return Path(root) / FICHIER_JOURNAL_IMPORT


def _etat_import_vide() -> dict:
    return {
        "echecs_consecutifs": 0,
        "prochain_essai_ts": 0.0,
        "dernier_echec_ts": 0.0,
        "derniere_erreur": "",
        "dernier_succes_ts": 0.0,
        "fichiers": {},
    }


def lire_etat_import(root) -> dict:
    """Relit l'état persistant ; un fichier absent ou abîmé repart de zéro."""
    base = _etat_import_vide()
    try:
        data = lire_json(chemin_etat_import(root))
    except (OSError, TypeError, ValueError, RecursionError):
        return base
    if not isinstance(data, dict):
        return base
    try:
        base["echecs_consecutifs"] = max(0, int(data.get("echecs_consecutifs") or 0))
    except (TypeError, ValueError):
        base["echecs_consecutifs"] = 0
    for cle in ("prochain_essai_ts", "dernier_echec_ts", "dernier_succes_ts"):
        try:
            base[cle] = max(0.0, float(data.get(cle) or 0.0))
        except (TypeError, ValueError):
            base[cle] = 0.0
    base["derniere_erreur"] = str(data.get("derniere_erreur") or "")[:MAX_RAISON]
    fichiers = data.get("fichiers")
    if isinstance(fichiers, dict):
        propres = {}
        for nom, info in list(fichiers.items())[:200]:
            if not isinstance(nom, str) or not isinstance(info, dict):
                continue
            try:
                tentatives = max(0, int(info.get("tentatives") or 0))
                prochain = max(0.0, float(info.get("prochain_essai_ts") or 0.0))
            except (TypeError, ValueError):
                continue
            entree = {"tentatives": tentatives, "prochain_essai_ts": prochain}
            ids = info.get("ids_traites")
            if isinstance(ids, list):
                ids_propres = []
                for ident in ids[:200]:
                    valeur = str(ident).strip()
                    if valeur and valeur not in ids_propres:
                        ids_propres.append(valeur)
                if ids_propres:
                    entree["ids_traites"] = ids_propres
            propres[nom[:200]] = entree
        base["fichiers"] = propres
    return base


def _ecrire_etat_import(root, etat: dict) -> None:
    try:
        chemin = chemin_etat_import(root)
        chemin.parent.mkdir(parents=True, exist_ok=True)
        ecrire_json(chemin, etat, indent=2)
    except (OSError, TypeError, ValueError):
        LOG.warning("État import ChatGPT LBC non enregistré")


def _enregistrer_echec_etat(root, etat: dict, maintenant: float, raison: str,
                           transitoire=False) -> None:
    """Backoff global réservé aux erreurs globales (dossier, base SQLite)."""
    etat["echecs_consecutifs"] = int(etat.get("echecs_consecutifs") or 0) + 1
    etat["prochain_essai_ts"] = maintenant + delai_reprise_import(etat["echecs_consecutifs"] - 1)
    etat["dernier_echec_ts"] = maintenant
    etat["derniere_erreur"] = str(raison or "")[:MAX_RAISON]
    _ecrire_etat_import(root, etat)


def delai_reprise_import(tentatives, base=None, plafond=None) -> float:
    """Délai progressif (secondes) avant de retenter un import en échec."""
    base_s = DELAI_REPRISE_BASE_S if base is None else max(0.0, float(base))
    plafond_s = DELAI_REPRISE_MAX_S if plafond is None else max(0.0, float(plafond))
    n = min(max(0, int(tentatives or 0)), 30)
    try:
        valeur = base_s * (2 ** n)
    except OverflowError:
        valeur = plafond_s
    return round(min(plafond_s, valeur), 3)


def _journaliser_echec(root, source, raison, transitoire=False) -> None:
    """Trace chaque échec d'import dans un journal local et dans logging."""
    raison_propre = " ".join(str(raison or "inconnue").split())[:MAX_RAISON]
    nom = " ".join(Path(str(source or "inconnu")).name.split())[:120] or "inconnu"
    try:
        horodatage = datetime.now().astimezone().isoformat(timespec="seconds")
    except (OSError, ValueError):
        horodatage = time.strftime("%Y-%m-%dT%H:%M:%S")
    ligne = (
        f"{horodatage} | ECHEC | transitoire={'oui' if transitoire else 'non'} | "
        f"source={nom} | raison={raison_propre}\n"
    )
    try:
        chemin = chemin_journal_import(root)
        chemin.parent.mkdir(parents=True, exist_ok=True)
        with chemin.open("a", encoding="utf-8") as flux:
            flux.write(ligne)
    except OSError:
        pass
    LOG.warning(
        "Import ChatGPT LBC échoué : source=%s transitoire=%s raison=%s",
        nom, bool(transitoire), raison_propre,
    )


def _tracer_erreurs_bilan(root, source, bilan) -> None:
    if not isinstance(bilan, dict):
        return
    for erreur in bilan.get("erreurs") or []:
        if not isinstance(erreur, dict):
            _journaliser_echec(root, source, "rejet invalide")
            continue
        _journaliser_echec(
            root,
            source,
            erreur.get("raison") or "invalide",
            bool(erreur.get("transitoire")),
        )


def _construire_embed_pour_detail(root, detail: dict):
    """Construit l'embed Discord (ou dict si discord.py absent) pour une annonce importée."""
    item = import_lbc._dernier_item(root, detail["url"]) or {
        "niche": "iphone",
        "titre": detail.get("titre") or "Annonce Leboncoin",
        "prix": int(round(float(detail.get("prix_eur") or 0) * 100)),
        "url": detail["url"],
        "plateforme": "leboncoin",
        "source_collecte": "chatgpt_lbc",
    }
    item.setdefault("plateforme", "leboncoin")
    item.setdefault("source_collecte", "chatgpt_lbc")
    import embed_alerte_iphone

    try:
        return embed_alerte_iphone.embed(item, root)
    except ModuleNotFoundError as exc:
        if exc.name != "discord":
            raise
        return embed_alerte_iphone.construire(item, root=root)


def traiter_texte_vers_crm_et_embeds(root, cfg, texte: str) -> dict:
    """Importe le texte ChatGPT dans le CRM et prépare le résumé + embeds Discord pour les affaires rentables."""
    contenu = _nettoyer_prefixe(texte)
    try:
        bilan = chatgpt_lbc.importer_depuis_texte(root, cfg, contenu)
    except Exception as exc:
        _journaliser_echec(root, "message_discord", f"Erreur interne {type(exc).__name__}")
        raise
    _tracer_erreurs_bilan(root, "message_discord", bilan)

    embeds = []
    for detail in bilan.get("details") or []:
        if detail.get("resultat") not in ("nouvelle", "baisse"):
            continue
        if detail.get("statut") != "confirmee" and not detail.get("pepite"):
            continue
        try:
            embeds.append(_construire_embed_pour_detail(root, detail))
        except Exception as exc:
            LOG.warning("Embed ChatGPT LBC impossible (%s)", type(exc).__name__)

    resume = (
        f"📥 **Import ChatGPT × Leboncoin** — "
        f"{bilan.get('nouvelles', 0)} nouvelle(s), "
        f"{bilan.get('baisses', 0)} baisse(s), "
        f"{bilan.get('rentables', 0)} rentable(s), "
        f"{bilan.get('rejets', 0)} rejet(s). "
        f"*(Achat manuel uniquement · aucun autobuy Leboncoin)*"
    )
    return {"bilan": bilan, "resume_discord": resume, "embeds": embeds}


def _archiver_fichier(chemin: Path, dossier_cible: Path, raison: str | None = None) -> Path:
    dossier_cible.mkdir(parents=True, exist_ok=True)
    dest = dossier_cible / chemin.name
    if dest.exists():
        dest = dossier_cible / f"{chemin.stem}_{time.time_ns()}{chemin.suffix}"
    shutil.move(str(chemin), str(dest))
    if raison:
        try:
            dest.with_suffix(dest.suffix + ".raison.txt").write_text(str(raison)[:500], encoding="utf-8")
        except OSError:
            pass
    return dest


def _lire_texte_inbox(chemin: Path) -> str:
    return chemin.read_text(encoding="utf-8-sig")


def importer_dossier_chatgpt(root, cfg, dossier=None, *, reessayer_io=False,
                            maintenant=None) -> list[tuple[str, dict]]:
    """Importe les fichiers .json/.txt/.md de inbox_chatgpt_lbc/ vers le CRM.

    Chaque échec est journalisé dans ``chatgpt_lbc_imports.log``. Une erreur
    locale à un fichier (lecture/archivage) laisse ce fichier en place avec un
    délai progressif par fichier, sans bloquer les exports suivants. Les
    erreurs globales (inbox inaccessible, base SQLite) sont propagées quand
    ``reessayer_io=True`` pour que le watchdog redémarre avec son propre backoff.
    Un rejet définitif est archivé et journalisé sans délai de blocage.
    """
    root = Path(root)
    inbox = Path(dossier) if dossier is not None else (root / DOSSIER_INBOX_NOM)
    if not inbox.exists():
        return []
    maintenant = time.time() if maintenant is None else float(maintenant)
    etat = lire_etat_import(root)
    fichiers_etat = etat.get("fichiers")
    if not isinstance(fichiers_etat, dict):
        fichiers_etat = {}
        etat["fichiers"] = fichiers_etat
    if not reessayer_io and float(etat.get("prochain_essai_ts") or 0.0) > maintenant:
        return []
    try:
        candidats = sorted(
            p for p in inbox.iterdir()
            if p.is_file() and p.suffix.lower() in EXTENSIONS_AUTORISEES
        )
        fichiers = []
        for candidat in candidats:
            precedent = fichiers_etat.get(candidat.name)
            if isinstance(precedent, dict):
                try:
                    prochain = float(precedent.get("prochain_essai_ts") or 0.0)
                except (TypeError, ValueError):
                    prochain = 0.0
                if prochain > maintenant:
                    continue
            fichiers.append(candidat)
            if len(fichiers) >= MAX_FICHIERS_PAR_PASSE:
                break
    except OSError as exc:
        raison = f"Lecture du dossier impossible ({type(exc).__name__})"
        _journaliser_echec(root, inbox.name, raison, transitoire=True)
        _enregistrer_echec_etat(root, etat, maintenant, raison, True)
        if reessayer_io:
            raise
        return []

    resultats = []
    echec_global = None
    echec_definitif = None
    modifie = False
    source_courante = inbox.name

    def journaliser(raison, transitoire):
        raison_propre = " ".join(str(raison or "inconnue").split())[:MAX_RAISON]
        _journaliser_echec(root, source_courante, raison_propre, transitoire)
        return raison_propre

    def oublier_fichier(nom):
        nonlocal modifie
        if nom in fichiers_etat:
            fichiers_etat.pop(nom, None)
            modifie = True

    def noter_echec_local(nom, ids_traites=None):
        nonlocal modifie
        precedent = fichiers_etat.get(nom)
        precedent = precedent if isinstance(precedent, dict) else {}
        tentatives = int(precedent.get("tentatives") or 0) + 1
        entree = {
            "tentatives": tentatives,
            "prochain_essai_ts": maintenant + delai_reprise_import(tentatives - 1),
        }
        ids = []
        anciens = precedent.get("ids_traites") if isinstance(precedent.get("ids_traites"), list) else []
        for ident in list(anciens) + list(ids_traites or []):
            valeur = str(ident).strip()
            if valeur and valeur not in ids:
                ids.append(valeur)
        if ids:
            entree["ids_traites"] = ids
        fichiers_etat[nom] = entree
        modifie = True
        return entree

    def memoriser_ids_fichier(nom, ids_traites):
        nonlocal modifie
        precedent = fichiers_etat.get(nom)
        precedent = precedent if isinstance(precedent, dict) else {}
        ids = []
        anciens = precedent.get("ids_traites") if isinstance(precedent.get("ids_traites"), list) else []
        for ident in list(anciens) + list(ids_traites or []):
            valeur = str(ident).strip()
            if valeur and valeur not in ids:
                ids.append(valeur)
        if not ids:
            return
        fichiers_etat[nom] = {
            "tentatives": int(precedent.get("tentatives") or 0),
            "prochain_essai_ts": 0.0,
            "ids_traites": ids,
        }
        modifie = True

    def archiver(fichier, cible, raison=None):
        try:
            _archiver_fichier(fichier, cible, raison)
            return None
        except OSError as exc:
            return exc

    def echec_local(fichier, raison, transitoire, ids_traites=None):
        nonlocal modifie
        raison_propre = journaliser(raison, transitoire)
        entree = noter_echec_local(fichier.name, ids_traites=ids_traites)
        resultats.append((fichier.name, {
            "ok": False, "rejets": 0, "transitoire": True,
            "erreur": raison_propre, "prochain_essai_ts": entree["prochain_essai_ts"],
        }))
        modifie = True

    def rejet_definitif(fichier, raison):
        nonlocal echec_definitif, modifie
        raison_propre = " ".join(str(raison or "invalide").split())[:MAX_RAISON]
        echec_definitif = {"raison": raison_propre, "transitoire": False}
        oublier_fichier(fichier.name)
        modifie = True
        return raison_propre

    for fichier in fichiers:
        source_courante = fichier.name
        precedent = fichiers_etat.get(fichier.name)
        precedent = precedent if isinstance(precedent, dict) else {}
        try:
            prochain = float(precedent.get("prochain_essai_ts") or 0.0)
        except (TypeError, ValueError):
            prochain = 0.0
        if prochain > maintenant:
            continue
        ids_ignores = set()
        if isinstance(precedent.get("ids_traites"), list):
            ids_ignores = {str(x) for x in precedent["ids_traites"] if str(x).strip()}

        try:
            taille = fichier.stat().st_size
        except FileNotFoundError:
            oublier_fichier(fichier.name)
            continue
        except OSError as exc:
            echec_local(fichier, f"Stat fichier impossible ({type(exc).__name__})", True)
            continue

        if taille > chatgpt_lbc.MAX_OCTETS:
            raison = "Fichier trop volumineux (> 512 Ko)"
            exc_arch = archiver(fichier, inbox / "rejets", raison)
            if exc_arch is not None:
                echec_local(fichier, f"Archivage impossible ({type(exc_arch).__name__})", True)
            else:
                journaliser(raison, False)
                rejet_definitif(fichier, raison)
                resultats.append((fichier.name, {"ok": False, "rejets": 1, "raison": raison}))
            continue

        try:
            texte = _lire_texte_inbox(fichier)
        except UnicodeDecodeError:
            raison = "Encodage UTF-8 invalide"
            exc_arch = archiver(fichier, inbox / "rejets", raison)
            if exc_arch is not None:
                echec_local(fichier, f"Archivage impossible ({type(exc_arch).__name__})", True)
            else:
                journaliser(raison, False)
                rejet_definitif(fichier, raison)
                resultats.append((fichier.name, {"ok": False, "rejets": 1, "raison": raison}))
            continue
        except FileNotFoundError:
            oublier_fichier(fichier.name)
            continue
        except OSError as exc:
            # Erreur locale à ce fichier : backoff par fichier, jamais propager au watchdog.
            echec_local(fichier, f"Lecture impossible ({type(exc).__name__})", True)
            continue

        try:
            bilan = chatgpt_lbc.importer_depuis_texte(
                root, cfg, texte, reessayer_io=reessayer_io, ids_ignores=ids_ignores
            )
        except sqlite3.IntegrityError as exc:
            # Données invalides définitives : rejet du fichier, pas de redémarrage watchdog.
            raison = f"Import invalide ({type(exc).__name__})"
            exc_arch = archiver(fichier, inbox / "rejets", raison)
            if exc_arch is not None:
                echec_local(fichier, f"Archivage impossible ({type(exc_arch).__name__})", True)
            else:
                journaliser(raison, False)
                rejet_definitif(fichier, raison)
                resultats.append((fichier.name, {"ok": False, "rejets": 1, "raison": raison}))
            continue
        except (sqlite3.Error, OSError) as exc:
            # Erreur globale (base SQLite ou E/S interne) : le watchdog reprend la main.
            raison = journaliser(
                f"Import temporairement impossible ({type(exc).__name__}: {str(exc)[:120]})", True
            )
            ids = getattr(exc, "ids_traites", [])
            if ids:
                memoriser_ids_fichier(fichier.name, ids)
            _enregistrer_echec_etat(root, etat, maintenant, raison, True)
            if reessayer_io:
                raise
            echec_global = raison
            resultats.append((fichier.name, {
                "ok": False, "rejets": 0, "transitoire": True, "erreur": raison,
            }))
            break
        except Exception as exc:
            raison = f"Erreur interne {type(exc).__name__}"
            exc_arch = archiver(fichier, inbox / "rejets", raison)
            if exc_arch is not None:
                echec_local(fichier, f"Archivage impossible ({type(exc_arch).__name__})", True)
            else:
                journaliser(raison, False)
                rejet_definitif(fichier, raison)
                resultats.append((fichier.name, {"ok": False, "rejets": 1, "raison": raison}))
            continue

        erreurs_brutes = list(bilan.get("erreurs") or [])
        for erreur in erreurs_brutes:
            if isinstance(erreur, dict):
                journaliser(
                    erreur.get("raison") or "invalide", bool(erreur.get("transitoire"))
                )
            else:
                journaliser("rejet invalide", False)
        erreurs = [e for e in erreurs_brutes if isinstance(e, dict)]
        transitoires = [e for e in erreurs if e.get("transitoire")]
        permanentes = [e for e in erreurs if not e.get("transitoire")]
        details = list(bilan.get("details") or [])

        if transitoires:
            # Réimporter uniquement les annonces manquantes au prochain essai.
            nouveaux_ids = [
                str(detail.get("id")) for detail in details if detail.get("id") is not None
            ]
            raison = "; ".join(str(e.get("raison", "invalide")) for e in transitoires[:3])[:MAX_RAISON]
            entree = noter_echec_local(fichier.name, ids_traites=nouveaux_ids)
            resultat_lot = dict(bilan)
            resultat_lot.update({
                "ok": False, "transitoire": True, "erreur": raison,
                "rejets": len(permanentes), "prochain_essai_ts": entree["prochain_essai_ts"],
            })
            resultats.append((fichier.name, resultat_lot))
        elif details or not erreurs_brutes:
            exc_arch = archiver(fichier, inbox / "traites")
            if exc_arch is not None:
                ids_ok = [
                    str(detail.get("id")) for detail in details
                    if detail.get("id") is not None
                ]
                echec_local(
                    fichier, f"Archivage impossible ({type(exc_arch).__name__})",
                    True, ids_traites=ids_ok,
                )
                continue
            oublier_fichier(fichier.name)
            if erreurs_brutes:
                base = permanentes or erreurs
                rejet_definitif(fichier, base[0].get("raison") or "erreur partielle")
            resultats.append((fichier.name, bilan))
        else:
            raison = "; ".join(
                str(e.get("raison", "invalide")) for e in (permanentes or erreurs)[:3]
            )[:MAX_RAISON] or "rejet invalide"
            exc_arch = archiver(fichier, inbox / "rejets", raison)
            if exc_arch is not None:
                echec_local(fichier, f"Archivage impossible ({type(exc_arch).__name__})", True)
            else:
                rejet_definitif(fichier, raison)
                resultats.append((fichier.name, {"ok": False, "rejets": 1, "raison": raison}))

    if echec_global is None:
        if etat.get("echecs_consecutifs") or etat.get("prochain_essai_ts"):
            etat["echecs_consecutifs"] = 0
            etat["prochain_essai_ts"] = 0.0
            modifie = True
        succes = any(
            isinstance(resultat, dict)
            and (resultat.get("details") or (resultat.get("ok") and not resultat.get("rejets")))
            for _, resultat in resultats
        )
        if succes:
            etat["dernier_succes_ts"] = maintenant
            modifie = True
        if echec_definitif is not None:
            # Rejet définitif : tracé, mais aucun délai ne bloque les fichiers suivants.
            etat["dernier_echec_ts"] = maintenant
            etat["derniere_erreur"] = str(echec_definitif["raison"])[:MAX_RAISON]
            modifie = True
    if modifie or resultats:
        _ecrire_etat_import(root, etat)
    return resultats


def _canal_autorise(channel, proprietaire_id=None) -> bool:
    if channel is None:
        return False
    guild = getattr(channel, "guild", None)
    if guild is None:
        return True
    if proprietaire_id and getattr(guild, "owner_id", None) != proprietaire_id:
        return False
    nom = str(getattr(channel, "name", "") or "").strip().lower()
    return nom in SALONS_AUTORISES


async def gerer_message_discord(message, root, cfg) -> bool:
    """Traite un message Discord entrant du propriétaire contenant un export ChatGPT LBC.

    Retourne True si le message a été traité, False sinon. Fail-closed sur l'ID propriétaire.
    """
    auteur = getattr(message, "author", None)
    if auteur is None or getattr(auteur, "bot", False):
        return False
    proprietaire_id = (cfg or {}).get("proprietaire_id")
    if not est_proprietaire_discord(
        getattr(auteur, "id", None),
        cfg_pour_garde(cfg, proprietaire_id),
    ):
        return False
    if not _canal_autorise(getattr(message, "channel", None), proprietaire_id=proprietaire_id):
        return False

    morceaux = []
    total_octets = 0
    contenu = str(getattr(message, "content", "") or "").strip()
    if contenu:
        octets_contenu = len(contenu.encode("utf-8", errors="replace"))
        if octets_contenu > chatgpt_lbc.MAX_OCTETS:
            return False
        morceaux.append(contenu)
        total_octets += octets_contenu

    for att in list(getattr(message, "attachments", None) or [])[:3]:
        nom = str(getattr(att, "filename", "") or "")
        taille = int(getattr(att, "size", 0) or 0)
        if Path(nom).suffix.lower() not in EXTENSIONS_AUTORISEES:
            continue
        if taille > chatgpt_lbc.MAX_OCTETS or total_octets + taille > chatgpt_lbc.MAX_OCTETS:
            continue
        try:
            brut = await att.read()
            if len(brut) > chatgpt_lbc.MAX_OCTETS or total_octets + len(brut) > chatgpt_lbc.MAX_OCTETS:
                continue
            morceaux.append(brut.decode("utf-8-sig", errors="replace"))
            total_octets += len(brut)
        except Exception:
            continue

    texte = "\n".join(m for m in morceaux if m).strip()
    if len(texte.encode("utf-8", errors="replace")) > chatgpt_lbc.MAX_OCTETS:
        return False
    if not est_message_chatgpt_lbc(texte):
        return False

    res = traiter_texte_vers_crm_et_embeds(root, cfg, texte)
    await message.channel.send(res["resume_discord"])
    for emb in res["embeds"][:10]:
        await message.channel.send(embed=emb)
    return True


def installer_ecoute_discord(client, root, cfg) -> None:
    """Branche l'écoute on_message sur le client Discord en préservant tout gestionnaire existant."""
    ancien = getattr(client, "on_message", None)

    @client.event
    async def on_message(message):
        traite = False
        try:
            traite = await gerer_message_discord(message, root, cfg)
        except Exception as exc:
            LOG.warning("Passerelle Discord ChatGPT LBC : %s", type(exc).__name__)
        if not traite and callable(ancien):
            await ancien(message)
