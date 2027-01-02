"""Lecture et modification des annonces du propriétaire. Fausses pages seulement, aucun accès à Vinted."""
import asyncio
import json
import sys
import time
from contextlib import asynccontextmanager
from datetime import datetime
from types import SimpleNamespace as NS

import pytest

import mes_annonces
import mes_annonces_vinted as M
import offre_vinted
import reglages
import reponses_vinted as V
import scraper_vinted
import searcher
from securite_vinted import FUSEAU

NUIT = scraper_vinted.NUIT  # lu avant que conftest.py ne l'ouvre
MIDI = datetime(2027, 1, 5, 15, 30, tzinfo=FUSEAU).timestamp()
REEL = dict(dry_run=False, autorisation_plateforme=True)
API = M.SITE + "/api/v2/wardrobe/42/items"


@pytest.fixture(autouse=True)
def propre(monkeypatch):
    for module in (mes_annonces, V):
        monkeypatch.setattr(module, "_BOT", {})
        monkeypatch.setattr(module, "_EXPEDITEUR", {})
    monkeypatch.setattr(M, "_TACHE", {})
    monkeypatch.setattr(offre_vinted, "_humain", lambda: asyncio.sleep(0))
    monkeypatch.setattr(M, "_humain", lambda: asyncio.sleep(0))
    monkeypatch.delenv("RESELL_SIMULATION_V1", raising=False)


def moteur(root, **cfg):
    m = NS(root=root, lock=asyncio.Lock(), pending=None,
           cfg=dict(dict(searcher.config(), dry_run=True, mes_annonces_active=True, proprietaire_id=891), **cfg))
    mes_annonces.brancher(NS(), m)
    M.brancher()
    return m


def objet(ident=7001, prix="180.0", **k):
    return dict(dict(id=ident, title="iPhone 13 128 Go noir", price=dict(amount=prix, currency_code="EUR"), view_count=50, favourite_count=4,
                     is_closed=False, photos=[dict(high_resolution=dict(timestamp=int(MIDI) - 10 * 86400))]), **k)


def profil(*objets, total=None):
    return dict(items=list(objets), pagination=dict(total_entries=len(objets) if total is None else total))


# ---------------------------------------------------------------- Données


def test_lire_les_annonces_en_vente():
    annonces, lus, total = M.lire_profil(profil(objet(), objet(2, None, is_closed=True), objet(3, is_hidden=True), objet(4, is_reserved=True),
                                                objet(5, photos=[], view_count=None)), MIDI)
    assert [a["article"] for a in annonces] == ["7001", "5"] and (len(lus), total) == (5, 5)
    a = annonces[0]
    assert (a["prix_cts"], a["vues"], a["favoris"], a["depuis"]) == (18000, 50, 4, int(MIDI) - 10 * 86400)
    assert annonces[1]["depuis"] is None


@pytest.mark.parametrize("abime", [None, {}, dict(items=None), profil("x"), profil(objet("a/b")), profil(objet(title="")), profil(objet(prix="gratuit"))])
def test_structure_inconnue_jamais_devinee(abime):
    with pytest.raises(M.Illisible):
        M.lire_profil(abime)


# ---------------------------------------------------------------- Cadence


def a(heure, minute=45):
    return datetime(2027, 1, 5, heure, minute, tzinfo=FUSEAU).timestamp()


def test_trois_passages_jamais_la_nuit(tmp_path, monkeypatch):
    monkeypatch.setattr(scraper_vinted, "NUIT", NUIT)
    cfg = {mes_annonces.REGLAGE: True}
    assert [h for h in range(24) if M.creneau(tmp_path, cfg, a(h))] == [9, 10, 14, 15, 20, 21]
    assert len({M.creneau(tmp_path, cfg, a(h)) for h in (9, 10, 14, 15, 20, 21)}) == 3
    assert not M.creneau(tmp_path, {}, a(9))
    assert M.creneau(tmp_path, dict(cfg, mes_annonces_heures=[11]), a(11)) and not M.creneau(tmp_path, dict(cfg, mes_annonces_heures=[11]), a(9))
    assert not M.creneau(tmp_path, dict(cfg, mes_annonces_heures=[22]), a(23))
    for nom in ("STOP", "PAUSE"):
        (tmp_path / nom).touch()
        assert not M.creneau(tmp_path, cfg, a(9))
        (tmp_path / nom).unlink()
    scraper_vinted.ecrire_etat(tmp_path, dict(scraper_vinted.lire_etat(tmp_path), reprise_ts=a(9) + 60))
    assert not M.creneau(tmp_path, cfg, a(9))


