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


if __name__ == "__main__":
    unittest.main()
