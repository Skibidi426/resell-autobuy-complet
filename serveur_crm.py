"""Routes JSON du CRM local : santé, vendeurs, checkouts, compta, argus et réparation.

Le serveur HTTP historique reste `assistant_ram.py`. Ce module construit
les payloads et traite les routes Argus / coûts de réparation, sans secret
et sans modifier le tableau HTML. Contrôles Host/Origin et réponses restent
gérés par le Handler existant.

Les exports comptables (`/api/compta/export.csv`, `/api/compta/export.html`),
la synthèse kanban (`/api/stock/kanban`) et le repricing stock
(`/api/stock/repricing`) sont aussi exposés ici pour
``Handler.dispatch`` ; ils réutilisent ``self.reply`` et respectent donc
les en-têtes (CSP, cache…) déjà posés par ce dernier.

Le bilan nocturne (`/api/rapport/bilan`) et le manifeste PWA (`/manifest.json`)
suivent le même schéma. Fiscalité URSSAF (`/api/fiscalite/resume`,
`/api/fiscalite/declaration.csv`, `/api/fiscalite/taux`) et suivi colis (`/api/colis/suivi`,
`/api/colis/enregistrer`) sont exposés de la même façon.
Stock pièces iPhone (`/api/pieces/stock`, `/api/pieces/mouvement`) et radar
marché (`/api/marche/tendances`) suivent le même schéma.
Dossiers litige Vinted (`/api/litiges/dossiers`, `/api/litiges/enregistrer`,
`/api/litiges/export`) et sauvegardes CRM (`/api/systeme/backups`,
`/api/systeme/backups/creer`) suivent le même schéma.
Objectifs mensuels (`/api/objectifs/progression`, `/api/objectifs/definir`)
et étiquettes atelier (`/api/stock/etiquette.svg`, `/api/stock/etiquette.html`)
suivent le même schéma.
Allocation du capital (`/api/capital/allocation`) et diagnostics iPhone
(`/api/reparation/diagnostics`, `/api/reparation/diagnostics/enregistrer`,
`/api/reparation/diagnostics/fiche.html`) suivent le même schéma.
Rentabilité : tableau de bord (`/api/rentabilite/tableau`) et gain horaire
(`/api/rentabilite/horaire`, `/api/rentabilite/temps`)
et calendrier de publication (`/api/revente/calendrier`) suivent le même schéma.
Onglet Réparation (`/api/reparations/opportunites`, `/api/reparations/simuler`)
suit le même schéma. L'atelier (`/api/reparations/atelier`, `…/annonce`, POST `…/etape`,
`…/piece`, `…/piece/supprimer`, `…/piece/recue`, `…/piece/garantie`, `…/piece/sav`, `…/qc`)
est traité par `atelier_crm` ; les tarifs, fiches et paniers des fournisseurs
(`/api/reparations/fournisseurs`, `…/panier`, `…/comparatif-grille`, `…/commandes-en-cours`,
POST `…/enregistrer`, `…/supprimer`, `…/fiche`, `…/panier/commander`, `…/commandes/recevoir`)
par `fournisseurs_pieces`.
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path

from horaires_scan import planning_actif
import lecture_checkouts
from score_vendeur import stats_vendeurs
from watchdog_resell import demarrer, snapshot


def _annonces_recentes(root, limite=80):
    root = Path(root)
    rows = []
    try:
        from searcher import database

        with database(root) as db:
            data = db.execute(
                "SELECT data FROM events ORDER BY id DESC LIMIT ?",
                (int(limite),),
            ).fetchall()
        for (brut,) in data:
            try:
                item = json.loads(brut)
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
            if isinstance(item, dict):
                rows.append(item)
    except Exception:
        rows = []
    if rows:
        return rows
    try:
        import crm

        for flux in crm.lister_flux(root, limite=limite) or []:
            rows.append(flux)
    except Exception:
        pass
    return rows


def _composants_sante(root):
    """Composants surveillés avec un état ok / ko connu (jamais « inconnu »)."""
    try:
        import crm

        return crm.sante_composants(root)
    except Exception:
        return {
            nom: dict(composant=nom, statut="ko", detail="santé illisible")
            for nom in ("searcher", "edge_recherche", "edge_achat", "discord")
        }


def payload_sante(root, cfg=None):
    cfg = cfg or {}
    try:
        demarrer(root, cfg)
    except Exception:
        pass
    live = snapshot(root, cfg)
    horaire = planning_actif(cfg)
    stats = dict(live.get("watchdog") or {})
    return dict(
        ok=True,
        dry_run=bool(cfg.get("dry_run", True)),
        source_annonces=str(cfg.get("source_annonces", "dossier")),
        autocop=bool(cfg.get("autocop", False)),
        uptime_s=live.get("uptime_s"),
        dernier_scan_edge_recherche=live.get("dernier_scan_edge_recherche"),
        dernier_scan_iso=live.get("dernier_scan_iso") or "",
        latence_moyenne_detection_ms=live.get("latence_moyenne_detection_ms") or 0.0,
        session_checkout_perso=live.get("session_checkout_perso") or {},
        erreurs_consecutives=int(live.get("erreurs_consecutives") or 0),
        alertes=live.get("alertes") or {},
        dernieres_alertes=live.get("dernieres_alertes") or [],
        horaire_adaptatif=horaire,
        watchdog=stats,
        sante=live,
        composants=_composants_sante(root),
        schema_crm=_schema_crm(root),
    )


def _schema_crm(root):
    """Sous-objet lecture seule : tables et colonnes clés du CRM présentes ou non. Jamais d'erreur."""
    try:
        from radar_pepites import schema_crm

        return schema_crm(root)
    except Exception:
        return dict(ok=False, tables_manquantes=[], colonnes_manquantes=[])


def payload_vendeurs(root, cfg=None, limite=80):
    annonces = _annonces_recentes(root, limite=limite)
    stats = stats_vendeurs(annonces)
    stats["ok"] = True
    stats["limite"] = int(limite)
    return stats


def payload_historique(root, cfg=None, limite=50):
    cfg = cfg or {}
    try:
        n = int(limite)
    except (TypeError, ValueError):
        n = 50
    # Lecture seule : le CRM ne crée ni dossier ni journal (seul le moteur d'achat écrit).
    toutes = lecture_checkouts.lire_checkouts(root)
    return dict(
        ok=True,
        dry_run=bool(cfg.get("dry_run", True)),
        source_annonces=str(cfg.get("source_annonces", "dossier")),
        autocop=bool(cfg.get("autocop", False)),
        limite=n,
        lecture_seule=True,
        journal=lecture_checkouts.resume_journal(root),
        checkouts=lecture_checkouts.lister(limite=n, rows=toutes),
        stats=lecture_checkouts.stats(rows=toutes),
    )


