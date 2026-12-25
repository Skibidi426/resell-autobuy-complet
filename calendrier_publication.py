"""Calendrier optimal de publication et republication Vinted (cadence humaine).

Croise les pics d'audience Vinted France (soirs de semaine 18h–21h,
week-end 10h–12h et 17h–21h) avec les articles CRM prêts à publier ou
en ligne depuis plus de 7 jours. Espacement anti-ban : jamais de rafale,
max 3 publications / jour par défaut, 45 min minimum plus un jitter
déterministe reproductible. Fuseau Europe/Paris, repli sans tzdata.
Aucun secret, aucun appel réseau. SQLite refermé via le CRM.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from pathlib import Path

from securite_vinted import FUSEAU

JOURS_PLANNING = 7
HEURES_PLANNING_DISCORD = 48
MAX_PUBLICATIONS_JOUR = 3
ESPACEMENT_MIN_MIN = 45
JITTER_MAX_MIN = 12
JOURS_REPUBLICATION = 7

# weekday() : lundi=0 … dimanche=6. Fenêtres [début, fin) en heures locales.
PICS_SEMAINE = ((18, 21),)
PICS_WEEKEND = ((10, 12), (17, 21))
JOURS_SEMAINE = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")

STATUTS_PRETS = frozenset({"recu", "en_vente", "pret", "pret_a_publier"})
STATUTS_EXCLUS = frozenset({"vendu", "annule", "annulé", "achete", "en_transit", "en_reparation"})


def maintenant_paris(maintenant=None):
    """Datetime aware Europe/Paris (repli CET/CEST sans tzdata)."""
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


def _ts(valeur):
    if valeur in (None, ""):
        return None
    if isinstance(valeur, datetime):
        dt = valeur if valeur.tzinfo else valeur.replace(tzinfo=FUSEAU)
        try:
            return dt.timestamp()
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(valeur, (int, float)) and not isinstance(valeur, bool):
        n = float(valeur)
        if n > 1e12:
            n = n / 1000.0
        return n if n > 0 else None
    texte = str(valeur).strip()
    try:
        n = float(texte)
        if n > 1e12:
            n = n / 1000.0
        if n > 0:
            return n
    except ValueError:
        pass
    iso = texte.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        dt = None
        for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%Y-%m-%d %H:%M:%S"):
            try:
                dt = datetime.strptime(texte[:19], fmt)
                break
            except ValueError:
                continue
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=FUSEAU)
    try:
        return dt.timestamp()
    except (OverflowError, OSError, ValueError):
        return None


def pics_du_jour(jour):
    """Fenêtres d'audience Vinted France pour un datetime local."""
    if jour.weekday() >= 5:
        return PICS_WEEKEND
    return PICS_SEMAINE


