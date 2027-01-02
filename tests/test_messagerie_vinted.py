"""Messagerie Vinted : fausses pages dans un vrai Edge, aucune requête ne sort du PC."""
import asyncio
import json
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

import acces_vinted
import messagerie_vinted as M
import offre_vinted
import reglages
import reponses_vinted as V
import scraper_vinted
import searcher
from securite_vinted import FUSEAU

MIDI = datetime(2027, 1, 5, 12, 0, tzinfo=FUSEAU).timestamp()
API = "https://www.vinted.fr/api/v2/"
REEL = dict(dry_run=False, autorisation_plateforme=True)


@pytest.fixture(autouse=True)
def rapide(monkeypatch):
    async def rien():
        pass

    monkeypatch.setattr(M, "_humain", rien)
    monkeypatch.setattr(offre_vinted, "_humain", rien)
    monkeypatch.setattr(M, "_TACHE", {})
    monkeypatch.setattr(V, "_BOT", {})
    monkeypatch.setattr(V, "_EXPEDITEUR", {})
    monkeypatch.delenv("RESELL_SIMULATION_V1", raising=False)


def moteur(root, **cfg):
    return NS(root=root, pending=False, lock=asyncio.Lock(), edge_ctx=None,
              cfg=dict(dict(searcher.config(), dry_run=True, reponses_vinted_active=True, proprietaire_id=891), **cfg))


def message(ident, texte, auteur=22):
    return dict(id=ident, entity_type="message", entity=dict(id=ident, body=texte, user_id=auteur))


def offre(ident, prix, auteur=22):
    return dict(id=ident, entity_type="offer_request_message", entity=dict(id=ident, user_id=auteur, price=dict(amount=prix, currency_code="EUR")))


def conversation(*messages, ident=501, cote="seller", **k):
    return dict(conversation=dict(dict(id=ident, opposite_user=dict(id=22, login="acheteur"), messages=list(messages),
                                       transaction=dict(current_user_side=cote, item_id=7001, item_title="iPhone 13 128 Go", item_price=dict(amount="180.0"))), **k))


# ---------------------------------------------------------------- Lecture des données


def test_dernier_message_de_l_acheteur():
    x = M.lire_conversation(conversation(message(3, "Alors ?"), message(1, "Bonjour"), message(2, "Salut", auteur=11)))
    assert x == dict(cle="501:3", conversation="501", article="7001", titre="iPhone 13 128 Go", affiche_cts=18000,
                     texte="Alors ?", genre="message", offre_cts=None)
    x = M.lire_conversation(conversation(message(1, "Bonjour"), offre(2, "150.5")))
    assert (x["genre"], x["offre_cts"], x["texte"]) == ("offre", 15050, "Bonjour")
    x = M.lire_conversation(conversation(offre(1, "90"), offre(2, "150.5"), message(3, "C'est possible ?")))  # l'offre attend toujours
    assert (x["cle"], x["genre"], x["offre_cts"], x["texte"]) == ("501:3", "offre", 15050, "C'est possible ?")
    x = M.lire_conversation(conversation(offre(1, "150"), message(2, "Non", auteur=11), message(3, "Dommage")))
    assert (x["genre"], x["offre_cts"], x["texte"]) == ("message", None, "Dommage")


def test_photo_seule_signalee(tmp_path):
    """La conversation est déjà marquée comme lue : sans ce message, l'acheteur serait oublié."""
    x = M.lire_conversation(conversation(message(1, " ")))
    assert x["texte"] == M.SANS_TEXTE
    V.recevoir(tmp_path, x, maintenant=time.time() - 200)
    V.preparer(tmp_path)
    assert V.lire(tmp_path, 1)["proposition"]["action"] == ""  # au propriétaire d'écrire


def test_rien_a_repondre():
    assert M.lire_conversation(conversation(message(1, "Bonjour"), message(2, "Salut", auteur=11))) is None
    assert M.lire_conversation(conversation()) is None


def test_conversation_ou_tu_achetes():
    """Rien à répondre ici, mais Vinted l'a marquée comme lue : le propriétaire doit le savoir."""
    x = M.lire_conversation(conversation(offre(1, "80", auteur=11), message(2, "Non"), offre(3, "85.0"), cote="buyer"))
    assert (x["genre"], x["cle"], x["article"], x["texte"], x["offre_cts"]) == ("info", "501:3", "7001", "Non", 8500)
    for fil in (conversation(message(1, "Bonjour", auteur=11), cote="buyer"), conversation(transaction=None), conversation(cote="buyer"),
                conversation(dict(id=4, entity_type="inconnu", entity=None), cote="buyer"), conversation(cote="buyer", messages=None)):
        x = M.lire_conversation(fil)
        assert (x["genre"], x["texte"], x["offre_cts"]) == ("info", M.OUVRIR, None)