def _query_params(chemin):
    from urllib.parse import parse_qs, urlparse

    brut = str(chemin or "")
    if "?" not in brut:
        return {}
    return {k: v[0] for k, v in parse_qs(urlparse(brut).query).items() if v}


def payload_repricing(root, cfg=None, jours_stagnation=5, jours_retard_colis=7, marge_min_eur=10.0):
    from repricing_stock import analyser_stock

    cfg = cfg or {}
    relais = None
    points = cfg.get("point_relais") or []
    if isinstance(points, (list, tuple)) and points:
        relais = str(points[0])
    elif isinstance(points, str) and points.strip():
        relais = points.strip()
    resultat = analyser_stock(
        root,
        jours_stagnation=jours_stagnation,
        jours_retard_colis=jours_retard_colis,
        marge_min_eur=marge_min_eur,
        point_relais=relais,
    )
    resultat["ok"] = True
    resultat["dry_run"] = bool(cfg.get("dry_run", True))
    resultat["source_annonces"] = str(cfg.get("source_annonces", "dossier"))
    resultat["autocop"] = bool(cfg.get("autocop", False))
    return resultat


def payload_bilan(root, cfg=None, heures=12, depuis=None):
    from rapport_nuit import generer_bilan

    return generer_bilan(heures=heures, depuis=depuis, root=root, cfg=cfg or {})


def payload_manifeste():
    from rapport_nuit import manifeste_pwa

    return manifeste_pwa()


def payload_croissance(root, cfg=None, query=None):
    """GET /api/croissance/simulation — projection compounding, stock tolérant."""
    from simulateur_croissance import payload_simulation

    return payload_simulation(root, query=query or {}, cfg=cfg)


def payload_opportunites(root, cfg=None, query=None):
    """GET /api/opportunites/classement — score 0–100, bases absentes tolérées."""
    from simulateur_croissance import payload_classement

    return payload_classement(root, query=query or {}, cfg=cfg)


def traiter_get(chemin, root, cfg=None, limite=50, heures=12, depuis=None, query=None):
    """Retourne (payload, code) pour les routes CRM JSON connues, sinon None."""
    params = _query_params(chemin)
    chemin = str(chemin or "").split("?", 1)[0]
    query = dict(query or {})
    for cle, valeur in params.items():
        query.setdefault(cle, valeur)
    if limite not in (None, "") and "limite" not in query:
        query["limite"] = limite
    if chemin == "/api/systeme/sante":
        return payload_sante(root, cfg), 200
    if chemin == "/api/systeme/ci":
        from etat_ci import payload_ci

        return payload_ci(), 200
    if chemin == "/api/systeme/vendeurs":
        return payload_vendeurs(root, cfg), 200
    if chemin == "/api/systeme/backups":
        from backup_crm import payload_backups

        return payload_backups(root, cfg), 200
    if chemin.startswith("/api/systeme/"):
        return {}, 404
    if chemin == "/api/checkouts/historique":
        return payload_historique(root, cfg, limite=limite), 200
    if chemin.startswith("/api/checkouts/"):
        return {}, 404
    if chemin == "/api/stock/repricing":
        return (
            payload_repricing(
                root,
                cfg,
                jours_stagnation=query.get("jours_stagnation", params.get("jours_stagnation", 5)),
                jours_retard_colis=query.get(
                    "jours_retard_colis", params.get("jours_retard_colis", 7)
                ),
                marge_min_eur=query.get("marge_min_eur", params.get("marge_min_eur", 10.0)),
            ),
            200,
        )
    if chemin == "/api/rapport/bilan":
        return payload_bilan(root, cfg, heures=heures, depuis=depuis), 200
    if chemin.startswith("/api/rapport/"):
        return {}, 404
    if chemin == "/manifest.json":
        return payload_manifeste(), 200
    if chemin == "/api/multicompte/resume":
        return payload_multicompte(root, cfg), 200
    if chemin == "/api/negociation/resume":
        return payload_negociation(root, cfg), 200
    from vue_multicompte_nego import traiter_get_cockpit as _get_cockpit_api
    cockpit_api = _get_cockpit_api(chemin, root, cfg, query)
    if cockpit_api is not None:
        return cockpit_api
    if chemin.startswith("/api/multicompte/"):
        return {}, 404
    if chemin.startswith("/api/negociation/"):
        return {}, 404
    if chemin == "/api/croissance/simulation":
        return payload_croissance(root, cfg, query), 200
    if chemin.startswith("/api/croissance/"):
        return {}, 404
    if chemin == "/api/opportunites/classement":
        return payload_opportunites(root, cfg, query), 200
    if chemin.startswith("/api/opportunites/"):
        return {}, 404
    if chemin == "/api/securite/vinted":
        return payload_securite_vinted(root, cfg), 200
    if chemin.startswith("/api/securite/"):
        return {}, 404
    from vue_multicompte_nego import traiter_get_cockpit
    cockpit = traiter_get_cockpit(chemin, root, cfg, query)
    if cockpit is not None:
        return cockpit
    if chemin == "/api/tresorerie/resume":
        from tresorerie_resell import resume_tresorerie

        return resume_tresorerie(root, cfg=cfg), 200
    if chemin == "/api/compta/livre-police.csv":
        # CSV servi par routes_get (Content-Disposition dédié), pas en JSON.
        return None
    if chemin == "/api/fiscalite/resume":
        from fiscalite_resell import payload_resume

        return payload_resume(root, query=query, cfg=cfg), 200
    if chemin == "/api/fiscalite/declaration.csv":
        # CSV servi par routes_get (Content-Type text/csv), pas en JSON.
        return None
    if chemin == "/api/fiscalite/taux":
        from fiscalite_resell import charger_reglages_fiscalite, resoudre_taux_urssaf

        taux = resoudre_taux_urssaf(root=root, cfg=cfg)
        overlay = charger_reglages_fiscalite(root)
        return dict(
            ok=True,
            taux_urssaf=taux,
            taux_urssaf_pct=round(taux * 100.0, 4),
            configurable=True,
            source="overlay" if "taux_urssaf" in overlay else "config",
        ), 200
    if chemin.startswith("/api/fiscalite/"):
        return {}, 404
    if chemin == "/api/colis/suivi":
        from suivi_colis import payload_suivi

        return payload_suivi(root, cfg=cfg, query=query), 200
    if chemin.startswith("/api/colis/"):
        return {}, 404
    if chemin == "/api/pieces/stock":
        from stock_pieces import payload_stock

        return payload_stock(root, cfg=cfg, query=query), 200
    if chemin.startswith("/api/pieces/"):
        return {}, 404
    if chemin == "/api/marche/tendances":
        from radar_tendances import payload_tendances

        return payload_tendances(root, cfg=cfg, query=query), 200
    if chemin.startswith("/api/marche/"):
        return {}, 404
    if chemin == "/api/litiges/dossiers":
        from dossier_litige import payload_dossiers

        return payload_dossiers(root, cfg=cfg, query=query), 200
    if chemin == "/api/litiges/export":
        # HTML servi par routes_get (Content-Type text/html), pas en JSON.
        return None
    if chemin.startswith("/api/litiges/"):
        return {}, 404
    if chemin == "/api/objectifs/progression":
        from objectifs_resell import payload_progression

        return payload_progression(root, cfg=cfg, query=query), 200
    if chemin.startswith("/api/objectifs/"):
        return {}, 404
    if chemin in ("/api/stock/etiquette.svg", "/api/stock/etiquette.html"):
        # SVG / HTML servis par routes_get (Content-Type dédié), pas en JSON.
        return None
    if chemin == "/api/capital/allocation":
        from allocation_capital import payload_allocation

        return payload_allocation(root, cfg=cfg, query=query), 200
    if chemin.startswith("/api/capital/"):
        return {}, 404
    if chemin == "/api/reparation/diagnostics":
        from diagnostic_iphone import payload_diagnostics

        return payload_diagnostics(root, cfg=cfg, query=query), 200
    if chemin == "/api/reparation/diagnostics/fiche.html":
        # HTML servi par routes_get (Content-Type text/html), pas en JSON.
        return None
    if chemin == "/api/rentabilite/tableau":
        from tableau_rentabilite import payload_tableau

        return payload_tableau(root, query=query, cfg=cfg), 200
    if chemin == "/api/rentabilite/horaire":
        from rentabilite_horaire import payload_horaire

        return payload_horaire(root, cfg=cfg, query=query), 200
    if chemin.startswith("/api/rentabilite/"):
        return {}, 404
    if chemin == "/api/revente/calendrier":
        from calendrier_publication import payload_calendrier

        return payload_calendrier(root, cfg=cfg, query=query), 200
    if chemin == "/api/reparations/opportunites":
        from reparation_crm import payload_opportunites as payload_reparations

        return payload_reparations(root, cfg=cfg, query=query), 200
    if chemin == "/api/reparations/pieces-a-commander":
        from reparation_crm import payload_pieces_a_commander

        return payload_pieces_a_commander(root, cfg=cfg, query=query), 200
    if chemin.startswith("/api/reparations/"):
        return {}, 404
    return None