def test_heures_validees(tmp_path):
    f = tmp_path / "reglages.json"
    reglages.enregistrer(dict(mes_annonces_heures=[18, 8]), fichier=f, cfg=searcher.config())
    assert json.loads(f.read_text(encoding="utf-8"))["mes_annonces_heures"] == [8, 18]
    for faux in ([], [6], [23], [8, 8], [8, 12, 16, 20], ["8"], [True], [[8]], "8", 8):
        with pytest.raises(ValueError):
            reglages.enregistrer(dict(mes_annonces_heures=faux), fichier=f, cfg=searcher.config())


def passer(m, resultat, ts=MIDI):
    @asynccontextmanager
    async def ouvrir(moteur_recu):
        assert moteur_recu.lock.locked()
        yield "page"

    async def lire(page, membre):
        if isinstance(resultat, Exception):
            raise resultat
        return resultat

    vrai, M.lire_annonces = M.lire_annonces, lire
    try:
        return asyncio.run(M.passe(m, ouvrir, ts))
    finally:
        M.lire_annonces = vrai


def test_un_passage_par_creneau_puis_rapport(tmp_path):
    m = moteur(tmp_path)
    lu = ("42", M.lire_profil(profil(objet()), MIDI)[0], True)
    assert passer(m, lu) == 1 and passer(m, lu) == 0
    (r,) = mes_annonces.rapports(tmp_path)
    assert r["annonces"][0]["article"] == "7001" and M._etat(tmp_path, MIDI)["membre"] == "42"


def test_pause_pendant_l_attente(tmp_path, monkeypatch):
    def arret(root):
        raise V.Refus("Le bot est en pause.")

    m = moteur(tmp_path)
    M._ecrire(tmp_path, dict(M._etat(tmp_path, MIDI), membre="42", echecs=1))
    monkeypatch.setattr(M, "_encore_permis", arret)
    assert passer(m, AssertionError("jamais lu")) == 0
    e = M._etat(tmp_path, MIDI)
    assert (e["echecs"], e["membre"]) == (1, "42")


def test_tout_est_vendu(tmp_path):
    m = moteur(tmp_path)
    passer(m, ("42", M.lire_profil(profil(objet()), MIDI)[0], True))
    assert passer(m, ("42", [], True), MIDI + 86400) == 0
    assert [len(r["annonces"]) for r in mes_annonces.rapports(tmp_path)] == [0, 1]


def test_lecture_partielle_ne_dit_pas_tout_vendu(tmp_path):
    m = moteur(tmp_path)
    passer(m, ("42", M.lire_profil(profil(objet()), MIDI)[0], True))
    assert passer(m, ("42", [], False), MIDI + 86400) == 0
    assert len(mes_annonces.rapports(tmp_path)) == 1 and len(mes_annonces.en_vente(tmp_path)) == 1


def test_un_achat_passe_avant(tmp_path):
    m = moteur(tmp_path)
    m.pending = "achat"
    assert passer(m, AssertionError("jamais ouvert")) == 0 and not (tmp_path / M.FICHIER).exists()


def test_blocage_arrete_tout(tmp_path):
    assert passer(moteur(tmp_path), offre_vinted.Blocage("captcha")) == 0
    assert reglages.pause_active(tmp_path) and offre_vinted.en_pause(tmp_path)


