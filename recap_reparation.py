"""Récapitulatif réparation : pépites récentes, état de l'atelier, clarté URSSAF.

Lecture seule sur les bases locales (ram.sqlite, crm.sqlite). Montants en
centimes entiers. Aucun achat, aucun appel réseau, aucun secret.
Fonctionne avant comme après l'arrivée de l'atelier (table pieces_posees,
colonnes etape / etape_at) : sans elles, on retombe sur les statuts.
"""
from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from crm import cout_net_cts

MENTION_URSSAF_ZERO = "Marge avant URSSAF (taux à 0 % — à configurer)"
MENTION_URSSAF_APRES = "Marge nette après cotisations URSSAF"
PLAFOND_PEPITE_CTS = 23000
BLOCAGE_S = 7 * 86400

ETAPES_ATELIER = (
    ("achete", "Acheté"),
    ("piece_commandee", "Pièce commandée"),
    ("en_reparation", "En réparation"),
    ("teste", "Testé"),
)
_AVANT_REPARATION = ("achete", "en_transit", "recu")


def mention_marge_urssaf(taux) -> str:
    """Libellé honnête de la marge selon le taux URSSAF configuré."""
    try:
        valeur = float(taux or 0)
    except (TypeError, ValueError):
        valeur = 0.0
    return MENTION_URSSAF_ZERO if valeur <= 0 else MENTION_URSSAF_APRES


def euros_cts(cts) -> str:
    """Formate des centimes entiers en euros : 12345 -> '123,45 €'."""
    if cts is None:
        return "—"
    n = int(cts)
    signe = "-" if n < 0 else ""
    n = abs(n)
    return f"{signe}{n // 100},{n % 100:02d} €"


def _ouvrir(chemin: Path):
    if not chemin.is_file():
        return None
    try:
        return sqlite3.connect(f"file:{chemin.as_posix()}?mode=ro", uri=True, timeout=5)
    except sqlite3.Error:
        return None


def _tables(db) -> set:
    return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _colonnes(db, table) -> set:
    return {r[1] for r in db.execute(f"PRAGMA table_info({table})")}


def _prix_cts(item: dict) -> int:
    brut = item.get("prix_annonce_cts")
    if brut in (None, ""):
        brut = item.get("prix")
    if isinstance(brut, bool) or brut is None:
        return 0
    if isinstance(brut, int):
        return max(0, brut)
    texte = str(brut).replace(",", ".").replace("€", "").strip()
    try:
        v = float(texte)
    except (TypeError, ValueError):
        return 0
    if v < 0 or v != v:
        return 0
    # Un texte décimal est en euros ; un entier écrit en texte est en centimes.
    return int(round(v * 100)) if "." in texte else int(round(v))


def _annonces_recentes(root: Path, depuis_ts, limite: int = 600) -> list:
    annonces = []
    db = _ouvrir(Path(root) / "ram.sqlite")
    if db is not None:
        with closing(db):
            try:
                if "events" in _tables(db):
                    if depuis_ts is None:
                        rows = db.execute(
                            "SELECT id, data, ts FROM events ORDER BY id DESC LIMIT ?", (limite,)
                        ).fetchall()
                    else:
                        rows = db.execute(
                            "SELECT id, data, ts FROM events WHERE ts >= ? ORDER BY id DESC LIMIT ?",
                            (float(depuis_ts), limite),
                        ).fetchall()
                    for ev_id, brut, ts in rows:
                        try:
                            item = json.loads(brut)
                        except (TypeError, ValueError):
                            continue
                        if isinstance(item, dict):
                            item = dict(item)
                            item["_ts"] = ts
                            annonces.append(item)
            except sqlite3.Error:
                pass
    db = _ouvrir(Path(root) / "crm.sqlite")
    if db is not None:
        with closing(db):
            try:
                if "flux_annonces" in _tables(db):
                    db.row_factory = sqlite3.Row
                    for row in db.execute(
                        "SELECT * FROM flux_annonces ORDER BY id DESC LIMIT ?", (limite,)
                    ):
                        item = dict(row)
                        ts = item.get("ts") or 0
                        if depuis_ts is not None and float(ts or 0) < float(depuis_ts):
                            continue
                        item["prix"] = item.get("prix_cts")
                        item["_ts"] = ts
                        annonces.append(item)
            except sqlite3.Error:
                pass
    return annonces