def payload_securite_vinted(root, cfg=None):
    """GET /api/securite/vinted — quota, cooldown, verrou Discord, signaux anti-bot.

    Lecture seule : aucun fichier n'est écrit, aucun identifiant Discord exposé.
    """
    from securite_discord import etat_verrouillage
    from securite_vinted import (
        etat_cooldown,
        payload_securite,
        racine_securite,
        resume_signaux_antibot,
    )

    cfg = cfg or {}
    try:
        racine = racine_securite(root)
        payload = payload_securite(racine, cfg)
    except Exception:
        racine = Path(root)
        payload = payload_securite(root, cfg)
    try:
        payload["cooldown_checkout"] = etat_cooldown(racine, cfg)
    except Exception:
        payload["cooldown_checkout"] = dict(
            actif=False, duree_s=payload.get("cooldown_checkout_s", 0), reste_s=0.0,
            dernier_checkout_ts=0.0,
        )
    payload["discord"] = etat_verrouillage(cfg)
    alertes, historique = {}, []
    try:
        from fichiers import lire_json as _lire
        from watchdog_resell import FICHIER as SANTE

        for base in (racine, Path(root)):
            if (Path(base) / SANTE).is_file():
                brut = _lire(Path(base) / SANTE)
                if isinstance(brut, dict):
                    alertes = brut.get("alertes") or {}
                    historique = brut.get("dernieres_alertes") or []
                break
    except Exception:
        alertes, historique = {}, []
    payload["signaux_antibot"] = resume_signaux_antibot(
        alertes, historique, payload.get("pause_antiban")
    )
    payload["ok"] = True
    payload["lecture_seule"] = True
    return payload


def payload_multicompte(root, cfg=None):
    from publication_multicompte import resume_multicompte

    cfg = cfg or {}
    payload = resume_multicompte(root)
    payload["dry_run"] = bool(cfg.get("dry_run", True))
    payload["publication_auto"] = False
    return payload


def payload_negociation(root, cfg=None, limite=40):
    from negociation_auto import resume_negociation

    cfg = cfg or {}
    payload = resume_negociation(root, limite=limite)
    payload["dry_run"] = bool(cfg.get("dry_run", True))
    payload["envoye"] = False
    return payload


_PHOTO_OK = {".jpg", ".jpeg", ".png", ".webp"}


def _dans_brouillons(root, candidat):
    """Résout un chemin et refuse toute sortie de brouillons_vinted/."""
    base = (Path(root) / "brouillons_vinted").resolve()
    try:
        cible = Path(candidat).resolve()
        cible.relative_to(base)
    except (OSError, ValueError):
        raise ValueError("Chemin photo hors brouillons_vinted") from None
    if cible == base:
        raise ValueError("Chemin photo hors brouillons_vinted")
    return base, cible


def resoudre_photo_brouillon(root, data):
    """Photo locale déjà présente dans brouillons_vinted/. Anti path-traversal strict."""
    data = data or {}
    brut = data.get("chemin") or data.get("photo") or data.get("fichier") or ""
    ident = str(data.get("id") or data.get("brouillon") or "").strip()
    nom = str(data.get("fichier") or "").strip()
    if ident and nom and not data.get("chemin"):
        if "/" in nom or "\\" in nom or nom in {".", ".."}:
            raise ValueError("Nom de fichier photo invalide")
        brut = str(Path("brouillons_vinted") / ident / nom)
    texte = str(brut or "").strip()
    if not texte or "\x00" in texte:
        raise ValueError("Chemin photo requis")
    if texte.startswith("~"):
        raise ValueError("Chemin photo invalide")
    relatif = Path(texte)
    if relatif.is_absolute():
        candidat = relatif
    else:
        # Refuse les segments « .. » avant même de résoudre.
        if any(part in {"..", ""} for part in relatif.parts):
            raise ValueError("Chemin photo invalide")
        if relatif.parts and relatif.parts[0] == "brouillons_vinted":
            candidat = Path(root) / relatif
        else:
            candidat = Path(root) / "brouillons_vinted" / relatif
    _base, cible = _dans_brouillons(root, candidat)
    if cible.suffix.lower() not in _PHOTO_OK:
        raise ValueError("Format photo non pris en charge")
    if not cible.is_file():
        raise ValueError("Photo introuvable")
    return cible