def test_structure_inconnue_previent_une_fois(tmp_path, monkeypatch):
    import vinted_searcher

    alertes, m = [], moteur(tmp_path)
    monkeypatch.setattr(vinted_searcher, "alerter_blocage", lambda texte, root=None: alertes.append(texte))
    for jour in range(4):
        passer(m, M.Illisible("x"), MIDI + jour * 86400)
    assert len(alertes) == 1 and "je ne devine pas" in alertes[0] and mes_annonces.rapports(tmp_path) == []


# ---------------------------------------------------------------- Fausses pages dans Edge

ACCUEIL = '<!doctype html><html><head><title>Vinted</title></head><body><header><a href="/inbox">Messages</a>%s</header></body></html>'
PROFIL = """<!doctype html><html><head><title>Profil</title></head><body><header><a href="/inbox">Messages</a></header>
<div style="height:3000px">Profil</div><script>
let p=1, libre=false; const lire=()=>{libre=false; return fetch('/api/v2/wardrobe/42/items?page='+p).then(r=>r.json()).then(j=>{p++; libre=true})};
lire().then(()=>addEventListener('scroll',()=>{if(libre&&scrollY+innerHeight>=document.body.scrollHeight-50)lire().catch(()=>0)}));
</script></body></html>"""
EDITION = """<!doctype html><html><head><title>Modifier</title></head><body><header>%(compte)s</header>
<input name="title" value="iPhone 13 128 Go noir"><input name="price" value="%(prix)s" %(saisie)s>%(boutons)s<script>
window.clics=0; function partir(){window.clics++; %(envoi)s}
</script></body></html>"""
ALLER = "history.replaceState(0,'','/items/7001-iphone'); document.body.innerHTML='<h1>'+document.getElementsByName('title')[0].value+'</h1><p>'+%s+' €</p>'"
PRIX = ALLER % "document.getElementsByName('price')[0].value"
CAPTCHA = "document.body.insertAdjacentHTML('beforeend','<iframe src=\\'https://geo.captcha-deli'+'very.com/captcha/\\'>x</iframe>')"


def edition(**k):
    return EDITION % dict(dict(compte='<a href="/inbox">Messages</a>', prix="180,00", saisie="", envoi=PRIX,
                               boutons='<button onclick="partir()">Enregistrer</button>'), **k)


@pytest.fixture(scope="module")
def edge():
    if sys.platform != "win32":
        pytest.skip("Edge Windows")
    playwright = pytest.importorskip("playwright.async_api")
    boucle = asyncio.new_event_loop()
    pw = boucle.run_until_complete(playwright.async_playwright().start())
    nav = boucle.run_until_complete(pw.chromium.launch(channel="msedge", headless=True))

    def jouer(action, routes):
        """``routes`` : adresse -> (statut, corps). Toute autre requête est coupée. Renvoie (résultat, clics, pages ouvertes)."""
        async def scene():
            ctx, vues = await nav.new_context(locale="fr-FR"), []

            async def servir(route):
                url = route.request.url
                if route.request.is_navigation_request():
                    vues.append(url)
                if url not in routes:
                    return await route.abort()
                statut, corps = routes[url]
                html = isinstance(corps, str)
                await route.fulfill(status=statut, content_type="text/html; charset=utf-8" if html else "application/json",
                                    body=corps if html else json.dumps(corps))

            await ctx.route("**/*", servir)
            page = await ctx.new_page()
            try:
                r = await action(page)
            except Exception as exc:
                r = exc
            clics = await page.evaluate("window.clics || 0")
            await ctx.close()
            return r, clics, vues

        return boucle.run_until_complete(scene())

    yield jouer
    boucle.run_until_complete(nav.close())
    boucle.run_until_complete(pw.stop())
    boucle.close()


