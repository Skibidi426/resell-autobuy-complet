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
from datetime import date
from pathlib import Path

from crm import COLONNES, cout_hors_port_cts, cout_net_cts

MENTION_URSSAF_ZERO = "Marge avant URSSAF (taux à 0 % — à configurer)"
MENTION_URSSAF_APRES = "Marge nette après cotisations URSSAF"
PLAFOND_PEPITE_CTS = 23000
BLOCAGE_S = 7 * 86400
GARANTIE_URGENTE_J = 7
CHAMP_DISCORD_MAX = 1024
LIGNE_ALERTE_MAX = 190  # quatre alertes tiennent dans un champ Discord, état de l'atelier compris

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
                temps_estime_min=int(diag.get("temps_estime_min") or 0),
                difficulte=diag.get("difficulte") or "",
                rentabilite_horaire_cts=int(diag.get("rentabilite_horaire_cts") or 0),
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


def _complet(ligne, table) -> dict:
    """Ligne avec toutes ses colonnes : celles qu'une ancienne base n'a pas valent None."""
    return {**dict.fromkeys(COLONNES[table]), **dict(ligne)}


def _titre(deal) -> str:
    return str(deal["titre"] or "iPhone")[:80]


def telephones_bloques(telephones, maintenant) -> list:
    """Téléphones depuis plus de 7 jours à la même étape de l'atelier, les plus anciens d'abord."""
    bloques = []
    for d in telephones:
        d = _complet(d, "inventaire")
        etape = _etape(d["statut"], d["etape"])
        if etape not in dict(ETAPES_ATELIER):
            continue
        try:
            ecoule = maintenant - float(d["etape_at"] or d["created_at"])
        except (TypeError, ValueError):
            continue
        if ecoule > BLOCAGE_S:
            bloques.append((ecoule, dict(id=int(d["id"]), titre=_titre(d), jours=int(ecoule // 86400), etape=etape)))
    return [b for _, b in sorted(bloques, key=lambda x: (-x[0], x[1]["id"]))]


def delais_attendus(pieces, tarifs) -> dict:
    """{clé du fournisseur: (délai en jours, observé)}.

    Le délai réel moyen ; sans livraison passée, le plus long délai annoncé dans ses tarifs.
    """
    from atelier_crm import cle_fournisseur, delais_reels

    delais = {}
    for t in tarifs:
        cle = cle_fournisseur(t["fournisseur"])
        delais[cle] = (max(delais.get(cle, (0,))[0], int(t["delai_jours"] or 0)), False)
    delais.update((cle, (jours, True)) for cle, (jours, _) in delais_reels(pieces).items())
    return delais


def _colis_en_retard(telephones, carnets, tarifs, aujourdhui) -> list:
    """Colis attendus depuis plus longtemps que ``delais_attendus``.

    Fournisseur au délai inconnu : aucune alerte, rien ne dit que le colis est en retard.
    """
    from atelier_crm import cle_fournisseur, piece_attendue

    delais = delais_attendus([p for pieces in carnets.values() for p in pieces], tarifs)
    colis = {}
    for d in telephones:
        for p in carnets.get(d["id"], ()):
            cle = cle_fournisseur(p["fournisseur"])
            delai, observe = delais.get(cle, (None, False))
            if not cle or delai is None or not piece_attendue(p, d):
                continue
            try:
                jours = (aujourdhui - date.fromisoformat(p["date"] or "")).days
            except ValueError:
                continue
            if jours <= delai:
                continue
            lot = colis.setdefault(
                p["commande"] or (cle, p["date"]),
                dict(fournisseur=str(p["fournisseur"])[:80], jours=jours, delai_jours=delai,
                     delai_observe=observe, nb_pieces=0, telephones=[]),
            )
            lot["nb_pieces"] += 1
            if d["id"] not in [t["id"] for t in lot["telephones"]]:
                lot["telephones"].append(dict(id=d["id"], titre=_titre(d)))
    return sorted(colis.values(), key=lambda c: (c["delai_jours"] - c["jours"], c["fournisseur"]))


def _garantie_urgente(piece, reste) -> bool:
    return piece["etat_sav"] == "defectueuse" and reste is not None and 0 <= reste <= GARANTIE_URGENTE_J


def alertes_atelier(telephones, carnets, tarifs, maintenant) -> dict:
    """Ce qui demande une action ce matin : quatre listes, les plus pressées d'abord.

    ``telephones`` : deals à suivre, vendus compris (une panne se règle aussi après la vente).
    ``carnets`` : {id du deal: pièces}, tous deals confondus, car les délais réels en viennent.
    Calcul seul. Ni note, ni motif de panne n'en sortent.
    """
    from atelier_crm import TYPES_PIECES, vue_piece

    aujourdhui = date.fromtimestamp(maintenant)
    telephones = sorted((_complet(d, "inventaire") for d in telephones), key=lambda d: d["id"])
    carnets = {ident: [_complet(p, "pieces_posees") for p in pieces] for ident, pieces in carnets.items()}
    garanties, remboursements = [], []
    for d in telephones:
        for p in carnets.get(d["id"], ()):
            reste = vue_piece(p, aujourdhui)["garantie_restante"]
            ligne = dict(
                id=d["id"],
                titre=_titre(d),
                piece=TYPES_PIECES.get(p["type"], "Pièce"),
                fournisseur=str(p["fournisseur"] or "")[:80],
                montant_cts=cout_hors_port_cts(p),
            )
            if p["etat_sav"] == "rma_envoye":
                remboursements.append((p["panne_le"] or "", p["id"], ligne))
            elif _garantie_urgente(p, reste):
                garanties.append((reste, p["id"], dict(ligne, garantie_restante=reste)))
    alertes = dict(
        bloques=telephones_bloques(telephones, maintenant),
        colis=_colis_en_retard(telephones, carnets, tarifs, aujourdhui),
        garanties=[ligne for *_, ligne in sorted(garanties, key=lambda x: x[:2])],
        remboursements=[ligne for *_, ligne in sorted(remboursements, key=lambda x: x[:2])],
    )
    return dict(
        alertes,
        nb=sum(map(len, alertes.values())),
        garanties_cts=sum(ligne["montant_cts"] for ligne in alertes["garanties"]),
        remboursements_cts=sum(ligne["montant_cts"] for ligne in alertes["remboursements"]),
    )


def messages_sav_urgents(telephones, carnets, maintenant) -> list:
    """Réclamations à envoyer avant la fin de garantie, la plus pressée d'abord.

    À part de ``alertes_atelier``, d'où aucun motif de panne ne sort : ces textes en citent un.
    """
    from atelier_crm import _modele, message_sav, vue_piece

    aujourdhui, urgents = date.fromtimestamp(maintenant), []
    for d in telephones:
        for p in carnets.get(d["id"], ()):
            vue = vue_piece(_complet(p, "pieces_posees"), aujourdhui)
            reste = vue["garantie_restante"]
            if _garantie_urgente(vue, reste):
                urgents.append((reste, vue["id"], dict(garantie_restante=reste, message=message_sav(vue, _modele(d)))))
    return [ligne for *_, ligne in sorted(urgents, key=lambda x: x[:2])]


def resume_atelier(root, *, maintenant=None) -> dict:
    """Appareils en cours par étape, capital immobilisé réel et alertes du matin.

    ``alertes`` vaut None si elles n'ont pas pu être calculées : ce n'est pas « rien à signaler ».
    """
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
        alertes=None,
        messages_sav=[],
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
            deals = [
                _complet(r, "inventaire") for r in db.execute("SELECT * FROM inventaire WHERE statut <> 'annule'")
            ]
            pieces, carnets, tarifs = {}, {}, []
            if "pieces_posees" in tables:
                resultat["carnet_pieces"] = True
                for r in db.execute("SELECT * FROM pieces_posees ORDER BY id"):
                    did = int(r["deal_id"])
                    pieces[did] = pieces.get(did, 0) + cout_net_cts(r)
                    carnets.setdefault(did, []).append(r)
            if "tarifs_pieces" in tables:
                tarifs = db.execute("SELECT fournisseur,delai_jours FROM tarifs_pieces").fetchall()
        except sqlite3.Error:
            return resultat
    resultat["disponible"] = True
    try:
        import reparation_crm
    except Exception:
        reparation_crm = None
    suivis = []
    for d in deals:
        etape = _etape(d["statut"], d["etape"])
        if not etape and d["statut"] != "vendu":
            continue
        if reparation_crm is not None:
            try:
                if not reparation_crm.est_telephone(d):
                    continue
            except Exception:
                pass
        elif "iphone" not in f"{d.get('niche') or ''} {d.get('titre') or ''}".lower():
            continue
        suivis.append(d)
        if not etape:
            continue  # vendu : seules ses pièces en SAV comptent encore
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
    resultat["dormants"] = telephones_bloques(suivis, maintenant)
    resultat["nb_dormants"] = len(resultat["dormants"])
    resultat["alerte_dormant"] = resultat["nb_dormants"] > 0
    try:
        resultat["alertes"] = alertes_atelier(suivis, carnets, tarifs, maintenant)
        resultat["messages_sav"] = messages_sav_urgents(suivis, carnets, maintenant)
    except Exception:
        pass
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


def _discord(texte, maxi) -> str:
    """Texte saisi ailleurs (titre d'annonce, fournisseur) : ni mise en forme, ni lien déguisé."""
    texte = str(texte or "").replace("](", "] (")[:maxi]
    try:
        from discord.utils import escape_markdown
    except Exception:
        return texte
    return escape_markdown(texte)


def _temps_discord(p) -> str:
    """« · ~40 min · 90 €/h » à côté de la marge nette, vide si le temps est inconnu."""
    if not p.get("temps_estime_min"):
        return ""
    from guides_reparation import euros_horaire

    texte = f" · ~{int(p['temps_estime_min'])} min"
    horaire = euros_horaire(p.get("rentabilite_horaire_cts"))
    return texte + (f" · {horaire}" if horaire else "")


def texte_pepites(pepites) -> str:
    if not pepites:
        return "Aucune pépite réparation récente sous 230 € tout compris."
    lignes = []
    for i, p in enumerate(pepites, 1):
        titre = _discord(p.get("titre") or "iPhone", 70)
        pannes = ", ".join(p.get("pannes") or []) or "panne non précisée"
        lignes.append(
            f"**{i}.** {titre} · {pannes} · tout compris {euros_cts(p.get('cout_total_estime_cts'))}"
            f" · marge nette estimée {euros_cts(p.get('marge_nette_estimee_cts'))}"
            + _temps_discord(p)
        )
    return "\n".join(lignes)[:1024]


def _jours(valeur) -> str:
    return f"{valeur:g}".replace(".", ",") + " j"


def _noms(elements, detail) -> str:
    """Trois éléments au plus, le reste compté."""
    noms = ", ".join(detail(e) for e in elements[:3])
    return noms + (f" et {len(elements) - 3} autre(s)" if len(elements) > 3 else "")


def _lignes_alertes(alertes) -> list:
    """Une ligne par alerte présente ; les téléphones bloqués ont déjà la leur."""
    colis, garanties = alertes["colis"], alertes["garanties"]
    remboursements = alertes["remboursements"]
    lignes = []
    if colis:
        lignes.append(
            f"📦 {len(colis)} colis en retard : "
            + _noms(colis, lambda c: f"{_discord(c['fournisseur'], 25)} ({c['jours']} j, "
                                     f"{'délai réel' if c['delai_observe'] else 'annoncé'} {_jours(c['delai_jours'])})")
        )
    if garanties:
        lignes.append(
            f"⏳ {len(garanties)} garantie(s) à faire jouer sous 7 jours, {euros_cts(alertes['garanties_cts'])} : "
            + _noms(garanties, lambda g: f"{_discord(g['titre'], 25)} ({_jours(g['garantie_restante'])})")
        )
    if remboursements:
        lignes.append(
            f"💶 {len(remboursements)} remboursement(s) attendu(s), **{euros_cts(alertes['remboursements_cts'])}** : "
            + _noms(remboursements, lambda r: _discord(r["fournisseur"] or r["titre"], 25))
        )
    return lignes


def _couper(ligne, maxi=LIGNE_ALERTE_MAX) -> str:
    return ligne if len(ligne) <= maxi else ligne[: maxi - 1].rstrip("\\") + "…"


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
        noms = _noms(a.get("dormants") or [], lambda d: f"{_discord(d.get('titre'), 25)} ({d.get('jours')} j)")
        lignes.append(
            _couper(f"⚠️ {int(a.get('nb_dormants') or 0)} appareil(s) dorment en atelier depuis plus de 7 jours : {noms}")
        )
    else:
        lignes.append("Aucun appareil en atelier depuis plus de 7 jours.")
    if a.get("alertes"):
        lignes += [_couper(ligne) for ligne in _lignes_alertes(a["alertes"])]
    elif "alertes" in a:
        lignes.append("Colis, garanties et remboursements : lecture impossible.")
    return "\n".join(lignes)[:CHAMP_DISCORD_MAX]


def ajouter_message_sav(carte, atelier):
    """Champ « à copier » avec la réclamation la plus pressée, seulement s'il y en a une.

    Réservé aux messages privés du propriétaire : le rapport de nuit ne l'affiche pas.
    """
    messages = (atelier or {}).get("messages_sav") or []
    if not messages:
        return
    autres = len(messages) - 1
    suite = f"\n+ {autres} autre(s) à copier dans l'onglet Réparation du CRM." if autres else ""
    # Sans accent grave, un nom de fournisseur ne peut pas fermer le bloc de code.
    corps = messages[0]["message"].replace("`", "'")[: CHAMP_DISCORD_MAX - len(suite) - 8]
    carte.add_field(name="✉️ Message SAV à copier", value=f"```\n{corps}\n```{suite}", inline=False)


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
    ajouter_message_sav(carte, recap.get("atelier"))
    return carte


def embed_point_matin(atelier):
    """Embed du point atelier du matin (point_matin) : l'état de l'atelier et ses alertes."""
    from style_discord import embed_systeme

    alertes_ventes = list(atelier.get("alertes_ventes") or [])
    nb = int(atelier["alertes"]["nb"]) + len(alertes_ventes)
    carte = embed_systeme(
        "☀️ Point atelier du matin",
        f"{nb} alerte(s) à traiter aujourd'hui.",
        niche="systeme",
    )
    carte.add_field(name="🧰 Atelier", value=texte_atelier(atelier), inline=False)
    if alertes_ventes:
        from suivi_ventes import lignes_alertes_discord

        lignes = lignes_alertes_discord(alertes_ventes)
        if lignes:
            carte.add_field(name="📦 Ventes & colis", value="\n".join(lignes)[:1024], inline=False)
    ajouter_message_sav(carte, atelier)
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


# ------------------------------------------------------------------ /annonce


def _euros_annonce(cts):
    if type(cts) is not int:
        return "—"
    signe = "-" if cts < 0 else ""
    euros, centimes = divmod(abs(cts), 100)
    return f"{signe}{euros:,}".replace(",", " ") + (f",{centimes:02d}" if centimes else "") + " €"


def choisir_telephone_annonce(root, ident=None):
    """(id, None) du téléphone demandé, sinon du premier prêt (testé / en vente), sinon en réparation."""
    from atelier_crm import ETAPES, etape_de, payload_atelier

    if ident not in (None, ""):
        try:
            return int(ident), None
        except (TypeError, ValueError):
            return None, "Identifiant invalide."
    telephones = [t for t in payload_atelier(root)["telephones"] if t["etape"] != "vendu"]
    for etapes in (("teste", "en_vente"), ("en_reparation", "piece_commandee", "achete")):
        candidats = [t for t in telephones if t["etape"] in etapes]
        if candidats:
            ordre = {c: i for i, (c, _) in enumerate(ETAPES)}
            candidats.sort(key=lambda t: (-ordre.get(t["etape"], 0), t["id"]))
            return candidats[0]["id"], None
    return None, "Aucun téléphone à l'atelier pour préparer une annonce."


def annonce_pour_discord(root, ident=None, cfg=None):
    """(annonce, erreur) : annonce complète d'un téléphone de l'atelier, lecture seule."""
    from atelier_crm import annonce_complete

    choisi, erreur = choisir_telephone_annonce(root, ident)
    if erreur:
        return None, erreur
    try:
        return annonce_complete(root, str(choisi), cfg), None
    except ValueError as exc:
        return None, str(exc)[:160]


def _bloc_discord(texte, maxi=900):
    texte = str(texte or "").replace(chr(96) * 3, chr(39) * 3)
    if len(texte) > maxi:
        texte = texte[: maxi - 1].rstrip() + "…"
    return "```\n" + texte + "\n```"


def embed_annonce(annonce):
    """Embed Discord /annonce : paliers de prix, textes Vinted et Leboncoin à copier, alerte QC."""
    import discord
    from style_discord import couleur, pied

    annonce = annonce or {}
    pret = bool(annonce.get("pret_a_publier"))
    paliers = (annonce.get("paliers_prix") or {}).get("paliers") or []
    carte = discord.Embed(
        title=f"Annonce à préparer · #{annonce.get('id', '?')}",
        description=("✅ Contrôle qualité complet : annonce prête à copier et à poster toi-même."
                     if pret else "⚠️ Contrôle qualité incomplet : ne poste pas encore."),
        color=couleur("SUCCES_REVENTE" if pret else "AUTOBUY_ALERTE"),
    )
    lignes = []
    for p in paliers:
        marge = p.get("marge_nette_cts")
        ligne = f"**{p.get('libelle')}** : {_euros_annonce(p.get('prix_cts'))}"
        if marge is not None:
            ligne += f" · marge nette {_euros_annonce(marge)}"
            if p.get("roi_pct") is not None:
                ligne += f" · ROI {int(p['roi_pct'])} %"
        if p.get("alerte_marge"):
            ligne += " · ⚠️ marge sous 30 €"
        lignes.append(ligne)
    carte.add_field(name="💶 Prix conseillés", value=("\n".join(lignes) or "Prix marché inconnu")[:1024], inline=False)
    if not pret:
        manquants = annonce.get("qc_manquants") or []
        carte.add_field(name="🔎 Points bloquants", value=("\n".join("• " + str(m) for m in manquants) or "—")[:1024],
                        inline=False)
    for site, libelle in (("vinted", "Vinted"), ("leboncoin", "Leboncoin")):
        bloc = annonce.get(site) or {}
        texte = str(bloc.get("titre") or "") + "\n\n" + str(bloc.get("description") or "")
        carte.add_field(name=f"📋 {libelle} · à copier", value=_bloc_discord(texte.strip()), inline=False)
    photos = annonce.get("checklist_photos") or []
    if photos:
        carte.add_field(name="📸 Photos qui font vendre",
                        value="\n".join(f"{p.get('numero')}. {p.get('texte')}" for p in photos)[:1024], inline=False)
    carte.set_footer(text=pied(extra="Owner-only · copie manuelle, aucune publication automatique"))
    return carte


def enregistrer_commande_annonce(client, owner_getter, root_getter, cfg_getter=None, guild=None):
    """Commande /annonce [id], propriétaire uniquement, lecture seule."""
    import asyncio

    import discord
    from discord import app_commands

    portee = {} if guild is None else {"guild": guild}
    tree = getattr(client, "tree", None)
    if tree is None:
        tree = app_commands.CommandTree(client)
        client.tree = tree
    if tree.get_command("annonce", guild=guild) is not None:
        return tree
    from securite_discord import (
        REFUS_PROPRIETAIRE,
        cfg_pour_garde,
        est_proprietaire_discord,
        journal_refus_securite,
    )

    @tree.command(
        name="annonce",
        description="Préparer l'annonce Vinted / Leboncoin d'un téléphone de l'atelier (copie manuelle)",
        **portee,
    )
    @app_commands.describe(id="Identifiant du téléphone dans l'atelier (vide : le premier prêt)")
    @app_commands.default_permissions(administrator=True)
    async def annonce(interaction: discord.Interaction, id: int = None):
        owner = owner_getter() if callable(owner_getter) else owner_getter
        cfg = cfg_getter() if callable(cfg_getter) else (cfg_getter or {})
        cfg = dict(cfg or {})
        if not est_proprietaire_discord(interaction.user.id, cfg_pour_garde(cfg, owner)):
            journal_refus_securite(interaction.user.id, "commande_annonce")
            await interaction.response.send_message(REFUS_PROPRIETAIRE, ephemeral=True)
            return
        root = root_getter() if callable(root_getter) else root_getter
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            resultat, erreur = await asyncio.to_thread(annonce_pour_discord, root, id, cfg)
            if erreur:
                await interaction.followup.send(erreur, ephemeral=True)
                return
            carte = embed_annonce(resultat)
        except Exception:
            await interaction.followup.send("Annonce indisponible pour le moment.", ephemeral=True)
            return
        await interaction.followup.send(embed=carte, ephemeral=True)

    return tree