def payload_courbe_prix(data):
    from studio_revente import estimer_courbe_prix_revente

    data = data or {}
    return estimer_courbe_prix_revente(
        data.get("categorie") or data.get("niche") or "ddr5",
        data.get("modele") or data.get("titre") or "",
        data.get("etat") or "",
        data.get("prix_achat", data.get("prix", 0)),
        data.get("cout_pieces", 0.0),
    )


def payload_optimiser_photo(root, data):
    from studio_revente import optimiser_photo_naturelle

    source = resoudre_photo_brouillon(root, data)
    dest_nom = str((data or {}).get("sortie") or "").strip()
    if dest_nom:
        if "/" in dest_nom or "\\" in dest_nom or dest_nom in {".", ".."}:
            raise ValueError("Nom de sortie invalide")
        dest = source.with_name(dest_nom)
    else:
        dest = source.with_name(source.stem + "_naturelle.jpg")
    _base, dest = _dans_brouillons(root, dest)
    if dest.suffix.lower() not in {".jpg", ".jpeg"}:
        dest = dest.with_suffix(".jpg")
        _dans_brouillons(root, dest)
    resultat = optimiser_photo_naturelle(source, dest)
    resultat["source"] = str(source)
    resultat["publication_auto"] = False
    return resultat


def traiter_post(chemin, data, root, cfg=None):
    """Retourne (payload, code) pour les POST studio v2, sinon None."""
    chemin = str(chemin or "").split("?", 1)[0]
    if chemin == "/api/revente/courbe-prix":
        return payload_courbe_prix(data), 200
    if chemin == "/api/revente/optimiser-photo":
        return payload_optimiser_photo(root, data), 200
    if chemin == "/api/multicompte/planifier":
        return payload_planifier(root, data), 201
    if chemin == "/api/negociation/simuler":
        return payload_simuler_nego(root, data), 200
    from vue_multicompte_nego import traiter_post_cockpit
    cockpit = traiter_post_cockpit(chemin, data, root, cfg)
    if cockpit is not None:
        return cockpit
    if chemin.startswith("/api/multicompte/"):
        return {}, 404
    if chemin.startswith("/api/negociation/"):
        return {}, 404
    if chemin == "/api/tresorerie/reglages":
        from tresorerie_resell import enregistrer_reglages

        return enregistrer_reglages(root, data), 200
    if chemin == "/api/fiscalite/taux":
        from fiscalite_resell import enregistrer_taux_urssaf

        if not isinstance(data, dict):
            raise ValueError("Corps JSON attendu")
        return enregistrer_taux_urssaf(data, root=root), 200
    if chemin.startswith("/api/fiscalite/"):
        return {}, 404
    if chemin == "/api/colis/enregistrer":
        from suivi_colis import enregistrer_colis

        if not isinstance(data, dict):
            raise ValueError("Corps JSON attendu")
        fiche = enregistrer_colis(data, root=root)
        fiche["ok"] = True
        return fiche, 200
    if chemin.startswith("/api/colis/"):
        return {}, 404
    if chemin == "/api/pieces/mouvement":
        from stock_pieces import enregistrer_mouvement

        if not isinstance(data, dict):
            raise ValueError("Corps JSON attendu")
        return enregistrer_mouvement(data, root=root), 200
    if chemin.startswith("/api/pieces/"):
        return {}, 404
    if chemin == "/api/litiges/enregistrer":
        from dossier_litige import enregistrer_dossier

        if not isinstance(data, dict):
            raise ValueError("Corps JSON attendu")
        fiche = enregistrer_dossier(data, root=root)
        fiche["ok"] = True
        return fiche, 200
    if chemin.startswith("/api/litiges/"):
        return {}, 404
    if chemin == "/api/systeme/backups/creer":
        from backup_crm import payload_creer_backup

        if data is None:
            data = {}
        if not isinstance(data, dict):
            raise ValueError("Corps JSON attendu")
        return payload_creer_backup(root, cfg=cfg, data=data), 201
    if chemin == "/api/objectifs/definir":
        from objectifs_resell import payload_definir

        if not isinstance(data, dict):
            raise ValueError("Corps JSON attendu")
        return payload_definir(data, root=root, cfg=cfg), 200
    if chemin.startswith("/api/objectifs/"):
        return {}, 404
    if chemin == "/api/reparation/diagnostics/enregistrer":
        from diagnostic_iphone import enregistrer_diagnostic

        if not isinstance(data, dict):
            raise ValueError("Corps JSON attendu")
        fiche = enregistrer_diagnostic(data, root=root)
        fiche["ok"] = True
        return fiche, 200
    if chemin == "/api/rentabilite/temps":
        from rentabilite_horaire import enregistrer_temps

        if not isinstance(data, dict):
            raise ValueError("Corps JSON attendu")
        fiche = enregistrer_temps(data, root=root, cfg=cfg)
        fiche["ok"] = True
        return fiche, 200
    if chemin.startswith("/api/rentabilite/"):
        return {}, 404
    if chemin == "/api/reparations/simuler":
        from reparation_crm import payload_simuler

        if not isinstance(data, dict):
            raise ValueError("Corps JSON attendu")
        return payload_simuler(data, root=root, cfg=cfg), 200
    if chemin.startswith("/api/reparations/"):
        return {}, 404
    return None


def payload_planifier(root, data):
    from publication_multicompte import planifier_publication, valider_planification

    propre = valider_planification(data or {})
    pub = planifier_publication(
        root,
        propre,
        mode_assignation=propre.get("mode_assignation") or "round_robin",
    )
    pub["ok"] = True
    pub["publication_auto"] = False
    pub["poste"] = False
    return pub


def payload_simuler_nego(root, data):
    from negociation_auto import simuler_negociation

    if not isinstance(data, dict):
        raise ValueError("Corps JSON attendu")
    resultat = simuler_negociation(root, data)
    resultat["ok"] = True
    resultat["envoye"] = False
    return resultat


def get_export_csv(handler):
    """GET /api/compta/export.csv — CSV UTF-8 (BOM) séparateur « ; »."""
    import compta_export

    mois = handler._qs().get("mois")
    body = compta_export.export_csv(handler.server.root, mois, handler.server.cfg)
    handler.reply(body, content_type="text/csv; charset=utf-8")


def get_export_html(handler):
    """GET /api/compta/export.html — synthèse imprimable style Stripe."""
    import compta_export

    mois = handler._qs().get("mois")
    handler.reply(
        compta_export.export_html(handler.server.root, mois, handler.server.cfg).encode("utf-8"),
        content_type="text/html; charset=utf-8",
    )


def get_stock_kanban(handler):
    """GET /api/stock/kanban — stock par étape (JSON)."""
    import compta_export

    handler.reply(compta_export.synthese_kanban(handler.server.root))