def test_edge_lit_tout_le_profil(edge):
    pages = {f"{API}?page={n}": (200, profil(objet(7000 + n), total=3)) for n in (1, 2, 3)}
    routes = {M.SITE + "/": (200, ACCUEIL % '<a href="/member/42-moi">Profil</a>'), M.SITE + "/member/42": (200, PROFIL), **pages}
    (membre, annonces, complet), _, vues = edge(lambda p: M.lire_annonces(p, "", 4000), routes)
    assert membre == "42" and complet and [x["article"] for x in annonces] == ["7001", "7002", "7003"]
    assert vues == [M.SITE + "/", M.SITE + "/member/42"]
    (_, annonces, _), _, vues = edge(lambda p: M.lire_annonces(p, "42", 4000), routes)
    assert len(annonces) == 3 and vues == [M.SITE + "/member/42"]  # numéro déjà connu : une seule page


def test_edge_defilement_trop_tot(edge, monkeypatch):
    """PC lent : la page n'écoute le défilement qu'une seconde après avoir reçu ses annonces."""
    monkeypatch.setattr(M, "REDESCENDRE_S", 0.3)
    lente = PROFIL.replace("p++; libre=true", "p++; setTimeout(()=>{libre=true},1000)")
    pages = {f"{API}?page={n}": (200, profil(objet(7000 + n), total=3)) for n in (1, 2, 3)}
    (_, annonces, complet), _, _ = edge(lambda p: M.lire_annonces(p, "42", 6000), {M.SITE + "/member/42": (200, lente), **pages})
    assert complet and len(annonces) == 3


def test_edge_trois_pages_au_plus(edge):
    pages = {f"{API}?page={n}": (200, profil(objet(7000 + n), total=99)) for n in range(1, 9)}
    (_, annonces, complet), _, _ = edge(lambda p: M.lire_annonces(p, "42", 4000), {M.SITE + "/member/42": (200, PROFIL), **pages})
    assert len(annonces) == M.PAGES_MAX and not complet


@pytest.mark.parametrize("routes,erreur", [
    ({M.SITE + "/": (200, ACCUEIL % "")}, M.Illisible),
    ({M.SITE + "/": (200, ACCUEIL % '<a href="/member/42">a</a><a href="/member/43">b</a>')}, M.Illisible),
    ({M.SITE + "/": (200, '<html><body><header><a href="/signup">Se connecter</a></header></body></html>')}, V.Refus),
    ({M.SITE + "/": (403, "non")}, offre_vinted.Blocage),
], ids=["sans-profil", "deux-profils", "deconnecte", "bloque"])
def test_edge_lecture_refusee(edge, routes, erreur):
    assert isinstance(edge(lambda p: M.lire_annonces(p, "", 1500), routes)[0], erreur)


def modifier(edge, html, statut=200, **k):
    action = dict(dict(article="7001", genre="prix", avant="18000", apres="16500"), **k)
    partis = []
    r, clics, _ = edge(lambda p: M.modifier(p, action, lambda: partis.append(1), 2500), {f"{M.SITE}/items/7001/edit": (statut, html)})
    return r, clics, len(partis)


def test_edge_change_le_prix_ou_le_titre(edge):
    assert modifier(edge, edition()) == (True, 1, 1)
    assert modifier(edge, edition(), apres="14550") == (True, 1, 1)
    assert modifier(edge, edition(), genre="titre", avant="iPhone 13 128 Go noir", apres="iPhone 13 128 Go noir débloqué") == (True, 1, 1)


def test_edge_resultat_incertain(edge):
    assert modifier(edge, edition(envoi="")) == (False, 1, 1)
    assert modifier(edge, edition(envoi=ALLER % "'180,00'")) == (False, 1, 1)  # l'ancien prix est toujours affiché


@pytest.mark.parametrize("html,options,motif", [
    (edition(prix="175,00"), {}, "a changé depuis"),
    (edition(saisie='oninput="this.value=1"'), {}, "pas la bonne"),
    (edition(boutons=""), {}, "introuvable"),
    (edition(boutons="<button>Enregistrer</button>" * 2), {}, "introuvable"),
    (edition(compte='<a href="/signup">Se connecter</a>'), {}, "pas connecté"),
    (edition(prix=""), {}, "pas reconnu"),
    (edition() + "<script>history.replaceState(0,'','/items/70015/edit')</script>", {}, "pas celle de l'annonce"),
    (edition(), dict(genre="photo"), "pas prévue"),
], ids=["prix-change", "saisie", "sans-bouton", "deux-boutons", "deconnecte", "vide", "adresse", "genre"])
def test_edge_rien_ne_change(edge, html, options, motif):
    r, clics, partis = modifier(edge, html, **options)
    assert motif in str(r) and isinstance(r, (V.Refus, offre_vinted.Refus)) and (clics, partis) == (0, 0)


