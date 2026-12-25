"""Refonte du tableau : assets statiques, CSP, route de marge et contrat DOM."""
import json
import re
import tempfile
import threading
import unittest
from html.parser import HTMLParser
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace

from assistant_ram import CSP, STATIC, Handler, Serveur, fichier_statique
from searcher import ROOT

ASSETS = ("stripe.css", "app.js", "charts.js", "theme.js")


class _Collecte(HTMLParser):
    """Relève ids, liens externes, scripts et feuilles de style du tableau."""

    def __init__(self):
        super().__init__()
        self.ids, self.liens_http, self.scripts, self.styles = set(), [], [], []
        self.scripts_inline = 0
        self.handlers_inline = []
        self._dans_script = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if "id" in a:
            self.ids.add(a["id"])
        for nom in a:
            if nom.startswith("on"):
                self.handlers_inline.append((tag, nom))
        if tag == "a" and str(a.get("href") or "").startswith("http"):
            self.liens_http.append(a["href"])
        if tag == "script":
            if a.get("src"):
                self.scripts.append(a["src"])
            else:
                self._dans_script = True
        if tag == "link" and a.get("rel") == "stylesheet":
            self.styles.append(a.get("href"))

    def handle_endtag(self, tag):
        if tag == "script":
            self._dans_script = False

    def handle_data(self, data):
        if self._dans_script and data.strip():
            self.scripts_inline += 1


def _tableau():
    p = _Collecte()
    p.feed((ROOT / "tableau.html").read_text(encoding="utf-8"))
    return p


class FichierStatique(unittest.TestCase):
    def test_assets_livres_avec_le_bon_type(self):
        attendus = {".css": "text/css", ".js": "text/javascript"}
        for nom in ASSETS:
            with self.subTest(nom=nom):
                trouve = fichier_statique("/static/" + nom)
                self.assertIsNotNone(trouve)
                cible, mime = trouve
                self.assertEqual(cible, (STATIC / nom).resolve())
                self.assertTrue(mime.startswith(attendus[cible.suffix]))

    def test_refuse_traversal_et_noms_douteux(self):
        for chemin in [
            "/static/",
            "/static/../assistant_ram.py",
            "/static/..%2fassistant_ram.py",
            "/static/%2e%2e/config.toml",
            "/static/../tableau.html",
            "/static/sous/app.js",
            "/static/..\\assistant_ram.py",
            "/static/.app.js",
            "/static/app.js/",
            "/static/app.js?x=1",
            "/static/app.py",
            "/static/app.html",
            "/static/inexistant.js",
            "/static/app.js\x00.css",
            "/static/" + "a" * 80 + ".js",
        ]:
            with self.subTest(chemin=chemin):
                self.assertIsNone(fichier_statique(chemin))

    def test_lien_symbolique_ou_sortie_de_dossier_refuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "static"
            base.mkdir()
            (base / "ok.css").write_text("a{}", encoding="utf-8")
            (Path(tmp) / "secret.css").write_text("x", encoding="utf-8")
            self.assertIsNotNone(fichier_statique("/static/ok.css", base=base))
            self.assertIsNone(fichier_statique("/static/secret.css", base=base))
            try:
                (base / "lien.css").symlink_to(Path(tmp) / "secret.css")
            except (OSError, NotImplementedError):
                return  # Windows sans privilège symlink : cas non testable.
            self.assertIsNone(fichier_statique("/static/lien.css", base=base))


