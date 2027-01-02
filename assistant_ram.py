"""Tableau local, supervision du Searcher et aide au contrôle."""

import copy
import json
import logging
import multiprocessing as mp
import os
import re
import subprocess
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from filtre_iphone import cotes_revente
from journal_arret import cause, noter_arret
from plateformes import verrouiller_leboncoin
from searcher import (
    JOURNAL,
    ROOT,
    analyse,
    cents,
    config,
    database,
    plafond_livre_centimes,
    run,
    source_vinted_active,
)


STATIC = ROOT / "static"
STATIC_MIME = {
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}
_NOM_STATIC = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\.[a-z0-9]{2,5}")
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "connect-src 'self'; img-src 'self' data: blob: https://*.vinted.net https://*.vinted.fr https://*.leboncoin.fr; font-src 'self'; "
    "manifest-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
)


def fichier_statique(chemin, base=None):
    """Résout ``/static/<nom>`` dans ``static/`` ; ``None`` si refusé ou absent.

    Un seul niveau, nom strict (pas de ``..``, de ``%``, de barre ni d'antislash),
    extension en liste blanche et contrôle final après résolution.
    """
    nom = str(chemin or "")[len("/static/"):]
    if not _NOM_STATIC.fullmatch(nom):
        return None
    mime = STATIC_MIME.get(Path(nom).suffix.lower())
    if mime is None:
        return None
    dossier = Path(base or STATIC).resolve()
    try:
        cible = (dossier / nom).resolve()
    except OSError:
        return None
    if cible.parent != dossier or not cible.is_file():
        return None
    return cible, mime


def reevaluate(data, cfg):
    item = json.loads(data)
    if not cfg:
        return item
    amount = item["prix"]
    item["prix"] = f"{amount // 100}.{amount % 100:02d}"
    return analyse(item, cfg)


_ANALYSES = {}  # annonces déjà analysées pour l'affichage ; l'achat et sa vérification recalculent toujours tout
_ANALYSES_MAX = 600
_VERROU_ANALYSES = threading.Lock()


def _reglages_lus(root, cfg):
    """Change dès qu'un réglage utilisé par l'analyse change."""
    marques = [json.dumps(cfg, sort_keys=True, default=str)]
    for dossier in (Path(root), Path(__file__).resolve().parent):
        for nom in ("rentabilite.json", "calibrage_autobuy.json"):
            try:
                s = (dossier / nom).stat()
                marques.append(f"{s.st_mtime_ns}-{s.st_size}")
            except OSError:
                marques.append("")
    return "|".join(marques)


def _analyse_affichee(data, cfg, reglages):
    """``reevaluate`` gardé en mémoire : analyser 100 iPhone prend plus de 20 s sur un petit PC."""
    cle = (reglages, data)
    with _VERROU_ANALYSES:  # deux pages ouvertes en même temps se partagent le travail
        item = _ANALYSES.get(cle)
        if item is None:
            item = reevaluate(data, cfg)
            while len(_ANALYSES) >= _ANALYSES_MAX:
                del _ANALYSES[next(iter(_ANALYSES))]
            _ANALYSES[cle] = item
    return copy.deepcopy(item)


def check(root, cfg, d):
    with database(root) as db:
        row = db.execute(
            "SELECT id,data FROM events WHERE url=(SELECT url FROM events WHERE id=?) ORDER BY id DESC LIMIT 1",
            (int(d["id"]),),
        ).fetchone()
    if not row or row[0] != int(d["id"]):
        raise ValueError("Annonce modifiée, recharge la fiche.")
    old = reevaluate(row[1], cfg)
    current = analyse(dict(d, url=old["url"]), cfg)
    if old["motif"] or current["motif"]:
        raise ValueError(current["motif"] or old["motif"])
    if any(current[k] != old[k] for k in ("prix", "format", "go")):
        raise ValueError("Prix ou caractéristiques modifiés. Réimporte la fiche.")
    delivery, protection = cents(d["port"]), cents(d["protection"])
    total = current["prix"] + delivery + protection
    if total != cents(d["total"]):
        raise ValueError("Le total affiché ne correspond pas au calcul.")
    return dict(total=total, ok=total <= plafond_livre_centimes(cfg))