def test_edge_captcha(edge):
    r, clics, partis = modifier(edge, edition(envoi=CAPTCHA))
    assert isinstance(r, offre_vinted.Blocage) and (clics, partis) == (1, 1)
    r, clics, partis = modifier(edge, "non", statut=403)
    assert isinstance(r, offre_vinted.Blocage) and (clics, partis) == (0, 0)


# ---------------------------------------------------------------- Du clic à la modification


def cliquer(m, resultat, avant=True, attente=lambda: None):
    @asynccontextmanager
    async def ouvrir(moteur_recu):
        attente()
        yield "page"

    async def faux(page, x, avant_envoi):
        if avant:
            avant_envoi()
        if isinstance(resultat, Exception):
            raise resultat
        return resultat

    vrais, M.modifier, M._page = (M.modifier, M._page), faux, ouvrir
    try:
        return asyncio.run(mes_annonces.appliquer(m, 1))
    finally:
        M.modifier, M._page = vrais


def pret(root):
    import crm

    ts = time.time()
    crm.ajouter_inventaire(root, dict(niche="iphone", titre="iPhone 13 128 Go noir", prix_achat_cts=10000, statut="en_vente"))
    mes_annonces.ranger(root, [dict(article="7001", titre="iPhone 13 128 Go noir", prix_cts=18000, vues=99, favoris=9, depuis=ts - 10 * 86400)], ts)
    mes_annonces.preparer(root, ts)


@pytest.mark.parametrize("resultat,avant,etat,mot", [
    (True, True, "fait", "C'est fait"), (False, True, "incertain", "Vérifie"), (RuntimeError("secret"), True, "incertain", "Vérifie"),
    (RuntimeError("secret"), False, "refuse", "rien n'a changé"), (offre_vinted.Refus("Page inconnue."), False, "refuse", "Page inconnue"),
    (offre_vinted.Blocage("captcha"), False, "refuse", "rien n'a changé"),
])
def test_resultat_de_la_modification(tmp_path, resultat, avant, etat, mot):
    pret(tmp_path)
    texte = cliquer(moteur(tmp_path, **REEL), resultat, avant)
    assert mot in texte and "secret" not in texte and mes_annonces.rapports(tmp_path)[0]["actions"][0]["etat"] == etat
    assert M._etat(tmp_path, time.time())["modifs"] == int(avant)
    assert offre_vinted.en_pause(tmp_path) == isinstance(resultat, offre_vinted.Blocage)


def test_annonce_jamais_ouverte_le_bouton_reste(tmp_path):
    def occupe():
        raise offre_vinted.Refus("Un autre programme utilise Vinted.")

    pret(tmp_path)
    m = moteur(tmp_path, **REEL)
    assert "autre programme" in cliquer(m, True, attente=occupe)
    assert "pas connecté" in cliquer(m, mes_annonces.PlusTard("Le compte Vinted n'est pas connecté."), avant=False)
    assert M._etat(tmp_path, time.time())["modifs"] == 0 and "C'est fait" in cliquer(m, True)


def test_sans_compteur_pas_de_clic(tmp_path, monkeypatch):
    def plein(*a):
        raise OSError("disque plein")

    pret(tmp_path)
    monkeypatch.setattr(M, "_ecrire", plein)
    assert "rien n'a changé" in cliquer(moteur(tmp_path, **REEL), True)