class Routes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.httpd = Serveur(("127.0.0.1", 0), Handler)
        self.httpd.origin = f"http://127.0.0.1:{self.httpd.server_port}"
        self.httpd.instance = "test"
        self.httpd.root = Path(tmp.name)
        self.httpd.cfg = dict(port=self.httpd.server_port)
        self.httpd.worker = SimpleNamespace(is_alive=lambda: True)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self._stop)

    def _stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def _req(self, methode, chemin, corps=None, host=None):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        headers = {"Host": host or f"127.0.0.1:{self.httpd.server_port}"}
        body = None
        if corps is not None:
            body = json.dumps(corps).encode()
            headers.update({"Content-Type": "application/json", "Origin": self.httpd.origin})
        conn.request(methode, chemin, body=body, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        entetes = dict(resp.getheaders())
        conn.close()
        return resp.status, data, entetes

    def test_assets_servis(self):
        for nom in ASSETS:
            with self.subTest(nom=nom):
                code, body, h = self._req("GET", "/static/" + nom)
                self.assertEqual(code, 200)
                self.assertEqual(body, (STATIC / nom).read_bytes())
                self.assertEqual(h.get("X-Content-Type-Options"), "nosniff")
                self.assertIn("charset=utf-8", h["Content-Type"])

    def test_assets_traversal_404(self):
        for chemin in ["/static/../assistant_ram.py", "/static/%2e%2e/config.toml", "/static/x/../../tableau.html", "/static/nope.js"]:
            with self.subTest(chemin=chemin):
                code, body, _ = self._req("GET", chemin)
                self.assertEqual(code, 404)
                self.assertNotIn(b"import", body)

    def test_host_etranger_refuse_meme_pour_les_assets(self):
        code, _, _ = self._req("GET", "/static/app.js", host="evil.example")
        self.assertEqual(code, 403)

    def test_csp_stricte_sur_la_page(self):
        code, body, h = self._req("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn(b"Resell CRM", body)
        csp = h["Content-Security-Policy"]
        self.assertEqual(csp, CSP)
        script_src = re.search(r"script-src ([^;]+)", csp).group(1)
        self.assertEqual(script_src.strip(), "'self'")
        self.assertIn("default-src 'none'", csp)
        self.assertIn("connect-src 'self'", csp)
        self.assertIn("frame-ancestors 'none'", csp)

    def test_marge_reparation(self):
        code, body, _ = self._req(
            "POST",
            "/api/reparation/marge",
            dict(modele="iphone 13", defauts=["ecran_casse"], prix_achat=180, prix_revente_estime=320),
        )
        self.assertEqual(code, 200)
        r = json.loads(body)
        self.assertEqual(r["modele"], "iPhone 13")
        self.assertEqual(r["cout_pieces"], 72.0)
        self.assertAlmostEqual(r["marge_nette"], 320 - 180 - 72 - r["frais_vinted"] - r["frais_port"], places=2)
        self.assertIn("roi_pct", r)

    def test_marge_reparation_entrees_invalides(self):
        for corps in [dict(modele="Nokia 3310"), dict(modele="iPhone 13", defauts="ecran"), dict(modele="iPhone 13", prix_achat=-1)]:
            with self.subTest(corps=corps):
                code, body, _ = self._req("POST", "/api/reparation/marge", corps)
                self.assertEqual(code, 400)
                self.assertIn("error", json.loads(body))

    def test_routes_historiques_toujours_la(self):
        for chemin in ["/api/crm/overview", "/api/autocop/regles", "/api/systeme/sante", "/api/reparation/couts", "/manifest.json"]:
            with self.subTest(chemin=chemin):
                code, _, _ = self._req("GET", chemin)
                self.assertEqual(code, 200)


class ContratTableau(unittest.TestCase):
    """Sélecteurs et garanties dont dépendent test_veille.py et l'utilisateur."""

    def test_ids_historiques_conserves(self):
        ids = _tableau().ids
        for i in [
            "demo", "toast", "list", "stat", "hist", "next", "in", "fields", "verify", "again",
            "dialog", "close", "stop", "status", "mode", "theme", "notify", "titre",
            "kpis", "sante", "f-niche", "f-decision", "f-q", "f-go", "add-deal", "s-statut",
            "pnl", "kanban", "stock", "niches", "pause-autocop", "reprendre-autocop", "presets",
            "regles-liste", "sim-prix", "sim-avis", "sim-note", "sim-titre", "sim-desc", "sim-go",
            "sim-out", "rv-deal", "rv-niche", "rv-ratio", "rv-titre", "rv-notes", "rv-generer",
            "rv-sauver", "rv-copy-titre", "rv-copy-desc", "rv-out-titre", "rv-out-desc", "rv-meta",
            "rv-photo", "rv-badge", "rv-studio", "studio-apercu", "brouillons", "ia-statut",
            "alertes", "csv", "deal-modal", "deal-form", "deal-title", "deal-close",
        ]:
            with self.subTest(id=i):
                self.assertIn(i, ids)

    def test_aucun_lien_externe_statique_ni_cdn(self):
        p = _tableau()
        self.assertEqual(p.liens_http, [])
        for src in p.scripts + p.styles:
            self.assertTrue(src.startswith("/static/"), src)
            self.assertIsNotNone(fichier_statique(src), src)

    def test_aucun_script_ni_handler_inline(self):
        p = _tableau()
        self.assertEqual(p.scripts_inline, 0)
        self.assertEqual(p.handlers_inline, [])

    def test_assets_sans_dependance_reseau(self):
        for nom in ASSETS:
            texte = (STATIC / nom).read_text(encoding="utf-8")
            with self.subTest(nom=nom):
                externes = re.findall(r"https?://(?!www\.w3\.org/2000/svg)(?!(?:www\.)?vinted\.fr)[^\s'\"]*", texte)
                self.assertEqual(externes, [])
                self.assertNotIn("@import", texte)
                # Données affichées via textContent uniquement (pas d'injection HTML).
                self.assertEqual(re.findall(r"\.(?:inner|outer)HTML\s*=|insertAdjacentHTML|document\.write", texte), [])

    def test_textes_uniques_attendus_par_playwright(self):
        # get_by_text est strict : ces textes ne doivent exister qu'à un seul endroit.
        html = (ROOT / "tableau.html").read_text(encoding="utf-8")
        js = (STATIC / "app.js").read_text(encoding="utf-8")
        for texte in ["Searcher local actif", "reconnexion automatique", "Simulation validée", "Dans le budget"]:
            with self.subTest(texte=texte):
                self.assertNotIn(texte, html)
                self.assertEqual(js.count(texte), 1)
        self.assertNotIn("ndisponible", html)

    def test_marqueurs_historiques_des_autres_suites(self):
        html = (ROOT / "tableau.html").read_bytes()
        for marqueur in [b"Resell CRM", b"Studio Revente", "Règles Autocop".encode(), b'<button class="btn" id="csv"']:
            with self.subTest(marqueur=marqueur):
                self.assertIn(marqueur, html)
        self.assertNotIn(b"<a ", html)


# ---------------------------------------------------------------------------
# Vague 2 : widgets live sécurité anti-ban, repricing / colis, croissance.
# ---------------------------------------------------------------------------
J = 86400


def _ecrire_quota(root, **champs):
    from securite_vinted import FICHIER_QUOTA, jour_local

    etat = dict(jour=jour_local(), max_autocops_par_jour=2, autocops=[], checkouts=[],
                pause_jusqu=0, pause_motif="", dernier_checkout_ts=0)
    etat.update(champs)
    (Path(root) / FICHIER_QUOTA).write_text(json.dumps(etat), encoding="utf-8")


def _semer_stock(root):
    """Inventaire CRM daté : 1 article dormant, 1 colis en retard, 1 récent."""
    import sqlite3
    import time
    from contextlib import closing

    import crm

    maintenant = time.time()
    ids = {}
    for titre, statut, age, achat, estime in [
        ("iPhone 13 dormant", "en_vente", 9, 21000, 36000),
        ("DDR5 colis bloqué", "en_transit", 10, 7500, 11500),
        ("DDR5 récente", "en_vente", 1, 6000, 9500),
    ]:
        x = crm.ajouter_inventaire(root, dict(titre=titre, niche="ddr5", statut=statut,
                                              prix_achat_cts=achat, prix_revente_estime_cts=estime))
        with closing(sqlite3.connect(Path(root) / "crm.sqlite")) as db, db:
            db.execute("UPDATE inventaire SET created_at=?, updated_at=? WHERE id=?",
                       (maintenant - age * J, maintenant - age * J, x["id"]))
        ids[titre] = x["id"]
    return ids


class SecuriteAntiBanPayload(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def _get(self, cfg=None):
        from serveur_crm import traiter_get

        payload, code = traiter_get("/api/securite/vinted", self.root, cfg or {})
        self.assertEqual(code, 200)
        return payload

    def test_schema_widget_et_lecture_seule(self):
        p = self._get()
        self.assertTrue(p["ok"] and p["lecture_seule"])
        self.assertEqual((p["autocops_jour"], p["max_autocops_par_jour"], p["quota_restant"]), (0, 2, 2))
        self.assertEqual(p["cooldown_checkout"], dict(actif=False, duree_s=180.0, reste_s=0.0, dernier_checkout_ts=0.0))
        self.assertTrue(p["discord"]["owner_only"] and p["discord"]["verrouille"] and p["discord"]["fail_closed"])
        self.assertEqual(set(p["signaux_antibot"]["compte"]), {"captcha", "3ds", "http_429", "cloudflare", "http_403"})
        self.assertFalse(p["signaux_antibot"]["contournement"])
        # Lecture seule : aucun fichier créé par la route.
        self.assertEqual(list(self.root.iterdir()), [])

    def test_quota_cooldown_et_pause_429(self):
        import time

        maintenant = time.time()
        _ecrire_quota(self.root, autocops=[dict(ts=maintenant - 100, statut="simule")],
                      checkouts=[dict(ts=maintenant - 60)], dernier_checkout_ts=maintenant - 60,
                      pause_jusqu=maintenant + 600, pause_motif="Pause anti-ban : http_429")
        p = self._get()
        self.assertEqual((p["autocops_jour"], p["quota_restant"]), (1, 1))
        cd = p["cooldown_checkout"]
        self.assertTrue(cd["actif"])
        self.assertTrue(100 < cd["reste_s"] <= 120, cd)
        self.assertTrue(p["pause_antiban"]["active"])
        self.assertEqual(p["signaux_antibot"]["signal_pause"], "http_429")
        self.assertGreaterEqual(p["signaux_antibot"]["compte"]["http_429"], 1)

    def test_quota_atteint(self):
        _ecrire_quota(self.root, autocops=[dict(ts=1), dict(ts=2)])
        p = self._get()
        self.assertTrue(p["quota_atteint"])
        self.assertFalse(p["autoriser_autocop"])
        self.assertIn("2/2", p["alerte_quota"])

    def test_signaux_lus_dans_le_watchdog(self):
        from watchdog_resell import noter_alerte

        _ecrire_quota(self.root)
        noter_alerte(self.root, {}, type_="captcha", detail="Captcha DataDome")
        noter_alerte(self.root, {}, type_="3ds", detail="3D Secure bancaire")
        noter_alerte(self.root, {}, type_="http_429", detail="HTTP 429 Too Many Requests")
        sig = self._get()["signaux_antibot"]
        self.assertEqual((sig["compte"]["captcha"], sig["compte"]["3ds"], sig["compte"]["http_429"]), (1, 1, 1))
        self.assertEqual(sig["total"], 3)
        self.assertEqual(sig["recents"][0]["type"], "http_429")

    def test_identifiant_discord_jamais_expose(self):
        owner = "123456789012345678"
        p = self._get(dict(proprietaire_discord_id=owner))
        self.assertTrue(p["discord"]["proprietaire_configure"])
        self.assertEqual(p["discord"]["source_proprietaire"], "config")
        self.assertNotIn(owner, json.dumps(p))

    def test_verrou_discord_fail_closed_sans_proprietaire(self):
        import os
        from unittest import mock

        from securite_discord import etat_verrouillage

        with mock.patch.dict(os.environ, {"DISCORD_OWNER_ID": ""}):
            etat = etat_verrouillage({})
        self.assertFalse(etat["proprietaire_configure"])
        self.assertTrue(etat["verrouille"] and etat["fail_closed"])
        with mock.patch.dict(os.environ, {"DISCORD_OWNER_ID": "42"}):
            self.assertEqual(etat_verrouillage({})["source_proprietaire"], "env")

    def test_resume_signaux_tolerant(self):
        from securite_vinted import resume_signaux_antibot

        r = resume_signaux_antibot(None, [None, dict(type="x", detail="cloudflare just a moment")], "oops")
        self.assertEqual(r["compte"]["cloudflare"], 1)
        self.assertIsNone(r["signal_pause"])
        r = resume_signaux_antibot(dict(captcha="abc"), [], dict(active=False, motif="http 429"))
        self.assertEqual(r["total"], 0)


class RoutesVague2(Routes):
    """Les 4 routes branchées en live répondent en JSON via le vrai Handler."""

    def _json(self, chemin):
        code, body, h = self._req("GET", chemin)
        self.assertEqual(code, 200, chemin)
        self.assertIn("application/json", h["Content-Type"])
        return json.loads(body)

    def test_securite_http(self):
        p = self._json("/api/securite/vinted")
        for cle in ("autocops_jour", "max_autocops_par_jour", "cooldown_checkout", "pause_antiban", "discord", "signaux_antibot"):
            self.assertIn(cle, p)
        code, _, _ = self._req("GET", "/api/securite/inconnu")
        self.assertEqual(code, 404)

    def test_repricing_et_colis_http(self):
        ids = _semer_stock(self.httpd.root)
        p = self._json("/api/stock/repricing")
        self.assertEqual(p["source"], "crm")
        self.assertFalse(p["application_auto"])
        props = {x["id"]: x for x in p["propositions_repricing"]}
        self.assertEqual(set(props), {ids["iPhone 13 dormant"]})
        prop = props[ids["iPhone 13 dormant"]]
        self.assertLess(prop["prix_propose_eur"], prop["prix_actuel_eur"])
        self.assertGreaterEqual(prop["prix_propose_eur"], prop["plancher_eur"])
        colis = p["colis_en_retard"]
        self.assertEqual([c["id"] for c in colis], [ids["DDR5 colis bloqué"]])
        self.assertGreater(colis[0]["jours_en_transit"], 7)
        self.assertEqual(self._json("/api/stock/repricing?jours_retard_colis=30")["colis_en_retard"], [])

    def test_croissance_http_parametres_et_bornes(self):
        p = self._json("/api/croissance/simulation?horizon=30&capital=500&marge=20&rotation=4&flips=3&reinvestir=0")
        self.assertEqual((p["horizon_jours"], p["capital_depart_eur"], p["flips_simultanes_max"], p["reinvestir"]), (30, 500.0, 3, False))
        self.assertEqual(len(p["courbe"]), 31)
        for nom in ("prudent", "agressif"):
            self.assertEqual(len(p["scenarios"][nom]["courbe"]), 31)
        b = self._json("/api/croissance/simulation?horizon=99999&flips=999&capital=-5")
        self.assertEqual((b["horizon_jours"], b["flips_simultanes_max"]), (365, 40))
        self.assertGreaterEqual(b["capital_depart_eur"], 0)

    def test_opportunites_http(self):
        import crm

        for titre, prix in [("DDR5 2x16 Go 5600", 6900), ("iPhone 13 128 Go", 30000), ("iPhone 11 pour pièces", 9000), ("DDR5 32 Go", 8800)]:
            crm.noter_flux(self.httpd.root, dict(titre=titre, prix=prix, niche="iphone" if "iPhone" in titre else "ddr5", vendeur="v"))
        p = self._json("/api/opportunites/classement?limite=3")
        rows = p["opportunites"]
        self.assertEqual((p["total_analysees"], len(rows)), (4, 3))
        scores = [r["score_opportunite"] for r in rows]
        self.assertEqual(scores, sorted(scores, reverse=True))
        for r in rows:
            self.assertTrue(0 <= r["score_opportunite"] <= 100)
            self.assertIn(r["verdict"], ("pepite", "interessant", "a_verifier", "eviter"))
            self.assertEqual(set(r["facteurs"]), {"marge", "confiance_vendeur", "rapidite_revente", "risque_piege"})


class ContratWidgetsVague2(unittest.TestCase):
    def setUp(self):
        self.html = (ROOT / "tableau.html").read_text(encoding="utf-8")
        self.js = (STATIC / "app.js").read_text(encoding="utf-8")
        self.charts = (STATIC / "charts.js").read_text(encoding="utf-8")

    def test_ids_des_widgets(self):
        ids = _tableau().ids
        for i in [
            "securite", "sec-etat", "sec-banner", "sec-banner-txt", "sys-securite", "sys-signaux", "sys-sec-jour",
            "stock-veille", "colis-card", "colis", "colis-count", "reprice-card", "reprice",
            "view-croissance", "cr-horizon", "cr-capital", "cr-marge", "cr-rotation", "cr-flips", "cr-reinvestir",
            "cr-kpis", "cr-chart", "cr-legend", "cr-jalons", "op-kpis", "op-table",
        ]:
            with self.subTest(id=i):
                self.assertIn(i, ids)
                if not i.startswith("view-"):  # les vues sont ouvertes dynamiquement par go()
                    self.assertRegex(self.js, r"['#]" + re.escape(i) + r"\b","élément jamais rempli par app.js")

    def test_chaque_vue_a_sa_section_et_son_loader(self):
        vues = set(re.findall(r'data-view="([a-z]+)"', self.html))
        self.assertIn("croissance", vues)
        for v in vues:
            with self.subTest(vue=v):
                self.assertIn('id="view-' + v + '"', self.html)
                self.assertRegex(self.js, r"\b" + v + r": load[A-Z]\w+")

    def test_routes_live_branchees(self):
        for route in ["api/securite/vinted", "api/stock/repricing", "api/croissance/simulation", "api/opportunites/classement"]:
            with self.subTest(route=route):
                self.assertIn("api('" + route, self.js)

    def test_courbe_svg_exportee_avec_infobulle(self):
        self.assertIn("projection: projection", self.charts)
        corps = self.charts.split("function projection", 1)[1]
        for attendu in ("showTip", "hideTip", "crosshair", "proj-band", "proj-line"):
            self.assertIn(attendu, corps)

    def test_styles_clair_et_sombre_par_jetons(self):
        css = (STATIC / "stripe.css").read_text(encoding="utf-8")
        for sel in (".quota", ".sig-grid", ".veille-stock", "svg .proj-line", "svg .proj-band", ".score-bar"):
            with self.subTest(sel=sel):
                self.assertIn(sel, css)
        bloc = css.split("/* ---------- Anti-ban : quota, signaux ---------- */", 1)[1].split("/* ---------- Dialogues", 1)[0]
        # Aucune couleur codée en dur : les deux thèmes passent par les variables.
        self.assertEqual(re.findall(r"#[0-9A-Fa-f]{3,8}\b", bloc), [])



# ---------------------------------------------------------------------------
# Vague 3 : fiscalité URSSAF net-net et suivi colis multi-transporteurs.
# ---------------------------------------------------------------------------
def _semer_ventes(root):
    """Deux ventes encaissées ce mois-ci (DDR5 + iPhone réparé) et un deal en cours."""
    import crm

    for d in [
        dict(titre="DDR5 2x16 Go", niche="ddr5", statut="vendu", prix_achat_cts=7000,
             frais_vinted_cts=500, prix_revente_reel_cts=12000),
        dict(titre="iPhone 13 écran remplacé", niche="iphone", statut="vendu", prix_achat_cts=20000,
             cout_reparation_cts=4000, frais_vinted_cts=800, prix_revente_reel_cts=36000),
        dict(titre="DDR5 en vente", niche="ddr5", statut="en_vente", prix_achat_cts=6000,
             prix_revente_estime_cts=9500),
    ]:
        crm.ajouter_inventaire(root, d)


class RoutesVague3(Routes):
    """Routes fiscalité / colis consommées par le tableau, via le vrai Handler."""

    def _json(self, chemin, attendu=200):
        code, body, h = self._req("GET", chemin)
        self.assertEqual(code, attendu, chemin)
        self.assertIn("application/json", h["Content-Type"])
        return json.loads(body)

    def _post(self, corps):
        code, body, _ = self._req("POST", "/api/colis/enregistrer", corps)
        return code, json.loads(body)

    def test_resume_fiscal_schema_utilise_par_le_tableau(self):
        _semer_ventes(self.httpd.root)
        r = self._json("/api/fiscalite/resume?periode=annee&acre=0&vl=0")
        for cle in ("regime", "periode", "periode_demandee", "annee_plafonds", "nb_ventes", "ca_encaisse_eur",
                    "taux_cotisations", "acre", "versement_liberatoire", "total_urssaf_eur", "cout_achat_eur",
                    "cout_pieces_eur", "frais_port_emballage_eur", "benefice_net_net_eur", "marge_nette_pct",
                    "plafond_micro_bic", "seuil_franchise_tva", "par_niche"):
            with self.subTest(cle=cle):
                self.assertIn(cle, r)
        self.assertEqual((r["periode_demandee"], r["nb_ventes"]), ("annee", 2))
        self.assertEqual(r["ca_encaisse_eur"], 480.0)
        self.assertAlmostEqual(r["total_urssaf_eur"], 0.0, places=2)
        self.assertEqual(r["taux_cotisations"], 0.0)
        net = r["ca_encaisse_eur"] - r["cout_achat_eur"] - r["cout_pieces_eur"] - r["frais_port_emballage_eur"] - r["total_urssaf_eur"]
        self.assertAlmostEqual(r["benefice_net_net_eur"], net, places=2)
        for cle in ("plafond_micro_bic", "seuil_franchise_tva"):
            p = r[cle]
            self.assertEqual(set(p), {"plafond_eur", "ca_eur", "reste_eur", "progression_pct", "depasse"})
            self.assertFalse(p["depasse"])
            self.assertAlmostEqual(p["reste_eur"], p["plafond_eur"] - p["ca_eur"], places=2)
        self.assertEqual(r["plafond_micro_bic"]["plafond_eur"], 203100.0)
        niches = {n["niche"]: n for n in r["par_niche"]}
        self.assertEqual(set(niches), {"ram_ddr5", "iphone_repare", "autre"})
        self.assertEqual((niches["ram_ddr5"]["nb_ventes"], niches["iphone_repare"]["nb_ventes"]), (1, 1))

    def test_bascules_acre_et_versement_liberatoire(self):
        _semer_ventes(self.httpd.root)
        std = self._json("/api/fiscalite/resume?periode=mois&acre=0&vl=0")
        acre = self._json("/api/fiscalite/resume?periode=mois&acre=1&vl=1")
        self.assertTrue(acre["acre"] and acre["versement_liberatoire"])
        self.assertEqual(std["taux_cotisations"], 0.0)
        self.assertEqual(acre["taux_cotisations"], 0.0)
        self.assertAlmostEqual(acre["versement_liberatoire_eur"], 4.80, places=2)
        self.assertLess(acre["benefice_net_net_eur"], std["benefice_net_net_eur"])
        code, body, _ = self._req("GET", "/api/fiscalite/resume?periode=%3D1%2B1")
        self.assertEqual(code, 400)
        self.assertIn("error", json.loads(body))

    def test_csv_urssaf_telechargeable(self):
        _semer_ventes(self.httpd.root)
        code, body, h = self._req("GET", "/api/fiscalite/declaration.csv?periode=annee&acre=0&vl=0")
        self.assertEqual(code, 200)
        self.assertIn("text/csv", h["Content-Type"])
        self.assertTrue(body.startswith(b"\xef\xbb\xbf"))
        lignes = body[3:].decode("utf-8").split("\r\n")
        entete = lignes[0].split(";")
        self.assertEqual(entete[:3], ["periode", "ventilation", "cle"])
        self.assertIn("benefice_net_net_eur", entete)
        total = dict(zip(entete, lignes[1].split(";")))
        self.assertEqual((total["ventilation"], total["ca_encaisse_eur"]), ("total", "480.00"))
        self.assertTrue(any(";plafond;micro_bic_marchandises;" in l for l in lignes))

    def test_enregistrer_puis_suivre_un_colis(self):
        import crm

        deal = crm.ajouter_inventaire(self.httpd.root, dict(titre="DDR5 en route", niche="ddr5", statut="en_transit", prix_achat_cts=7000))
        code, fiche = self._post(dict(transporteur="Mondial Relay", numero="1234 5678", sens="entrant",
                                      statut="en_transit", deal_id=deal["id"], titre="DDR5 en route", point_relais="Tabac"))
        self.assertEqual(code, 200)
        self.assertTrue(fiche["ok"])
        self.assertEqual((fiche["transporteur"], fiche["numero"], fiche["deal_id"]), ("mondial_relay", "12345678", deal["id"]))
        self.assertTrue(fiche["url_suivi"].startswith("https://www.mondialrelay.fr/"))
        self.assertEqual(fiche["alertes"], [])
        code, _ = self._post(dict(transporteur="vinted_go", numero="VG12345678AB", sens="sortant", statut="disponible_relais"))
        self.assertEqual(code, 200)
        actifs = self._json("/api/colis/suivi?actifs=1")
        self.assertEqual((actifs["nb"], actifs["nb_actifs"]), (2, 2))
        self.assertEqual(actifs["par_transporteur"]["mondial_relay"], 1)
        self.assertEqual(actifs["par_transporteur"]["vinted_go"], 1)
        for c in actifs["colis"]:
            for cle in ("id", "transporteur", "numero", "sens", "statut", "heures_statut", "alertes", "actif", "url_suivi"):
                self.assertIn(cle, c)
        # Mise à jour partielle depuis le sélecteur de statut du tableau.
        code, maj = self._post(dict(id=fiche["id"], statut="livre"))
        self.assertEqual((code, maj["statut"], maj["actif"]), (200, "livre", False))
        self.assertEqual(self._json("/api/colis/suivi?actifs=1")["nb"], 1)
        tous = self._json("/api/colis/suivi")
        self.assertEqual((tous["nb"], tous["compteurs"]["livre"]), (2, 1))

    def test_colis_refuse_les_entrees_douteuses(self):
        for corps in [
            dict(transporteur="chronopost", numero="12345678"),
            dict(transporteur="autre", numero="ABC123/../x"),
            dict(transporteur="colissimo", numero=""),
            dict(transporteur="colissimo", numero="=HYPERLINK(1)"),
            dict(transporteur="mondial_relay", numero="12345678", deal_id="abc"),
            dict(id="inconnu", statut="livre"),
        ]:
            with self.subTest(corps=corps):
                code, r = self._post(corps)
                # Colis introuvable : 404 ; données refusées : 400.
                self.assertEqual(code, 404 if "id" in corps else 400)
                self.assertIn("error", r)
        self.assertEqual(self._json("/api/colis/suivi")["nb"], 0)
        # Écriture sans Origin locale : refusée (même garde que les autres POST).
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        conn.request("POST", "/api/colis/enregistrer", body=b'{"transporteur":"autre","numero":"ABCDEF12"}',
                     headers={"Host": f"127.0.0.1:{self.httpd.server_port}", "Content-Type": "application/json"})
        self.assertEqual(conn.getresponse().status, 403)
        conn.close()

    def test_alerte_retard_remontee_pour_les_badges(self):
        from datetime import datetime, timedelta

        from suivi_colis import FICHIER_DEFAUT, FUSEAU

        vieux = (datetime.now(FUSEAU) - timedelta(days=9)).isoformat()
        cible = Path(self.httpd.root) / FICHIER_DEFAUT
        cible.parent.mkdir(parents=True, exist_ok=True)
        cible.write_text(json.dumps(dict(version=1, colis=[
            dict(id="a1", transporteur="colissimo", numero="6A12345678901", sens="entrant", statut="en_transit",
                 titre="iPhone 12", cree_at=vieux, maj_at=vieux, statut_depuis=vieux),
            dict(id="a2", transporteur="relais_colis", numero="RC12345678", sens="sortant", statut="disponible_relais",
                 titre="DDR5", cree_at=vieux, maj_at=vieux, statut_depuis=vieux),
        ])), encoding="utf-8")
        p = self._json("/api/colis/suivi?actifs=1")
        self.assertEqual(p["nb_alertes"], 2)
        types = {a["type"]: a["gravite"] for a in p["alertes"]}
        self.assertEqual(types, {"transit_long": "haute", "relais_trop_long": "critique"})
        self.assertTrue(all(c["heures_statut"] > 24 * 8 for c in p["colis"]))


class ContratVague3(unittest.TestCase):
    """Contrat DOM / JS / CSS de l'intégration fiscalité URSSAF + suivi colis."""

    def setUp(self):
        self.html = (ROOT / "tableau.html").read_text(encoding="utf-8")
        self.js = (STATIC / "app.js").read_text(encoding="utf-8")
        self.charts = (STATIC / "charts.js").read_text(encoding="utf-8")
        self.css = (STATIC / "stripe.css").read_text(encoding="utf-8")

    def _objet_js(self, nom):
        corps = self.js.split("const " + nom + " = {", 1)[1].split("};", 1)[0]
        return re.findall(r"^\s*([a-z0-9_]+):", corps, flags=re.M)

    def test_ids_presents_et_remplis(self):
        ids = _tableau().ids
        for i in [
            "fisc-periode", "fisc-taux-saisie", "fisc-taux-sauver", "fisc-acre", "fisc-vl", "fisc-csv", "fisc-regime", "fisc-kpis", "fisc-plafonds",
            "fisc-etat", "fisc-annee", "fisc-taux", "fisc-niches",
            "sc-sub", "sc-filtre", "sc-add", "sc-transporteurs", "sc-table",
            "colis-modal", "colis-form", "colis-transporteur", "colis-numero", "colis-statut", "colis-deal",
            "colis-x", "colis-close",
        ]:
            with self.subTest(id=i):
                self.assertIn(i, ids)
                self.assertRegex(self.js, r"['#]" + re.escape(i) + r"\b", "élément jamais branché par app.js")

    def test_sections_dans_les_bonnes_vues(self):
        export = self.html.split('id="view-export"', 1)[1].split("</section>", 1)[0]
        stock = self.html.split('id="view-stock"', 1)[1].split("</section>", 1)[0]
        self.assertIn('id="fisc-kpis"', export)
        self.assertIn('id="csv"', export)  # export historique conservé
        self.assertIn('id="sc-table"', stock)
        self.assertIn('id="kanban"', stock)

    def test_export_csv_urssaf_par_bouton_sans_lien_http(self):
        self.assertRegex(self.html, r'<button type="button" class="btn primary push" id="fisc-csv">')
        self.assertNotIn("<a ", self.html)
        self.assertEqual(_tableau().liens_http, [])
        handler = self.js.split("$('fisc-csv').onclick", 1)[1].split("};", 1)[0]
        self.assertIn("telecharger('/api/fiscalite/declaration.csv?' + fiscQ()", handler)
        # Téléchargement local via blob:, jamais d'URL absolue.
        corps = self.js.split("async function telecharger", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("URL.createObjectURL(blob)", corps)

    def test_routes_branchees(self):
        for appel in ["api('api/fiscalite/resume?", "api('api/colis/suivi", "api('api/colis/enregistrer', corps)",
                      "api('api/colis/enregistrer', { id: c.id, statut: sel.value })"]:
            with self.subTest(appel=appel):
                self.assertIn(appel, self.js)
        self.assertIn("periode: FISC.periode", self.js)
        self.assertIn("vl: $('fisc-vl').checked", self.js)
        self.assertIn("api('api/fiscalite/taux'", self.js)
        self.assertNotIn("ACRE · 6,2 %", self.html)
        self.assertNotIn("6,2 %", self.html)
        self.assertIn("'?actifs=1'", self.js)

    def test_kpis_fiscaux_attendus(self):
        for label in ["'CA encaissé'", "'Cotisations URSSAF'", "'Coûts & frais'", "'Bénéfice net-net'"]:
            with self.subTest(label=label):
                self.assertIn("tile(" + label, self.js)
        periodes = re.findall(r'data-p="([a-z]+)"', self.html)
        from fiscalite_resell import resoudre_periode

        self.assertEqual(periodes, ["mois", "trimestre", "annee", "tout"])
        for p in periodes:
            resoudre_periode(p)  # chaque bouton correspond à une période acceptée par le serveur

    def test_transporteurs_statuts_et_alertes_alignes_sur_le_backend(self):
        import suivi_colis

        self.assertEqual(self._objet_js("COLIS_TRANSPORTEURS"), list(suivi_colis.TRANSPORTEURS))
        self.assertEqual(self._objet_js("COLIS_STATUTS"), list(suivi_colis.STATUTS))
        alertes = re.search(r"const COLIS_ALERTES = \{([^}]*)\}", self.js).group(1)
        self.assertEqual(set(re.findall(r"([a-z_]+):", alertes)), {"non_depose", "transit_long", "relais_trop_long"})
        for nom in ["Mondial Relay", "Colissimo", "Chronopost", "Vinted Go", "Relais Colis"]:
            self.assertIn(nom, self.js)

    def test_ouverture_suivi_limitee_aux_pages_officielles(self):
        import suivi_colis

        brut = re.search(r"const COLIS_SUIVI_OK = /(.+)/;", self.js).group(1)
        motif = re.compile(brut.replace("\\/", "/"))
        exemples = dict(mondial_relay="12345678", vinted_go="VG12345678", chronopost_shop2shop="XY123456789FR",
                        colissimo="6A123456789", relais_colis="RC12345678")
        for transp, numero in exemples.items():
            with self.subTest(transp=transp):
                self.assertRegex(suivi_colis.url_suivi(transp, numero), motif)
        for douteux in ["http://www.laposte.fr/x", "https://laposte.fr.evil.example/", "javascript:alert(1)", "https://evil.example/www.laposte.fr/"]:
            self.assertIsNone(motif.search(douteux), douteux)
        self.assertIn("window.open(url, '_blank', 'noopener,noreferrer')", self.js)

    def test_jauge_exportee_accessible(self):
        self.assertIn("gauge: gauge", self.charts)
        corps = self.charts.split("function gauge", 1)[1].split("\n  }\n", 1)[0]
        for attendu in ("'role', 'meter'", "aria-valuenow", "aria-valuetext", "gauge-mark", "Math.min(100, v)", "showTip"):
            with self.subTest(attendu=attendu):
                self.assertIn(attendu, corps)
        self.assertIn("C.gauge({", self.js)
        self.assertIn("marks: [70, 90]", self.js)

    def test_styles_fiscalite_colis_par_jetons(self):
        bloc = self.css.split("/* ---------- Fiscalité URSSAF & suivi colis ---------- */", 1)[1].split("/* ---------- Dialogues", 1)[0]
        for sel in (".grid-fisc", ".gauge-track", ".gauge.warn", ".gauge.bad", ".gauge-mark", ".carrier-mark", "td.mono", "select.sel-sm", "tr.has-alert"):
            with self.subTest(sel=sel):
                self.assertIn(sel, bloc)
        self.assertEqual(re.findall(r"#[0-9A-Fa-f]{3,8}\b", bloc), [])
        self.assertIn("tabular-nums", bloc)
        self.assertRegex(self.css, r"\.grid-bilan, \.grid-fisc \{ grid-template-columns: minmax\(0, 1fr\); \}")
        self.assertIn(".gauge-track > i { forced-color-adjust: none", self.css)

    def test_aucun_texte_reserve_aux_parcours_playwright(self):
        # test_veille.py utilise get_by_text (strict) : la vague 3 ne doit pas dupliquer ces textes.
        nouveau = self.js.split("/* Suivi colis multi-transporteurs", 1)[1].split("const CTS_FIELDS", 1)[0]
        nouveau += self.js.split("/* Fiscalité URSSAF", 1)[1].split("async function telecharger", 1)[0]
        for texte in ["ndisponible", "nouvelle", "Searcher local actif", "reconnexion automatique", "Simulation validée", "Dans le budget", "Remplir dans Edge"]:
            with self.subTest(texte=texte):
                self.assertNotIn(texte, nouveau)
                self.assertNotIn(texte, self.html)


# ---------------------------------------------------------------------------
# Vague 4 : pièces détachées iPhone, radar tendances, bouclier litiges, backups.
# ---------------------------------------------------------------------------
IMEI_OK = "490154203237518"  # IMEI d'exemple valide (formule de Luhn)


class RoutesVague4(Routes):
    """Routes pièces / tendances / litiges / backups consommées par le tableau."""

    def _json(self, chemin, attendu=200):
        code, body, h = self._req("GET", chemin)
        self.assertEqual(code, attendu, chemin)
        self.assertIn("application/json", h["Content-Type"])
        return json.loads(body)

    def _post(self, chemin, corps, attendu=200):
        code, body, _ = self._req("POST", chemin, corps)
        self.assertEqual(code, attendu, (chemin, corps, body[:200]))
        return json.loads(body)

    def test_stock_pieces_schema_pmp_alertes_et_capacite(self):
        vide = self._json("/api/pieces/stock")
        for cle in ("articles", "nb_articles", "valeur_immobilisee_eur", "alertes", "nb_alertes",
                    "capacite_reparation", "mouvements", "modeles", "types_pieces", "fuseau"):
            with self.subTest(cle=cle):
                self.assertIn(cle, vide)
        self.assertEqual((vide["nb_articles"], vide["valeur_immobilisee_eur"]), (0, 0.0))
        self.assertEqual(len(vide["capacite_reparation"]), len(vide["modeles"]))
        # PMP : 2 × 10 € puis 2 × 20 € → 15 €.
        self._post("/api/pieces/mouvement", dict(type="entree", modele="iPhone 13", piece="batterie", quantite=2, prix_unitaire=10))
        r = self._post("/api/pieces/mouvement", dict(type="entree", modele="iPhone 13", piece="batterie", quantite="2", prix_unitaire=20))
        self.assertEqual(r["article"]["pmp_eur"], 15.0)
        self.assertEqual((r["mouvement"]["quantite_avant"], r["mouvement"]["quantite_apres"]), (2, 4))
        self.assertIn("stock", r)  # le tableau se redessine sans second appel
        for piece in ("ecran_oled", "vitre_arriere", "connecteur_charge", "camera", "kit_joints"):
            self._post("/api/pieces/mouvement", dict(type="entree", modele="iPhone 13", piece=piece, quantite=1, prix_unitaire=5))
        p = self._json("/api/pieces/stock")
        cap = {c["modele"]: c for c in p["capacite_reparation"]}
        self.assertEqual(cap["iPhone 13"]["capacite"], 1)
        self.assertEqual(cap["iPhone 13"]["ecran"], "ecran_oled")
        self.assertEqual(cap["iPhone 11"]["ecran"], "ecran_lcd")
        self.assertEqual(set(cap["iPhone 13"]["pieces"]), {"ecran_oled", "batterie", "vitre_arriere", "connecteur_charge", "camera", "kit_joints"})
        bas = {(a["piece"], a["niveau"]) for a in p["alertes"]}
        self.assertIn(("camera", "stock_bas"), bas)
        self.assertAlmostEqual(p["valeur_immobilisee_eur"], 60 + 5 * 5, places=2)
        # Sortie de réparation puis inventaire (ajustement absolu).
        self._post("/api/pieces/mouvement", dict(type="sortie_reparation", modele="iPhone 13", piece="camera", quantite=1))
        r = self._post("/api/pieces/mouvement", dict(type="ajustement", modele="iPhone 13", piece="batterie", quantite=3))
        self.assertEqual(r["article"]["quantite"], 3)
        p = self._json("/api/pieces/stock?limite=2")
        self.assertEqual(len(p["mouvements"]), 2)
        self.assertEqual(p["mouvements"][0]["type"], "ajustement")  # plus récent d'abord
        self.assertIn(("camera", "rupture"), {(a["piece"], a["niveau"]) for a in p["alertes"]})

    def test_mouvement_pieces_refuse_les_entrees_invalides(self):
        for corps in [
            dict(type="sortie_reparation", modele="iPhone 13", piece="batterie", quantite=1),  # stock vide
            dict(type="entree", modele="iPhone 13", piece="batterie", quantite=1),  # prix manquant
            dict(type="entree", modele="Nokia 3310", piece="batterie", quantite=1, prix_unitaire=4),
            dict(type="entree", modele="iPhone 13", piece="antenne", quantite=1, prix_unitaire=4),
            dict(type="vol", modele="iPhone 13", piece="batterie", quantite=1),
            dict(type="entree", modele="iPhone 13", piece="batterie", quantite=-2, prix_unitaire=4),
        ]:
            with self.subTest(corps=corps):
                code, body, _ = self._req("POST", "/api/pieces/mouvement", corps)
                self.assertEqual(code, 400)
                self.assertIn("error", json.loads(body))
        self.assertEqual(self._json("/api/pieces/stock")["nb_articles"], 0)
        self.assertEqual(self._req("GET", "/api/pieces/inconnu")[0], 404)
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        conn.request("POST", "/api/pieces/mouvement", body=b'{"type":"entree"}',
                     headers={"Host": f"127.0.0.1:{self.httpd.server_port}", "Content-Type": "application/json"})
        self.assertEqual(conn.getresponse().status, 403)
        conn.close()

    def test_tendances_schema_heures_dor_et_sous_cotes(self):
        import sqlite3
        import time
        from contextlib import closing

        import crm
        from radar_tendances import NICHES, SEUIL_SOUS_COTE

        vide = self._json("/api/marche/tendances")
        for cle in ("tendances", "heures_dor", "arbitrage", "nb_observations", "seuil_sous_cote_pct", "genere_le", "fuseau"):
            self.assertIn(cle, vide)
        self.assertEqual([t["niche"] for t in vide["tendances"]], list(NICHES))
        self.assertEqual(len(vide["heures_dor"]["repartition"]), 24)
        maintenant = time.time()
        for i, prix in enumerate([300, 310, 320, 330, 340, 150, 160]):
            crm.noter_flux(self.httpd.root, dict(titre="iPhone 13 128 Go", prix=prix * 100, niche="iphone", vendeur="v%d" % i))
        with closing(sqlite3.connect(Path(self.httpd.root) / "crm.sqlite")) as db, db:
            db.execute("UPDATE flux_annonces SET ts=? WHERE prix_cts < 20000", (maintenant - 3600,))
        r = self._json("/api/marche/tendances")
        self.assertEqual(r["nb_observations"], 7)
        t13 = {t["niche"]: t for t in r["tendances"]}["iPhone 13"]
        for cle in ("mediane_7j", "mediane_30j", "p25_7j", "p75_7j", "variation_7j_vs_30j_pct", "echantillon_7j", "echantillon_30j"):
            self.assertIn(cle, t13)
        self.assertEqual(t13["echantillon_7j"], 7)
        hd = r["heures_dor"]
        self.assertEqual([x["heure"] for x in hd["repartition"]], list(range(24)))
        self.assertEqual(sum(x["nb_pepites"] for x in hd["repartition"]), hd["nb_pepites"])
        self.assertEqual(hd["nb_pepites"], 2)
        self.assertTrue(all(x["fuseau"] == "Europe/Paris" and "–" in x["creneau"] for x in hd["heures"]))
        sc = r["arbitrage"]["sous_cotes"]
        self.assertEqual(len(sc), 2)
        self.assertTrue(all(x["decote_pct"] > SEUIL_SOUS_COTE * 100 for x in sc))
        for cle in ("titre", "niche", "prix_unitaire_eur", "mediane_eur", "decote_pct", "lot", "quantite_lot", "heure", "url"):
            self.assertIn(cle, sc[0])
        self.assertEqual(self._req("GET", "/api/marche/inconnu")[0], 404)

    def test_bouclier_litiges_enregistrement_et_export_html(self):
        vide = self._json("/api/litiges/dossiers")
        for cle in ("dossiers", "nb", "nb_incomplets", "nb_litiges_ouverts", "compteurs"):
            self.assertIn(cle, vide)
        self.assertEqual(vide["nb"], 0)
        d = self._post("/api/litiges/enregistrer", dict(
            titre="<script>alert(1)</script> iPhone 13", categorie="iphone", identifiant_materiel=IMEI_OK,
            poids_grammes="320", transporteur="Mondial Relay", numero_suivi="12345678", statut="pret_expedition",
            checklist=dict(photo_identifiant=True, photo_test_fonctionnel=True, photo_emballage_etiquette=False, video_fermeture=True)))
        self.assertTrue(d["ok"])
        self.assertEqual((d["score_completude"], d["type_identifiant"]), (85, "imei"))
        self.assertTrue(d["checklist"]["photo_identifiant"]["horodatage"])
        self.assertFalse(d["checklist"]["photo_emballage_etiquette"]["present"])
        # Mise à jour par id : la preuve manquante est ajoutée, le dossier devient complet.
        maj = self._post("/api/litiges/enregistrer", dict(id=d["id"], checklist=dict(photo_emballage_etiquette=True)))
        self.assertEqual((maj["id"], maj["score_completude"], maj["complet"]), (d["id"], 100, True))
        liste = self._json("/api/litiges/dossiers")
        self.assertEqual(liste["nb"], 1)
        self.assertIn("texte_vinted", liste["dossiers"][0])
        code, body, h = self._req("GET", "/api/litiges/export?id=" + d["id"])
        self.assertEqual(code, 200)
        self.assertIn("text/html", h["Content-Type"])
        html = body.decode("utf-8")
        self.assertIn("Dossier de preuves Vinted", html)
        self.assertIn(IMEI_OK, html)
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)
        for corps in [
            dict(titre="iPhone", categorie="iphone", identifiant_materiel="490154203237519"),  # Luhn faux
            dict(titre="iPhone", categorie="iphone", identifiant_materiel="1234"),
            dict(titre="", categorie="iphone", identifiant_materiel=IMEI_OK),
            dict(titre="RAM", categorie="ram_ddr5", identifiant_materiel="<img src=x>"),
            dict(titre="RAM", categorie="ram_ddr5", identifiant_materiel="ABC123", poids_grammes="-4"),
        ]:
            with self.subTest(corps=corps):
                code, body, _ = self._req("POST", "/api/litiges/enregistrer", corps)
                self.assertEqual(code, 400)
        self.assertEqual(self._req("GET", "/api/litiges/export?id=inconnu")[0], 404)
        self.assertEqual(self._req("GET", "/api/litiges/inconnu")[0], 404)

    def test_backups_sha256_verifies_sans_secret(self):
        import hashlib

        import crm

        root = Path(self.httpd.root)
        crm.ajouter_inventaire(root, dict(titre="DDR5 16 Go", niche="ddr5", statut="achete", prix_achat_cts=4000))
        (root / "config.toml").write_text('discord_token = "secret"\n', encoding="utf-8")
        self.assertEqual(self._json("/api/systeme/backups")["nb"], 0)
        snap = self._post("/api/systeme/backups/creer", {}, attendu=201)
        self.assertTrue(snap["ok"])
        self.assertRegex(snap["empreinte_sha256"], r"^[0-9a-f]{64}$")
        self.assertTrue(snap["integrite"]["ok"])
        noms = [f["nom"] for f in snap["fichiers"]]
        self.assertIn("crm.sqlite", noms)
        self.assertNotIn("config.toml", noms)
        liste = self._json("/api/systeme/backups")
        self.assertEqual(liste["nb"], 1)
        s0 = liste["snapshots"][0]
        for cle in ("nom", "horodatage", "taille_totale", "nb_fichiers", "empreinte_sha256", "integrite_ok", "sqlite", "erreurs"):
            self.assertIn(cle, s0)
        self.assertTrue(s0["integrite_ok"])
        self.assertEqual(s0["sqlite"], "ok")
        manifeste = Path(s0["dossier"]) / "manifest.json"
        self.assertEqual(s0["empreinte_sha256"], hashlib.sha256(manifeste.read_bytes()).hexdigest())
        self.assertEqual(s0["empreinte_sha256"], snap["empreinte_sha256"])
        # Altération détectée : l'empreinte du fichier ne concorde plus.
        (Path(s0["dossier"]) / "crm.sqlite").write_bytes(b"corrompu")
        s0 = self._json("/api/systeme/backups")["snapshots"][0]
        self.assertFalse(s0["integrite_ok"])
        self.assertTrue(any("SHA-256" in e for e in s0["erreurs"]))


class ContratVague5(unittest.TestCase):
    """Objectifs, capital, temps, contrôle iPhone, étiquettes, calendrier."""

    def setUp(self):
        self.html = (ROOT / "tableau.html").read_text(encoding="utf-8")
        self.js = (STATIC / "app.js").read_text(encoding="utf-8")
        self.css = (STATIC / "stripe.css").read_text(encoding="utf-8")

    def _cles(self, nom):
        corps = self.js.split("const " + nom + " = {", 1)[1].split("};", 1)[0]
        return re.findall(r"(?:^|[\s,{])([a-z0-9_]+): ", corps)

    def test_ids_presents_et_branches(self):
        ids = [i for i in _tableau().ids if re.match(r"(ob|al|rh|dg|et|cp)-", i)]
        self.assertGreater(len(ids), 35)
        for i in ids:
            with self.subTest(id=i):
                self.assertRegex(self.js, r"['#]" + re.escape(i) + r"\b", "élément jamais branché par app.js")

    def test_blocs_dans_les_bonnes_vues(self):
        for vue, ids in dict(croissance=("ob-jauges", "al-parts"), stock=("rh-table",), argus=("dg-table",), revente=("cp-semaine",)).items():
            bloc = self.html.split('id="view-' + vue + '"', 1)[1].split("</section>", 1)[0]
            for i in ids:
                self.assertIn('id="' + i + '"', bloc)

    def test_listes_alignees_sur_les_modules(self):
        import allocation_capital
        import diagnostic_iphone
        import objectifs_resell
        import rentabilite_horaire

        self.assertEqual(self._cles("OBJECTIFS"), list(objectifs_resell.CLES_OBJECTIFS))
        self.assertEqual(self._cles("TRAVAUX"), list(rentabilite_horaire.TYPES_REPARATION))
        self.assertEqual(self._cles("COSMETIQUES"), list(diagnostic_iphone.COSMETIQUES))
        self.assertEqual(self._cles("NICHES_CAPITAL"), list(rentabilite_horaire.NICHES))
        self.assertLessEqual(set(allocation_capital.NICHES), set(self._cles("NICHES_CAPITAL")))
        p = diagnostic_iphone.payload_diagnostics(ROOT / "dossier-absent")
        self.assertEqual([x["cle"] for x in p["points_controle"]], list(diagnostic_iphone.POINTS))
        self.assertEqual({x["cle"] for x in p["points_controle"] if x["bloquant"]}, set(diagnostic_iphone.POINTS_BLOQUANTS))

    def test_aucun_achat_declenche_depuis_ces_ecrans(self):
        bloc = self.js.split("Objectifs, capital, temps, contrôle iPhone", 1)[1].split("/* =====", 1)[0]
        for interdit in ("autocop/", "checkout", "api/acheter", "innerHTML", "vinted.fr"):
            with self.subTest(interdit=interdit):
                self.assertNotIn(interdit, bloc)
        self.assertIn("l'autobuy et l'autocop gardent leurs propres règles", self.html)

    def test_styles_par_jetons(self):
        bloc = self.css.split("/* ---------- Objectifs, capital", 1)[1].split("/* ---------- Dialogues", 1)[0]
        self.assertEqual(re.findall(r"#[0-9A-Fa-f]{3,8}\b", bloc), [])


class ContratVague4(unittest.TestCase):
    """Contrat DOM / JS / CSS des blocs pièces, radar, litiges et backups."""

    def setUp(self):
        self.html = (ROOT / "tableau.html").read_text(encoding="utf-8")
        self.js = (STATIC / "app.js").read_text(encoding="utf-8")
        self.charts = (STATIC / "charts.js").read_text(encoding="utf-8")
        self.css = (STATIC / "stripe.css").read_text(encoding="utf-8")

    def _objet_js(self, nom):
        corps = self.js.split("const " + nom + " = {", 1)[1].split("};", 1)[0]
        return re.findall(r"^\s*([a-z0-9_]+):", corps, flags=re.M)

    def _vue(self, nom):
        return self.html.split('id="view-' + nom + '"', 1)[1].split("</section>", 1)[0]

    def test_ids_presents_et_branches(self):
        ids = _tableau().ids
        for i in [
            "pc-kpis", "pc-capacite", "pc-cap-sub", "pc-filtre", "pc-table", "pc-valeur", "pc-form", "pc-type",
            "pc-type-hint", "pc-modele", "pc-piece", "pc-quantite", "pc-qte-label", "pc-prix", "pc-prix-field",
            "pc-go", "pc-out", "pc-alertes", "pc-alertes-count", "pc-mouvements",
            "mt-kpis", "mt-sub", "mt-tendances", "mt-heures", "mt-heures-sub", "mt-legend", "mt-sous-cotes", "mt-sc-sub", "radar",
            "lt-sub", "lt-add", "lt-chips", "lt-table", "lt-modal", "lt-form", "lt-categorie", "lt-ident", "lt-ident-label",
            "lt-transporteur", "lt-statut", "lt-preuves", "lt-score", "lt-x", "lt-close",
            "bk-sub", "bk-creer", "bk-chips", "bk-table",
        ]:
            with self.subTest(id=i):
                self.assertIn(i, ids)
                self.assertRegex(self.js, r"['#]" + re.escape(i) + r"\b", "élément jamais branché par app.js")

    def test_blocs_dans_les_bonnes_vues(self):
        argus, croissance, alertes = self._vue("argus"), self._vue("croissance"), self._vue("alertes")
        for i in ("pc-capacite", "pc-table", "pc-form", "pc-alertes"):
            self.assertIn('id="' + i + '"', argus)
        self.assertIn('id="argus"', argus)  # argus historique conservé
        for i in ("mt-tendances", "mt-heures", "mt-sous-cotes"):
            self.assertIn('id="' + i + '"', croissance)
        self.assertIn('id="op-table"', croissance)
        for i in ("lt-table", "bk-table", "bk-creer", "alertes"):
            self.assertIn('id="' + i + '"', alertes)

    def test_routes_branchees(self):
        for appel in [
            "api('api/pieces/stock?limite=8')", "api('api/pieces/mouvement', corps)", "api('api/marche/tendances')",
            "api('api/litiges/dossiers')", "api('api/litiges/enregistrer', corps)", "api('api/systeme/backups'",
            "api('api/systeme/backups/creer', {}, 'POST'",
            "telecharger('/api/litiges/export?id=' + encodeURIComponent(d.id), nom)",
        ]:
            with self.subTest(appel=appel):
                self.assertIn(appel, self.js)

    def test_constantes_alignees_sur_le_backend(self):
        import dossier_litige
        import stock_pieces

        self.assertEqual(self._objet_js("PIECES_STOCK"), list(stock_pieces.TYPES_PIECES))
        self.assertEqual(self._objet_js("PIECES_MOUVEMENTS"), list(stock_pieces.TYPES_MOUVEMENT))
        self.assertEqual(re.findall(r'data-t="([a-z_]+)"', self.html), list(stock_pieces.TYPES_MOUVEMENT))
        self.assertEqual(self._objet_js("LITIGE_STATUTS"), list(dossier_litige.STATUTS))
        self.assertEqual(self._objet_js("LITIGE_PREUVES"), list(dossier_litige.CHECKLIST_CLES))
        self.assertEqual(self._objet_js("LITIGE_CATEGORIES"), list(dossier_litige.CATEGORIES))
        modale = self.html.split('id="lt-categorie"', 1)[1].split("</select>", 1)[0]
        self.assertEqual(re.findall(r'value="([a-z_0-9]+)"', modale), list(dossier_litige.CATEGORIES))
        poids = dict(re.findall(r"(\w+): (\d+)", re.search(r"const LITIGE_POIDS = \{([^}]*)\}", self.js).group(1)))
        ref = dossier_litige._POIDS_SCORE
        self.assertEqual(int(poids["identifiant"]), ref["identifiant"])
        self.assertEqual(int(poids["poids"]), ref["poids"])
        self.assertEqual(int(poids["suivi"]), ref["suivi"])
        self.assertEqual(int(poids["transporteur"]), ref["transporteur"])
        self.assertTrue(all(ref[k] == int(poids["preuve"]) for k in dossier_litige.CHECKLIST_CLES))
        # Libellés de preuve demandés : IMEI / S/N, photos, vidéo colis.
        for libelle in ("IMEI / S/N", "Vidéo de fermeture du colis", "Photo emballage"):
            self.assertIn(libelle, self.js)

    def test_controle_luhn_client_et_score_serveur(self):
        corps = self.js.split("function luhn(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("t % 10 === 0", corps)
        self.assertIn("setCustomValidity(cat === 'iphone'", self.js)
        self.assertIn("luhn(ch)", self.js)

    def test_export_et_backup_par_boutons_sans_lien_http(self):
        self.assertRegex(self.html, r'<button type="button" class="btn primary sm" id="bk-creer">.*Créer un backup vérifié SHA-256</button>')
        self.assertNotIn("<a ", self.html)
        self.assertEqual(_tableau().liens_http, [])
        bloc = self.js.split("const LITIGE_STATUTS", 1)[1].split("Vendeurs", 1)[0]
        self.assertIn("h('button', { type: 'button'", bloc)
        self.assertNotIn("h('a'", bloc)
        self.assertNotIn("window.open", bloc)
        self.assertIn("'Export HTML'", bloc)
        self.assertIn("hash.slice(0, 12)", bloc)  # empreinte tronquée, complète au survol / copie

    def test_liste_backups_relue_avec_parcimonie(self):
        # La vue Santé se recharge toutes les 5 s : la liste (qui rehash chaque snapshot) au plus toutes les 60 s.
        self.assertIn("if (force || Date.now() - GARDE.at > 60000) chargerGarde()", self.js)
        self.assertIn("async function loadSysteme(force)", self.js)
        # L'heure est notée avant l'appel : une vérification lente n'est pas relancée par-dessus.
        garde = self.js.split("async function chargerGarde()", 1)[1].split("\n}\n", 1)[0]
        self.assertLess(garde.index("GARDE.at = Date.now()"), garde.index("await settle"))
        self.assertIn("await fn(force)", self.js)
        self.assertIn("Date.now() - RADAR.at > 30000", self.js)

    def test_heatmap_heures_dor_accessible(self):
        self.assertIn("heatmap: heatmap", self.charts)
        corps = self.charts.split("function heatmap", 1)[1].split("\n  }\n", 1)[0]
        for attendu in ("'role', 'list'", "'role', 'listitem'", "aria-label", "showTip", "hideTip", "var(--series-1)", "var(--surface-3)"):
            with self.subTest(attendu=attendu):
                self.assertIn(attendu, corps)
        self.assertIn("C.heatmap(cells, { cols: 12", self.js)
        self.assertIn("hd.repartition", self.js)

    def test_styles_par_jetons_et_responsive(self):
        bloc = self.css.split("/* ---------- Pièces, radar tendances, litiges & backups ---------- */", 1)[1].split("/* ---------- Dialogues", 1)[0]
        for sel in (".grid-pieces", ".grid-radar", ".cap-table", ".heatmap", ".heat-cell", ".gold-list", ".proof-dots", ".proofs", ".hash", ".score-bar.decote"):
            with self.subTest(sel=sel):
                self.assertIn(sel, bloc)
        self.assertEqual(re.findall(r"#[0-9A-Fa-f]{3,8}\b", bloc), [])
        self.assertIn(".grid-pieces, .grid-radar { grid-template-columns: minmax(0, 1fr); }", self.css)
        self.assertIn(".heatmap { --cols: 6 !important; }", self.css)
        self.assertIn(".heat-cell i, .ramp { forced-color-adjust: none; }", self.css)

    def test_aucun_texte_reserve_aux_parcours_playwright(self):
        nouveau = self.js.split("/* Pièces détachées iPhone", 1)[1].split("/* =====", 1)[0]
        nouveau += self.js.split("/* Radar tendances marché", 1)[1].split("/* =====", 1)[0]
        nouveau += self.js.split("/* Bouclier Litiges Vinted", 1)[1].split("/* =====", 1)[0]
        for texte in ["ndisponible", "nouvelle", "Searcher local actif", "reconnexion automatique", "Simulation validée",
                      "Dans le budget", "Remplir dans Edge", "Ouverture d'Edge"]:
            with self.subTest(texte=texte):
                self.assertNotIn(texte.lower(), nouveau.lower())
                self.assertNotIn(texte.lower(), self.html.lower())


if __name__ == "__main__":
    unittest.main()