@pytest.mark.parametrize("abime", [
    {}, [], dict(conversation=None), conversation(opposite_user={}), conversation(messages=None), conversation(cote="?"),
    conversation(dict(entity_type="message", entity=None)), conversation(offre(1, "cher")), conversation(message(1, "x", auteur=None)),
])
def test_structure_inconnue_jamais_devinee(abime):
    with pytest.raises(M.Illisible):
        M.lire_conversation(abime)


def test_conversations_non_lues():
    liste = [dict(id=3, unread=True), dict(id=2, unread=False), dict(id=1, unread=True)]
    assert M.non_lues(dict(conversations=liste)) == ["1", "3"]
    for abime in ({}, dict(conversations=None), dict(conversations=[dict(id=1)]), dict(conversations=[dict(id="a/b", unread=True)])):
        with pytest.raises(M.Illisible):
            M.non_lues(abime)


# ---------------------------------------------------------------- Cadence


NUIT = scraper_vinted.NUIT  # lu avant que conftest.py ne l'ouvre


def test_quand_ouvrir_la_messagerie(tmp_path, monkeypatch):
    monkeypatch.setattr(scraper_vinted, "NUIT", NUIT)
    cfg = {V.REGLAGE: True}
    assert M.due(tmp_path, cfg, MIDI) and not M.due(tmp_path, {}, MIDI)
    for heure in (23, 3, 6):
        assert not M.due(tmp_path, cfg, datetime(2027, 1, 5, heure, 30, tzinfo=FUSEAU).timestamp())
    for nom in ("STOP", "PAUSE"):
        (tmp_path / nom).touch()
        assert not M.due(tmp_path, cfg, MIDI)
        (tmp_path / nom).unlink()
    scraper_vinted.ecrire_etat(tmp_path, dict(scraper_vinted.lire_etat(tmp_path), reprise_ts=MIDI + 60))
    assert not M.due(tmp_path, cfg, MIDI) and M.due(tmp_path, cfg, MIDI + 61)


def passer(m, resultat, ts=MIDI, monkeypatch=None):
    @asynccontextmanager
    async def ouvrir(moteur_recu):
        assert moteur_recu.lock.locked()
        yield "page"

    async def lire(page):
        if isinstance(resultat, Exception):
            raise resultat
        for x in resultat:
            if isinstance(x, Exception):
                raise x
            yield x

    vrai, M.lire_boite = M.lire_boite, lire
    try:
        return asyncio.run(M.passe(m, ouvrir, ts))
    finally:
        M.lire_boite = vrai


def test_huit_passages_par_jour_espaces(tmp_path):
    m, ts = moteur(tmp_path), datetime(2027, 1, 5, 7, 0, tzinfo=FUSEAU).timestamp()
    for _ in range(M.PASSES_JOUR_MAX):
        assert M.due(tmp_path, m.cfg, ts)
        passer(m, [], ts)
        assert not M.due(tmp_path, m.cfg, ts + M.INTERVALLE_S[0] - 1)
        ts += 100
        e = M._etat(tmp_path, ts)
        M._ecrire(tmp_path, dict(e, prochaine_ts=0))
    assert not M.due(tmp_path, m.cfg, ts) and M.due(tmp_path, m.cfg, ts + 86400)


def test_message_range_pour_le_proprietaire(tmp_path):
    m = moteur(tmp_path)
    x = M.lire_conversation(conversation(message(3, "Dispo ?")))
    assert passer(m, [x]) == 1 and passer(m, [x]) == 0
    assert V.lire(tmp_path, 1)["texte"] == "Dispo ?"


