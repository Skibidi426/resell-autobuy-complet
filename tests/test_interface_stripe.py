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
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=5)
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


if __name__ == "__main__":
    unittest.main()
