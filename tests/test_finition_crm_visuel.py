"""Test de fumée du tableau CRM : chaque onglet s'ouvre, sans erreur ni débordement.

``PageSansNavigateur`` lit seulement les fichiers (CI Linux). ``VuesEdge`` ouvre Edge
une seule fois, parcourt toutes les vues dans les deux thèmes et les deux largeurs,
puis chaque test juge un aspect de ce relevé.
Hors ligne : serveur local sur un port libre, dossier temporaire, données d'exemple.
"""
import re
import sys
import tempfile
import threading
import unittest
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
for dossier in (ROOT, ROOT / "tests"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from assistant_ram import Handler, Serveur
from searcher import config, ingest
from test_ecrans_edge import remplir, remplir_suite

PAGE = ROOT / "tableau.html"
STATIC = ROOT / "static"
THEMES = ("light", "dark")
LARGEURS = (1360, 390)


def lire(chemin):
    return chemin.read_text(encoding="utf-8")


class _Balises(HTMLParser):
    """Relève les balises et leurs attributs, et le contenu des <style>."""

    def __init__(self, texte):
        super().__init__()
        self.balises, self.styles, self._style = [], [], False
        self.feed(texte)

    def handle_starttag(self, tag, attrs):
        self.balises.append((tag, {nom: valeur or "" for nom, valeur in attrs}, self.getpos()[0]))
        self._style = tag == "style"

    def handle_endtag(self, tag):
        self._style = False

    def handle_data(self, data):
        if self._style:
            self.styles.append(data)


def ids_de(balises):
    return [a["id"] for _, a, _ in balises if "id" in a]


def onglets(balises):
    """Les vues du menu, lues dans la page : ``button.nav[data-view]``."""
    return [a["data-view"] for tag, a, _ in balises
            if tag == "button" and "nav" in a.get("class", "").split() and "data-view" in a]


def tons(css, base):
    """Variantes de couleur écrites dans la feuille : ``.badge.ok`` donne ``ok``."""
    return sorted(set(re.findall(r"\.%s\.([a-z]+)\b" % base, css)))


# ---------------------------------------------------------------------------
# Sans navigateur
# ---------------------------------------------------------------------------
EXTERNE = re.compile(r"(?:^|[\s,('\"`=])((?:https?:|wss?:)?//[^\s'\"`)]*)", re.I)
# Jamais chargées : l'espace de noms SVG et l'adresse d'exemple du formulaire « Essai fictif ».
TOLEREES = {"http://www.w3.org/2000/svg", "https://www.vinted.fr/items/123456789"}


def adresses_css(texte):
    texte = re.sub(r"/\*.*?\*/", "", texte, flags=re.S)
    return [x for x in EXTERNE.findall(texte) if x not in TOLEREES] + re.findall(r"@import[^;]*", texte)


def adresses_js(texte):
    # Un commentaire commence une ligne ou suit un blanc : « image/* » et « https:// » restent.
    texte = re.sub(r"(?:^|(?<=\s))/\*.*?\*/", "", texte, flags=re.S)
    texte = re.sub(r"(^|\s)//[^\n]*", r"\1", texte)
    return [x for x in EXTERNE.findall(texte) if x not in TOLEREES]


def ids_cherches(js):
    """Identifiants écrits en dur dans une recherche : ``$('x')``, ``querySelector('#x …')``
    et les listes parcourues sous le nom ``id``. Un nom calculé (``'view-' + v``) est ignoré."""
    trouves = {m[1] for m in re.findall(r"(?:\$|getElementById)\(\s*(['\"`])([\w-]+)\1\s*\)", js)}
    for _, selecteur, suite in re.findall(
            r"(?:querySelector(?:All)?|closest|matches)\(\s*(['\"`])(.*?)\1\s*(\+?)", js):
        if not suite and "${" not in selecteur:
            trouves.update(re.findall(r"#([\w-]+)", re.sub(r"\[[^\]]*\]", "", selecteur)))
    for listes in re.findall(r"\bconst id of \[([^\[\]]*)\]|\[([^\[\]]*)\]\.forEach\(id\b", js):
        trouves.update(re.findall(r"['\"]([\w-]+)['\"]", " ".join(listes)))
    return trouves


def ids_crees(js):
    return {x for groupe in re.findall(
        r"\bid:\s*['\"]([\w-]+)['\"]|\.id\s*=\s*['\"]([\w-]+)['\"]|setAttribute\(\s*['\"]id['\"]\s*,\s*['\"]([\w-]+)['\"]", js)
        for x in groupe if x}


class PageSansNavigateur(unittest.TestCase):
    def setUp(self):
        self.page = _Balises(lire(PAGE))
        self.scripts = {p.name: lire(p) for p in sorted(STATIC.glob("*.js"))}
        self.styles = {p.name: lire(p) for p in sorted(STATIC.glob("*.css"))}
        self.assertIn("app.js", self.scripts)
        self.assertIn("stripe.css", self.styles)

    def test_aucune_ressource_externe(self):
        externes = []
        for tag, attributs, ligne in self.page.balises:
            for nom, valeur in attributs.items():
                # Un lien <a> s'ouvre au clic, il ne charge rien ; data: est embarqué.
                if (tag, nom) == ("a", "href") or nom.startswith("xmlns") or valeur.strip().startswith("data:"):
                    continue
                if nom in ("title", "placeholder", "alt", "aria-label", "value"):
                    continue
                externes += ["tableau.html:%d <%s %s> %s" % (ligne, tag, nom, x) for x in EXTERNE.findall(valeur)]
        externes += ["tableau.html <style> " + x for bloc in self.page.styles for x in adresses_css(bloc)]
        for nom, texte in self.styles.items():
            externes += [nom + " " + x for x in adresses_css(texte)]
        for nom, texte in self.scripts.items():
            externes += [nom + " " + x for x in adresses_js(texte)]
        self.assertEqual(externes, [])

    def test_identifiants_uniques(self):
        doubles = {i: n for i, n in Counter(ids_de(self.page.balises)).items() if n > 1}
        self.assertEqual(doubles, {})

    def test_identifiants_cherches_par_le_script(self):
        connus = set(ids_de(self.page.balises))
        for texte in self.scripts.values():
            connus |= ids_crees(texte)
        cherches = ids_cherches(self.scripts["app.js"])
        self.assertGreater(len(cherches), 100)  # sinon l'extraction ne lit plus rien
        self.assertEqual(sorted(cherches - connus), [])

    def test_icones_definies(self):
        connus = set(ids_de(self.page.balises))
        utilisees = {a["href"][1:] for tag, a, _ in self.page.balises if tag == "use" and a.get("href", "").startswith("#")}
        for texte in self.scripts.values():
            utilisees |= {"i-" + x for x in re.findall(r"\b(?:icon\(|icone: )'([\w-]+)'", texte)}
        self.assertGreater(len(utilisees), 20)
        self.assertEqual(sorted(utilisees - connus), [])

    def test_graphiques_a_la_largeur_de_leur_carte(self):
        # Sans la classe « chart », le SVG garde sa largeur d'avant quand la fenêtre rétrécit.
        dessines = set(re.findall(r"C\.(?:bars|diverging|projection)\(\$\('([\w-]+)'\)", self.scripts["app.js"]))
        self.assertIn("mg-mois", dessines)
        classes = {a.get("id"): a.get("class", "").split() for _, a, _ in self.page.balises}
        self.assertEqual([i for i in sorted(dessines) if "chart" not in classes.get(i, [])], [])

    def test_chaque_onglet_a_sa_vue(self):
        vues = onglets(self.page.balises)
        self.assertTrue(vues)
        sections = [a.get("id", "") for tag, a, _ in self.page.balises
                    if tag == "section" and "view" in a.get("class", "").split()]
        self.assertEqual(sorted("view-" + v for v in vues), sorted(sections))


# ---------------------------------------------------------------------------
# Avec Edge
# ---------------------------------------------------------------------------
# Suit l'activité de la page pour attendre un vrai calme (réponses reçues, écran posé)
# au lieu d'une durée fixe. Les relances automatiques de la barre d'état ne comptent pas.
# Le tableau abandonne une réponse après 4,5 s : sur un PC saturé la vue reste vide sans être
# en faute. On juge l'affichage, pas la vitesse, donc ce délai passe ici à 60 s.
SUIVI = r"""(() => {
  const E = window.__suivi = { attente: 0, acte: performance.now() };
  const delai = AbortSignal.timeout.bind(AbortSignal);
  AbortSignal.timeout = ms => delai(Math.max(ms, 60000));
  const vrai = window.fetch, relance = /^\/(etat\/|api\/systeme\/ci)/;
  window.fetch = async (...a) => {
    if (relance.test(String(a[0]))) return vrai(...a);
    E.attente++;
    try { const r = await vrai(...a); await r.clone().arrayBuffer(); return r; }
    finally { E.attente--; E.acte = performance.now(); }
  };
  addEventListener('resize', () => { E.acte = performance.now(); });
  new MutationObserver(l => {
    if (l.some(m => (m.target.closest ? m.target : m.target.parentElement)?.closest('section.view'))) E.acte = performance.now();
  }).observe(document, { childList: true, subtree: true, characterData: true });
})()"""
# 300 ms : plus que les 150 ms laissées par app.js avant de redessiner après un changement de taille.
CALME = "() => __suivi.attente === 0 && performance.now() - __suivi.acte > 300"

OUTILS = r"""
  const nom = e => e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + [...e.classList].map(c => '.' + c).join('');
  const visible = e => { const b = e.getBoundingClientRect(); return b.width > 0 && b.height > 0 && e.checkVisibility({ visibilityProperty: true }); };
  // Couleur calculée par le navigateur -> [r, v, b, alpha] entre 0 et 1.
  const couleur = s => {
    const n = (s.match(/-?[\d.]+(?:e-?\d+)?/g) || []).map(Number);
    if (/^rgba?\(/.test(s)) return [n[0] / 255, n[1] / 255, n[2] / 255, n[3] === undefined ? 1 : n[3]];
    if (/^color\(srgb /.test(s)) return [n[0], n[1], n[2], n[3] === undefined ? 1 : n[3]];
    throw Error('couleur non lue : ' + s);
  };
  const sur = (a, b) => { // a posée sur b, transparences comprises
    const t = a[3] + b[3] * (1 - a[3]);
    return t ? [0, 1, 2].map(i => (a[i] * a[3] + b[i] * b[3] * (1 - a[3])) / t).concat(t) : [0, 0, 0, 0];
  };
  const fonds = s => { // un dégradé est jugé sur chacune de ses couleurs, on garde la pire
    const c = couleur(s.backgroundColor);
    if (s.backgroundImage === 'none') return [c];
    const arrets = s.backgroundImage.match(/rgba?\([^)]*\)|color\(srgb [^)]*\)/g);
    if (!arrets || s.backgroundImage.includes('url(')) throw Error('fond non mesurable : ' + s.backgroundImage.slice(0, 60));
    return arrets.map(x => sur(couleur(x), c));
  };
  const lum = c => { const f = c.slice(0, 3).map(v => v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4); return .2126 * f[0] + .7152 * f[1] + .0722 * f[2]; };
  const contraste = e => {
    let essais = [[couleur(getComputedStyle(e).color), [0, 0, 0, 0]]];
    for (let n = e; n; n = n.parentElement) {
      const s = getComputedStyle(n), o = Number(s.opacity), couches = fonds(s);
      essais = essais.flatMap(([t, f]) => couches.map(c => [sur(t, c), sur(f, c)].map(x => [x[0], x[1], x[2], x[3] * o])));
    }
    return Math.min(...essais.map(p => { const [x, y] = p.map(c => lum(sur(c, [1, 1, 1, 1]))); return (Math.max(x, y) + .05) / (Math.min(x, y) + .05); }));
  };
  const juger = (elements, zone) => {
    const faibles = [], choix = '.kpi, .badge, .pill, .mode, .nav-count, .statusbar';
    let mesures = 0;
    for (const e of elements) {
      const bloc = e.closest(choix);
      if (!bloc || e.closest('svg') || !visible(e) || ![...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) continue;
      const s = getComputedStyle(e), taille = parseFloat(s.fontSize), q = contraste(e);
      mesures++;
      if (q < (taille >= 24 || taille >= 18.66 && Number(s.fontWeight) >= 700 ? 3 : 4.5))
        faibles.push(zone + (bloc === e ? '' : nom(bloc) + ' > ') + nom(e) + ' « ' + e.textContent.trim().slice(0, 40) + ' » : ' + q.toFixed(2));
    }
    return { mesures, faibles };
  };
"""

MESURE = "vue => {" + OUTILS + r"""
  const section = document.getElementById('view-' + vue), large = document.documentElement.clientWidth;
  const zones = [section, document.querySelector('.topbar'), document.querySelector('.sidebar'), document.querySelector('.statusbar')].filter(Boolean);

  // Affichage : la bonne vue, seule, remplie.
  const absents = [], ouvertes = [...document.querySelectorAll('section.view')].filter(visible).map(s => s.id);
  if (ouvertes.join() !== section.id) absents.push('vues visibles : ' + (ouvertes.join(', ') || 'aucune'));
  if (document.getElementById('titre').textContent !== section.dataset.title) absents.push('titre « ' + document.getElementById('titre').textContent + ' »');
  const actifs = [...document.querySelectorAll('button.nav.actif')].map(b => b.dataset.view);
  if (actifs.join() !== vue) absents.push('onglet actif : ' + actifs.join());
  if (document.body.classList.contains('offline')) absents.push('tableau hors ligne');
  if (!section.innerText.trim()) absents.push('vue vide');
  for (const e of section.querySelectorAll('.kpis, tbody')) if (e.parentElement.checkVisibility() && !e.hidden && !e.children.length) absents.push(nom(e.closest('table') || e) + ' vide, sans message');
  // .etat-vue : le bandeau « Chargement… » ou « Données incomplètes » en haut d'une vue.
  for (const e of section.querySelectorAll('.skeleton, .etat-vue')) if (visible(e)) absents.push('encore en attente : ' + nom(e) + ' « ' + e.textContent.trim().slice(0, 80) + ' »');

  // Textes affichés, valeurs des champs, choix des listes et bulles d'aide.
  const casse = [], faux = /undefined|\bNaN|\[object \w+\]|Invalid Date/, attente = /chargement…|lecture du quota…/i;
  const voir = (t, e) => { if (faux.test(t)) casse.push(nom(e) + ' « ' + t.trim().slice(0, 80) + ' » dans « ' + e.parentElement.textContent.replace(/\s+/g, ' ').trim().slice(0, 80) + ' »'); if (attente.test(t)) absents.push('encore en attente : ' + nom(e)); };
  const textes = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (textes.nextNode()) { const e = textes.currentNode.parentElement; if (!/^(SCRIPT|STYLE)$/.test(e.tagName) && visible(e)) voir(textes.currentNode.data, e); }
  for (const e of document.querySelectorAll('input, textarea, [title], [aria-label], [placeholder]')) if (visible(e)) for (const t of [e.value, e.title, e.getAttribute('aria-label'), e.placeholder]) if (typeof t === 'string') voir(t, e);
  for (const e of document.querySelectorAll('select')) if (visible(e)) for (const o of e.options) voir(o.text, e);

  // Débordement : la page, et l'élément qui sort de l'écran sans zone de défilement à lui.
  const sortent = [];
  for (const r of zones) for (const e of [r, ...r.querySelectorAll('*')]) {
    const b = e.getBoundingClientRect();
    if (b.right <= large + 1 || !visible(e)) continue;
    let cadre = false;
    for (let n = e.parentElement; n && n !== document.body; n = n.parentElement) if (getComputedStyle(n).overflowX !== 'visible') { cadre = true; break; }
    if (!cadre) sortent.push(nom(e) + ' +' + Math.round(b.right - large) + ' px');
  }
  const releves = zones.map(z => juger(z.querySelectorAll('*'), z === section ? '' : nom(z) + ' '));
  const statut = document.getElementById('statusbar');
  return {
    absents, casse, sortent, largeur: large, trop: document.documentElement.scrollWidth - large,
    faibles: releves.flatMap(x => x.faibles), mesures: releves.reduce((a, x) => a + x.mesures, 0),
    theme: document.documentElement.dataset.theme, fond: lum(couleur(getComputedStyle(document.body).backgroundColor)),
    statut: statut.className
  };
}"""

# Les données d'exemple ne montrent pas tous les états : on pose chaque variante écrite
# dans la feuille de style, à sa vraie place, puis on remet la page comme avant.
PLANCHE = "tons => {" + OUTILS + r"""
  const faibles = [], vus = [];
  const noter = (e, zone) => { const r = juger([e, ...e.querySelectorAll('*')], zone + ' : '); faibles.push(...r.faibles); if (r.mesures) vus.push(zone); };
  const poser = (html, parent, zone) => { const d = document.createElement('div'); d.append(...html); parent.append(d); noter(d, zone); d.remove(); };
  const creer = (tag, classe, texte, ...enfants) => { const e = document.createElement(tag); e.className = classe; e.append(texte, ...enfants); return e; };
  const carte = document.querySelector('#view-cockpit .card');
  for (const base of ['badge', 'pill']) for (const t of ['', ...tons[base]]) poser([creer('span', base + ' ' + t, 'État')], carte, base + ' ' + t);
  for (const t of ['', 'pos', 'neg']) poser([creer('div', 'kpi', '', creer('span', '', 'Libellé'), creer('b', t, '12,50 €'), creer('small', '', 'détail'))], carte, 'kpi ' + t);
  for (const [base, e] of [['mode', document.getElementById('mode')], ['statusbar', document.getElementById('statusbar')]]) {
    const avant = e.className;
    for (const t of tons[base]) { e.className = base + ' ' + t; noter(e, base + ' ' + t); }
    e.className = avant;
  }
  for (const t of ['', ...tons['nav-count']]) for (const place of ['.nav.actif', '.nav:not(.actif)']) {
    const e = creer('em', 'nav-count ' + t, '3'), b = document.querySelector('button' + place);
    b.append(e); noter(e, 'nav-count ' + t + ' ' + place); e.remove();
  }
  return { faibles, vus };
}"""


class VuesEdge(unittest.TestCase):
    """Un seul parcours pour toute la classe : le relevé est gardé dans ``cls``."""

    @classmethod
    def setUpClass(cls):
        cls.vues = onglets(_Balises(lire(PAGE)).balises)
        css = lire(STATIC / "stripe.css")
        cls.tons = {base: tons(css, base) for base in ("badge", "pill", "mode", "nav-count", "statusbar")}
        cls.releve, cls.planches, cls.pannes, cls.erreurs = {}, {}, [], []
        cls.lieu, cls.temoins = "", set()

        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        root = Path(tmp.name)
        cfg = dict(config(), dry_run=True, notifications=False)
        remplir(root)
        remplir_suite(root)
        for numero, titre, prix in ((1, "RAM DDR5 32 Go (2x16 Go) DIMM " + "Corsair Vengeance " * 4, "35"),
                                    (2, "DDR4 16 Go DIMM", "20")):
            ingest(root, dict(url="https://www.vinted.fr/items/%d-essai" % numero, titre=titre, prix=prix,
                              description="Kit testé et fonctionnel", disponible=True), cfg)

        httpd = Serveur(("127.0.0.1", 0), Handler)
        httpd.origin = f"http://127.0.0.1:{httpd.server_port}"
        httpd.instance, httpd.root = "test", root
        httpd.cfg = dict(cfg, port=httpd.server_port)
        httpd.worker = SimpleNamespace(is_alive=lambda: True)
        fil = threading.Thread(target=httpd.serve_forever, daemon=True)
        fil.start()
        cls.addClassCleanup(fil.join, 10)
        cls.addClassCleanup(httpd.server_close)
        cls.addClassCleanup(httpd.shutdown)
        cls.parcourir(httpd.origin)

    @classmethod
    def parcourir(cls, origine):
        from playwright.sync_api import Error, sync_playwright

        with sync_playwright() as pw:
            nav = pw.chromium.launch(channel="msedge", headless=True)
            try:
                for theme in THEMES:
                    # Thème choisi par le système, comme à la première ouverture chez l'utilisateur.
                    contexte = nav.new_context(viewport=dict(width=LARGEURS[0], height=900),
                                               color_scheme=theme, reduced_motion="reduce")
                    page = contexte.new_page()
                    page.set_default_timeout(60000)
                    cls.lieu = theme + "/ouverture"
                    cls.ecouter(page, origine)
                    page.add_init_script(SUIVI)
                    try:
                        page.goto(origine, timeout=45000)
                        page.get_by_text("Searcher local actif", exact=False).wait_for(timeout=45000)
                        page.wait_for_function(CALME)
                        # Témoin : une erreur avalée volontaire, pour savoir si le débogueur écoute encore.
                        page.evaluate("() => { try { null.temoin; } catch (e) { return; } }")
                    except Error as e:
                        cls.pannes.append(cls.lieu + " : " + e.message.splitlines()[0])
                        contexte.close()
                        continue
                    for vue in cls.vues:
                        cls.visiter(page, theme, vue)
                    contexte.close()
            finally:
                nav.close()

    @classmethod
    def ecouter(cls, page, origine):
        def noter(texte):
            cls.erreurs.append((cls.lieu, texte))

        page.on("pageerror", lambda e: noter("erreur JS " + str(e)))
        page.on("console", lambda m: noter("console " + m.text) if m.type == "error" else None)
        page.on("dialog", lambda d: (noter("alerte " + d.message), d.dismiss()))
        page.on("response", lambda r: noter("HTTP %d %s" % (r.status, r.url)) if r.status >= 400 else None)
        page.on("request", lambda r: None if r.url.startswith((origine + "/", "data:", "blob:"))
                else noter("requête externe " + r.url))

        from playwright.sync_api import Error

        # loadView() avale les erreurs de ses vues : sans le débogueur, une vue à moitié
        # dessinée ne laisse aucune trace, ni dans la console ni dans pageerror.
        cdp, scripts = page.context.new_cdp_session(page), {}

        def pause(p):
            # Edge laisse « url » vide dans les cadres : on passe par le numéro du script.
            cadres = [(scripts.get(c["location"]["scriptId"], ""), c["location"]["lineNumber"] + 1) for c in p["callFrames"]]
            cadre = next((c for c in cadres if "/static/" in c[0]), None)
            texte = str(p.get("data", {}).get("description", "")).split("\n")[0]
            if "'temoin'" in texte and any(u.endswith("/static/app.js") for u in scripts.values()):
                cls.temoins.add(cls.lieu.split("/")[0])
            if cadre:
                noter("exception %s (%s:%d)" % (texte, cadre[0].rsplit("/", 1)[1], cadre[1]))
            try:
                cdp.send("Debugger.resume")
            except Error:
                pass  # la page vient d'être fermée : plus rien à reprendre

        cdp.on("Debugger.scriptParsed", lambda s: scripts.update({s["scriptId"]: s["url"]}))
        cdp.on("Debugger.paused", pause)
        cdp.send("Debugger.enable")
        cdp.send("Debugger.setPauseOnExceptions", dict(state="all"))

    @classmethod
    def visiter(cls, page, theme, vue):
        from playwright.sync_api import Error

        cls.lieu = "%s/%s/%d" % (theme, vue, LARGEURS[0])
        try:
            page.evaluate("() => { __suivi.acte = performance.now(); }")
            page.click('button.nav[data-view="%s"]' % vue)
            for largeur in LARGEURS:
                cls.lieu = "%s/%s/%d" % (theme, vue, largeur)
                page.set_viewport_size(dict(width=largeur, height=900))
                page.wait_for_function("l => innerWidth === l", arg=largeur)
                page.wait_for_function(CALME)
                cls.releve[theme, vue, largeur] = page.evaluate(MESURE, vue)
            page.set_viewport_size(dict(width=LARGEURS[0], height=900))
            page.wait_for_function("l => innerWidth === l", arg=LARGEURS[0])
            if vue == "cockpit":
                cls.lieu = theme + "/planche"
                cls.planches[theme] = page.evaluate(PLANCHE, cls.tons)
        except Error as e:
            cls.pannes.append(cls.lieu + " : " + e.message.splitlines()[0])

    def setUp(self):
        # Un parcours incomplet ne doit jamais passer pour un parcours sans défaut.
        self.assertTrue(self.vues)
        attendus = {(t, v, l) for t in THEMES for v in self.vues for l in LARGEURS}
        self.assertEqual((self.pannes, attendus - set(self.releve)), ([], set()), self.erreurs)

    def defauts(self, champ):
        return [("%s/%s/%d" % cle, x) for cle, r in self.releve.items() for x in r[champ]]

    def sans_defaut(self, defauts):
        """Échoue sur le moindre défaut ; un même défaut vu à plusieurs endroits est dit une fois."""
        lieux = {}
        for lieu, texte in dict.fromkeys(defauts):
            lieux.setdefault(texte, []).append(lieu)
        if lieux:
            lignes = ["%s   [%s]" % (texte, ", ".join(ou[:3]) + (" et %d autres" % (len(ou) - 3) if len(ou) > 3 else ""))
                      for texte, ou in lieux.items()]
            self.fail("%d défaut(s), les 40 premiers au plus :\n%s" % (len(lignes), "\n".join(lignes[:40])))

    def test_edge_chaque_vue_s_affiche(self):
        self.sans_defaut(self.defauts("absents"))
        for (theme, vue, largeur), r in self.releve.items():
            with self.subTest(theme=theme, vue=vue, largeur=largeur):
                self.assertEqual((r["theme"], r["largeur"], r["statut"]), (theme, largeur, "statusbar ok"))
                self.assertTrue(r["fond"] > 0.5 if theme == "light" else r["fond"] < 0.1, r["fond"])

    def test_edge_aucune_erreur_javascript_ni_reseau(self):
        self.assertEqual(self.temoins, set(THEMES))  # sinon les erreurs avalées passeraient inaperçues
        self.sans_defaut(self.erreurs)

    def test_edge_aucun_debordement_horizontal(self):
        page = [("%s/%s/%d" % cle, "la page dépasse de %d px" % r["trop"]) for cle, r in self.releve.items() if r["trop"] > 0]
        self.sans_defaut(page + self.defauts("sortent"))

    def test_edge_aucun_texte_casse(self):
        self.sans_defaut(self.defauts("casse"))

    def test_edge_contraste_kpi_et_badges(self):
        faibles = self.defauts("faibles")
        for theme in THEMES:
            planche = self.planches[theme]
            # Chaque variante de la feuille de style a bien été mesurée.
            attendus = {"badge " + t for t in self.tons["badge"]} | {"mode " + t for t in self.tons["mode"]}
            self.assertGreaterEqual(attendus, {"badge ok", "badge warn", "badge bad", "mode dry"})
            self.assertEqual(attendus - set(planche["vus"]), set())
            faibles += [(theme + "/planche", x) for x in planche["faibles"]]
        self.assertGreater(min(r["mesures"] for r in self.releve.values()), 0)
        self.sans_defaut(faibles)



class ReparationEtFiscaliteAffichage(unittest.TestCase):
    def test_onglet_reparation_prix_max_donneurs_et_commandes(self):
        html = (ROOT / "tableau.html").read_text(encoding="utf-8")
        js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("Prix max à payer", html)
        self.assertIn('id="rp-donneurs"', html)
        self.assertIn('id="rp-commandes"', html)
        self.assertIn("Jamais un téléphone bloqué iCloud, volé", html)
        self.assertIn("prix_max_a_payer_eur", js)
        self.assertIn("pieces_a_commander", js)
        self.assertIn("Donneur de pièces", js)
        self.assertNotIn("innerHTML", js.split("function renderCommandes")[1].split("function preparerSimulateur")[0])

    def test_fiscalite_erreur_visible_sans_zero_silencieux(self):
        html = (ROOT / "tableau.html").read_text(encoding="utf-8")
        js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn('id="fisc-erreur"', html)
        self.assertIn("Déclaration URSSAF impossible à lire", js)
        self.assertIn("Aucun montant à 0 €", js)


if __name__ == "__main__":
    unittest.main()