def history(root, before=0, cfg=None):
    with database(root) as db:
        rows = db.execute(
            """SELECT id,data,ts,ms,NOT EXISTS
          (SELECT 1 FROM events b WHERE b.url=a.url AND b.id>a.id)
          FROM events a WHERE id<? ORDER BY id DESC LIMIT 100""",
            (before or 2**63 - 1,),
        ).fetchall()
    reglages = _reglages_lus(root, cfg) if cfg else ""
    out = [
        dict(
            _analyse_affichee(data, cfg, reglages) if latest and cfg else json.loads(data),
            id=i,
            ts=t,
            ms=round(ms, 2),
            latest=bool(latest),
        )
        for i, data, t, ms, latest in rows
    ]
    # Cotes iPhone calculées ici, jamais enregistrées avec l'annonce : une fiche
    # modifiée serait prise pour une nouvelle version et signalée une seconde fois.
    for row in out:
        if row.get("niche") == "iphone":
            row.update(cotes_revente(row.get("modele_filtre") or row.get("modele"), row.get("go") or 0))
    try:
        from regles_autocop import enrichir_annonce

        for row in out:
            enrichir_annonce(root, row)
    except Exception:
        pass
    try:
        import avis_claude

        avis_claude.attacher(root, out)
    except Exception:
        logging.warning("Avis de Claude illisibles")
    # enrichir_annonce recalcule decision_regle : jamais « autobuy » hors Vinted.
    for row in out:
        verrouiller_leboncoin(row)
    return out


def etat_parent():
    """None si le CRM tourne en autonome, sinon True/False selon que le processus parent vit encore."""
    try:
        parent = mp.parent_process()
        return None if parent is None else bool(parent.is_alive())
    except Exception:
        logging.warning("État du processus parent illisible")
        return False


