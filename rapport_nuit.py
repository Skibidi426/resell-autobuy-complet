"""Bilan nocturne local : scans, affaires, blocages, achats et santé.

Lit uniquement les bases et journaux déjà présents sous la racine de
simulation (ou local) : ram.sqlite / annonces.db, journal_checkouts.jsonl,
sante_systeme.json, regles_autocop.json. Aucun secret, aucun appel réseau,
aucun contournement captcha / 3DS.
"""
from __future__ import annotations

import asyncio
import json
import math
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

# Cote DDR5 locale (€ / Go) : entre les seuils EXCELLENTE (2,20) et BONNE (3,00).
ARGUS_DDR5_EURO_PAR_GO = 2.80
HEURES_DEFAUT = 12
HEURES_MIN = 1
HEURES_MAX = 168

MANIFESTE_PWA = {
    "name": "Resell Studio",
    "short_name": "Resell Studio",
    "description": "Tableau local Resell Autobuy : veille DDR5 / iPhone, CRM et bilan.",
    "start_url": "/",
    "scope": "/",
    "display": "standalone",
    "orientation": "any",
    "background_color": "#F6F9FC",
    "theme_color": "#0A2540",
    "lang": "fr",
    "dir": "ltr",
}

_STATUTS_SIMULES = (
    "simulation",
    "simule",
    "simulé",
    "dry",
    "dry_run",
    "essai",
)
_STATUTS_REELS = (
    "ok",
    "paye",
    "payé",
    "achete",
    "acheté",
    "succes",
    "succès",
    "reel",
    "réel",
    "confirme",
    "confirmé",
    "achat",
)
_MOTIFS_ANTIPIEGE = (
    "red flag",
    "anti-piege",
    "anti-piège",
    "antipiege",
    "photo",
    "iphone bloqué",
    "bloque icloud",
    "bloqué icloud",
)


def racine_defaut(cfg=None):
    from searcher import ROOT

    dry = True if cfg is None else bool(cfg.get("dry_run", True))
    return ROOT / ("simulation" if dry else "local")


def manifeste_pwa():
    """Manifeste PWA « Resell Studio » (couleurs Stripe-like, sans secret)."""
    return dict(MANIFESTE_PWA)


def _nombre(valeur, defaut=0.0):
    if valeur in (None, ""):
        return defaut
    try:
        n = float("".join(str(valeur).split()).replace(",", ".").replace("€", ""))
    except (TypeError, ValueError):
        return defaut
    return n if math.isfinite(n) else defaut


def _entier(valeur, defaut=0):
    try:
        return int(round(_nombre(valeur, defaut)))
    except (TypeError, ValueError):
        return defaut


def _texte(valeur, maxi=160):
    return " ".join(str(valeur or "").split())[:maxi]


def _dico(valeur):
    """Copie d'un dictionnaire lu dans un fichier d'état ; vide s'il est abîmé."""
    return dict(valeur) if isinstance(valeur, dict) else {}


def _centimes_vers_euros(valeur):
    """Convertit un montant explicitement stocké en centimes."""
    if valeur in (None, "") or isinstance(valeur, bool):
        return 0.0
    return round(_nombre(valeur, 0.0) / 100.0, 2)


def _prix_euros(valeur):
    """Montant déjà en euros. Ne divise jamais un float / str / int « 320 » par 100."""
    if valeur in (None, "") or isinstance(valeur, bool):
        return 0.0
    return round(_nombre(valeur, 0.0), 2)


def _prix_annonce_euros(item):
    """Prix d'annonce : champs *_cts / prix Searcher en centimes, sinon euros."""
    if not isinstance(item, dict):
        return _prix_euros(item)
    for cle in ("prix_cts", "prix_cents", "prix_centimes"):
        if item.get(cle) not in (None, ""):
            return _centimes_vers_euros(item.get(cle))
    prix = item.get("prix")
    # Le Searcher persiste toujours `prix` en centimes entiers.
    if isinstance(prix, int) and not isinstance(prix, bool):
        return _centimes_vers_euros(prix)
    return _prix_euros(prix)


def _heures_ok(heures):
    try:
        n = int(heures)
    except (TypeError, ValueError, OverflowError):
        n = HEURES_DEFAUT
    return max(HEURES_MIN, min(HEURES_MAX, n))