def test_dry_run_ne_modifie_jamais(tmp_path):
    pret(tmp_path)
    m = moteur(tmp_path)
    assert "Simulation" in cliquer(m, AssertionError("jamais appelé"))
    with pytest.raises(V.Refus, match="simulation"):
        asyncio.run(M.appliquer(m, {}))


def test_dix_modifications_par_jour(tmp_path):
    pret(tmp_path)
    M._ecrire(tmp_path, dict(M._etat(tmp_path, time.time()), modifs=M.MODIFS_JOUR_MAX))
    assert "maximum" in cliquer(moteur(tmp_path, **REEL), True)


# ---------------------------------------------------------------- La chaîne complète


class Canal:
    def __init__(self):
        self.envois = []

    async def send(self, **k):
        self.envois.append(k)
        return NS(id=555)


class Clic:
    """Un clic sur un bouton du rapport."""

    def __init__(self, uid=891):
        self.user, self.dits, self.guild, self.channel = NS(id=uid), [], None, None
        self.message = NS(edit=self._rien)
        self.response = NS(defer=self._rien, send_message=self._dire, is_done=lambda: False)
        self.followup = NS(send=self._dire)

    async def _rien(self, *a, **k):
        pass

    async def _dire(self, texte=None, content=None, **k):
        self.dits.append(texte or content)


@pytest.mark.parametrize("prix_page,etat", [("180,00", "fait"), ("175,00", "refuse")], ids=["inchangee", "changee-avant-le-clic"])
def test_edge_de_la_lecture_au_crm(edge, tmp_path, prix_page, etat):
    """Lecture du profil, rapport, MP, clic, modification, CRM. Ni Vinted ni Discord : tout est faux sauf le code et Edge."""
    import crm
    from negociation_auto import lister_negociations
    from serveur_crm import routes_get

    crm.ajouter_inventaire(tmp_path, dict(niche="iphone", titre="iPhone 13 128 Go noir", prix_achat_cts=10000, statut="en_vente"))
    m, canal = moteur(tmp_path, **REEL), Canal()
    routes = {M.SITE + "/": (200, ACCUEIL % '<a href="/member/42-moi">Profil</a>'), M.SITE + "/member/42": (200, PROFIL),
              f"{API}?page=1": (200, profil(objet())), f"{M.SITE}/items/7001/edit": (200, edition(prix=prix_page))}
    clics = [Clic(uid=123), Clic(), Clic(), Clic()]  # un intrus, un double clic, puis un clic en retard

    async def chaine(page):
        @asynccontextmanager
        async def ouvrir(moteur_recu):
            yield page

        mes_annonces._EXPEDITEUR["appliquer"] = lambda moteur_recu, x: M.appliquer(moteur_recu, x, ouvrir)
        assert await M.passe(m, ouvrir, MIDI) == 1
        with mes_annonces.closing(mes_annonces._base(tmp_path)) as db, db:
            db.execute("UPDATE rapports SET maj_at=0")  # le passage a eu lieu à une date de test
        assert await mes_annonces.envoyer_mp(NS(), tmp_path, canal) == 1
        assert f"{M.SITE}/items/7001/edit" not in page.url and M._etat(tmp_path, time.time())["modifs"] == 0  # rien sans clic
        (appliquer,) = canal.envois[0]["view"].children
        await appliquer.callback(clics[0])
        await asyncio.gather(appliquer.callback(clics[1]), appliquer.callback(clics[2]))
        await appliquer.callback(clics[3])

    r, n, _ = edge(chaine, routes)
    assert r is None, r
    fait = int(etat == "fait")
    assert n == fait and M._etat(tmp_path, time.time())["modifs"] == fait
    assert "propriétaire" in clics[0].dits[0] and sum("C'est fait" in c.dits[0] for c in clics) == fait
    assert sum(x["envoye"] for x in lister_negociations(tmp_path)) == fait
    vues = []
    assert routes_get(NS(server=NS(root=tmp_path, cfg=m.cfg), reply=vues.append), "/api/mes-annonces")
    assert vues[0]["active"] is True and [x["etat"] for x in vues[0]["rapports"][0]["actions"]] == [etat]