def get_stock_repricing(handler):
    """GET /api/stock/repricing — propositions de baisse et alertes colis (JSON)."""
    q = handler._qs()
    handler.reply(
        payload_repricing(
            handler.server.root,
            handler.server.cfg,
            jours_stagnation=q.get("jours_stagnation", 5),
            jours_retard_colis=q.get("jours_retard_colis", 7),
            marge_min_eur=q.get("marge_min_eur", 10.0),
        )
    )


def _limite(brut, defaut=500):
    if brut in (None, ""):
        return defaut
    try:
        return max(0, min(int(brut), 5000))
    except (TypeError, ValueError) as exc:
        raise ValueError("Limite invalide") from exc


def routes_get(handler, chemin):
    """Comme ``_routes_get`` ; une ValueError portant un ``code_http`` répond ce code.

    Les autres ValueError remontent : le Handler les répond déjà en 400.
    """
    try:
        return _routes_get(handler, chemin)
    except ValueError as exc:
        return _repondre_erreur(handler, exc)


def _repondre_erreur(handler, exc):
    code = getattr(exc, "code_http", None)
    if code is None:
        raise
    handler.reply({"error": str(exc)[:120]}, code)
    return True


_verrou_validation_lbc = threading.Lock()


def _validation_lbc(server, lancer=False):
    with _verrou_validation_lbc:
        processus = getattr(server, "validation_lbc", None)
        code = processus.poll() if processus is not None else None
        en_cours = processus is not None and code is None
        if lancer and not en_cours:
            script = Path(__file__).resolve().with_name("leboncoin_searcher.py")
            server.validation_lbc = subprocess.Popen(
                [sys.executable, str(script), "--validation", "--root", str(Path(server.root).resolve())],
                cwd=script.parent,
            )
            en_cours, code = True, None
        return {"validation_en_cours": en_cours, "code_validation": code}


