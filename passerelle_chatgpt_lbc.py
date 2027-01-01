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
from pathlib import Path

import chatgpt_lbc
import import_lbc
from securite_discord import cfg_pour_garde, est_proprietaire_discord

LOG = logging.getLogger("resell.passerelle_chatgpt_lbc")

DOSSIER_INBOX_NOM = "inbox_chatgpt_lbc"
EXTENSIONS_AUTORISEES = {".json", ".txt", ".md"}
SALONS_AUTORISES = {"veille-chatgpt-lbc", "veille-leboncoin", "chatgpt-lbc"}
MAX_FICHIERS_PAR_PASSE = 20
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
    bilan = chatgpt_lbc.importer_depuis_texte(root, cfg, contenu)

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
        dest.with_suffix(dest.suffix + ".raison.txt").write_text(str(raison)[:500], encoding="utf-8")
    return dest


def importer_dossier_chatgpt(root, cfg, dossier=None, *, reessayer_io=False) -> list[tuple[str, dict]]:
    """Importe les fichiers .json/.txt/.md déposés dans inbox_chatgpt_lbc/ vers le CRM."""
    inbox = Path(dossier) if dossier is not None else (Path(root) / DOSSIER_INBOX_NOM)
    if not inbox.exists():
        return []
    fichiers = sorted(
        p for p in inbox.iterdir()
        if p.is_file() and p.suffix.lower() in EXTENSIONS_AUTORISEES
    )[:MAX_FICHIERS_PAR_PASSE]
    resultats = []
    for fichier in fichiers:
        try:
            if fichier.stat().st_size > chatgpt_lbc.MAX_OCTETS:
                _archiver_fichier(fichier, inbox / "rejets", "Fichier trop volumineux (> 512 Ko)")
                resultats.append((fichier.name, {"ok": False, "rejets": 1}))
                continue
            texte = fichier.read_text(encoding="utf-8-sig")
            if reessayer_io:
                bilan = chatgpt_lbc.importer_depuis_texte(root, cfg, texte, reessayer_io=True)
            else:
                bilan = chatgpt_lbc.importer_depuis_texte(root, cfg, texte)
            if bilan.get("erreurs"):
                LOG.warning("Import fichier ChatGPT %s : %s rejet(s)", fichier.name, len(bilan["erreurs"]))
            if bilan.get("details") or not bilan.get("erreurs"):
                _archiver_fichier(fichier, inbox / "traites")
            else:
                raison = "; ".join(str(e.get("raison", "invalide")) for e in bilan["erreurs"][:3])
                _archiver_fichier(fichier, inbox / "rejets", raison)
            resultats.append((fichier.name, bilan))
        except Exception as exc:
            LOG.warning("Import fichier ChatGPT %s échoué (%s)", fichier.name, type(exc).__name__)
            if reessayer_io and isinstance(exc, (OSError, sqlite3.Error)):
                raise
            try:
                _archiver_fichier(fichier, inbox / "rejets", f"erreur {type(exc).__name__}")
            except OSError:
                pass
            resultats.append((fichier.name, {"ok": False, "rejets": 1}))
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
