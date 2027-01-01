"""Essai réel du scraper Vinted, sans bot, sans CRM et sans achat possible.

    python essai_vinted.py                 deux recherches (iPhone puis RAM), 20 pages au plus
    python essai_vinted.py --passes 4      jusqu'à 5 recherches

Tout est écrit dans un dossier temporaire neuf : ni Discord, ni base du CRM, ni
réglages en service. Les pages sont lues dans Edge-Recherche, comme en service, au
même rythme. Au premier blocage ou compte connecté, l'essai s'arrête : aucun nouvel
essai, aucun contournement. Le bilan ne montre ni vendeur ni lien.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

import scraper_vinted as V
import vinted_searcher as vs
from searcher import config, database, scan

PASSES_MAX = 5
# Champs attendus dans une fiche bien lue : un taux bas montre que la page Vinted a changé.
CHAMPS = ("description", "photos", "vendeur", "avis_vendeur", "note_vendeur")


def reglages(root):
    """Réglages du projet, avec tout achat et tout appel extérieur coupés."""
    return dict(config(), _root=str(root), source_annonces="vinted", niches_actives=["ddr5", "iphone"],
                dry_run=True, autorisation_plateforme=False, autocop=False, leboncoin_actif=False, ia_active=False)


def retenue(x):
    """L'annonce serait signalée : aucun motif de refus, et rentabilité confirmée pour un iPhone."""
    if x.get("motif") or x.get("disponible") is not True:
        return False
    return x.get("niche") != "iphone" or (x.get("rentabilite") or {}).get("statut") == "confirmee"


def _raison(x):
    motifs = (x.get("rentabilite") or {}).get("motifs") or []
    return x.get("motif") or (motifs[0] if motifs else "") or "à revoir à la main"


def resumer(root, passes):
    """Bilan en texte : lecture des pages, champs remplis, puis décision pour chaque annonce."""
    fiches = [json.loads(f.read_text(encoding="utf-8")) for f in sorted((Path(root) / "entree").glob("*.traite"))]
    with database(root) as db:
        annonces = [json.loads(data) for (data,) in db.execute("SELECT data FROM events ORDER BY id")]
    lignes = []
    for texte, b in passes:
        lignes.append(f"Recherche « {texte} » : {b['catalogue']} annonces au catalogue, {b['depots']} fiches lues, "
                      f"{b['ecartees']} écartées, {b['reportees']} pour plus tard")
    rejets = len(list((Path(root) / "entree").glob("*.erreur")))
    lignes.append(f"Fiches analysées : {len(annonces)}" + (f", {rejets} refusées à l'import" if rejets else ""))
    if fiches:
        lignes.append("Champs lus : " + ", ".join(
            f"{c} {sum(f.get(c) not in (None, '', []) for f in fiches)}/{len(fiches)}" for c in CHAMPS))
    for x in annonces:
        detail = "RETENUE" if retenue(x) else _raison(x)
        lignes.append(f"- {x['prix'] / 100:.2f} € · {' '.join(str(x['titre']).split())[:70]} · {detail}")
    return "\n".join(lignes)


def essayer(root, passes=2, page=None):
    """Lance l'essai. Renvoie (code de sortie, bilan)."""
    root = Path(root)
    cfg = reglages(root)
    vs._ALERTE["root"] = root  # une alerte de blocage reste dans ce dossier
    vs.verifier_isolation_profils()
    nav, etat, faites, souci = V.Navigateur(), V.lire_etat(root), [], ""
    try:
        page = page or nav.ouvrir()
        for numero in range(max(1, min(passes, PASSES_MAX))):
            if numero:
                vs._pause(root, vs.intervalle_effectif(cfg))
            avant = dict(etat["vues"])
            bilan = V.une_passe(root, cfg, page, etat)
            if bilan is None:  # passe interrompue
                break
            texte = next(t for t, ts in etat["vues"].items() if avant.get(t) != ts)
            faites.append((texte, bilan))
    except vs.BlocageVinted as exc:
        souci = f"ARRÊT : Vinted bloque ou demande une vérification ({exc}). Attends quelques heures."
    except Exception as exc:
        cause = (str(exc).splitlines() or [""])[0][:200]
        souci = f"ARRÊT : {type(exc).__name__} : {cause}"
        if page is None:
            souci += "\nEdge-Recherche est peut-être déjà ouvert par le bot."
    finally:
        nav.fermer()
    scan(root, cfg)
    texte = resumer(root, faites)
    return (1 if souci else 0), f"{texte}\n{souci}".strip()


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="Essai réel du scraper Vinted, sans achat")
    p.add_argument("--passes", type=int, default=2, help=f"nombre de recherches, {PASSES_MAX} au plus")
    args = p.parse_args(argv)
    root = Path(tempfile.mkdtemp(prefix="essai-vinted-"))
    code, bilan = essayer(root, args.passes)
    print(bilan)
    print(f"Détails : {root}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