def _routes_get(handler, chemin):
    """Traite un GET Argus / réparation ; renvoie True si la route est prise en charge."""
    racine = handler.server.root
    if chemin == "/api/recherche":
        from etiquettes_annonce import completer_en_fond
        from recherche_crm import rechercher

        reponse = rechercher(racine, handler._qs(), cache_s=20)
        handler.reply(dict(reponse, etiquettes_en_cours=completer_en_fond(racine)))
        return True
    if chemin == "/api/offres-vinted":
        import offre_vinted
        import reponses_vinted

        handler.reply(dict(active=offre_vinted.active(handler.server.cfg), lecture=reponses_vinted.active(handler.server.cfg), offres=offre_vinted.resume(racine)))
        return True
    if chemin == "/api/reponses-vinted":
        import reponses_vinted

        handler.reply(dict(active=reponses_vinted.active(handler.server.cfg), reponses=reponses_vinted.resume(racine)))
        return True
    if chemin == "/api/mes-annonces":
        import mes_annonces

        handler.reply(dict(active=mes_annonces.active(handler.server.cfg), rapports=mes_annonces.rapports(racine)))
        return True
    if chemin == "/api/mobile/statut":
        from acces_distant import payload_statut_mobile
        from assistant_ram import etat_parent

        handler.reply(
            payload_statut_mobile(
                racine,
                handler.server.cfg,
                worker=getattr(handler.server, "worker", None),
                parent=etat_parent(),
            )
        )
        return True
    if chemin == "/api/mobile/annonces":
        from flux_crm import payload_flux_annonces

        plateforme = handler._qs().get("plateforme", "toutes")
        flux = payload_flux_annonces(racine, handler.server.cfg, {
            "plateforme": plateforme, "limit": 25, "admissibles": True,
        })
        champs = ("id", "titre", "plateforme", "niche", "prix", "url")
        handler.reply({"annonces": [
            {champ: annonce[champ] for champ in champs} for annonce in flux["annonces"]
        ]})
        return True
    if chemin == "/api/stock/audit-reparations":
        from crm import audit_reparations
        handler.reply(audit_reparations(racine))
        return True
    if chemin == "/api/leboncoin/etat":
        from leboncoin_searcher import etat_crm

        validation = _validation_lbc(handler.server)
        handler.reply({**etat_crm(racine, handler.server.cfg), **validation})
        return True
    if chemin.startswith("/api/leboncoin/"):
        import routes_leboncoin

        if routes_leboncoin.gerer_get(handler, chemin, racine):
            return True
    q = handler._qs()
    if chemin == "/api/argus/resume":
        import argus_vinted

        regles = q.get("regles")
        if regles in (None, ""):
            regles = None
        elif str(regles).lower() in ("1", "true", "oui"):
            import regles_autocop

            regles = regles_autocop.lister_regles(racine)
        else:
            regles = []
        handler.reply(argus_vinted.resume(racine, regles=regles, limite=_limite(q.get("limite"), 200)))
        return True
    if chemin == "/api/reparation/couts":
        import couts_reparation

        handler.reply(couts_reparation.couts_publics())
        return True
    if chemin == "/api/radar/pepites":
        from radar_pepites import radar_pepites

        handler.reply(radar_pepites(racine, cfg=handler.server.cfg, query=q))
        return True
    if chemin.startswith("/api/radar/"):
        handler.reply({"error": "Route inconnue"}, 404)
        return True
    if chemin == "/api/tresorerie/resume":
        from tresorerie_resell import resume_tresorerie

        handler.reply(resume_tresorerie(racine, cfg=handler.server.cfg))
        return True
    if chemin == "/api/ventes/suivi":
        from suivi_ventes import lire_suivi

        handler.reply(lire_suivi(racine))
        return True
    if chemin.startswith("/api/ventes/"):
        handler.reply({"error": "Route inconnue"}, 404)
        return True
    if chemin == "/api/compta/livre-police.csv":
        from tresorerie_resell import livre_police_csv, nom_fichier_livre

        handler.reply(
            livre_police_csv(racine, cfg=handler.server.cfg).encode("utf-8"),
            content_type="text/csv; charset=utf-8",
            entetes={"Content-Disposition": f'attachment; filename="{nom_fichier_livre()}"'},
        )
        return True
    if chemin == "/api/fiscalite/resume":
        from fiscalite_resell import payload_resume

        handler.reply(payload_resume(racine, query=q, cfg=handler.server.cfg))
        return True
    if chemin == "/api/fiscalite/declaration.csv":
        from fiscalite_resell import declaration_csv_depuis_query

        body = declaration_csv_depuis_query(racine, query=q, cfg=handler.server.cfg)
        handler.reply(body, content_type="text/csv; charset=utf-8")
        return True
    if chemin == "/api/fiscalite/taux":
        from fiscalite_resell import charger_reglages_fiscalite, resoudre_taux_urssaf

        taux = resoudre_taux_urssaf(root=racine, cfg=handler.server.cfg)
        overlay = charger_reglages_fiscalite(racine)
        handler.reply(
            dict(
                ok=True,
                taux_urssaf=taux,
                taux_urssaf_pct=round(taux * 100.0, 4),
                configurable=True,
                source="overlay" if "taux_urssaf" in overlay else "config",
            )
        )
        return True
    if chemin == "/api/colis/suivi":
        from suivi_colis import payload_suivi

        handler.reply(payload_suivi(racine, cfg=handler.server.cfg, query=q))
        return True
    if chemin == "/api/pieces/stock":
        from stock_pieces import payload_stock

        handler.reply(payload_stock(racine, cfg=handler.server.cfg, query=q))
        return True
    if chemin == "/api/marche/tendances":
        from radar_tendances import payload_tendances

        handler.reply(payload_tendances(racine, cfg=handler.server.cfg, query=q))
        return True
    if chemin == "/api/litiges/dossiers":
        from dossier_litige import payload_dossiers

        handler.reply(payload_dossiers(racine, cfg=handler.server.cfg, query=q))
        return True
    if chemin == "/api/litiges/export":
        from dossier_litige import payload_export_html

        ident = q.get("id") or q.get("dossier_id") or ""
        html = payload_export_html(racine, ident)
        handler.reply(html.encode("utf-8"), content_type="text/html; charset=utf-8")
        return True
    if chemin.startswith("/api/litiges/"):
        handler.reply({}, 404)
        return True
    if chemin == "/api/systeme/backups":
        from backup_crm import payload_backups

        handler.reply(payload_backups(racine, cfg=handler.server.cfg))
        return True
    if chemin == "/api/objectifs/progression":
        from objectifs_resell import payload_progression

        handler.reply(payload_progression(racine, cfg=handler.server.cfg, query=q))
        return True
    if chemin.startswith("/api/objectifs/"):
        handler.reply({}, 404)
        return True
    if chemin == "/api/stock/etiquette.svg":
        from etiquettes_stock import payload_svg

        code = q.get("code") or q.get("code_lot") or ""
        svg = payload_svg(code)
        handler.reply(svg.encode("utf-8"), content_type="image/svg+xml")
        return True
    if chemin == "/api/stock/etiquette.html":
        from etiquettes_stock import LotIntrouvable, payload_html_lot

        ident = q.get("id") or q.get("lot_id") or ""
        try:
            html, _fiche = payload_html_lot(racine, ident)
        except LotIntrouvable:
            handler.reply({"error": "Lot introuvable"}, 404)
            return True
        handler.reply(html.encode("utf-8"), content_type="text/html; charset=utf-8")
        return True
    if chemin == "/api/capital/allocation":
        from allocation_capital import payload_allocation

        handler.reply(payload_allocation(racine, cfg=handler.server.cfg, query=q))
        return True
    if chemin.startswith("/api/capital/"):
        handler.reply({}, 404)
        return True
    if chemin == "/api/reparation/diagnostics":
        from diagnostic_iphone import payload_diagnostics

        handler.reply(payload_diagnostics(racine, cfg=handler.server.cfg, query=q))
        return True
    if chemin == "/api/reparation/diagnostics/fiche.html":
        from diagnostic_iphone import DiagnosticIntrouvable, payload_fiche_html

        ident = q.get("id") or q.get("diag_id") or ""
        try:
            html = payload_fiche_html(racine, ident)
        except DiagnosticIntrouvable:
            handler.reply({"error": "Diagnostic introuvable"}, 404)
            return True
        handler.reply(html.encode("utf-8"), content_type="text/html; charset=utf-8")
        return True
    if chemin == "/api/rentabilite/horaire":
        from rentabilite_horaire import payload_horaire

        handler.reply(payload_horaire(racine, cfg=handler.server.cfg, query=q))
        return True
    if chemin == "/api/rentabilite/tableau":
        from tableau_rentabilite import payload_tableau

        handler.reply(payload_tableau(racine, query=q, cfg=handler.server.cfg))
        return True
    if chemin.startswith("/api/rentabilite/"):
        handler.reply({}, 404)
        return True
    if chemin == "/api/revente/calendrier":
        from calendrier_publication import payload_calendrier

        handler.reply(payload_calendrier(racine, cfg=handler.server.cfg, query=q))
        return True
    if chemin == "/api/reparations/opportunites":
        from reparation_crm import payload_opportunites as payload_reparations

        handler.reply(payload_reparations(racine, cfg=handler.server.cfg, query=q))
        return True
    if chemin == "/api/reparations/pieces-a-commander":
        from reparation_crm import payload_pieces_a_commander

        handler.reply(payload_pieces_a_commander(racine, cfg=handler.server.cfg, query=q))
        return True
    if chemin.startswith("/api/reparations/atelier"):
        from atelier_crm import route_get

        payload = route_get(chemin, racine, handler.server.cfg, q)
        handler.reply(payload or {}, 200 if payload else 404)
        return True
    if chemin.startswith("/api/reparations/fournisseurs"):
        from fournisseurs_pieces import route_get

        payload = route_get(chemin, racine, handler.server.cfg, q)
        handler.reply(payload or {}, 200 if payload else 404)
        return True
    if chemin.startswith("/api/reparations/"):
        handler.reply({}, 404)
        return True
    if chemin == "/api/nego/suivi":
        from pipeline_nego import lister_suivi

        handler.reply(lister_suivi(racine, inclure_archivees=str(q.get("archivees") or "") in ("1", "true", "oui")))
        return True
    if chemin.startswith("/api/nego/"):
        handler.reply({}, 404)
        return True
    return False


def payload_marge_reparation(data):
    """Marge nette d'un flip iPhone (pièces + frais Vinted/port), en euros."""
    import couts_reparation

    data = data or {}
    defauts = data.get("defauts") or []
    if not isinstance(defauts, list):
        raise ValueError("defauts doit être une liste")
    out = couts_reparation.calculer_marge_reparation(
        data.get("modele"),
        [str(d)[:40] for d in defauts[:20]],
        data.get("prix_achat"),
        data.get("prix_revente_estime"),
    )
    out["modele"] = couts_reparation.normaliser_modele(data.get("modele"))
    return out