def enqueue(root, data):
    folder = root / "entree"
    folder.mkdir(exist_ok=True, parents=True)
    file = folder / f"{time.time_ns()}-{uuid.uuid4().hex}.tmp"
    file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    file.rename(file.with_suffix(".json"))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, obj, code=200, content_type=None, entetes=None):
        # Refus avant lecture du corps (403, 413...) : drainer le corps, borne, avant de repondre.
        from serveur_crm import drainer_corps_borne

        drainer_corps_borne(self)
        html = isinstance(obj, bytes)
        body = obj if html else json.dumps(obj).encode()
        self.send_response(code)
        if content_type:
            mime = content_type
        elif html and body[:15].lstrip().lower().startswith(b"<!doctype"):
            mime = "text/html; charset=utf-8"
        elif html:
            mime = "text/html; charset=utf-8"
        else:
            mime = "application/json; charset=utf-8"
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for nom, valeur in (entetes or {}).items():
            self.send_header(nom, valeur)
        self.end_headers()
        self.wfile.write(body)

    def _flux_direct(self):
        """Un instantané puis les changements, sans transaction ouverte entre deux lectures."""
        from flux_crm import payload_flux_annonces

        s = self.server
        filtres = self._qs()
        donnees = payload_flux_annonces(s.root, s.cfg, filtres)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", CSP)
        self.end_headers()
        precedent = None
        self.connection.settimeout(5)
        try:
            while True:
                etat = donnees["dernier_id"], donnees["mode_pause"]
                if etat != precedent:
                    trame = f"data: {json.dumps(donnees)}\n\n"
                    precedent = etat
                    filtres["depuis_id"] = etat[0]
                else:
                    trame = ": veille\n\n"
                self.wfile.write(trame.encode())
                self.wfile.flush()
                time.sleep(1)
                donnees = payload_flux_annonces(s.root, s.cfg, filtres)
        except (ConnectionError, TimeoutError):
            return

    def dispatch(self):
        s = self.server
        distant = False
        if s.cfg.get("crm_acces_distant") is True:
            from acces_distant import controler

            refus = controler(self, s.cfg)
            if refus is not None:
                code, payload, entetes = refus
                return self.reply(payload, code, entetes=entetes)
            distant = bool(getattr(self, "_acces_distant", False))
        # Requête distante authentifiée : l'hôte a déjà été vérifié (liste autorisée).
        if not distant and self.headers.get("Host") != s.origin[7:]:
            return self.reply({}, 403)
        chemin = self.path.split("?", 1)[0]
        if self.command == "GET":
            if chemin == "/":
                return self.reply((ROOT / "tableau.html").read_bytes())
            if chemin == "/multicompte-nego":
                from serveur_crm import traiter_get

                traite = traiter_get(chemin, s.root, s.cfg)
                if traite is None:
                    return self.reply({}, 404)
                payload, code = traite
                return self.reply(payload, code)
            if chemin.startswith("/static/"):
                trouve = fichier_statique(chemin)
                if trouve is None:
                    return self.reply({}, 404)
                cible, mime = trouve
                return self.reply(cible.read_bytes(), content_type=mime)
            if chemin == "/api/flux/direct":
                if self.headers.get("Origin", s.origin) != s.origin:
                    return self.reply({}, 403)
                return self._flux_direct()
            if chemin == "/api/flux/annonces":
                from flux_crm import payload_flux_annonces

                return self.reply(payload_flux_annonces(s.root, s.cfg, self._qs()))
            if chemin.startswith("/api/crm/"):
                return self._crm_get(chemin)
            if chemin.startswith("/api/autocop/"):
                return self._autocop_get(chemin)
            if chemin == "/api/revente/calendrier":
                from serveur_crm import traiter_get

                traite = traiter_get(self.path, s.root, s.cfg, query=self._qs())
                if traite is None:
                    return self.reply({}, 404)
                payload, code = traite
                return self.reply(payload, code)
            if chemin.startswith("/api/revente/") or chemin.startswith("/api/ia/"):
                return self._revente_get(chemin)
            if chemin.startswith("/api/systeme/"):
                from serveur_crm import traiter_get

                traite = traiter_get(chemin, s.root, s.cfg)
                if traite is None:
                    return self.reply({}, 404)
                payload, code = traite
                return self.reply(payload, code)
            if chemin.startswith("/api/checkouts/"):
                from serveur_crm import traiter_get

                q = self._qs()
                traite = traiter_get(
                    chemin, s.root, s.cfg, limite=q.get("limite", 50)
                )
                if traite is None:
                    return self.reply({}, 404)
                payload, code = traite
                return self.reply(payload, code)
            if chemin.startswith("/api/rapport/"):
                from serveur_crm import traiter_get

                q = self._qs()
                traite = traiter_get(
                    chemin,
                    s.root,
                    s.cfg,
                    heures=q.get("heures", 12),
                    depuis=q.get("depuis"),
                )
                if traite is None:
                    return self.reply({}, 404)
                payload, code = traite
                return self.reply(payload, code)
            if chemin == "/manifest.json":
                from serveur_crm import traiter_get

                traite = traiter_get(chemin, s.root, s.cfg)
                if traite is None:
                    return self.reply({}, 404)
                payload, code = traite
                return self.reply(
                    payload,
                    code,
                    content_type="application/manifest+json; charset=utf-8",
                )
            if chemin.startswith("/api/multicompte/") or chemin.startswith("/api/negociation/"):
                from serveur_crm import traiter_get

                traite = traiter_get(chemin, s.root, s.cfg)
                if traite is None:
                    return self.reply({}, 404)
                payload, code = traite
                return self.reply(payload, code)
            if chemin.startswith("/api/securite/"):
                from serveur_crm import traiter_get

                traite = traiter_get(chemin, s.root, s.cfg)
                if traite is None:
                    return self.reply({}, 404)
                payload, code = traite
                return self.reply(payload, code)
            if chemin in ("/api/compta/export.csv", "/api/compta/export.html"):
                import serveur_crm
                return (
                    serveur_crm.get_export_csv(self)
                    if chemin.endswith(".csv")
                    else serveur_crm.get_export_html(self)
                )
            if chemin == "/api/stock/kanban":
                import serveur_crm
                return serveur_crm.get_stock_kanban(self)
            if chemin == "/api/stock/repricing":
                import serveur_crm
                return serveur_crm.get_stock_repricing(self)
            if chemin.startswith("/api/croissance/") or chemin.startswith(
                "/api/opportunites/"
            ):
                from serveur_crm import traiter_get

                q = self._qs()
                traite = traiter_get(
                    chemin, s.root, s.cfg, limite=q.get("limite", 25), query=q
                )
                if traite is None:
                    return self.reply({}, 404)
                payload, code = traite
                return self.reply(payload, code)
            from serveur_crm import routes_get

            if routes_get(self, chemin):
                return

            if chemin.startswith("/etat/"):
                before = int(chemin[6:])
                with database(s.root) as db:
                    version = (
                        db.execute("SELECT max(id) FROM events").fetchone()[0] or 0
                    )
                token = f"{s.instance}-{version}"
                if self.headers.get("X-Version") == token and not before:
                    rows = None
                else:
                    rows = history(s.root, before, s.cfg)
                    from moteur_rentabilite import annoter_affichage
                    rows = annoter_affichage(rows, s.root)
                    for row in rows:
                        row.pop("description", None)
                return self.reply(
                    dict(
                        rows=rows,
                        token=token,
                        dry=s.cfg["dry_run"],
                        notify=s.cfg["notifications"],
                        budget=plafond_livre_centimes(s.cfg),
                        alive=s.worker.is_alive(),
                        parent_actif=etat_parent(),
                        errors=sum(1 for _ in (s.root / "entree").glob("*.erreur")),
                    )
                )
            return self.reply({}, 404)
        if (
            self.headers.get("Origin") != s.origin
            or (
                self.command != "DELETE"
                and self.headers.get("Content-Type") != "application/json"
            )
        ):
            return self.reply({}, 403)
        d = {}
        if self.command != "DELETE":
            size = int(self.headers.get("Content-Length", "0"))
            limite = 12_000_000 if chemin.startswith("/api/revente/studio-chatgpt/") and chemin.endswith("/couverture") else 8_000_000 if chemin in ("/api/revente/photo", "/api/revente/studio-chatgpt/photo") else 65536
            if not 0 < size <= limite:
                return self.reply({}, 413)
            d = json.loads(self.rfile.read(size))
            self._corps_lu = True
            if not isinstance(d, dict):
                raise ValueError()
        if chemin == "/stop":
            noter_arret(s.root, f"route /stop du CRM, appelée depuis {self.client_address[0]}, "
                                f"origine {self.headers.get('Origin')}, "
                                f"programme {self.headers.get('User-Agent') or 'inconnu'}")
            (s.root / "STOP").touch()
            return self.reply({"stop": True})
        if chemin.startswith("/api/crm/"):
            return self._crm_write(chemin, d)
        if chemin.startswith("/api/autocop/"):
            return self._autocop_write(chemin, d)
        if chemin.startswith("/api/ia/"):
            return self._ia_write(chemin, d)
        if chemin.startswith("/api/revente/"):
            from serveur_crm import traiter_post

            traite = traiter_post(chemin, d, s.root, s.cfg)
            if traite is not None:
                payload, code = traite
                return self.reply(payload, code)
            return self._revente_write(chemin, d)
        if chemin.startswith("/api/multicompte/") or chemin.startswith("/api/negociation/"):
            from serveur_crm import traiter_post

            traite = traiter_post(chemin, d, s.root, s.cfg)
            if traite is None:
                return self.reply({}, 404)
            payload, code = traite
            return self.reply(payload, code)
        from serveur_crm import routes_post

        if routes_post(self, chemin, d):
            return
        if (s.root / "STOP").exists() or not s.worker.is_alive():
            return self.reply({"error": "Searcher arrêté"}, 503)
        if chemin == "/ajout":
            x = analyse(d, s.cfg)
            enqueue(
                s.root,
                dict(
                    url=x["url"],
                    titre=x["titre"],
                    description=x["description"],
                    prix=d["prix"],
                    disponible=x["disponible"],
                ),
            )
            return self.reply({"motif": x["motif"]})
        if chemin == "/controle":
            return self.reply(check(s.root, s.cfg, d))
        self.reply({}, 404)

    def _qs(self):
        from urllib.parse import parse_qs, urlparse

        return {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items() if v}

    def _crm_get(self, chemin):
        import crm
        from niches import lister

        s = self.server
        q = self._qs()
        if chemin == "/api/crm/rotation":
            from tresorerie_resell import resume_rotation

            return self.reply(resume_rotation(s.root, s.cfg))
        if chemin == "/api/crm/overview":
            return self.reply(crm.overview(s.root, s.cfg))
        if chemin == "/api/crm/reglages":
            from flux_crm import payload_reglages

            return self.reply(payload_reglages(s.root, s.cfg))
        if chemin == "/api/crm/flux":
            return self.reply(
                crm.lister_flux(
                    s.root, niche=q.get("niche"), decision=q.get("decision"), q=q.get("q")
                )
            )
        if chemin == "/api/crm/inventaire":
            deals = crm.lister_inventaire(
                s.root, niche=q.get("niche"), statut=q.get("statut"), q=q.get("q")
            )
            # Recherche par IMEI : ?imei=490154203237518 (espaces et tirets tolérés).
            imei = "".join(c for c in str(q.get("imei") or "") if c not in " -")
            if imei:
                deals = [d for d in deals if imei in str(d.get("imei") or "")]
            return self.reply(deals)
        if chemin == "/api/crm/niches":
            from scraper_vinted import recherches_par_niche

            # Niche active : les recherches vraiment lancées, pas la liste d'origine.
            reelles = recherches_par_niche(s.cfg)
            # Mode local sans collecte : config() force « dossier », même si le CRM dit « vinted ».
            local = os.getenv("RESELL_SIMULATION_V1") == "1" and os.getenv("RESELL_COLLECTE_V1") != "1"
            collecte = source_vinted_active(s.cfg) and not local
            return self.reply([dict(n, collecte=collecte,
                                    requetes=reelles.get(n["id"], []) if n["actif"] else n["requetes"])
                               for n in lister(s.cfg)])
        if chemin == "/api/crm/offres":
            from offres_leboncoin import suivi

            return self.reply(suivi(s.root))
        if chemin == "/api/crm/alertes":
            return self.reply(crm.lister_alertes(s.root))
        if chemin == "/api/crm/profils":
            from profils_crm import bilan

            return self.reply(bilan(s.root, s.cfg))
        if chemin == "/api/crm/export.csv":
            body = crm.export_csv(s.root).encode("utf-8")
            return self.reply(body, content_type="text/csv; charset=utf-8")
        return self.reply({}, 404)

    def _crm_write(self, chemin, data):
        import crm

        s = self.server
        try:
            return self._crm_write_route(chemin, data)
        except ValueError as exc:
            code = getattr(exc, "code_http", None)
            if code is None:
                raise
            return self.reply({"error": str(exc)[:160]}, code)

    def _crm_write_route(self, chemin, data):
        import crm

        s = self.server
        if chemin == "/api/crm/offres" and self.command == "POST":
            from offres_leboncoin import suivi

            return self.reply(suivi(s.root, data))
        if chemin == "/api/crm/reglages" and self.command == "POST":
            from flux_crm import enregistrer_reglages_crm

            return self.reply(enregistrer_reglages_crm(s.root, s.cfg, data))
        if chemin == "/api/crm/autobuy" and self.command == "POST":
            from flux_crm import traiter_autobuy

            # CRM orphelin : plus personne pour vider la file, on refuse avant toute action.
            if etat_parent() is False:
                return self.reply(
                    {
                        "ok": False,
                        "error": "Moteur d'achat arrêté (processus parent disparu) : aucune demande transmise.",
                        "parent_actif": False,
                    },
                    503,
                )

            payload, code = traiter_autobuy(
                s.root,
                s.cfg,
                data,
                engine=getattr(s, "engine", None),
                autobuy_queue=getattr(s, "autobuy_queue", None),
            )
            return self.reply(payload, code)
        if chemin == "/api/crm/inventaire" and self.command == "POST":
            return self.reply(crm.ajouter_inventaire(s.root, data), 201)
        if chemin.startswith("/api/crm/inventaire/"):
            ident = chemin.rsplit("/", 1)[-1]
            if self.command == "PATCH":
                return self.reply(crm.modifier_inventaire(s.root, ident, data))
            if self.command == "DELETE":
                return self.reply(crm.supprimer_inventaire(s.root, ident))
        return self.reply({}, 404)

    def _autocop_get(self, chemin):
        import regles_autocop as R

        s = self.server
        if chemin == "/api/autocop/regles":
            return self.reply(R.snapshot(s.root))
        if chemin == "/api/autocop/rentabilite":
            from moteur_rentabilite import charger as charger_rent
            return self.reply(charger_rent(s.root))
        if chemin == "/api/autocop/ia":
            from verdict_ia import charger as charger_ia, journal as journal_ia, quota_bloque
            cfg = charger_ia(s.root)
            cfg["quota_bloque"] = quota_bloque(s.root)
            cfg["journal"] = journal_ia(s.root)
            return self.reply(cfg)
        if chemin == "/api/autocop/rentabilite/historique":
            from moteur_rentabilite import historique
            return self.reply({"historique": historique(s.root)})
        if chemin == "/api/autocop/grille-iphone":
            from grille_iphone import charger, MODELES, CONDITIONS
            g = charger(s.root)
            return self.reply({"ok": True, "modeles": list(MODELES), "conditions": list(CONDITIONS), **g})
        return self.reply({}, 404)

    def _autocop_write(self, chemin, data):
        import regles_autocop as R
        from salon_autocop import simuler

        s = self.server
        if chemin == "/api/autocop/ia" and self.command == "POST":
            from verdict_ia import sauver as sauver_ia
            return self.reply(sauver_ia(s.root, data))
        if chemin == "/api/autocop/rentabilite" and self.command == "POST":
            from moteur_rentabilite import sauver as sauver_rent
            return self.reply(sauver_rent(s.root, data))
        if chemin == "/api/autocop/rentabilite/simuler" and self.command == "POST":
            from moteur_rentabilite import evaluer
            return self.reply(evaluer(data, root=s.root, prix_euros=float(data.get("prix") or 0)))
        if chemin == "/api/autocop/grille-iphone" and self.command == "POST":
            from grille_iphone import sauver
            return self.reply({"ok": True, **sauver(s.root, data)})
        if chemin == "/api/autocop/regles" and self.command == "POST":
            return self.reply(R.upsert(s.root, data), 201)
        if chemin.startswith("/api/autocop/regles/") and self.command == "DELETE":
            ident = chemin.rsplit("/", 1)[-1]
            return self.reply(R.supprimer(s.root, ident))
        if chemin.startswith("/api/autocop/presets/") and self.command == "POST":
            ident = chemin.rsplit("/", 1)[-1]
            actif = True if not data else bool(data.get("actif", True))
            mode = (data or {}).get("mode")
            return self.reply(R.activer_preset(s.root, ident, actif=actif, mode=mode))
        if chemin == "/api/autocop/simuler" and self.command == "POST":
            texte, _embed = simuler(
                s.root,
                data.get("prix"),
                data.get("titre") or "",
                data.get("description") or "",
                avis=data.get("avis_vendeur", data.get("avis")),
                note=data.get("note_vendeur", data.get("note")),
            )
            dec = R.evaluer_annonce_regles(
                dict(
                    titre=data.get("titre") or "",
                    description=data.get("description") or "",
                    prix=data.get("prix"),
                    avis_vendeur=data.get("avis_vendeur", data.get("avis")),
                    note_vendeur=data.get("note_vendeur", data.get("note")),
                ),
                R.lister_regles(s.root),
                R.charger_compteurs(s.root),
            )
            payload = dec.to_dict()
            payload["texte"] = texte
            return self.reply(payload)
        if chemin == "/api/autocop/pause" and self.command == "POST":
            actif = bool(data.get("actif", True))
            return self.reply(dict(pause_urgence=R.pause_urgence(s.root, actif)))
        return self.reply({}, 404)

    def _revente_get(self, chemin):
        import studio_revente
        from connecteur_ia import statut_ia

        s = self.server
        if chemin == "/api/ia/statut":
            return self.reply(statut_ia(s.cfg))
        if chemin == "/api/ia/chatgpt-gratuit":
            from chatgpt_gratuit import statut as statut_chatgpt

            return self.reply(statut_chatgpt(s.cfg))
        if chemin.startswith("/api/revente/studio-chatgpt"):
            import studio_chatgpt

            traite = studio_chatgpt.route_get(chemin, s.root, s.cfg)
            if traite is None:
                return self.reply({}, 404)
            return self.reply(*traite)
        if chemin == "/api/revente/brouillons":
            import brouillon_vinted

            liste = studio_revente.lister_brouillons(s.root)
            for b in liste:
                b["edge"] = brouillon_vinted.etat(s.root, b["id"])
            return self.reply(liste)
        return self.reply({}, 404)

    def _ia_write(self, chemin, data):
        s = self.server
        if chemin == "/api/ia/chatgpt-gratuit" and self.command == "POST":
            from chatgpt_gratuit import enregistrer_activation

            if "actif" not in (data or {}):
                raise ValueError("Indique si ChatGPT gratuit doit être activé.")
            return self.reply(enregistrer_activation(data.get("actif") is True))
        if chemin == "/api/ia/chatgpt-gratuit/connexion" and self.command == "POST":
            from chatgpt_gratuit import lancer_connexion

            explicite = data.get("action_explicite") is True
            return self.reply(lancer_connexion(action_explicite=explicite), 202)
        return self.reply({}, 404)

    def _revente_write(self, chemin, data):
        import base64
        import crm
        import studio_revente

        s = self.server
        if chemin == "/api/revente/generer" and self.command == "POST":
            article = dict(data or {})
            ident = article.pop("inventaire_id", None) or article.pop("id", None)
            if ident not in (None, ""):
                deals = [d for d in crm.lister_inventaire(s.root) if str(d.get("id")) == str(ident)]
                if not deals:
                    raise ValueError("Deal introuvable")
                fusion = dict(deals[0])
                for cle_privee in (
                    "notes",
                    "notes_internes",
                    "notes_privees",
                    "note_interne",
                    "note_privee",
                    "vendeur",
                    "url",
                    "url_annonce",
                ):
                    fusion.pop(cle_privee, None)
                fusion.update({k: v for k, v in article.items() if v not in (None, "")})
                if article.get("notes") and not article.get("notes_publiques"):
                    fusion["notes_publiques"] = article["notes"]
                article = fusion
            sauver = bool(article.pop("sauver", False) or data.get("brouillon"))
            # Du navigateur viennent des images encodées, jamais des chemins du disque.
            photos = [studio_revente.decoder_photo(p) for p in data.get("photos") or []]
            if sauver:
                brouillon = studio_revente.creer_brouillon_vinted(
                    s.root,
                    article,
                    photos=photos,
                    ratio=data.get("ratio") or "4:5",
                    badge=bool(data.get("badge")),
                )
                return self.reply(brouillon, 201)
            return self.reply(studio_revente.generer_annonce_revente(article))
        if chemin == "/api/revente/photo" and self.command == "POST":
            brut = data.get("photo") or data.get("image") or data.get("data")
            if not brut:
                raise ValueError("Photo requise")
            image = studio_revente.decoder_photo(brut)
            options = dict(ratio=data.get("ratio") or "4:5", badge=bool(data.get("badge")))
            if data.get("brouillon"):
                preparee = studio_revente.ajouter_photo(s.root, data["brouillon"], image, **options)
                preparee.pop("chemin", None)
            else:
                preparee = studio_revente.preparer_photo_studio(image, **options)
            octets = preparee.pop("octets", b"") or b""
            preparee["apercu"] = "data:image/jpeg;base64," + base64.b64encode(octets).decode("ascii")
            preparee["publication_auto"] = False
            return self.reply(preparee)
        edge = re.fullmatch(r"/api/revente/brouillons/([^/]+)/edge", chemin)
        if edge and self.command == "POST":
            import brouillon_vinted

            # Remplit le formulaire Vinted dans une fenêtre visible, sans jamais cliquer.
            explicite = data.get("action_explicite") is True
            return self.reply(brouillon_vinted.lancer(s.root, edge.group(1), action_explicite=explicite), 202)
        if chemin.startswith("/api/revente/brouillons/") and self.command == "DELETE":
            ident = chemin.rsplit("/", 1)[-1]
            return self.reply(studio_revente.supprimer_brouillon(s.root, ident))
        if chemin.startswith("/api/revente/studio-chatgpt"):
            import studio_chatgpt

            if self.command == "DELETE":
                traite = studio_chatgpt.route_delete(chemin, s.root)
            elif self.command == "POST":
                traite = studio_chatgpt.route_post(chemin, data, s.root, s.cfg)
            else:
                traite = None
            if traite is None:
                return self.reply({}, 404)
            return self.reply(*traite)
        return self.reply({}, 404)

    def do_GET(self):
        try:
            self.dispatch()
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError) as e:
            self.reply({"error": str(e)[:120] or "Valeurs incorrectes"}, getattr(e, "code_http", None) or 400)
        except (ConnectionError, TimeoutError):
            logging.warning("Client déconnecté")
        except Exception:
            logging.exception("Erreur locale")
            self.reply({"error": "Erreur interne, voir le journal"}, 500)

    do_POST = do_GET
    do_PATCH = do_GET
    do_DELETE = do_GET