def jitter_minutes(cle, maximum=JITTER_MAX_MIN):
    """Jitter déterministe 0..maximum minutes, reproductible pour une clé."""
    maximum = max(0, int(maximum))
    digest = hashlib.sha256(str(cle).encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % (maximum + 1)


def charger_inventaire(root=None, inventaire=None):
    if inventaire is not None:
        if isinstance(inventaire, dict):
            inventaire = (
                inventaire.get("inventaire")
                or inventaire.get("articles")
                or inventaire.get("stock")
                or inventaire.get("items")
                or []
            )
        if not isinstance(inventaire, (list, tuple)):
            return []
        return [dict(x) for x in inventaire if isinstance(x, dict)]
    if root is None:
        return []
    racine = Path(root)
    if not (racine / "crm.sqlite").is_file():
        return []
    try:
        import crm

        return list(crm.lister_inventaire(racine) or [])
    except Exception:
        return []


def _jours_en_ligne(item, maintenant):
    item = item or {}
    for cle in (
        "en_ligne_depuis",
        "publie_at",
        "publie_depuis",
        "mis_en_vente_at",
        "updated_at",
        "created_at",
    ):
        ts = _ts(item.get(cle))
        if ts is None:
            continue
        delta = (maintenant.timestamp() - ts) / 86400.0
        return max(0.0, delta)
    return 0.0


def classer_article(item, maintenant=None, jours_republication=JOURS_REPUBLICATION):
    """Retourne (action, jours) : publication, republication, ou None."""
    maintenant = maintenant_paris(maintenant)
    item = item or {}
    statut = str(item.get("statut") or "").strip().lower()
    if statut in STATUTS_EXCLUS:
        return None, 0.0
    if item.get("pret_a_publier") in (True, 1, "1", "true", "oui"):
        return "publication", 0.0
    jours = _jours_en_ligne(item, maintenant)
    if statut == "en_vente" or item.get("en_ligne") in (True, 1, "1", "true"):
        if jours > float(jours_republication):
            return "republication", jours
        return None, jours
    if statut in STATUTS_PRETS or statut in ("", "recu"):
        if statut == "en_vente":
            return None, jours
        return "publication", jours
    return None, jours


def articles_eligibles(inventaire, maintenant=None, jours_republication=JOURS_REPUBLICATION):
    """Articles prêts à publier ou à republier, plus anciens d'abord."""
    maintenant = maintenant_paris(maintenant)
    out = []
    for item in inventaire or []:
        if not isinstance(item, dict):
            continue
        action, jours = classer_article(item, maintenant, jours_republication)
        if not action:
            continue
        ident = item.get("id", item.get("lot_id"))
        out.append(
            dict(
                id=ident,
                titre=str(item.get("titre") or f"Lot {ident}")[:120],
                niche=str(item.get("niche") or ""),
                statut=str(item.get("statut") or ""),
                action=action,
                jours_en_ligne=round(float(jours), 2),
            )
        )
    out.sort(
        key=lambda a: (
            0 if a["action"] == "republication" else 1,
            -float(a.get("jours_en_ligne") or 0.0),
            str(a.get("id") or ""),
        )
    )
    return out


def _debut_fenetre(jour, heure_debut, maintenant):
    debut = jour.replace(hour=int(heure_debut), minute=0, second=0, microsecond=0)
    if debut.tzinfo is None:
        debut = debut.replace(tzinfo=FUSEAU)
    if debut < maintenant:
        # Arrondir à la minute suivante pour rester dans le futur immédiat.
        plus = maintenant.replace(second=0, microsecond=0)
        if plus < maintenant:
            plus = plus + timedelta(minutes=1)
        if plus > debut:
            debut = plus
    return debut


def _fin_fenetre(jour, heure_fin):
    fin = jour.replace(hour=int(heure_fin), minute=0, second=0, microsecond=0)
    if fin.tzinfo is None:
        fin = fin.replace(tzinfo=FUSEAU)
    return fin


def construire_creneaux(
    articles,
    maintenant=None,
    jours=JOURS_PLANNING,
    max_par_jour=MAX_PUBLICATIONS_JOUR,
    espacement_min=ESPACEMENT_MIN_MIN,
):
    """Place les articles sur les pics, cadence humaine, jitter déterministe."""
    maintenant = maintenant_paris(maintenant)
    jours = max(1, min(int(jours or JOURS_PLANNING), 14))
    max_par_jour = max(1, min(int(max_par_jour or MAX_PUBLICATIONS_JOUR), 8))
    espacement_min = max(15, int(espacement_min or ESPACEMENT_MIN_MIN))
    restants = [dict(a) for a in (articles or [])]
    creneaux = []
    dernier = None
    index_global = 0
    for decalage in range(jours):
        jour = (maintenant + timedelta(days=decalage)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        poses_jour = 0
        for heure_debut, heure_fin in pics_du_jour(jour):
            if poses_jour >= max_par_jour or not restants:
                break
            curseur = _debut_fenetre(jour, heure_debut, maintenant)
            fin = _fin_fenetre(jour, heure_fin)
            while poses_jour < max_par_jour and restants and curseur < fin:
                article = restants[0]
                cle = f"{jour.date().isoformat()}|{article.get('id')}|{index_global}|{article.get('action')}"
                jitter = jitter_minutes(cle)
                if dernier is not None:
                    mini = dernier + timedelta(minutes=espacement_min + jitter)
                    if curseur < mini:
                        curseur = mini
                if curseur >= fin:
                    break
                if curseur < maintenant:
                    curseur = maintenant.replace(second=0, microsecond=0)
                    if curseur < maintenant:
                        curseur = curseur + timedelta(minutes=1)
                    if curseur >= fin:
                        break
                restants.pop(0)
                iso = curseur.isoformat()
                creneaux.append(
                    dict(
                        quand=iso,
                        date=curseur.strftime("%Y-%m-%d"),
                        heure=curseur.strftime("%H:%M"),
                        jour_semaine=JOURS_SEMAINE[curseur.weekday()],
                        article_id=article.get("id"),
                        titre=article.get("titre"),
                        niche=article.get("niche"),
                        action=article.get("action"),
                        jours_en_ligne=article.get("jours_en_ligne"),
                        jitter_min=jitter,
                        espacement_min=espacement_min,
                    )
                )
                dernier = curseur
                poses_jour += 1
                index_global += 1
                curseur = curseur + timedelta(minutes=espacement_min)
        if not restants:
            break
    return creneaux, restants


def _verifier_espacement(creneaux, espacement_min=ESPACEMENT_MIN_MIN):
    """True si aucun créneau n'est collé (anti-rafale)."""
    precedents = None
    for creneau in creneaux or []:
        try:
            quand = datetime.fromisoformat(creneau["quand"])
        except (KeyError, TypeError, ValueError):
            return False
        if precedents is not None:
            delta = (quand - precedents).total_seconds() / 60.0
            if delta + 1e-9 < float(espacement_min):
                return False
        precedents = quand
    return True


def calculer_calendrier(
    inventaire=None,
    root=None,
    maintenant=None,
    jours=JOURS_PLANNING,
    max_par_jour=MAX_PUBLICATIONS_JOUR,
    espacement_min=ESPACEMENT_MIN_MIN,
    jours_republication=JOURS_REPUBLICATION,
):
    maintenant = maintenant_paris(maintenant)
    items = charger_inventaire(root, inventaire)
    eligibles = articles_eligibles(items, maintenant, jours_republication)
    creneaux, restants = construire_creneaux(
        eligibles,
        maintenant=maintenant,
        jours=jours,
        max_par_jour=max_par_jour,
        espacement_min=espacement_min,
    )
    par_jour = {}
    for creneau in creneaux:
        par_jour.setdefault(creneau["date"], []).append(creneau)
    jours_payload = []
    for decalage in range(max(1, min(int(jours or JOURS_PLANNING), 14))):
        jour = (maintenant + timedelta(days=decalage)).date().isoformat()
        jours_payload.append(
            dict(
                date=jour,
                creneaux=par_jour.get(jour, []),
                nb=len(par_jour.get(jour, [])),
            )
        )
    return dict(
        ok=True,
        fuseau="Europe/Paris",
        genere_at=maintenant.isoformat(),
        jours=int(jours or JOURS_PLANNING),
        max_publications_jour=int(max_par_jour or MAX_PUBLICATIONS_JOUR),
        espacement_min_min=int(espacement_min or ESPACEMENT_MIN_MIN),
        jitter_max_min=JITTER_MAX_MIN,
        jours_republication=int(jours_republication),
        pics=dict(
            semaine=["18:00-21:00"],
            weekend=["10:00-12:00", "17:00-21:00"],
        ),
        articles_eligibles=eligibles,
        nb_eligibles=len(eligibles),
        creneaux=creneaux,
        nb_creneaux=len(creneaux),
        planning=jours_payload,
        non_places=restants,
        anti_rafale=_verifier_espacement(creneaux, espacement_min),
        publication_auto=False,
        lecture_seule=True,
    )


def creneaux_sous_48h(calendrier, maintenant=None, heures=HEURES_PLANNING_DISCORD):
    maintenant = maintenant_paris(maintenant)
    limite = maintenant + timedelta(hours=int(heures or HEURES_PLANNING_DISCORD))
    out = []
    for creneau in (calendrier or {}).get("creneaux") or []:
        try:
            quand = datetime.fromisoformat(creneau["quand"])
        except (KeyError, TypeError, ValueError):
            continue
        if quand.tzinfo is None:
            quand = quand.replace(tzinfo=FUSEAU)
        if maintenant <= quand <= limite:
            out.append(creneau)
    return out


def payload_calendrier(root=None, cfg=None, query=None, inventaire=None, maintenant=None):
    """GET /api/revente/calendrier — planning 7 jours, lecture seule."""
    cfg = cfg or {}
    query = query or {}
    jours = query.get("jours", JOURS_PLANNING)
    try:
        jours = int(jours)
    except (TypeError, ValueError):
        jours = JOURS_PLANNING
    max_jour = query.get("max_par_jour", cfg.get("max_publications_jour", MAX_PUBLICATIONS_JOUR))
    try:
        max_jour = int(max_jour)
    except (TypeError, ValueError):
        max_jour = MAX_PUBLICATIONS_JOUR
    payload = calculer_calendrier(
        inventaire=inventaire,
        root=root,
        maintenant=maintenant,
        jours=jours,
        max_par_jour=max_jour,
    )
    payload["dry_run"] = bool(cfg.get("dry_run", True))
    payload["source_annonces"] = str(cfg.get("source_annonces", "dossier"))
    payload["autocop"] = bool(cfg.get("autocop", False))
    payload["creneaux_48h"] = creneaux_sous_48h(payload, maintenant=maintenant)
    return payload
