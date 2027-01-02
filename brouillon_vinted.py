"""Remplit le formulaire de vente Vinted dans l'Edge du projet, sur clic explicite.

Le programme écrit le titre, la description et le prix, puis joint les photos.
Il ne clique sur RIEN : ni « Enregistrer le brouillon », ni « Ajouter ». C'est
l'utilisateur qui relit, complète et valide. Connexion ou captcha : il attend,
sans rien contourner, et Edge n'est pas maquillé en navigateur ordinaire.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from edge_projet import PROFIL
from studio_revente import _id_ok, dossier_brouillon, ecrire_json, lire_brouillon, lire_json, preparer_brouillon_edge

URL = "https://www.vinted.fr/items/new"
ATTENTE_S = 15 * 60
EN_COURS = ("ouverture", "attente", "pret")
FERMER = "Ferme cette fenêtre Edge avant de lancer l'autobuy : ils partagent la même session."
_processus = None

# Le formulaire de Vinted peut changer : plusieurs pistes, et sinon « à remplir à la main ».
CHAMPS = {
    "titre": ('input[name="title"]', 'input#title', r"^\s*titre"),
    "description": ('textarea[name="description"]', 'textarea#description', r"^\s*(?:décris|description)"),
    "prix": ('input[name="price"]', 'input#price', r"^\s*prix"),
}


def noter(root, ident, etat, message, **infos):
    try:
        dossier = dossier_brouillon(root, ident)
        if dossier.is_dir():
            ecrire_json(dossier / "edge.json", dict(infos, etat=etat, message=message, ts=time.time()))
    except OSError:
        pass  # brouillon supprimé entre-temps
    return etat


def _actif():
    return _processus is not None and _processus.poll() is None


def etat(root, ident):
    """Dernier état connu pour le tableau, ou None si Edge n'a jamais été ouvert."""
    try:
        data = lire_json(dossier_brouillon(root, ident) / "edge.json")
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    if data.get("etat") in EN_COURS and not _actif():
        return dict(data, etat="ferme", message="Fenêtre Edge fermée. Rien n'a été publié par le bot.")
    return data


def profil_occupe(profil=PROFIL):
    """Edge garde `lockfile` verrouillé tant que ce profil est ouvert."""
    try:
        with open(Path(profil) / "lockfile", "r+b"):
            return False
    except FileNotFoundError:
        return False
    except OSError:
        return True