def payload_lecture_annonce(data, cfg):
    """Ce que le filtre lit dans une annonce, et si le chercheur l'écarte avant les règles.

    Affichage seulement : rien n'est enregistré et aucune décision n'en dépend.
    """
    from lecture_description import lire
    from niches import analyse_iphone
    from searcher import analyse_ddr5

    if not isinstance(data, dict):
        raise ValueError("Corps JSON attendu")
    titre, description = (str(data.get(k) or "").strip() for k in ("titre", "description"))
    if not titre or not description:
        raise ValueError("Titre et description requis")
    # Même coupée, la niche iPhone reste essayable dans le simulateur.
    niche = "iphone" if "iphone" in titre.lower().replace(" ", "") else "ddr5"
    fiche = (analyse_iphone if niche == "iphone" else analyse_ddr5)(
        dict(
            data,
            url="https://www.vinted.fr/items/1",
            titre=titre,
            description=description,
            prix=str(data.get("prix") or "").strip().replace(",", "."),
            disponible=True,
        ),
        cfg,
    )
    lu = lire(titre, description, niche)
    return dict(
        niche=niche,
        motif=fiche.get("motif") or "",
        verdict=lu["verdict"],
        refus=lu["refus"],
        doutes=lu["doutes"],
    )


def routes_post(handler, chemin, data):
    """Comme ``_routes_post`` ; une ValueError portant un ``code_http`` répond ce code.

    Les autres ValueError remontent : le Handler les répond déjà en 400.
    """
    if handler.command == "PATCH" and chemin.startswith("/api/ventes/"):
        from suivi_ventes import modifier_expedition

        morceaux = chemin.strip("/").split("/")
        if len(morceaux) != 4 or morceaux[1] != "ventes" or morceaux[3] != "expedition" or not morceaux[2].isdigit():
            handler.reply({"error": "Route inconnue"}, 404)
            return True
        try:
            handler.reply(modifier_expedition(handler.server.root, morceaux[2], data))
        except ValueError as exc:
            handler.reply({"error": str(exc)[:160]}, getattr(exc, "code_http", 400))
        return True
    if handler.command == "PATCH" and chemin.startswith("/api/nego/"):
        from assistant_nego import ErreurNego
        from pipeline_nego import modifier_suivi

        try:
            morceaux = chemin.strip("/").split("/")
            if len(morceaux) != 4 or morceaux[2] != "suivi":
                handler.reply({}, 404)
                return True
            handler.reply(modifier_suivi(handler.server.root, morceaux[3], data))
        except ErreurNego as exc:
            handler.reply({"error": str(exc)[:160]}, getattr(exc, "code_http", 400))
        return True
    if handler.command != "POST":
        handler.reply({"error": "Méthode non autorisée"}, 405)
        return True
    try:
        return _routes_post(handler, chemin, data)
    except ValueError as exc:
        return _repondre_erreur(handler, exc)


def _routes_post(handler, chemin, data):
    """Traite un POST Argus / réparation / colis ; renvoie True si la route est prise en charge."""
    if chemin == "/api/stock/corriger-reparation":
        from crm import corriger_reparation
        handler.reply(corriger_reparation(handler.server.root, data))
        return True
    if chemin == "/api/leboncoin/validation":
        try:
            validation = _validation_lbc(handler.server, lancer=True)
        except OSError:
            handler.reply({"error": "Impossible de lancer la validation Leboncoin."}, 503)
        else:
            handler.reply(validation, 202)
        return True
    if chemin.startswith("/api/leboncoin/"):
        import routes_leboncoin

        if routes_leboncoin.gerer_post(handler, chemin, data, handler.server.root):
            return True
    if chemin == "/api/annonce/lecture":
        handler.reply(payload_lecture_annonce(data, handler.server.cfg))
        return True
    if chemin == "/api/reparation/marge":
        handler.reply(payload_marge_reparation(data))
        return True
    if chemin == "/api/reparations/simuler":
        from reparation_crm import payload_simuler

        if not isinstance(data, dict):
            raise ValueError("Corps JSON attendu")
        handler.reply(payload_simuler(data, root=handler.server.root, cfg=handler.server.cfg))
        return True
    if chemin.startswith("/api/reparations/atelier"):
        from atelier_crm import route_post

        payload = route_post(chemin, data, handler.server.root, handler.server.cfg)
        handler.reply(payload or {}, 200 if payload else 404)
        return True
    if chemin.startswith("/api/reparations/fournisseurs"):
        from fournisseurs_pieces import route_post

        payload = route_post(chemin, data, handler.server.root)
        handler.reply(payload or {}, 200 if payload else 404)
        return True
    if chemin.startswith("/api/reparations/"):
        handler.reply({}, 404)
        return True
    if chemin == "/api/tresorerie/reglages":
        from tresorerie_resell import enregistrer_reglages

        handler.reply(enregistrer_reglages(handler.server.root, data))
        return True
    if chemin == "/api/fiscalite/taux":
        from fiscalite_resell import enregistrer_taux_urssaf

        if not isinstance(data, dict):
            raise ValueError("Corps JSON attendu")
        handler.reply(enregistrer_taux_urssaf(data, root=handler.server.root))
        return True
    if chemin.startswith("/api/fiscalite/"):
        handler.reply({}, 404)
        return True
    if chemin == "/api/colis/enregistrer":
        from suivi_colis import enregistrer_colis

        if not isinstance(data, dict):
            raise ValueError("Corps JSON attendu")
        fiche = enregistrer_colis(data, root=handler.server.root)
        fiche["ok"] = True
        handler.reply(fiche)
        return True
    if chemin == "/api/pieces/mouvement":
        from stock_pieces import enregistrer_mouvement

        if not isinstance(data, dict):
            raise ValueError("Corps JSON attendu")
        handler.reply(enregistrer_mouvement(data, root=handler.server.root))
        return True
    if chemin.startswith("/api/pieces/") or chemin.startswith("/api/marche/"):
        handler.reply({}, 404)
        return True
    if chemin == "/api/litiges/enregistrer":
        from dossier_litige import enregistrer_dossier

        if not isinstance(data, dict):
            raise ValueError("Corps JSON attendu")
        fiche = enregistrer_dossier(data, root=handler.server.root)
        fiche["ok"] = True
        handler.reply(fiche)
        return True
    if chemin.startswith("/api/litiges/"):
        handler.reply({}, 404)
        return True
    if chemin == "/api/systeme/backups/creer":
        from backup_crm import payload_creer_backup

        if data is None:
            data = {}
        if not isinstance(data, dict):
            raise ValueError("Corps JSON attendu")
        handler.reply(payload_creer_backup(handler.server.root, cfg=handler.server.cfg, data=data), 201)
        return True
    if chemin == "/api/objectifs/definir":
        from objectifs_resell import payload_definir

        if not isinstance(data, dict):
            raise ValueError("Corps JSON attendu")
        handler.reply(payload_definir(data, root=handler.server.root, cfg=handler.server.cfg))
        return True
    if chemin.startswith("/api/objectifs/"):
        handler.reply({}, 404)
        return True
    if chemin == "/api/reparation/diagnostics/enregistrer":
        from diagnostic_iphone import enregistrer_diagnostic

        if not isinstance(data, dict):
            raise ValueError("Corps JSON attendu")
        fiche = enregistrer_diagnostic(data, root=handler.server.root)
        fiche["ok"] = True
        handler.reply(fiche)
        return True
    if chemin == "/api/rentabilite/temps":
        from rentabilite_horaire import enregistrer_temps

        if not isinstance(data, dict):
            raise ValueError("Corps JSON attendu")
        fiche = enregistrer_temps(data, root=handler.server.root, cfg=handler.server.cfg)
        fiche["ok"] = True
        handler.reply(fiche)
        return True
    if chemin.startswith("/api/rentabilite/"):
        handler.reply({}, 404)
        return True
    if chemin == "/api/nego/calculer":
        from assistant_nego import payload_calculer

        if isinstance(data, dict) and (
            data.get("contre_offre_vendeur_centimes") not in (None, "")
            or data.get("contre_offre_vendeur_euros") not in (None, "")
        ):
            from pipeline_nego import verdict_depuis_payload

            plan = verdict_depuis_payload(data, root=handler.server.root, cfg=handler.server.cfg)
            if isinstance(plan, dict):
                plan["tresorerie"] = indicateur_tresorerie(handler.server.root, plan)
            handler.reply(plan)
            return True
        plan = payload_calculer(data, root=handler.server.root, cfg=handler.server.cfg)
        if isinstance(plan, dict):
            plan["tresorerie"] = indicateur_tresorerie(handler.server.root, plan)
        handler.reply(plan)
        return True
    if chemin == "/api/nego/suivi":
        from assistant_nego import suivi_nego

        if not isinstance(data, dict):
            raise ValueError("Corps JSON attendu")
        handler.reply(suivi_nego(handler.server.root, data if data.get("enregistrer") else None))
        return True
    if chemin.startswith("/api/nego/suivi/") and chemin.endswith("/convertir"):
        from assistant_nego import ErreurNego
        from pipeline_nego import convertir_en_stock

        morceaux = chemin.strip("/").split("/")
        if len(morceaux) != 5 or morceaux[2] != "suivi":
            handler.reply({}, 404)
            return True
        try:
            handler.reply(convertir_en_stock(handler.server.root, morceaux[3], data))
        except ErreurNego as exc:
            handler.reply({"error": str(exc)[:160]}, getattr(exc, "code_http", 400))
        return True
    if chemin.startswith("/api/nego/"):
        handler.reply({}, 404)
        return True
    if chemin == "/api/terrain/verifier":
        from controle_terrain import payload_verifier

        handler.reply(payload_verifier(data, root=handler.server.root))
        return True
    if chemin.startswith("/api/terrain/"):
        handler.reply({"error": "Route inconnue"}, 404)
        return True
    if chemin != "/api/argus/backtest":
        return False
    import argus_vinted

    if not isinstance(data, dict):
        raise ValueError("Corps JSON attendu")
    regles = data.get("regles")
    if regles is None:
        regles = []
    if not isinstance(regles, list):
        raise ValueError("regles doit être une liste")
    handler.reply(
        argus_vinted.simuler_backtest(
            handler.server.root, regles, limite=_limite(data.get("limite"))
        )
    )
    return True




