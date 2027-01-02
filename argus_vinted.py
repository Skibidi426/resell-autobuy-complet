"""Argus Vinted local : mémoire des annonces vues et backtest des règles.

Base ``simulation/argus_vinted.db``. Aucun appel réseau. Quand une base CRM
existe, ``flux_annonces`` est lue en mode strictement read-only.
"""
from __future__ import annotations

import sqlite3
import statistics
import time
from contextlib import closing
from pathlib import Path

from filtre_iphone import cotes_revente, defauts_reparables, detecter_modele, detecter_stockage, red_flags

ETATS = ("neuf", "tres_bon", "bon", "correct", "defectueux")
MARGE_CIBLE_CTS = 1500
JOURS_COTE = 30
PRIX_MAX_CTS = 100_000_000  # un million d'euros : au-delà, c'est une erreur de saisie

SCHEMA = """CREATE TABLE IF NOT EXISTS annonces(
    id INTEGER PRIMARY KEY,
    niche TEXT, modele TEXT, capacite_go INTEGER, etat TEXT,
    prix_cts INTEGER, parti_vite INTEGER DEFAULT 0,
    source TEXT, url TEXT, ts REAL)"""


def chemin_base(root):
    return Path(root) / "simulation" / "argus_vinted.db"


def _connecter(root):
    p = chemin_base(root)
    p.parent.mkdir(exist_ok=True, parents=True)
    db = sqlite3.connect(p, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute(SCHEMA)
    return db


def _centimes(prix):
    if prix in (None, ""):
        raise ValueError("Prix requis")
    if isinstance(prix, bool):
        raise ValueError("Prix invalide")
    texte = "".join(str(prix).split()).replace("€", "").replace(",", ".")
    try:
        return int(round(float(texte) * 100))
    except (ValueError, OverflowError) as exc:
        raise ValueError(f"Prix invalide : {prix!r}") from exc


def enregistrer_annonce(
    root,
    modele="",
    capacite_go=0,
    etat="bon",
    prix=0,
    parti_vite=False,
    niche="iphone",
    source="observation",
    url="",
    titre="",
    ts=None,
    prix_cts=None,
):
    """Enregistre une annonce observée ; prix en euros (ou prix_cts)."""
    modele = str(modele or "").strip()
    titre = str(titre or "").strip()
    if not modele and titre:
        modele = detecter_modele(titre)
    niche = str(niche or "iphone").strip().lower()
    if niche == "iphone" and not modele:
        raise ValueError("Modèle iPhone requis")
    try:
        prix_cts = int(prix_cts) if prix_cts is not None else _centimes(prix)
    except OverflowError as exc:
        raise ValueError("Prix invalide") from exc
    if prix_cts <= 0:
        raise ValueError("Prix positif requis")
    if prix_cts > PRIX_MAX_CTS:
        raise ValueError("Prix trop élevé")
    etat = str(etat or "bon").strip().lower()
    if etat not in ETATS:
        raise ValueError(f"État inconnu : {etat}")
    try:
        capacite_go = int(capacite_go or 0)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Capacité invalide") from exc
    if capacite_go < 0:
        raise ValueError("Capacité négative")
    with closing(_connecter(root)) as db, db:
        cur = db.execute(
            """INSERT INTO annonces(
                niche,modele,capacite_go,etat,prix_cts,parti_vite,source,url,ts)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (
                niche,
                modele,
                capacite_go,
                etat,
                prix_cts,
                1 if parti_vite else 0,
                str(source or ""),
                str(url or ""),
                float(ts if ts is not None else time.time()),
            ),
        )
        ident = cur.lastrowid
        row = db.execute("SELECT * FROM annonces WHERE id=?", (ident,)).fetchone()
    return dict(row)


def _filtre(modele, capacite_go, etat):
    sql, args = " WHERE modele=?", [str(modele or "").strip()]
    if capacite_go:
        sql += " AND capacite_go=?"
        args.append(int(capacite_go))
    if etat:
        sql += " AND etat=?"
        args.append(str(etat).strip().lower())
    return sql, args


def _percentile(valeurs, fraction):
    if not valeurs:
        return None
    tries = sorted(valeurs)
    rang = max(0, min(len(tries) - 1, int(round((len(tries) - 1) * fraction))))
    return int(tries[rang])


def argus_dynamique(root, modele, capacite_go=None, etat=None):
    """Médiane, p25 des ventes rapides et prix max conseillé (centimes)."""
    sql, args = _filtre(modele, capacite_go, etat)
    vide = dict(
        modele=str(modele or "").strip(),
        capacite_go=int(capacite_go or 0),
        etat=etat or None,
        echantillon=0,
        mediane_cts=None,
        p25_vente_rapide_cts=None,
        prix_max_conseille_cts=None,
    )
    if not chemin_base(root).exists():
        return vide
    with closing(sqlite3.connect(chemin_base(root), timeout=5)) as db:
        db.row_factory = sqlite3.Row
        try:
            rows = db.execute("SELECT prix_cts,parti_vite FROM annonces" + sql, args).fetchall()
        except sqlite3.Error:  # ancienne, occupée ou abîmée
            return vide
    return _cote(vide, rows)


def _cote(vide, rows):
    """Complète la fiche ``vide`` avec les prix de ``rows`` (``prix_cts``, ``parti_vite``)."""
    prix = [int(r["prix_cts"]) for r in rows if r["prix_cts"]]
    vites = [int(r["prix_cts"]) for r in rows if r["prix_cts"] and r["parti_vite"]]
    if not prix:
        return vide
    mediane = int(statistics.median(prix))
    p25 = _percentile(vites, 0.25) if vites else _percentile(prix, 0.25)
    reference = min(mediane, p25 if p25 is not None else mediane)
    return dict(
        vide,
        echantillon=len(prix),
        mediane_cts=mediane,
        p25_vente_rapide_cts=p25,
        prix_max_conseille_cts=max(0, reference - MARGE_CIBLE_CTS),
    )


def _lire_flux(root, limite):
    """Lecture seule du flux CRM ; jamais d'écriture dans crm.sqlite."""
    p = Path(root) / "crm.sqlite"
    if not p.exists():
        return []
    try:
        # as_uri protège les « # », « % » et « ? » du chemin, sinon le flux passe pour vide.
        db = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    except sqlite3.Error:
        return []
    with closing(db):
        db.row_factory = sqlite3.Row
        try:
            rows = db.execute(
                # Cotes Vinted uniquement : les prix Leboncoin les fausseraient.
                "SELECT * FROM flux_annonces "
                "WHERE coalesce(url,'') NOT LIKE 'https://www.leboncoin.fr/%' "
                "ORDER BY id DESC LIMIT ?",
                (int(limite),),
            ).fetchall()
        except sqlite3.Error:
            return []
    return [dict(r) for r in rows]


def _lire_argus(root, limite):
    if not chemin_base(root).exists():
        return []
    with closing(sqlite3.connect(chemin_base(root), timeout=5)) as db:
        db.row_factory = sqlite3.Row
        try:
            rows = db.execute("SELECT * FROM annonces ORDER BY id DESC LIMIT ?", (int(limite),)).fetchall()
        except sqlite3.Error:
            return []
    return [dict(r) for r in rows]


def _vers_annonce(row):
    """Normalise une ligne CRM ou argus en annonce évaluable."""
    texte = f"{row.get('titre') or ''} {row.get('modele') or ''}"
    niche = row.get("niche") or ("iphone" if detecter_modele(texte) else "ddr5")
    modele = row.get("modele") or detecter_modele(texte)
    capacite = row.get("capacite_go") or row.get("go") or 0
    if not modele and niche == "ddr5":
        if row.get("capacite_go") or row.get("go"):
            go = int(capacite)
        else:
            go = 16 if "16" in texte else (32 if "32" in texte else 0)
        capacite = go
        modele = f"DDR5 {go} Go" if go else "DDR5"
    capacite = int(capacite or 0)
    if row.get("prix_cts") is not None:
        prix = int(row["prix_cts"]) / 100.0
        prix_cts = int(row["prix_cts"])
    elif row.get("prix") is not None:
        prix_cts = int(row["prix"])
        prix = prix_cts / 100.0
    else:
        return None
    if not modele or prix_cts <= 0:
        return None
    titre = row.get("titre") or ""
    if modele and (modele not in titre or (capacite and f"{capacite}" not in titre)):
        titre = " ".join(x for x in (modele, f"{capacite} Go" if capacite else "", titre) if x)
    return dict(
        titre=titre,
        description=row.get("raison") or row.get("description") or "",
        prix=prix,
        prix_cts=prix_cts,
        modele=modele,
        capacite_go=capacite,
        go=capacite,
        niche=niche,
        url=row.get("url") or "",
    )


def _regles_propres(regles):
    from regles_autocop import valider_regle

    out = []
    for regle in regles or []:
        if not isinstance(regle, dict):
            raise ValueError("Règle invalide")
        propre = valider_regle(regle)
        if propre.get("actif"):
            out.append(propre)
    return out


def _plafond(regle, analyse_argus):
    plafonds = [
        int(float(regle.get(cle) or 0) * 100)
        for cle in ("prix_max_article", "prix_max_livre")
        if regle.get(cle)
    ]
    if plafonds:
        return min(plafonds)
    # Pas de prix max explicite : le plafond reel vient de la marge minimale
    # (prix de revente estime - marge min - cout de reparation).
    revente = float(regle.get("prix_revente_estime") or 0)
    marge_min = float(regle.get("marge_min_euros") or 0)
    if revente and marge_min:
        cout = float(regle.get("cout_reparation_estime") or 0)
        return max(0, int(round((revente - marge_min - cout) * 100)))
    if analyse_argus and analyse_argus.get("prix_max_conseille_cts") is not None:
        return int(analyse_argus["prix_max_conseille_cts"])
    return None


def simuler_backtest(root, regles, limite=500):
    """Rejoue les règles sur les dernières annonces vues.

    Classe chaque annonce : achetée, bloquée anti-piège, ou ratée à 5 € près.
    """
    from regles_autocop import evaluer_annonce_regles

    limite = max(0, min(int(limite or 0), 5000))
    actives = _regles_propres(regles)
    lignes = _lire_flux(root, limite) if limite else []
    if not lignes and limite:
        lignes = _lire_argus(root, limite)
    resultat = dict(
        total=0,
        achetees=[],
        bloquees_anti_piege=[],
        ratees_a_5_euros=[],
        ignorees=0,
    )
    cotes = {}  # une seule lecture de la base par modèle et capacité
    for ligne in lignes:
        annonce = _vers_annonce(ligne)
        if not annonce:
            resultat["ignorees"] += 1
            continue
        resultat["total"] += 1
        dec = evaluer_annonce_regles(
            dict(
                titre=annonce["titre"],
                description=annonce["description"],
                prix=annonce["prix"],
                go=annonce["go"],
            ),
            actives,
        )
        fiche = dict(
            url=annonce["url"],
            modele=annonce["modele"],
            capacite_go=annonce["capacite_go"],
            prix_cts=annonce["prix_cts"],
            prix_eur=round(annonce["prix_cts"] / 100, 2),
            decision=dec.decision,
            raison=" ".join(dec.explications)[:240],
        )
        if dec.red_flags:
            fiche["anti_piege"] = list(dec.red_flags)
            resultat["bloquees_anti_piege"].append(fiche)
            continue
        if dec.decision in ("autobuy", "autocop", "achete"):
            resultat["achetees"].append(fiche)
            continue
        regle = dec.regle or (actives[0] if actives else {})
        cle = (annonce["modele"], annonce["capacite_go"])
        if cle not in cotes:
            cotes[cle] = argus_dynamique(root, *cle)
        plafond = _plafond(regle, cotes[cle])
        if plafond is not None and annonce["prix_cts"] <= plafond + 500:
            fiche["ecart_cts"] = max(0, annonce["prix_cts"] - plafond)
            resultat["ratees_a_5_euros"].append(fiche)
    resultat["compte"] = dict(
        achetees=len(resultat["achetees"]),
        bloquees_anti_piege=len(resultat["bloquees_anti_piege"]),
        ratees_a_5_euros=len(resultat["ratees_a_5_euros"]),
        ignorees=resultat["ignorees"],
    )
    return resultat


def _observations_flux(root, maintenant=None):
    """Prix vus par le chercheur depuis 30 jours, prêts pour la cote.

    Une annonce relevée plusieurs fois compte une fois. Les lots, les accessoires
    et les téléphones en panne sont écartés : ils tireraient la médiane vers le bas.
    """
    from hors_cible import est_hors_cible
    from radar_tendances import capacite_ddr5, nb_pieces_lot

    debut = (time.time() if maintenant is None else float(maintenant)) - JOURS_COTE * 86400
    vus, out = set(), []
    for ligne in _lire_flux(root, 5000):
        titre, url = ligne.get("titre") or "", ligne.get("url") or ""
        if not ligne.get("prix_cts") or (ligne.get("ts") or 0) < debut or (url and url in vus):
            continue
        vus.add(url)
        if nb_pieces_lot(dict(titre=titre)) > 1 or est_hors_cible(ligne):
            continue
        modele = detecter_modele(titre)
        if modele:
            if red_flags(titre) or defauts_reparables(titre):
                continue
            capacite = detecter_stockage(titre)
        else:
            capacite = capacite_ddr5(ligne) if ligne.get("niche") == "ddr5" else 0
            if not capacite:
                continue
            modele = f"DDR5 {capacite} Go"
        out.append(dict(modele=modele, capacite_go=capacite, prix_cts=ligne["prix_cts"], parti_vite=0))
    return out


def resume(root, regles=None, limite=200):
    """Résumé argus : base locale et flux du chercheur, avec backtest facultatif."""
    groupes = {}
    for row in _observations_flux(root):
        groupes.setdefault((row["modele"], row["capacite_go"]), []).append(row)
    if chemin_base(root).exists():
        with closing(sqlite3.connect(chemin_base(root), timeout=5)) as db:
            db.row_factory = sqlite3.Row
            try:
                rows = db.execute(
                    "SELECT modele,capacite_go,prix_cts,parti_vite FROM annonces"
                ).fetchall()
            except sqlite3.Error:
                rows = []
        for row in rows:
            groupes.setdefault((row["modele"] or "", row["capacite_go"] or 0), []).append(row)
    modeles = [
        _cote(
            dict(modele=modele, capacite_go=capacite, etat=None, echantillon=0, mediane_cts=None,
                 p25_vente_rapide_cts=None, prix_max_conseille_cts=None),
            groupes[modele, capacite],
        )
        for modele, capacite in sorted(groupes)
    ]
    for fiche in modeles:
        fiche.update(cotes_revente(fiche["modele"], fiche["capacite_go"]))
    out = dict(modeles=modeles, backtest=None)
    if regles:
        out["backtest"] = simuler_backtest(root, regles, limite)
    return out