def pepites_reparation_recentes(
    root, *, depuis_ts=None, limite=5, plafond_total_cts=PLAFOND_PEPITE_CTS, cfg=None
) -> list:
    """Meilleures pépites réparation récentes, sous le budget tout compris, par marge décroissante."""
    from diagnostic_reparation import diagnostiquer_annonce_iphone

    if isinstance(cfg, dict) and cfg.get("budget_reparation_cts"):
        try:
            plafond_total_cts = int(cfg.get("budget_reparation_cts"))
        except (TypeError, ValueError):
            pass
    limite = max(1, min(5, int(limite or 5)))
    vus = set()
    pepites = []
    for item in _annonces_recentes(Path(root), depuis_ts):
        titre = str(item.get("titre") or "")
        niche = str(item.get("niche") or "").lower()
        if "iphone" not in titre.lower() and niche != "iphone":
            continue
        cle = str(item.get("url") or "").strip() or titre.strip().lower()
        if cle in vus:
            continue
        vus.add(cle)
        plateforme = "leboncoin" if "leboncoin" in str(item.get("url") or "").lower() else "vinted"
        try:
            diag = diagnostiquer_annonce_iphone(
                titre,
                str(item.get("description") or ""),
                _prix_cts(item),
                plateforme=plateforme,
                plafond_total_cts=plafond_total_cts,
            )
        except Exception:
            continue
        if not diag.get("est_pepite_reparation"):
            continue
        if int(diag.get("cout_total_estime_cts") or 0) > int(plafond_total_cts):
            continue
        pepites.append(
            dict(
                titre=titre[:120],
                modele=diag.get("modele") or "",
                pannes=list(diag.get("pannes_libelles") or []),
                prix_annonce_cts=int(diag.get("prix_annonce_cts") or 0),
                cout_pieces_estime_cts=int(diag.get("cout_pieces_estime_cts") or 0),
                cout_total_estime_cts=int(diag.get("cout_total_estime_cts") or 0),
                marge_nette_estimee_cts=int(diag.get("marge_nette_estimee_cts") or 0),
                score_confiance=int(diag.get("score_confiance") or 0),
                url=str(item.get("url") or ""),
                ts=item.get("_ts"),
            )
        )
    pepites.sort(key=lambda p: (-p["marge_nette_estimee_cts"], p["cout_total_estime_cts"]))
    return pepites[:limite]


def _etape(statut, etape) -> str:
    statut = str(statut or "")
    if statut in _AVANT_REPARATION:
        return "piece_commandee" if etape == "piece_commandee" else "achete"
    if statut == "en_reparation":
        return "teste" if etape == "teste" else "en_reparation"
    if statut == "en_vente":
        return "en_vente"
    return ""