def test_blocage_arrete_tout(tmp_path):
    m = moteur(tmp_path)
    assert passer(m, offre_vinted.Blocage("captcha"), time.time()) == 0
    assert reglages.pause_active(tmp_path) and offre_vinted.en_pause(tmp_path)
    reglages.reprendre(tmp_path)
    demain_midi = MIDI if MIDI > time.time() + 86400 else MIDI + 86400 * (1 + (time.time() + 86400 - MIDI) // 86400)
    assert not offre_vinted.en_pause(tmp_path, time.time() + 86401) and M.due(tmp_path, m.cfg, demain_midi)


def test_structure_inconnue_previent_une_fois(tmp_path, monkeypatch):
    import vinted_searcher

    alertes, m = [], moteur(tmp_path)
    monkeypatch.setattr(vinted_searcher, "alerter_blocage", lambda texte, root=None: alertes.append(texte))
    for _ in range(4):
        passer(m, M.Illisible("x"))
    assert len(alertes) == 1 and "je ne devine pas" in alertes[0] and not reglages.pause_active(tmp_path)


def test_message_lu_garde_meme_si_la_suite_echoue(tmp_path, monkeypatch):
    import vinted_searcher

    alertes, m = [], moteur(tmp_path)
    monkeypatch.setattr(vinted_searcher, "alerter_blocage", lambda texte, root=None: alertes.append(texte))
    x = M.lire_conversation(conversation(message(3, "Dispo ?")))
    assert passer(m, [x, M.MessagePerdu("x")]) == 1 and V.lire(tmp_path, 1)["texte"] == "Dispo ?"
    assert len(alertes) == 1 and "pas pu lire" in alertes[0]  # dès la première fois
    x = M.lire_conversation(conversation(message(4, "Alors ?")))
    assert passer(m, [x, offre_vinted.Blocage("captcha")]) == 1 and offre_vinted.en_pause(tmp_path)


def test_un_achat_passe_avant(tmp_path):
    m = moteur(tmp_path)
    m.pending = True
    assert passer(m, [1]) == 0 and not (tmp_path / M.FICHIER).exists()


# ---------------------------------------------------------------- Un seul accès à la fois

TENIR = """import sys, time; sys.path.insert(0, sys.argv[1])
import acces_vinted
with acces_vinted.essayer(sys.argv[2]) as libre:
    print(libre, flush=True); sys.stdin.readline()"""


def test_un_seul_acces_entre_programmes(tmp_path):
    racine = str(Path(M.__file__).parent)
    p = subprocess.Popen([sys.executable, "-c", TENIR, racine, str(tmp_path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout.readline().strip() == "True"
        with acces_vinted.essayer(tmp_path) as libre:
            assert not libre

        async def page():
            async with offre_vinted._page(moteur(tmp_path)):
                raise AssertionError("jamais ouverte")

        async def patienter():
            async with acces_vinted.attendre(tmp_path, 0.1):
                raise AssertionError("jamais ouverte")

        with pytest.raises(acces_vinted.Occupe):
            asyncio.run(patienter())
    finally:
        p.communicate("\n", timeout=20)
    for _ in range(2):  # rendu après usage
        with acces_vinted.essayer(tmp_path) as libre:
            assert libre


def test_la_recherche_attend_son_tour(tmp_path, monkeypatch):
    passes, pauses = [], []
    monkeypatch.setattr(scraper_vinted, "une_passe", lambda *a: passes.append(1))
    monkeypatch.setattr(scraper_vinted, "attente_due", lambda etat: (0, ""))
    monkeypatch.setattr(scraper_vinted, "source_vinted_active", lambda cfg: True)
    monkeypatch.setattr(scraper_vinted.vs, "verifier_isolation_profils", lambda: True)
    monkeypatch.setattr(scraper_vinted.Navigateur, "ouvrir", lambda self: None)
    monkeypatch.setattr(scraper_vinted.vs, "_pause", lambda root, s, arret=None: pauses.append(s))
    tours = iter([False, True])
    monkeypatch.setattr(scraper_vinted.vs, "_doit_arreter", lambda *a: next(tours))
    with acces_vinted.essayer(tmp_path) as libre:
        scraper_vinted.boucle_sync(tmp_path, {})
    assert libre and passes == [] and pauses == [15]
    tours = iter([False, True])
    scraper_vinted.boucle_sync(tmp_path, {})
    assert passes == [1]


# ---------------------------------------------------------------- Fausses pages dans Edge

PAGE = """<!doctype html><html><head><title>Messages</title></head><body><header>%(compte)s</header>
<div id="fil"></div>%(zone)s%(boutons)s<div role="dialog" id="d" hidden>%(fenetre)s</div><script>
window.clics=0; const $=i=>document.getElementById(i);
fetch('%(api)s').then(r=>r.json()).then(j=>{(j.conversation?.messages||[]).forEach(m=>{
  const p=document.createElement('p'); p.textContent=m.entity.body||('Offre '+m.entity.price.amount); $('fil').append(p)})}).catch(()=>{});
function dire(t){const p=document.createElement('p'); p.textContent=t; $('fil').append(p)}
function partir(){window.clics++; %(envoi)s}
</script></body></html>"""
CAPTCHA = "document.body.insertAdjacentHTML('beforeend','<iframe src=\\'https://geo.captcha-deli'+'very.com/captcha/\\'>x</iframe>')"


def page_fil(**k):
    return PAGE % dict(dict(compte='<a href="/inbox">Messages</a>', zone='<textarea id="z"></textarea>', api=API + "conversations/501?x=1",
                            boutons='<button onclick="partir()">Envoyer</button>', fenetre="",
                            envoi="dire($('z').value); $('z').value=''"), **k)


def page_boite(**k):
    return page_fil(**dict(dict(api=API + "inbox?page=1", zone="", boutons=""), **k))


@pytest.fixture(scope="module")
def edge():
    if sys.platform != "win32":
        pytest.skip("Edge Windows")
    playwright = pytest.importorskip("playwright.async_api")
    boucle = asyncio.new_event_loop()
    pw = boucle.run_until_complete(playwright.async_playwright().start())
    nav = boucle.run_until_complete(pw.chromium.launch(channel="msedge", headless=True))

    def jouer(action, routes):
        """``routes`` : début d'adresse -> (statut, corps). Renvoie (résultat, clics, adresses ouvertes)."""
        async def scene():
            ctx, vues = await nav.new_context(locale="fr-FR"), []

            async def servir(route):
                url = route.request.url
                if not url.startswith(API) and route.request.is_navigation_request():
                    vues.append(url)
                for debut in sorted(routes, key=len, reverse=True):
                    if url.startswith(debut):
                        statut, corps = routes[debut]
                        genre = "text/html; charset=utf-8" if isinstance(corps, str) else "application/json"
                        return await route.fulfill(status=statut, content_type=genre, body=corps if isinstance(corps, str) else json.dumps(corps))
                await route.abort()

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


def boite(page, attente_ms, recus=None):
    async def lire():
        recus_ici = [] if recus is None else recus
        async for x in M.lire_boite(page, attente_ms):
            recus_ici.append(x)
        return recus_ici

    return lire()


def test_edge_lit_trois_conversations_au_plus(edge):
    liste = dict(conversations=[dict(id=i, unread=i != 503) for i in (505, 504, 503, 502, 501)])
    routes = {M.BOITE: (200, page_boite()), API + "inbox?": (200, liste)}
    for i in range(501, 506):
        routes[f"{M.BOITE}/{i}"] = (200, page_fil(api=f"{API}conversations/{i}"))
        routes[f"{API}conversations/{i}"] = (200, conversation(message(i * 10, f"Dispo {i} ?"), ident=i))
    recus, clics, vues = edge(lambda p: boite(p, 4000), routes)
    assert [x["texte"] for x in recus] == ["Dispo 501 ?", "Dispo 502 ?", "Dispo 504 ?"]
    assert vues == [M.BOITE] + [f"{M.BOITE}/{i}" for i in (501, 502, 504)] and clics == 0


def test_edge_conversation_illisible_n_arrete_pas_les_autres(edge):
    routes = {M.BOITE: (200, page_boite()), API + "inbox?": (200, dict(conversations=[dict(id=i, unread=True) for i in (502, 501)]))}
    for i, fil in ((501, dict(conversation=dict(id=501, transaction={}))), (502, conversation(message(9, "Dispo ?"), ident=502))):
        routes[f"{M.BOITE}/{i}"], routes[f"{API}conversations/{i}"] = (200, page_fil(api=f"{API}conversations/{i}")), (200, fil)
    recus = []
    r, _, _ = edge(lambda p: boite(p, 4000, recus), routes)
    assert isinstance(r, M.MessagePerdu) and [x["texte"] for x in recus] == ["Dispo ?"]


@pytest.mark.parametrize("page,api,erreur", [
    ((403, page_boite()), (200, {}), offre_vinted.Blocage), ((200, page_boite()), (429, {}), offre_vinted.Blocage),
    ((200, "<h1>Ta session a été bloquée</h1>"), (200, {}), offre_vinted.Blocage),
    ((200, page_boite(compte='<a href="/signup">Se connecter</a>')), (200, dict(conversations=[])), V.Refus),
    ((200, page_boite()), (401, {}), V.Refus), ((200, page_boite()), (200, dict(autre=1)), M.Illisible),
    ((200, page_boite(api="/rien")), (200, {}), M.Illisible),
], ids=["403", "api-429", "session", "deconnecte", "api-401", "structure", "sans-donnees"])
def test_edge_lecture_refusee(edge, page, api, erreur):
    r, _, vues = edge(lambda p: boite(p, 1200), {M.BOITE: page, API + "inbox?": api})
    assert isinstance(r, erreur) and len(vues) == 1


TEXTE = "Salut ! Oui, toujours dispo. J'envoie le lendemain de la commande."
OFFRE = dict(zone="", boutons='<button onclick="partir()">Accepter</button><button onclick="$(\'d\').hidden=false">Faire une contre-offre</button>',
             envoi="dire('Offre acceptée')")
CONTRE = dict(OFFRE, fenetre='<input id="p"><button onclick="partir()">Proposer</button>', envoi="$('d').hidden=true; dire('Tu as fait une offre de '+$('p').value+' €')")


def repondre(edge, html, fil, proposition, cle=None, offre_cts=None, statut=200, affiche_cts=None):
    x = dict(cle=cle or f"501:{fil['conversation']['messages'][-1]['id']}", conversation="501", offre_cts=offre_cts, proposition=proposition,
             affiche_cts=affiche_cts or M._cts(fil["conversation"]["transaction"].get("item_price")))
    partis = []
    r, clics, _ = edge(lambda p: M.repondre(p, x, lambda: partis.append(1), 2500),
                       {f"{M.BOITE}/501": (statut, html), API + "conversations/501": (200, fil)})
    return r, clics, len(partis)


def test_edge_envoie_le_texte_une_fois(edge):
    fil = conversation(message(1, TEXTE, auteur=11), message(2, "Dispo ?"))  # même texte déjà envoyé avant : il ne compte pas
    assert repondre(edge, page_fil(), fil, dict(action="texte", texte=TEXTE)) == (True, 1, 1)
    assert repondre(edge, page_fil(envoi=""), fil, dict(action="texte", texte=TEXTE)) == (False, 1, 1)


def test_edge_prix_affiche_change(edge):
    r, clics, partis = repondre(edge, page_fil(), conversation(message(2, "Dispo ?")), dict(action="texte", texte=TEXTE), affiche_cts=12345)
    assert "a changé" in str(r) and (clics, partis) == (0, 0)


def test_edge_mauvaise_adresse(edge):
    """Le numéro 5019 commence par 501 : ce n'est pas la même conversation."""
    html = page_fil() + "<script>history.replaceState(0,'','/inbox/5019')</script>"
    r, clics, partis = repondre(edge, html, conversation(message(2, "Dispo ?")), dict(action="texte", texte=TEXTE))
    assert "n'est pas cette conversation" in str(r) and (clics, partis) == (0, 0)


def test_edge_accepte_ou_contre_offre(edge):
    fil = conversation(offre(1, "100.0", auteur=11), offre(2, "150.0"))
    assert repondre(edge, page_fil(**OFFRE), fil, dict(action="accepter", cts=15000), offre_cts=15000) == (True, 1, 1)
    confirmer = dict(OFFRE, boutons='<button onclick="$(\'d\').hidden=false">Accepter</button>',
                     fenetre='<button onclick="this.parentNode.hidden=true;partir()">Confirmer</button>')
    assert repondre(edge, page_fil(**confirmer), fil, dict(action="accepter", cts=15000), offre_cts=15000) == (True, 1, 1)
    assert repondre(edge, page_fil(**CONTRE), fil, dict(action="contre_offre", cts=16000), offre_cts=15000) == (True, 1, 1)


@pytest.mark.parametrize("html,fil,cle,offre_cts,motif", [
    (page_fil(), conversation(message(2, "Dispo ?"), message(3, "Alors ?")), "501:2", None, "a changé"),
    (page_fil(), conversation(message(2, "Dispo ?"), message(3, "Oui", auteur=11)), "501:2", None, "a changé"),
    (page_fil(), conversation(offre(2, "90.0")), None, 15000, "a changé"),
    (page_fil(), dict(conversation=dict(id=501, messages=[dict(id=2)], transaction={})), "501:2", None, "pas lisible"),
    (page_fil(zone=""), conversation(message(2, "Dispo ?")), None, None, "zone de message"),
    (page_fil(zone="<textarea></textarea><textarea></textarea>"), conversation(message(2, "Dispo ?")), None, None, "zone de message"),
    (page_fil(zone='<textarea id="z" oninput="this.value=\'autre\'"></textarea>'), conversation(message(2, "Dispo ?")), None, None, "pas le bon"),
    (page_fil(boutons=""), conversation(message(2, "Dispo ?")), None, None, "introuvable"),
    (page_fil(compte='<a href="/signup">Se connecter</a>'), conversation(message(2, "Dispo ?")), None, None, "pas connecté"),
], ids=["reecrit", "deja-repondu", "offre-changee", "illisible", "sans-zone", "deux-zones", "texte", "sans-bouton", "deconnecte"])
def test_edge_rien_ne_part(edge, html, fil, cle, offre_cts, motif):
    r, clics, partis = repondre(edge, html, fil, dict(action="texte", texte=TEXTE), cle, offre_cts)
    assert motif in str(r) and isinstance(r, (V.Refus, offre_vinted.Refus)) and (clics, partis) == (0, 0)


def test_edge_captcha_apres_l_envoi(edge):
    r, clics, partis = repondre(edge, page_fil(envoi=CAPTCHA), conversation(message(2, "Dispo ?")), dict(action="texte", texte=TEXTE))
    assert isinstance(r, offre_vinted.Blocage) and (clics, partis) == (1, 1)


# ---------------------------------------------------------------- Du clic à l'envoi


def cliquer(m, resultat, avant=True, attente=lambda: None):
    V._EXPEDITEUR.clear()
    M.brancher()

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

    vrais, M.repondre, M._page = (M.repondre, M._page), faux, ouvrir
    try:
        x = V.lire(m.root, 1)
        return asyncio.run(V.envoyer(m, 1, x["version"]))[0]
    finally:
        M.repondre, M._page = vrais


def pret(root):
    V.recevoir(root, dict(cle="501:2", conversation="501", article="7001", titre="iPhone 13", texte="Dispo ?"), maintenant=time.time() - 200)
    V.preparer(root)
    with V.closing(V._base(root)) as db, db:
        db.execute("UPDATE recus SET etat='attend'")


@pytest.mark.parametrize("resultat,avant,etat,mot", [
    (True, True, "envoye", "envoyée"), (False, True, "incertain", "ne la renverrai pas"), (RuntimeError(), True, "incertain", "ne la renverrai pas"),
    (RuntimeError("secret"), False, "pret", "rien n'est parti"), (offre_vinted.Refus("Page inconnue."), False, "pret", "Page inconnue"),
])
def test_resultat_de_l_envoi(tmp_path, resultat, avant, etat, mot):
    pret(tmp_path)
    texte = cliquer(moteur(tmp_path, **REEL), resultat, avant)
    assert mot in texte and "secret" not in texte and V.lire(tmp_path, 1)["etat"] == etat
    assert M._etat(tmp_path, time.time())["envois"] == int(avant)


def test_captcha_a_l_envoi_met_en_pause(tmp_path):
    pret(tmp_path)
    m = moteur(tmp_path, **REEL)
    cliquer(m, offre_vinted.Blocage("captcha"), avant=False)
    assert reglages.pause_active(tmp_path) and offre_vinted.en_pause(tmp_path)
    reglages.reprendre(tmp_path)
    with V.closing(V._base(tmp_path)) as db, db:
        db.execute("UPDATE recus SET etat='attend'")  # le nouveau MP est affiché
    assert "mis en pause" in cliquer(m, True)


@pytest.mark.parametrize("arret,mot", [
    (lambda root: (root / "PAUSE").write_text("x"), "pause ou arrêté"),
    (lambda root: offre_vinted._bloquer(root, "captcha"), "pause"),
])
def test_arret_pendant_l_attente(tmp_path, arret, mot):
    """Le bot s'arrête pendant que la réponse attend son tour : rien ne part."""
    pret(tmp_path)
    texte = cliquer(moteur(tmp_path, **REEL), AssertionError("jamais appelé"), attente=lambda: arret(tmp_path))
    assert mot in texte and M._etat(tmp_path, time.time())["envois"] == 0


def test_ecriture_impossible_ne_casse_rien(tmp_path, monkeypatch):
    def plein(*a):
        raise OSError("disque plein")

    m = moteur(tmp_path)
    monkeypatch.setattr(M, "_ecrire", plein)
    assert passer(m, []) == 0


def test_sans_compteur_pas_de_clic(tmp_path, monkeypatch):
    """La limite du jour se note avant le clic. Si c'est impossible, rien ne part."""
    def plein(*a):
        raise OSError("disque plein")

    pret(tmp_path)
    monkeypatch.setattr(M, "_ecrire", plein)
    assert "rien n'est parti" in cliquer(moteur(tmp_path, **REEL), True) and V.lire(tmp_path, 1)["etat"] == "pret"


@pytest.mark.parametrize("fil,mot,etats", [
    (conversation(message(2, "Dispo ?"), message(3, "Je le prends à 150 €")), "nouvelle réponse", ["perime", "nouveau"]),
    (conversation(message(2, "Dispo ?"), message(3, "Oui", auteur=11)), "plus rien à répondre", ["perime"]),
    (conversation(message(2, "Dispo ?"), transaction=dict(current_user_side="seller", item_id=7001, item_price="170")), "nouvelle réponse", ["nouveau"]),
], ids=["reecrit", "deja-repondu", "prix-change"])
def test_conversation_changee_au_moment_du_clic(tmp_path, fil, mot, etats):
    """Rien ne part, et le nouveau message n'est pas perdu : la page vient de le marquer comme lu."""
    pret(tmp_path)
    m = moteur(tmp_path, **REEL)
    texte = cliquer(m, V.Change("La conversation a changé depuis : rien n'est parti.", M.lire_conversation(fil)), avant=False)
    assert mot in texte and M._etat(tmp_path, time.time())["envois"] == 0
    assert [x["etat"] for x in reversed(V.resume(tmp_path))] == etats
    if etats[-1] == "nouveau":
        dernier = V.resume(tmp_path)[0]
        assert dernier["proposition"] is None and V.preparer(tmp_path, time.time() + 200) == 1
        assert dernier["affiche_cts"] == (17000 if len(etats) == 1 else 18000)


def test_dry_run_n_envoie_jamais(tmp_path):
    pret(tmp_path)
    m = moteur(tmp_path)
    assert "Simulation" in cliquer(m, AssertionError("jamais appelé"))
    with pytest.raises(V.Refus, match="simulation"):
        asyncio.run(M.envoyer(m, {}))


def test_trente_reponses_par_jour(tmp_path):
    M._ecrire(tmp_path, dict(M._etat(tmp_path, time.time()), envois=M.ENVOIS_JOUR_MAX))
    pret(tmp_path)
    assert "maximum" in cliquer(moteur(tmp_path, **REEL), True)


# ---------------------------------------------------------------- La chaîne complète


class Canal:
    def __init__(self):
        self.envois = []

    async def send(self, texte=None, **k):
        self.envois.append(dict(k, texte=texte))
        return NS(id=555)


class Clic:
    """Un clic sur un bouton du MP."""

    def __init__(self, uid=891):
        self.user, self.dits, self.guild, self.channel = NS(id=uid), [], None, None
        self.message = NS(edit=self._rien)
        self.response = NS(defer=self._rien, send_message=self._dire, is_done=lambda: False)
        self.followup = NS(send=self._dire)

    async def _rien(self, *a, **k):
        pass

    async def _dire(self, texte=None, content=None, **k):
        self.dits.append(texte or content)


@pytest.mark.parametrize("fil,html,apres,attendu", [
    (conversation(message(2, "Dispo ?")), {}, None, "envoye"),
    (conversation(offre(2, "175.0"), message(3, "C'est bon ?")), OFFRE, None, "envoye"),
    (conversation(offre(2, "150.0")), CONTRE, None, "envoye"),
    (conversation(offre(2, "175.0")), OFFRE, conversation(offre(2, "175.0"), offre(3, "120.0")), "perime"),
], ids=["texte", "acceptation", "contre-offre", "offre-changee-avant-le-clic"])
def test_edge_de_la_lecture_au_crm(edge, tmp_path, monkeypatch, fil, html, apres, attendu):
    """Lecture, brouillon, MP, clic, envoi, CRM. Ni Vinted ni Discord : tout est faux sauf le code et Edge."""
    import crm
    from negociation_auto import lister_negociations
    from serveur_crm import routes_get

    crm.ajouter_inventaire(tmp_path, dict(niche="iphone", titre="iPhone 13 128 Go", prix_achat_cts=10000, frais_vinted_cts=500,
                                          cout_reparation_cts=3000, statut="en_vente"))
    monkeypatch.setattr(V, "DELAI_CLAUDE_S", -1)  # les règles répondent tout de suite
    m, canal = moteur(tmp_path, **REEL), Canal()
    V.brancher(NS(), m)
    routes = {M.BOITE: (200, page_boite()), API + "inbox?": (200, dict(conversations=[dict(id=501, unread=True)])),
              f"{M.BOITE}/501": (200, page_fil(**html)), API + "conversations/501": (200, fil)}
    clics = [Clic(uid=123), Clic(), Clic(), Clic()]  # un intrus, un double clic, puis un clic en retard

    async def chaine(page):
        @asynccontextmanager
        async def ouvrir(moteur_recu):
            yield page

        V._EXPEDITEUR["envoyer"] = lambda moteur_recu, x: M.envoyer(moteur_recu, x, ouvrir)
        assert await M.passe(m, ouvrir, MIDI) == 1
        assert await V.envoyer_mp(NS(), tmp_path, canal) == 1
        assert await page.evaluate("window.clics") == 0 and M._etat(tmp_path, time.time())["envois"] == 0  # rien sans clic
        envoyer = canal.envois[0]["view"].children[0]
        await envoyer.callback(clics[0])
        assert V.lire(tmp_path, 1)["etat"] == "attend"
        if apres:
            routes[API + "conversations/501"] = (200, apres)
        await asyncio.gather(envoyer.callback(clics[1]), envoyer.callback(clics[2]))
        await envoyer.callback(clics[3])

    r, n, _ = edge(chaine, routes)
    assert r is None, r
    parti = int(attendu == "envoye")
    assert n == parti and M._etat(tmp_path, time.time())["envois"] == parti and V.lire(tmp_path, 1)["etat"] == attendu
    assert "propriétaire" in clics[0].dits[0] and sum("envoyée sur Vinted" in c.dits[0] for c in clics) == parti
    assert sum(x["envoye"] for x in lister_negociations(tmp_path)) == parti
    vues = []
    assert routes_get(NS(server=NS(root=tmp_path, cfg=m.cfg), reply=vues.append), "/api/reponses-vinted")
    assert vues[0]["active"] is True and [x["etat"] for x in vues[0]["reponses"]] == (["envoye"] if parti else ["nouveau", "perime"])


@pytest.mark.parametrize("a_l_envoi,etat", [("dire('Ton offre a été envoyée')", "envoyee"), ("", "incertaine")], ids=["envoyee", "incertaine"])
def test_edge_de_l_avis_negocier_au_crm(edge, tmp_path, monkeypatch, a_l_envoi, etat):
    """Avis NÉGOCIER, carte Discord, clic, offre sur la page, réponse du vendeur, MP, CRM. Tout est faux sauf le code et Edge."""
    import avis_claude
    from negociation_auto import lister_negociations
    from serveur_crm import routes_get

    monkeypatch.setattr(offre_vinted, "_BOT", {})
    monkeypatch.setattr(offre_vinted, "ATTENTE_MS", 1500)
    monkeypatch.setattr(offre_vinted.deposer, "__defaults__", (1500,))
    url, cle = "https://www.vinted.fr/items/5000201-iphone-13", "vinted:5000201"
    avis_claude.proposer(tmp_path, dict(url=url, titre="iPhone 13 128 Go", description="Écran fissuré.", prix=9500, niche="iphone"))
    avis_claude.prendre(tmp_path)
    avis_claude.rediger(tmp_path, cle, dict(avis="NÉGOCIER", note=7, justification="Trop cher.", modele="iPhone 13", etat="Conforme", prix_cible=80))
    m, canal = moteur(tmp_path, niches_actives=["iphone"], offre_vinted_active=True, **REEL), Canal()
    offre_vinted.brancher(NS(), m)
    produit = {"@type": "Product", "name": "iPhone 13 128 Go", "description": "Écran fissuré.",
               "offers": {"price": "95.00", "availability": "https://schema.org/InStock"}}
    annonce = page_fil(api="/rien", zone=f'<script type="application/ld+json">{json.dumps(produit)}</script>', fenetre='<input id="p"><button onclick="partir()">Proposer</button>',
                       boutons='<button>Acheter</button><button onclick="$(\'d\').hidden=false">Faire une offre</button>', envoi="$('d').hidden=true;" + a_l_envoi)
    fil = conversation(offre(1, "80.0", auteur=11), message(2, "Je peux faire 85"), offre(3, "85.0"), cote="buyer")
    fil["conversation"]["transaction"]["item_id"] = 5000201
    routes = {url: (200, annonce), M.BOITE: (200, page_boite()), API + "inbox?": (200, dict(conversations=[dict(id=501, unread=True)])),
              f"{M.BOITE}/501": (200, page_fil()), API + "conversations/501": (200, fil)}
    clics, envoyees = [Clic(uid=123), Clic(), Clic(), Clic()], []  # un intrus, un double clic, puis un clic en retard

    async def chaine(page):
        @asynccontextmanager
        async def ouvrir(moteur_recu):
            yield page

        monkeypatch.setattr(offre_vinted, "_page", ouvrir)
        assert await avis_claude.envoyer(NS(), tmp_path, canal) == 1
        assert page.url == "about:blank" and offre_vinted.resume(tmp_path) == []  # rien sans clic
        (bouton,) = canal.envois[0]["view"].children
        await bouton.callback(clics[0])
        assert page.url == "about:blank" and offre_vinted.resume(tmp_path) == []
        await asyncio.gather(bouton.callback(clics[1]), bouton.callback(clics[2]))
        await bouton.callback(clics[3])
        envoyees.append(await page.evaluate("window.clics"))
        assert await M.passe(m, ouvrir, MIDI) == 1
        assert await offre_vinted.envoyer_mp(tmp_path, canal) == 1

    r, n, _ = edge(chaine, routes)
    assert r is None, r
    assert envoyees == [1] and n == 0  # une seule offre, et rien d'envoyé dans la conversation
    assert "propriétaire" in clics[0].dits[0] and sum("envoyée au vendeur" in c.dits[0] for c in clics) == int(etat == "envoyee")
    assert sum(x["envoye"] for x in lister_negociations(tmp_path)) == int(etat == "envoyee")
    assert "ton offre" in canal.envois[1]["embed"].title and V.resume(tmp_path) == []
    vues = []
    assert routes_get(NS(server=NS(root=tmp_path, cfg=m.cfg), reply=vues.append), "/api/offres-vinted")
    (x,) = vues[0]["offres"]
    assert vues[0]["active"] is True and (x["etat"], x["cts"], x["titre"], x["url"]) == (etat, 8000, "iPhone 13 128 Go", url)
    assert (x["reponse"]["texte"], x["reponse"]["cts"]) == ("Je peux faire 85", 8500)


def test_messages_visibles_dans_le_crm(tmp_path):
    from test_crm_flux_live_reglages import _demarrer_serveur

    if sys.platform != "win32":
        pytest.skip("Edge Windows")
    playwright = pytest.importorskip("playwright.sync_api")
    piege = "<img src=x onerror=window.pirate=1> dispo ?"
    srv, _ = _demarrer_serveur(tmp_path)
    try:
        with playwright.sync_playwright() as pw:
            nav = pw.chromium.launch(channel="msedge", headless=True)
            page = nav.new_page(viewport={"width": 390, "height": 844})
            page.set_default_timeout(60000)
            page.goto(f"http://127.0.0.1:{srv.server_port}/#negos")
            page.locator("#negos-liste .empty").wait_for()
            assert page.locator("#rv-bloc").is_hidden() and page.locator("#of-bloc").is_hidden()  # coupé et vide : rien de plus à l'écran
            offre_vinted.reserver(tmp_path, "vinted:5000201", 8000)
            offre_vinted.noter(tmp_path, "vinted:5000201", "envoyee")
            offre_vinted.recevoir(tmp_path, dict(cle="502:3", article="5000201", titre="iPhone 13", texte=piege, offre_cts=8500))
            V.recevoir(tmp_path, dict(cle="501:2", conversation="501", article="7001", titre="iPhone 13", texte=piege), maintenant=time.time() - 200)
            V.preparer(tmp_path)
            page.reload()
            carte = page.locator("#rv-liste article")
            carte.wait_for()
            texte = carte.inner_text()
            assert piege in texte and "Bientôt dans Discord" in texte and "toujours dispo" in texte
            vendue = page.locator("#of-liste article")
            vendue.wait_for()
            texte = vendue.inner_text()
            assert piege in texte and "Envoyée" in texte and "80" in texte and "Propose 85" in texte
            assert page.evaluate("window.pirate") is None
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            nav.close()
    finally:
        srv.shutdown()
        srv.server_close()