def _parse_depuis(depuis):
    """Timestamp unix (s ou ms), ISO, ou date AAAA-MM-JJ. None si illisible."""
    ts = _lire_depuis(depuis)
    if ts is None:
        return None
    if ts > 1e12:  # horodatage JavaScript, en millisecondes
        ts /= 1000.0
    try:
        annee = datetime.fromtimestamp(ts, tz=timezone.utc).year
    except (OverflowError, OSError, ValueError):
        return None
    # « 9999-12-31 » est une date valide sous Linux, impossible sous Windows :
    # hors de 1970-2100, la date est impossible partout.
    if not 1970 <= annee <= 2100:
        return None
    return ts


def _lire_depuis(depuis):
    if depuis in (None, ""):
        return None
    if isinstance(depuis, (int, float)) and not isinstance(depuis, bool):
        ts = float(depuis)
        return ts if ts > 0 else None
    brut = str(depuis).strip()
    if not brut:
        return None
    try:
        ts = float(brut)
        if ts > 1_000_000_000:
            return ts
    except ValueError:
        pass
    if brut.endswith("Z"):  # heure UTC, comme « depuis_iso » ; pas l'heure locale
        try:
            return datetime.fromisoformat(brut[:-1] + "+00:00").timestamp()
        except (ValueError, OverflowError, OSError):
            pass
    for fmt in (
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M",
        "%Y-%m-%d",
        "%d/%m/%Y %H:%M",
        "%d/%m/%Y",
    ):
        try:
            dt = datetime.strptime(brut.replace("Z", ""), fmt)
            return dt.timestamp()
        except (ValueError, OverflowError, OSError):
            continue
    try:
        dt = datetime.fromisoformat(brut.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            return dt.timestamp()
        return dt.timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def fenetre_bilan(heures=HEURES_DEFAUT, depuis=None, maintenant=None):
    """Retourne (depuis_ts, jusqua_ts, heures_effectives)."""
    maintenant = float(maintenant if maintenant is not None else time.time())
    debut = _parse_depuis(depuis)
    if debut is not None:
        heures_eff = max(HEURES_MIN, round((maintenant - debut) / 3600.0, 2))
        return debut, maintenant, heures_eff
    h = _heures_ok(heures)
    return maintenant - (h * 3600.0), maintenant, float(h)


def _ouvrir_sqlite(chemin):
    chemin = Path(chemin)
    if not chemin.is_file():
        return None
    try:
        uri = chemin.resolve().as_uri() + "?mode=ro"
        return sqlite3.connect(uri, uri=True, timeout=5)
    except sqlite3.Error:
        try:
            return sqlite3.connect(str(chemin), timeout=5)
        except sqlite3.Error:
            return None


def _tables(db):
    try:
        rows = db.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    except sqlite3.Error:
        return set()
    return {str(r[0]) for r in rows}


def _colonnes(db, table):
    try:
        return {str(r[1]) for r in db.execute(f"PRAGMA table_info({table})")}
    except sqlite3.Error:
        return set()


def _charger_json_ligne(brut):
    if isinstance(brut, dict):
        return dict(brut)
    try:
        item = json.loads(brut)
    except (TypeError, ValueError, json.JSONDecodeError):
        return None
    return item if isinstance(item, dict) else None


def _lire_events_sqlite(chemin, depuis_ts):
    db = _ouvrir_sqlite(chemin)
    if db is None:
        return []
    rows = []
    try:
        with closing(db):
            tables = _tables(db)
            if "events" in tables:
                cols = _colonnes(db, "events")
                if {"data", "ts"} <= cols:
                    extra = ", ms" if "ms" in cols else ""
                    url_col = ", url" if "url" in cols else ""
                    data = db.execute(
                        f"SELECT data, ts{extra}{url_col} FROM events WHERE ts>=? ORDER BY ts DESC",
                        (float(depuis_ts),),
                    ).fetchall()
                    for row in data:
                        item = _charger_json_ligne(row[0])
                        if item is None:
                            continue
                        item["_ts"] = _nombre(row[1], 0.0)
                        idx = 2
                        if "ms" in cols:
                            item["_ms"] = _nombre(row[idx], 0.0)
                            idx += 1
                        if "url" in cols and not item.get("url"):
                            item["url"] = row[idx]
                        rows.append(item)
                    return rows
            for table in ("annonces", "listings", "items"):
                if table not in tables:
                    continue
                cols = _colonnes(db, table)
                ts_col = next((c for c in ("ts", "created_at", "vu_le", "horodatage") if c in cols), None)
                data_col = "data" if "data" in cols else None
                if data_col and ts_col:
                    data = db.execute(
                        f"SELECT {data_col}, {ts_col} FROM {table} WHERE {ts_col}>=?",
                        (float(depuis_ts),),
                    ).fetchall()
                    for brut, ts in data:
                        item = _charger_json_ligne(brut)
                        if item is None:
                            continue
                        item["_ts"] = _nombre(ts, 0.0)
                        rows.append(item)
                    return rows
                if ts_col:
                    data = db.execute(
                        f"SELECT * FROM {table} WHERE {ts_col}>=?",
                        (float(depuis_ts),),
                    ).fetchall()
                    noms = [d[0] for d in db.execute(f"SELECT * FROM {table} LIMIT 0").description]
                    for brut in data:
                        item = dict(zip(noms, brut))
                        item["_ts"] = _nombre(item.get(ts_col), 0.0)
                        rows.append(item)
                    return rows
    except sqlite3.Error:
        return []
    return rows


def _lire_flux_crm(root, depuis_ts):
    chemin = Path(root) / "crm.sqlite"
    db = _ouvrir_sqlite(chemin)
    if db is None:
        return []
    rows = []
    try:
        with closing(db):
            if "flux_annonces" not in _tables(db):
                return []
            data = db.execute(
                """SELECT niche, titre, prix_cts, go, euro_par_go, score, vendeur,
                          decision, raison, detection_ms, url, ts
                   FROM flux_annonces WHERE ts>=? ORDER BY ts DESC""",
                (float(depuis_ts),),
            ).fetchall()
        for niche, titre, prix, go, euro_go, score, vendeur, decision, raison, ms, url, ts in data:
            rows.append(
                dict(
                    niche=niche or "ddr5",
                    titre=titre or "",
                    prix=_entier(prix),
                    go=_entier(go),
                    prix_par_go=euro_go,
                    score_affaire=score or "",
                    vendeur=vendeur or "",
                    decision=decision or "",
                    motif=raison or "",
                    detection_ms=ms,
                    url=url or "",
                    _ts=_nombre(ts, 0.0),
                    _ms=_nombre(ms, 0.0),
                )
            )
    except sqlite3.Error:
        return []
    return rows


def _dedupliquer(annonces):
    vus = {}
    ordre = []
    for item in annonces:
        cle = str(item.get("url") or "") or f"titre:{item.get('titre')}:{item.get('_ts')}"
        ancien = vus.get(cle)
        if ancien is None:
            vus[cle] = item
            ordre.append(cle)
            continue
        if _nombre(item.get("_ts"), 0.0) >= _nombre(ancien.get("_ts"), 0.0):
            fusion = dict(ancien)
            fusion.update({k: v for k, v in item.items() if v not in (None, "", [], {})})
            vus[cle] = fusion
    return [vus[c] for c in ordre]


def charger_annonces(root, depuis_ts):
    """Annonces de la fenêtre, ram.sqlite puis annonces.db, flux CRM en secours."""
    root = Path(root)
    rows = []
    sources = []
    for nom in ("ram.sqlite", "annonces.db"):
        chemin = root / nom
        if chemin.is_file():
            sources.append(nom)
            rows.extend(_lire_events_sqlite(chemin, depuis_ts))
    if not rows:
        flux = _lire_flux_crm(root, depuis_ts)
        if flux:
            sources.append("crm.sqlite")
            rows.extend(flux)
    return _dedupliquer(rows), sources


def _lire_json(chemin):
    chemin = Path(chemin)
    if not chemin.is_file():
        return None
    try:
        from fichiers import lire_json

        data = lire_json(chemin)
    except (OSError, ValueError, FileNotFoundError):
        try:
            data = json.loads(chemin.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            return None
    return data if isinstance(data, dict) else None


def _niche(item):
    n = str(item.get("niche") or "").strip().lower()
    if n in ("ddr5", "iphone"):
        return n
    texte = f"{item.get('titre') or ''} {item.get('description') or ''}".lower()
    if "iphone" in texte:
        return "iphone"
    if item.get("modele") and "iphone" in str(item.get("modele")).lower():
        return "iphone"
    return "ddr5"


def _detection_ms(item):
    for cle in ("_ms", "ms", "detection_ms", "latence_ms"):
        if item.get(cle) not in (None, ""):
            ms = _nombre(item.get(cle), -1.0)
            if ms >= 0:
                return ms
    return None


def _argus_et_marge(item):
    niche = _niche(item)
    prix = _prix_annonce_euros(item)
    cout = 0.0
    if item.get("cout_reparation") not in (None, ""):
        cout = _nombre(item.get("cout_reparation"), 0.0)
    elif item.get("cout_piece_cts") not in (None, ""):
        cout = _centimes_vers_euros(item.get("cout_piece_cts"))
    elif item.get("cout_reparation_estime") not in (None, ""):
        cout = _nombre(item.get("cout_reparation_estime"), 0.0)

    argus = 0.0
    if item.get("revente_estimee_cts") not in (None, ""):
        argus = _centimes_vers_euros(item.get("revente_estimee_cts"))
    elif item.get("prix_revente") not in (None, ""):
        argus = _nombre(item.get("prix_revente"), 0.0)
    elif item.get("prix_revente_estime") not in (None, ""):
        argus = _nombre(item.get("prix_revente_estime"), 0.0)
    elif niche == "iphone":
        modele = item.get("modele") or item.get("modele_filtre") or ""
        stockage = _entier(item.get("go") or item.get("stockage") or 0)
        try:
            from filtre_iphone import prix_revente_conseille

            argus = float(prix_revente_conseille(modele, stockage) or 0.0)
        except Exception:
            argus = 0.0
    else:
        go = _entier(item.get("go"), 0)
        if go > 0:
            argus = round(go * ARGUS_DDR5_EURO_PAR_GO, 2)
        elif item.get("prix_par_go") not in (None, "") and prix:
            # Reconstitue une cote à partir du prix au Go observé vs la cote locale.
            ppg = _nombre(item.get("prix_par_go"), 0.0)
            if ppg > 0:
                argus = round(prix * (ARGUS_DDR5_EURO_PAR_GO / ppg), 2)

    if item.get("marge_nette") not in (None, ""):
        marge = round(_nombre(item.get("marge_nette"), 0.0), 2)
    elif item.get("marge_cts") not in (None, ""):
        marge = _centimes_vers_euros(item.get("marge_cts"))
    else:
        marge = round(argus - prix - cout, 2)
    ecart = round(argus - prix, 2) if argus else 0.0
    return dict(
        prix_euros=prix,
        argus_euros=round(argus, 2),
        marge_estimee=marge,
        ecart_argus=ecart,
        cout_reparation=round(cout, 2),
    )


def _bloque_antipiege(item):
    if item.get("red_flags"):
        return True
    if item.get("blocage_photo") or item.get("antipiege") or item.get("anti_piege"):
        return True
    risque = str(item.get("risque_photo") or item.get("risque") or "").strip().lower()
    if risque == "eleve":
        return True
    motif = str(item.get("motif") or item.get("raison") or "").lower()
    if any(m in motif for m in _MOTIFS_ANTIPIEGE):
        return True
    flags = item.get("red_flags") or item.get("defauts_detectes") or []
    if isinstance(flags, (list, tuple)) and any(
        "piege" in str(x).lower() or "icloud" in str(x).lower() for x in flags
    ):
        return True
    return False


def _bloque_vendeur(item):
    # Leboncoin est toujours verrouillé : ce n'est pas un signal sur le vendeur.
    if item.get("blocage_autocop") is True and item.get("plateforme") != "leboncoin":
        return True
    if item.get("paiement_hors_vinted") is True:
        return True
    score = item.get("score_vendeur")
    if score not in (None, ""):
        try:
            if int(score) < 35:
                return True
        except (TypeError, ValueError):
            pass
    try:
        from score_vendeur import evaluer_vendeur

        ev = evaluer_vendeur(item)
        return bool(ev.get("bloquer_autocop"))
    except Exception:
        return False


def _affaire_publique(item):
    chiffres = _argus_et_marge(item)
    return dict(
        titre=_texte(item.get("titre"), 120),
        niche=_niche(item),
        url=_texte(item.get("url"), 200),
        prix_euros=chiffres["prix_euros"],
        argus_euros=chiffres["argus_euros"],
        marge_estimee=chiffres["marge_estimee"],
        ecart_argus=chiffres["ecart_argus"],
        score_affaire=_texte(item.get("score_affaire"), 24),
        detection_ms=_detection_ms(item),
    )


def _top_affaires(annonces, limite=5, bloquees=None):
    """``bloquees`` : un booléen par annonce, si le tri anti-piège et vendeur est déjà fait."""
    if bloquees is None:
        bloquees = [_bloque_antipiege(a) or _bloque_vendeur(a) for a in annonces]
    candidats = []
    for item, bloquee in zip(annonces, bloquees):
        if bloquee:
            continue
        if str(item.get("motif") or "").strip():
            continue
        from moteur_rentabilite import est_iphone, statut_annonce
        if est_iphone(item) and statut_annonce(item).get("statut") != "confirmee":
            continue
        fiche = _affaire_publique(item)
        # Sans cote connue, la marge vaut « moins le prix » : ce n'est pas une affaire.
        if fiche["marge_estimee"] <= 0:
            continue
        candidats.append(fiche)
    candidats.sort(
        key=lambda x: (x["marge_estimee"], x["ecart_argus"], -x["prix_euros"]),
        reverse=True,
    )
    return candidats[: max(1, int(limite))]


def _statut_checkout(ligne):
    return str(ligne.get("statut") or "").strip().lower()


def _est_simule(statut, dry_run=True):
    if any(s in statut for s in _STATUTS_SIMULES):
        return True
    if dry_run and statut in ("", "inconnu"):
        return True
    return False


def _est_reel(statut):
    if any(s in statut for s in _STATUTS_SIMULES):
        return False
    tokens = set(statut.replace("-", " ").replace("_", " ").split())
    return statut in _STATUTS_REELS or bool(tokens & set(_STATUTS_REELS))


def _achats_fenetre(root, depuis_ts, jusqua_ts, dry_run=True):
    import lecture_checkouts

    # Lecture seule via lecture_checkouts : rien n'est créé sous la racine.
    lignes = lecture_checkouts.lire_checkouts(root)
    simules = 0
    reels = 0
    autres = 0
    retenues = []
    for ligne in lignes:
        ts = _nombre(ligne.get("horodatage") or ligne.get("ts"), 0.0)
        if ts and (ts < depuis_ts or ts > jusqua_ts + 1):
            continue
        retenues.append(ligne)
        statut = _statut_checkout(ligne)
        if _est_simule(statut, dry_run=dry_run):
            simules += 1
        elif _est_reel(statut):
            reels += 1
        else:
            autres += 1
    latence = lecture_checkouts.stats(rows=retenues)
    return dict(
        reels=reels,
        simules=simules,
        autres=autres,
        total=len(retenues),
        journal_present=lecture_checkouts.chemin_journal(root).is_file(),
        checkout_ms_p50=latence["checkout_ms"]["p50"],
        checkout_ms_p95=latence["checkout_ms"]["p95"],
        sous_seconde=latence["sous_seconde"],
        taux_sous_seconde=latence["taux_sous_seconde"],
        dernier_statut=latence["dernier_statut"],
    )


def _sante_watchdog(root, cfg=None):
    live = {}
    try:
        from watchdog_resell import snapshot

        live = snapshot(root, cfg) or {}
    except Exception:
        live = _lire_json(Path(root) / "sante_systeme.json") or {}
    watchdog = _dico(live.get("watchdog"))
    session = _dico(live.get("session_checkout_perso"))
    # Jamais de cookie, jeton ou secret dans le bilan.
    for cle in list(session):
        if any(x in str(cle).lower() for x in ("cookie", "token", "secret", "password", "jeton")):
            session.pop(cle, None)
    erreurs = _entier(live.get("erreurs_consecutives"))
    alertes = _dico(live.get("alertes"))
    n_alertes = sum(_entier(alertes.get(k)) for k in ("captcha", "3ds", "expiration_session"))
    if erreurs >= 3 or n_alertes:
        statut = "attention"
    elif live:
        statut = "ok"
    else:
        statut = "inconnu"
    return dict(
        statut=statut,
        scans=_entier(watchdog.get("scans")),
        erreurs=_entier(watchdog.get("erreurs")),
        redemarrages=_entier(watchdog.get("redemarrages")),
        erreurs_consecutives=erreurs,
        dernier_scan_iso=str(live.get("dernier_scan_iso") or ""),
        latence_moyenne_detection_ms=_nombre(live.get("latence_moyenne_detection_ms"), 0.0),
        alertes=alertes,
        uptime_s=_nombre(live.get("uptime_s"), 0.0),
        session=dict(
            etat=str(session.get("etat") or "inconnu"),
            profil=str(session.get("profil") or ""),
            detail=str(session.get("detail") or "Lecture d'état uniquement."),
        ),
        fichier_present=(Path(root) / "sante_systeme.json").is_file(),
    )


def _regles_resume(root):
    data = _lire_json(Path(root) / "regles_autocop.json") or {}
    regles = data.get("regles") if isinstance(data.get("regles"), list) else data.get("items")
    if not isinstance(regles, list):
        # Fichier parfois une liste racine, parfois {regles: [...]}.
        if isinstance(data.get("regles"), dict):
            regles = list(data["regles"].values())
        else:
            regles = []
    actives = [r for r in regles if isinstance(r, dict) and r.get("actif")]
    return dict(
        total=len([r for r in regles if isinstance(r, dict)]),
        actives=len(actives),
        pause_urgence=bool(data.get("pause_urgence")),
        fichier_present=(Path(root) / "regles_autocop.json").is_file(),
    )


def generer_bilan(heures=HEURES_DEFAUT, depuis=None, root=None, cfg=None, maintenant=None):
    """Bilan structuré JSON-sérialisable sur les dernières heures ou depuis une date."""
    cfg = dict(cfg or {})
    if root is None:
        root = racine_defaut(cfg)
    root = Path(root)
    depuis_ts, jusqua_ts, heures_eff = fenetre_bilan(
        heures=heures, depuis=depuis, maintenant=maintenant
    )
    dry = bool(cfg.get("dry_run", True))
    annonces, sources = charger_annonces(root, depuis_ts)
    n_ddr5 = sum(1 for a in annonces if _niche(a) == "ddr5")
    n_iphone = sum(1 for a in annonces if _niche(a) == "iphone")
    latences = [ms for ms in (_detection_ms(a) for a in annonces) if ms is not None]
    sante = _sante_watchdog(root, cfg)
    if latences:
        vitesse = round(sum(latences) / len(latences), 2)
    else:
        vitesse = round(_nombre(sante.get("latence_moyenne_detection_ms"), 0.0), 2)

    # Un seul examen par annonce : le même tri sert aux compteurs et aux affaires.
    pieges = [_bloque_antipiege(a) for a in annonces]
    vendeurs = [_bloque_vendeur(a) for a in annonces]
    bloque_piege = [a for a, oui in zip(annonces, pieges) if oui]
    bloque_vendeur = [a for a, oui in zip(annonces, vendeurs) if oui]
    bloques_uniques = {
        str(a.get("url") or a.get("titre") or id(a))
        for a in bloque_piege + bloque_vendeur
    }
    achats = _achats_fenetre(root, depuis_ts, jusqua_ts, dry_run=dry)
    return dict(
        ok=True,
        heures=heures_eff if depuis not in (None, "") else float(_heures_ok(heures)),
        depuis_ts=round(depuis_ts, 3),
        jusqua_ts=round(jusqua_ts, 3),
        depuis_iso=datetime.fromtimestamp(depuis_ts, tz=timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
        jusqua_iso=datetime.fromtimestamp(jusqua_ts, tz=timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
        dry_run=dry,
        source_annonces=str(cfg.get("source_annonces", "dossier")),
        autocop=bool(cfg.get("autocop", False)),
        sources_lues=sources,
        annonces=dict(total=len(annonces), ddr5=n_ddr5, iphone=n_iphone),
        vitesse_moyenne_detection_ms=vitesse,
        meilleures_affaires=_top_affaires(
            annonces, limite=5, bloquees=[p or v for p, v in zip(pieges, vendeurs)]
        ),
        bloquees=dict(
            anti_piege=len(bloque_piege),
            score_vendeur=len(bloque_vendeur),
            total=len(bloques_uniques),
        ),
        achats=achats,
        watchdog=dict(
            statut=sante["statut"],
            scans=sante["scans"],
            erreurs=sante["erreurs"],
            redemarrages=sante["redemarrages"],
            erreurs_consecutives=sante["erreurs_consecutives"],
            dernier_scan_iso=sante["dernier_scan_iso"],
            alertes=sante["alertes"],
            uptime_s=sante["uptime_s"],
            fichier_present=sante["fichier_present"],
        ),
        sante_session=sante["session"],
        regles_autocop=dict(_regles_resume(root), autocop=bool(cfg.get("autocop"))),
        **_recap_reparation(root, depuis_ts, cfg, maintenant),
        negos=_resume_negos(root, maintenant),
    )


def _resume_negos(root, maintenant=None):
    """Négos actives / à relancer (lecture seule, tolérant si la base manque)."""
    try:
        from pipeline_nego import resume_negos

        return resume_negos(root, maintenant=maintenant)
    except Exception:
        return dict(disponible=False, actives=0, a_relancer=0, meilleure=None)

def _recap_reparation(root, depuis_ts, cfg, maintenant):
    """Pépites réparation de la fenêtre + état de l'atelier (lecture seule)."""
    try:
        from recap_reparation import lignes_recap

        return lignes_recap(root, depuis_ts=depuis_ts, cfg=cfg, maintenant=maintenant)
    except Exception:
        return dict(pepites_reparation=[], atelier=dict(disponible=False))


def _ligne_affaire(i, affaire):
    from discord.utils import escape_markdown

    # Titre écrit par un vendeur : ni mise en forme ni lien déguisé dans la carte.
    titre = escape_markdown(str(affaire.get("titre") or "annonce").replace("](", "] ("))
    prix = float(affaire.get("prix_euros") or 0)
    argus = float(affaire.get("argus_euros") or 0)
    marge = float(affaire.get("marge_estimee") or 0)
    niche = affaire.get("niche") or "ddr5"
    return (
        f"**{i}.** {titre} · {niche} · {prix:.2f} € vs argus {argus:.2f} € · "
        f"marge {marge:+.2f} €"
    )


def formater_bilan_discord(bilan):
    """Embed Discord ultra-propre, via la palette `style_discord`."""
    from style_discord import embed_systeme

    b = dict(bilan or {})
    heures = b.get("heures") or HEURES_DEFAUT
    annonces = dict(b.get("annonces") or {})
    bloquees = dict(b.get("bloquees") or {})
    achats = dict(b.get("achats") or {})
    watchdog = dict(b.get("watchdog") or {})
    session = dict(b.get("sante_session") or {})
    mode = "Simulation" if b.get("dry_run", True) else "Réel"
    desc = (
        f"**{mode}** · source `{b.get('source_annonces') or 'dossier'}` · "
        f"autocop `{'on' if b.get('autocop') else 'off'}`\n"
        f"Fenêtre **{heures:g} h** · {b.get('depuis_iso') or '—'} → {b.get('jusqua_iso') or '—'}"
    )
    carte = embed_systeme(
        f"Bilan nocturne · {heures:g} h",
        desc,
        niche="systeme",
    )
    carte.add_field(
        name="Annonces scannées",
        value=(
            f"**{int(annonces.get('total') or 0)}** au total\n"
            f"DDR5 · {int(annonces.get('ddr5') or 0)}\n"
            f"iPhone · {int(annonces.get('iphone') or 0)}"
        ),
        inline=True,
    )
    carte.add_field(
        name="Vitesse moyenne",
        value=f"**{float(b.get('vitesse_moyenne_detection_ms') or 0):.1f} ms**",
        inline=True,
    )
    carte.add_field(
        name="Blocages",
        value=(
            f"Anti-piège · **{int(bloquees.get('anti_piege') or 0)}**\n"
            f"Score vendeur · **{int(bloquees.get('score_vendeur') or 0)}**\n"
            f"Uniques · {int(bloquees.get('total') or 0)}"
        ),
        inline=True,
    )
    carte.add_field(
        name="Achats",
        value=(
            f"Réels · **{int(achats.get('reels') or 0)}**\n"
            f"Simulés · **{int(achats.get('simules') or 0)}**"
            + (
                f"\nCheckout p50 · {float(achats.get('checkout_ms_p50') or 0):.0f} ms"
                if achats.get("total")
                else ""
            )
        ),
        inline=True,
    )
    carte.add_field(
        name="Watchdog",
        value=(
            f"Statut · **{watchdog.get('statut') or 'inconnu'}**\n"
            f"Scans · {int(watchdog.get('scans') or 0)} · "
            f"erreurs · {int(watchdog.get('erreurs') or 0)}\n"
            f"Dernier scan · {watchdog.get('dernier_scan_iso') or '—'}"
        ),
        inline=True,
    )
    carte.add_field(
        name="Santé session",
        value=(
            f"État · **{session.get('etat') or 'inconnu'}**\n"
            f"{session.get('detail') or 'Lecture d’état uniquement.'}"
        )[:1024],
        inline=True,
    )
    affaires = list(b.get("meilleures_affaires") or [])[:5]
    if affaires:
        texte = "\n".join(_ligne_affaire(i, a) for i, a in enumerate(affaires, 1))
    else:
        texte = "Aucune affaire retenue sur cette fenêtre."
    carte.add_field(name="Top 5 meilleures affaires", value=texte[:1024], inline=False)
    try:
        from recap_reparation import texte_atelier, texte_pepites

        carte.add_field(
            name="🔥 Pépites réparation",
            value=texte_pepites(b.get("pepites_reparation")),
            inline=False,
        )
        carte.add_field(name="🧰 Atelier", value=texte_atelier(b.get("atelier")), inline=False)
    except Exception:
        pass
    try:
        from pipeline_nego import texte_resume_negos

        carte.add_field(name="🤝 Mes négos", value=texte_resume_negos(b.get("negos")), inline=False)
    except Exception:
        pass
    return carte


def enregistrer_commandes(client, owner_getter, root_getter, cfg_getter=None, guild=None):
    """Commande `/bilan` (option heures, défaut 12), propriétaire uniquement."""
    from discord import app_commands
    import discord

    portee = {} if guild is None else {"guild": guild}
    tree = getattr(client, "tree", None)
    if tree is None:
        tree = app_commands.CommandTree(client)
        client.tree = tree
    try:
        from recap_reparation import enregistrer_commande_reparation

        enregistrer_commande_reparation(client, owner_getter, root_getter, cfg_getter, guild)
    except Exception:
        pass
    try:
        from recap_reparation import enregistrer_commande_annonce

        enregistrer_commande_annonce(client, owner_getter, root_getter, cfg_getter, guild)
    except Exception:
        pass
    try:
        from controle_terrain import enregistrer_commande_terrain

        enregistrer_commande_terrain(client, owner_getter, root_getter, cfg_getter, guild)
    except Exception:
        pass
    try:
        from assistant_nego import enregistrer_commande_nego

        enregistrer_commande_nego(client, owner_getter, root_getter, cfg_getter, guild)
    except Exception:
        pass
    try:
        from tresorerie_resell import enregistrer_commande_tresorerie

        enregistrer_commande_tresorerie(client, owner_getter, root_getter, cfg_getter, guild)
    except Exception:
        pass
    try:
        from radar_pepites import enregistrer_commande_pepites

        enregistrer_commande_pepites(client, owner_getter, root_getter, cfg_getter, guild)
    except Exception:
        pass
    try:
        import point_matin

        point_matin.demarrer(client, owner_getter, root_getter, cfg_getter)
    except Exception:
        pass
    if tree.get_command("bilan", guild=guild) is not None:
        return tree

    from securite_discord import (
        REFUS_PROPRIETAIRE,
        brancher_arbre,
        cfg_pour_garde,
        est_proprietaire_discord,
        journal_refus_securite,
    )

    async def _owner():
        o = owner_getter() if callable(owner_getter) else owner_getter
        return int(o) if o is not None else None

    def _cfg_garde():
        owner = owner_getter() if callable(owner_getter) else owner_getter
        cfg = {}
        if cfg_getter is not None:
            cfg = cfg_getter() if callable(cfg_getter) else cfg_getter
            cfg = dict(cfg or {})
        # proprietaire_id = 0 (défaut config.toml) n'est pas un propriétaire :
        # cfg_pour_garde ignore 0 / invalide, puis repli sur l'owner déjà vérifié.
        # Sans aucun identifiant valide, est_proprietaire_discord refuse tout le monde.
        return cfg_pour_garde(cfg, owner)

    brancher_arbre(tree, _cfg_garde)

    @tree.command(
        name="bilan",
        description="Bilan des dernières heures : scans, affaires, blocages et santé",
        **portee,
    )
    @app_commands.describe(heures="Fenêtre en heures (défaut 12, max 168)")
    @app_commands.default_permissions(administrator=True)
    async def bilan(interaction: discord.Interaction, heures: int = HEURES_DEFAUT):
        owner = await _owner()
        cfg = _cfg_garde()
        if not est_proprietaire_discord(interaction.user.id, cfg):
            journal_refus_securite(interaction.user.id, "commande_bilan")
            await interaction.response.send_message(REFUS_PROPRIETAIRE, ephemeral=True)
            return
        root = root_getter() if callable(root_getter) else root_getter
        # Sur une grosse veille, le calcul dure plusieurs secondes : dans un fil à part,
        # il ne bloque ni les alertes ni l'achat, et Discord attend la réponse.
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            payload = await asyncio.to_thread(generer_bilan, heures=heures, root=root, cfg=cfg)
            carte = formater_bilan_discord(payload)
        except Exception:
            await interaction.followup.send("Bilan indisponible pour le moment.", ephemeral=True)
            return
        await interaction.followup.send(embed=carte, ephemeral=True)

    return tree