# ------------------------------------------------------------------ Corps des requêtes refusées

LIMITE_CORPS = 65536
LIMITE_CORPS_PHOTO = 8_000_000
DRAIN_ATTENTE_S = 2.0


def drainer_corps_borne(handler):
    """Lit et jette le corps non lu d'une requête refusée tôt (403, 413, 400...).

    Sous Windows, fermer un socket alors que des octets reçus n'ont pas été lus envoie un
    RST : le client voit « ConnectionAbortedError: [WinError 10053] » au lieu de la réponse.
    Le drainage est borné : seulement si Content-Length est connu et ne dépasse pas la limite
    déjà appliquée à la route (jamais illimité, jamais de corps chunked). Au-delà, ou si le
    client n'envoie pas tout dans le délai, la connexion est simplement fermée ensuite.
    """
    if getattr(handler, "_corps_draine", False):
        return
    handler._corps_draine = True
    if getattr(handler, "_corps_lu", False):
        return
    if getattr(handler, "command", None) not in ("POST", "PATCH", "PUT", "DELETE"):
        return
    entetes = getattr(handler, "headers", None)
    if entetes is None:
        return
    if "chunked" in str(entetes.get("Transfer-Encoding") or "").lower():
        handler.close_connection = True
        return
    brut = entetes.get("Content-Length")
    if brut in (None, ""):
        return
    try:
        taille = int(str(brut).strip())
    except (TypeError, ValueError):
        handler.close_connection = True
        return
    if taille <= 0:
        return
    chemin = str(getattr(handler, "path", "") or "").split("?", 1)[0]
    limite = LIMITE_CORPS_PHOTO if chemin == "/api/revente/photo" else LIMITE_CORPS
    if taille > limite:
        # Corps trop gros : on ne le lit pas (protection contre les corps volumineux).
        handler.close_connection = True
        return
    connexion = getattr(handler, "connection", None)
    ancien = None
    try:
        if connexion is not None:
            ancien = connexion.gettimeout()
            connexion.settimeout(DRAIN_ATTENTE_S)
        reste = taille
        while reste > 0:
            bloc = handler.rfile.read(min(reste, 65536))
            if not bloc:
                break
            reste -= len(bloc)
        if reste > 0:
            handler.close_connection = True
    except (OSError, ValueError, AttributeError):
        handler.close_connection = True
    finally:
        handler._corps_lu = True
        try:
            if connexion is not None:
                connexion.settimeout(ancien)
        except OSError:
            pass


def indicateur_tresorerie(root, plan):
    """Petit objet « Finançable cash libre » pour un plan de négociation. Lecture seule.

    Tolérant : base, table ou réglages absents donnent le budget par défaut (230 €).
    """
    from tresorerie_resell import resume_tresorerie

    try:
        budget = int(resume_tresorerie(root)["budget_prochain_achat_cts"]) if root is not None else None
    except Exception:
        budget = None
    if budget is None:
        return None
    offre = plan.get("offre_ouverture_centimes") if isinstance(plan, dict) else None
    plafond = plan.get("prix_max_rentable_centimes") if isinstance(plan, dict) else None
    offre = int(offre) if isinstance(offre, int) and not isinstance(offre, bool) else None
    plafond = int(plafond) if isinstance(plafond, int) and not isinstance(plafond, bool) else None
    return dict(
        budget_prochain_achat_cts=budget,
        financable_offre=offre is not None and offre <= budget,
        financable_plafond=plafond is not None and plafond <= budget,
        manque_offre_cts=max(0, offre - budget) if offre is not None else None,
        manque_plafond_cts=max(0, plafond - budget) if plafond is not None else None,
        offre_ouverture_cts=offre,
        prix_max_rentable_cts=plafond,
    )