class Serveur(ThreadingHTTPServer):
    # Sous Windows, SO_REUSEADDR laisserait deux tableaux écouter le même port.
    allow_reuse_address = os.name != "nt"
    # 5 par défaut : PC occupé, Windows refusait le reste et le tableau s'affichait hors ligne.
    request_queue_size = 64


def _precharger(root, cfg):
    """Imports et premières analyses, lents sur un PC chargé : faits avant la première page, qui n'attend pas longtemps."""
    import moteur_rentabilite  # noqa: F401
    import scraper_vinted  # noqa: F401

    try:
        history(root, 0, cfg)
    except Exception:
        logging.warning("Préchargement de l'historique impossible")


def serve(root, cfg, open_edge=True, ready=None, engine=None, autobuy_queue=None):
    root.mkdir(exist_ok=True, parents=True)
    logging.basicConfig(filename=root / "erreurs.log", **JOURNAL)
    from acces_distant import actif as acces_distant_actif, adresse_ecoute, charger_jeton

    ecoute = adresse_ecoute(cfg)
    with Serveur((ecoute, cfg["port"]), Handler) as s:
        s.origin = f"http://127.0.0.1:{s.server_port}"
        if acces_distant_actif(cfg):
            charger_jeton()  # crée le jeton s'il manque, hors git
        s.instance = uuid.uuid4().hex
        s.root, s.cfg, s.timeout = root, cfg, 0.2
        s.engine = engine
        s.autobuy_queue = autobuy_queue
        stop = root / "STOP"
        stop.unlink(missing_ok=True)
        from crm import auditer_demarrage
        auditer_demarrage(root)
        s.worker = mp.Process(target=run, args=(root, cfg))
        s.worker.start()
        threading.Thread(target=_precharger, args=(root, cfg), daemon=True, name="prechargement").start()
        if ready is not None:
            ready.set()
        try:
            print("Tableau", s.origin, "• Ctrl+C pour quitter", flush=True)
            if open_edge:
                edge = next(
                    (
                        Path(os.getenv(k, "."))
                        / "Microsoft/Edge/Application/msedge.exe"
                        for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")
                        if (
                            Path(os.getenv(k, "."))
                            / "Microsoft/Edge/Application/msedge.exe"
                        ).is_file()
                    ),
                    None,
                )
                if edge:
                    subprocess.Popen([str(edge), s.origin])
            while not stop.exists():
                s.handle_request()
            motif_arret = "fichier STOP trouvé"
        except KeyboardInterrupt:
            motif_arret = "Ctrl+C"
        except BaseException as exc:
            motif_arret = cause(exc)
            raise
        finally:
            noter_arret(root, f"tableau CRM, {motif_arret}")
            stop.touch()
            s.worker.join(7)
            if s.worker.is_alive():
                s.worker.terminate()
                s.worker.join()


if __name__ == "__main__":
    cfg = config()
    serve(ROOT / ("simulation" if cfg["dry_run"] else "local"), cfg)