def lancer(root, ident, *, action_explicite=False):
    """Ouvre la fenêtre dans un autre processus : le tableau et le bot n'attendent pas."""
    global _processus
    if action_explicite is not True:
        raise ValueError("Action explicite requise pour le mode Edge.")
    ident = _id_ok(ident)
    lire_brouillon(root, ident)
    if _actif() or profil_occupe():
        raise ValueError("L'Edge du projet est déjà ouvert (autobuy ou autre brouillon). Ferme-le puis réessaie.")
    noter(root, ident, "ouverture", "Ouverture d'Edge…")
    _processus = subprocess.Popen(
        [sys.executable, "-X", "utf8", str(Path(__file__).resolve()), ident, "--root", str(Path(root).resolve())],
        cwd=str(Path(__file__).resolve().parent),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return etat(root, ident)


async def _champ(page, nom):
    css_nom, css_id, libelle = CHAMPS[nom]
    for piste in (
        page.locator(css_nom),
        page.locator(css_id),
        page.get_by_label(re.compile(libelle, re.I)),
    ):
        if await piste.count() == 1 and await piste.is_visible() and await piste.is_editable():
            return piste
    return None


def _formulaire(url):
    u = urlsplit(url)
    return u.scheme == "https" and u.hostname == "www.vinted.fr" and u.path.rstrip("/") == "/items/new"


async def remplir(page, brouillon, dossier):
    """Écrit dans les champs vides et relit. Aucun clic, aucune touche Entrée."""
    champs = preparer_brouillon_edge(brouillon, action_explicite=True)
    valeurs = dict(
        titre=str(champs["titre"] or ""),
        description=str(champs["description"] or ""),
        prix=f"{float(champs['prix'] or 0):.2f}".replace(".", ","),
    )
    remplis, a_la_main = [], []
    photos = [dossier / Path(str(p.get("fichier") or "x")).name for p in brouillon.get("photos") or []]
    photos = [p for p in photos if p.is_file()]
    if photos:
        try:
            entree = page.locator('input[type="file"]').first
            multiple = await entree.evaluate("e => e.multiple", timeout=5000)
            envoi = photos if multiple else photos[:1]
            await entree.set_input_files([str(p) for p in envoi], timeout=30000)
            remplis.append(f"{len(envoi)} photo(s)")
            if len(envoi) < len(photos):
                a_la_main.append(f"{len(photos) - len(envoi)} photo(s) restante(s), dans {dossier}")
        except Exception:
            a_la_main.append(f"photos, dans {dossier}")
    else:
        a_la_main.append("photos (aucune dans le brouillon)")
    for nom, valeur in valeurs.items():
        try:
            champ = await _champ(page, nom)
            if champ is None or (nom == "prix" and valeur == "0,00"):
                a_la_main.append(nom)
            elif (await champ.input_value()).strip():
                a_la_main.append(f"{nom} (déjà rempli, pas remplacé)")
            else:
                await champ.fill(valeur, timeout=5000)
                relu = await champ.input_value()
                attendu, lu = (re.sub(r"\D", "", v) if nom == "prix" else " ".join(v.split()) for v in (valeur, relu))
                (remplis if lu and attendu.startswith(lu) else a_la_main).append(nom)
        except Exception:
            a_la_main.append(nom)
    return remplis, a_la_main + ["catégorie, marque et état"]


async def _obstacle(page):
    from achat import ALERTE_CAPTCHA

    try:
        if await page.evaluate(ALERTE_CAPTCHA):
            return "Vinted demande une vérification. Fais-la toi-même dans la fenêtre Edge."
    except Exception:
        pass
    return "Connecte-toi à Vinted dans la fenêtre Edge, puis ouvre « Vends tes articles »."


async def executer(root, ident, *, profil=PROFIL, headless=False, preparer=None, attente=ATTENTE_S, pas=1.0):
    from playwright.async_api import async_playwright

    import acces_vinted

    root = Path(root)
    # Relu au démarrage : une modification entre le clic et l'ouverture ne doit pas partir.
    brouillon = lire_brouillon(root, ident)
    dossier = dossier_brouillon(root, ident)
    if profil_occupe(profil):
        return noter(root, ident, "erreur", "L'Edge du projet est déjà ouvert. Ferme-le puis réessaie.")
    Path(profil).mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        ctx = None
        try:
            with acces_vinted.essayer(root) as libre:
                if not libre:
                    return noter(root, ident, "erreur", "Un autre accès Vinted est en cours. Réessaie dans un instant.")
                ctx, ferme, pret = await _preparer_sous_verrou(
                    pw, root, ident, brouillon, dossier, profil, headless, preparer, attente, pas
                )
            if not pret:
                # noter() renvoie l'état, comme avant : les appelants attendent « erreur » ou « ferme ».
                fiche = lire_json(dossier / "edge.json") if (dossier / "edge.json").is_file() else {}
                return fiche.get("etat") if isinstance(fiche, dict) else None
            # Le verrou est rendu : la recherche peut reprendre pendant la relecture.
            await ferme.wait()
            return noter(root, ident, "ferme", "Fenêtre Edge fermée. Rien n'a été publié par le bot.")
        finally:
            if ctx is not None:
                try:
                    await ctx.close()
                except Exception:
                    pass


async def _preparer_sous_verrou(pw, root, ident, brouillon, dossier, profil, headless, preparer, attente, pas):
    try:
        ctx = await pw.chromium.launch_persistent_context(
            str(profil), channel="msedge", headless=headless, locale="fr-FR", viewport=None,
            args=["--no-first-run", "--no-default-browser-check", "--start-maximized"],
        )
    except Exception:
        noter(root, ident, "erreur", "Edge ne s'est pas ouvert. Ferme l'Edge du projet puis réessaie.")
        return None, None, False
    ferme = asyncio.Event()
    ctx.on("close", lambda *_: ferme.set())
    try:
        if preparer:
            await preparer(ctx)
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        try:
            await page.goto(URL, wait_until="domcontentloaded", timeout=30000)
        except Exception:
            if not ferme.is_set():
                noter(root, ident, "erreur", "Vinted ne répond pas. Réessaie plus tard.")
                return ctx, ferme, False
        fin, dit = time.monotonic() + attente, None
        formulaire = None
        while formulaire is None and not ferme.is_set() and time.monotonic() < fin:
            for p in ctx.pages:
                try:
                    if _formulaire(p.url) and await _champ(p, "titre"):
                        formulaire = p
                        break
                except Exception:
                    continue  # page en train de changer
            if formulaire is None:
                await asyncio.sleep(pas)
                message = await _obstacle(ctx.pages[-1]) if ctx.pages and not ferme.is_set() else dit
                if message and message != dit:
                    dit = message
                    noter(root, ident, "attente", message)
        if formulaire is None:
            if ferme.is_set():
                noter(root, ident, "ferme", "Fenêtre Edge fermée avant le remplissage.")
            else:
                noter(root, ident, "erreur", "Formulaire de vente introuvable. Copie le texte à la main.")
            return ctx, ferme, False
        remplis, a_la_main = await remplir(formulaire, brouillon, dossier)
        noter(
            root, ident, "pret",
            "Formulaire préparé dans Edge. Relis tout, puis clique toi-même sur « Enregistrer le brouillon ». " + FERMER,
            remplis=remplis, a_la_main=a_la_main,
        )
        return ctx, ferme, True
    except Exception:
        try:
            await ctx.close()
        except Exception:
            pass
        raise


def main(argv=None):
    p = argparse.ArgumentParser(description="Prépare un brouillon dans le formulaire Vinted. Ne publie jamais.")
    p.add_argument("ident")
    p.add_argument("--root", default=os.getcwd())
    a = p.parse_args(argv)
    try:
        asyncio.run(executer(a.root, a.ident))
    except Exception as exc:
        noter(a.root, a.ident, "erreur", f"Edge s'est arrêté ({type(exc).__name__}). Rien n'a été publié.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