def resume_atelier(root, *, maintenant=None) -> dict:
    """Appareils en cours par étape, capital immobilisé réel, alerte > 7 jours."""
    maintenant = time.time() if maintenant is None else float(maintenant)
    resultat = dict(
        disponible=False,
        nb_en_cours=0,
        par_etape={cle: 0 for cle, _ in ETAPES_ATELIER},
        nb_en_vente=0,
        capital_immobilise_cts=0,
        pieces_reelles_cts=0,
        nb_avec_pieces_reelles=0,
        nb_dormants=0,
        dormants=[],
        alerte_dormant=False,
        carnet_pieces=False,
    )
    db = _ouvrir(Path(root) / "crm.sqlite")
    if db is None:
        return resultat
    with closing(db):
        db.row_factory = sqlite3.Row
        try:
            tables = _tables(db)
            if "inventaire" not in tables:
                return resultat
            colonnes = _colonnes(db, "inventaire")
            deals = [dict(r) for r in db.execute("SELECT * FROM inventaire WHERE statut <> 'annule'")]
            pieces = {}
            if "pieces_posees" in tables:
                resultat["carnet_pieces"] = True
                for r in db.execute("SELECT * FROM pieces_posees"):
                    did = int(r["deal_id"])
                    pieces[did] = pieces.get(did, 0) + cout_net_cts(r)
        except sqlite3.Error:
            return resultat
    resultat["disponible"] = True
    try:
        import reparation_crm
    except Exception:
        reparation_crm = None
    for d in deals:
        etape = _etape(d.get("statut"), d.get("etape") if "etape" in colonnes else None)
        if not etape:
            continue
        if reparation_crm is not None:
            try:
                if not reparation_crm.est_telephone(d):
                    continue
            except Exception:
                pass
        elif "iphone" not in f"{d.get('niche') or ''} {d.get('titre') or ''}".lower():
            continue
        if etape == "en_vente":
            resultat["nb_en_vente"] += 1
            continue
        resultat["nb_en_cours"] += 1
        resultat["par_etape"][etape] = resultat["par_etape"].get(etape, 0) + 1
        did = int(d["id"])
        reelles = int(pieces.get(did, 0))
        if did in pieces:
            resultat["nb_avec_pieces_reelles"] += 1
        resultat["pieces_reelles_cts"] += reelles
        resultat["capital_immobilise_cts"] += (
            int(d.get("prix_achat_cts") or 0) + int(d.get("frais_vinted_cts") or 0) + reelles
        )
        depuis = (
            (d.get("etape_at") if "etape_at" in colonnes else None)
            or d.get("updated_at")
            or d.get("created_at")
        )
        try:
            ecoule = maintenant - float(depuis)
        except (TypeError, ValueError):
            ecoule = 0.0
        if ecoule > BLOCAGE_S:
            resultat["nb_dormants"] += 1
            resultat["dormants"].append(
                dict(
                    id=did,
                    titre=str(d.get("titre") or "iPhone")[:80],
                    jours=int(ecoule // 86400),
                    etape=etape,
                )
            )
    resultat["alerte_dormant"] = resultat["nb_dormants"] > 0
    return resultat


def lignes_recap(root, *, depuis_ts=None, cfg=None, maintenant=None, limite=5) -> dict:
    """Bloc prêt pour Discord / bilan : pépites réparation + atelier."""
    try:
        pepites = pepites_reparation_recentes(root, depuis_ts=depuis_ts, limite=limite, cfg=cfg)
    except Exception:
        pepites = []
    try:
        atelier = resume_atelier(root, maintenant=maintenant)
    except Exception:
        atelier = dict(disponible=False)
    return dict(pepites_reparation=pepites, atelier=atelier)


def texte_pepites(pepites) -> str:
    try:
        from discord.utils import escape_markdown
    except Exception:
        def escape_markdown(t):
            return t

    if not pepites:
        return "Aucune pépite réparation récente sous 230 € tout compris."
    lignes = []
    for i, p in enumerate(pepites, 1):
        titre = escape_markdown(str(p.get("titre") or "iPhone").replace("](", "] ("))[:70]
        pannes = ", ".join(p.get("pannes") or []) or "panne non précisée"
        lignes.append(
            f"**{i}.** {titre} · {pannes} · tout compris {euros_cts(p.get('cout_total_estime_cts'))}"
            f" · marge nette estimée {euros_cts(p.get('marge_nette_estimee_cts'))}"
        )
    return "\n".join(lignes)[:1024]


def texte_atelier(atelier) -> str:
    a = dict(atelier or {})
    if not a.get("disponible"):
        return "Atelier indisponible (aucune base CRM locale)."
    etapes = " · ".join(
        f"{libelle} {int((a.get('par_etape') or {}).get(cle, 0))}" for cle, libelle in ETAPES_ATELIER
    )
    lignes = [
        f"En cours · **{int(a.get('nb_en_cours') or 0)}** ({etapes})",
        f"En vente · {int(a.get('nb_en_vente') or 0)}",
        f"Capital immobilisé · **{euros_cts(a.get('capital_immobilise_cts'))}** "
        f"(achat + pièces réelles {euros_cts(a.get('pieces_reelles_cts'))})",
    ]
    if a.get("alerte_dormant"):
        noms = ", ".join(
            f"{d.get('titre')} ({d.get('jours')} j)" for d in (a.get("dormants") or [])[:3]
        )
        lignes.append(
            f"⚠️ {int(a.get('nb_dormants') or 0)} appareil(s) dorment en atelier depuis plus de 7 jours : {noms}"
        )
    else:
        lignes.append("Aucun appareil en atelier depuis plus de 7 jours.")
    return "\n".join(lignes)[:1024]


def embed_reparation(recap):
    """Embed Discord de /reparation."""
    from style_discord import embed_systeme

    carte = embed_systeme(
        "🔧 Réparation · pépites et atelier",
        "Lecture seule : pépites réparation récentes (≤ 230 € tout compris) et état de l'atelier.",
        niche="systeme",
    )
    carte.add_field(
        name="🔥 Meilleures pépites réparation",
        value=texte_pepites(recap.get("pepites_reparation")),
        inline=False,
    )
    carte.add_field(name="🧰 Atelier", value=texte_atelier(recap.get("atelier")), inline=False)
    return carte


def enregistrer_commande_reparation(client, owner_getter, root_getter, cfg_getter=None, guild=None):
    """Commande /reparation, propriétaire uniquement, lecture seule."""
    import asyncio

    import discord
    from discord import app_commands

    portee = {} if guild is None else {"guild": guild}
    tree = getattr(client, "tree", None)
    if tree is None:
        tree = app_commands.CommandTree(client)
        client.tree = tree
    if tree.get_command("reparation", guild=guild) is not None:
        return tree
    from securite_discord import (
        REFUS_PROPRIETAIRE,
        cfg_pour_garde,
        est_proprietaire_discord,
        journal_refus_securite,
    )

    @tree.command(
        name="reparation",
        description="Pépites réparation récentes et état de l'atelier",
        **portee,
    )
    @app_commands.default_permissions(administrator=True)
    async def reparation(interaction: discord.Interaction):
        owner = owner_getter() if callable(owner_getter) else owner_getter
        cfg = cfg_getter() if callable(cfg_getter) else (cfg_getter or {})
        cfg = dict(cfg or {})
        if not est_proprietaire_discord(interaction.user.id, cfg_pour_garde(cfg, owner)):
            journal_refus_securite(interaction.user.id, "commande_reparation")
            await interaction.response.send_message(REFUS_PROPRIETAIRE, ephemeral=True)
            return
        root = root_getter() if callable(root_getter) else root_getter
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            recap = await asyncio.to_thread(lignes_recap, root, cfg=cfg)
            carte = embed_reparation(recap)
        except Exception:
            await interaction.followup.send(
                "Récapitulatif réparation indisponible.", ephemeral=True
            )
            return
        await interaction.followup.send(embed=carte, ephemeral=True)

    return tree
