"""Bouton « Envoyer l'offre » : pages factices, aucun accès réseau, aucune vraie offre."""
import asyncio
import json
import sys
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace as NS

import discord
import pytest

import avis_claude as A
import offre_vinted as O
import reglages
import searcher
from negociation_auto import lister_negociations

URL = "https://www.vinted.fr/items/5000201-iphone-13"
CLE = "vinted:5000201"
OWNER = 891
RAPPORT = dict(avis="NÉGOCIER", note=7, justification="Trop cher de 15 €.", modele="iPhone 13", etat="Conforme", prix_cible=80)
REEL = dict(dry_run=False, autorisation_plateforme=True)


@pytest.fixture(autouse=True)
def rapide(monkeypatch):
    async def rien():
        pass

    monkeypatch.setattr(O, "_humain", rien)
    monkeypatch.setattr(O, "_BOT", {})
    monkeypatch.delenv("RESELL_SIMULATION_V1", raising=False)


def moteur(root, **cfg):
    base = dict(searcher.config(), niches_actives=["iphone"], dry_run=True, offre_vinted_active=True, proprietaire_id=OWNER)
    return NS(root=root, cfg=dict(base, **cfg), pending=False, lock=asyncio.Lock(), edge_ctx=None)


def avis(root, cle_url=URL, prix=9500, **rapport):
    A.proposer(root, dict(url=cle_url, titre="iPhone 13 128 Go", description="Écran fissuré.", prix=prix, niche="iphone"))
    x = A.prendre(root)
    A.rediger(root, x["cle"], dict(RAPPORT, **rapport))
    return A.a_envoyer(root)[-1]


def cliquer(m, resultat=True, cts=8000, cle=CLE, simulation_affichee=False):
    """Un clic ; ``resultat`` remplace la page Vinted : True, False ou une exception."""
    appels = []

    @asynccontextmanager
    async def ouvrir(moteur_recu):
        assert moteur_recu is m and m.lock.locked()
        yield "page"

    async def faux(page, annonce, montant, avant_envoi, **k):
        appels.append(montant)
        if isinstance(resultat, O.Refus):
            raise resultat
        avant_envoi()
        if isinstance(resultat, Exception):
            raise resultat
        return resultat

    vrai, O.deposer = O.deposer, faux
    try:
        texte, fini = asyncio.run(O.envoyer(m, cle, cts, simulation_affichee, ouvrir=ouvrir))
    finally:
        O.deposer = vrai
    return texte, fini, appels


# ---------------------------------------------------------------- Affichage du bouton


def test_coupe_par_defaut(tmp_path):
    x = avis(tmp_path)
    m = moteur(tmp_path)
    del m.cfg["offre_vinted_active"]
    O.brancher(NS(), m)
    assert O.REGLAGE not in searcher.config() and O.vue(tmp_path, x) is None
    assert cliquer(m)[2] == [] and "désactivées" in cliquer(m)[0]


@pytest.mark.parametrize("valeur", [1, "true", None, False])
def test_seul_vrai_active(tmp_path, valeur):
    assert not O.active({O.REGLAGE: valeur})
    with pytest.raises(ValueError):
        reglages.valider({O.REGLAGE: valeur if valeur is not False else "non"})
    assert reglages.valider({O.REGLAGE: True}) == {O.REGLAGE: True}


def test_bouton_seulement_pour_negocier_sur_vinted(tmp_path):
    O.brancher(NS(), moteur(tmp_path))
    x = avis(tmp_path)
    (bouton,) = O.vue(tmp_path, x).children
    assert bouton.item.label == "Envoyer l'offre à 80 € · simulation" and bouton.item.custom_id == f"offre:s:{CLE}:8000"
    assert O.vue(tmp_path, dict(x, avis=dict(x["avis"], avis="ACHETER"))) is None
    assert O.vue(tmp_path, dict(x, cle="leboncoin:5000201")) is None
    assert O.vue(tmp_path, dict(x, prix=8000)) is None  # pas moins cher que le prix demandé
    assert O.vue(tmp_path, dict(x, prix=90000, avis=dict(x["avis"], prix_cible=800))) is None  # au-dessus du plafond
    O._BOT["moteur"].cfg.update(REEL)
    assert O.vue(tmp_path, x).children[0].item.label == "Envoyer l'offre à 80 €"


def test_bouton_joint_a_l_avis_discord(tmp_path):
    envois = []

    class Canal:
        id, recipient = 10, NS(id=OWNER)

        async def send(self, **k):
            envois.append(k)

    O.brancher(NS(), moteur(tmp_path))
    avis(tmp_path)
    assert asyncio.run(A.envoyer(NS(), tmp_path, Canal())) == 1
    assert envois[0]["view"].children[0].item.label.startswith("Envoyer l'offre à 80 €")


# ---------------------------------------------------------------- Clic


def test_dry_run_simule_meme_apres_un_clic(tmp_path):
    avis(tmp_path)
    texte, fini, appels = cliquer(moteur(tmp_path))
    assert appels == [] and fini and "Rien n'est parti" in texte and O.etat(tmp_path, CLE) == ("simulee", 8000)
    (ligne,) = lister_negociations(tmp_path)
    assert ligne["simulation"] is True and ligne["envoye"] is False and ligne["offre"] == 80
    # dry_run = false ne suffit pas : il faut aussi l'autorisation de la plateforme.
    assert cliquer(moteur(tmp_path, dry_run=False, autorisation_plateforme=False))[2] == []


def test_une_simulation_ne_bloque_ni_n_efface_rien(tmp_path):
    avis(tmp_path)
    for n in range(O.OFFRES_JOUR_MAX + 1):
        O._noter_simulation(tmp_path, f"vinted:600000{n}", 1000)
    cliquer(moteur(tmp_path))
    assert cliquer(moteur(tmp_path, **REEL))[2] == [8000]  # le quota et la place de l'annonce sont libres
    O._noter_simulation(tmp_path, CLE, 7000)
    assert O.etat(tmp_path, CLE) == ("envoyee", 8000)


def test_offre_coupee_par_un_arret_a_verifier(tmp_path):
    avis(tmp_path)
    O.reserver(tmp_path, CLE, 8000)
    m = moteur(tmp_path, **REEL)
    O.brancher(NS(), m)
    assert O.etat(tmp_path, CLE) == ("incertaine", 8000) and "arrêté" in O.resume(tmp_path)[0]["detail"]
    assert cliquer(m)[2] == []


def test_reponse_d_avant_l_offre_ignoree(tmp_path):
    avis(tmp_path)
    x = dict(cle="501:1", article="5000201", titre="iPhone 13", texte="Ferme", offre_cts=None)
    assert O.recevoir(tmp_path, x, maintenant=time.time() - 60) and not O.recevoir(tmp_path, x)
    cliquer(moteur(tmp_path, **REEL))
    assert O.resume(tmp_path)[0]["reponse"] is None
    O.recevoir(tmp_path, dict(x, cle="501:2", texte="85 et c'est bon", offre_cts=8500))
    r = O.resume(tmp_path)[0]
    assert (r["reponse"]["texte"], r["reponse"]["cts"], r["titre"], r["url"]) == ("85 et c'est bon", 8500, "iPhone 13 128 Go", URL)


def test_mp_du_vendeur_reessaye_puis_envoye_une_fois(tmp_path):
    envois, panne = [], [True]

    class Canal:
        async def send(self, **k):
            if panne:
                raise RuntimeError("Discord coupé")
            assert k["allowed_mentions"].everyone is False
            envois.append(k["embed"])

    avis(tmp_path)
    cliquer(moteur(tmp_path, **REEL))
    O.recevoir(tmp_path, dict(cle="501:2", article="5000201", titre="iPhone 13", texte="85 ? https://exemple.fr/x", offre_cts=8500))
    O.recevoir(tmp_path, dict(cle="502:1", article="", titre="Message Vinted", texte="Colis livré", offre_cts=None))
    assert asyncio.run(O.envoyer_mp(tmp_path, Canal())) == 0
    panne.clear()
    assert asyncio.run(O.envoyer_mp(tmp_path, Canal())) == 0  # on attend avant de réessayer
    with O.closing(O._base(tmp_path)) as db, db:
        db.execute("UPDATE nouvelles SET maj_at=0")
    assert asyncio.run(O.envoyer_mp(tmp_path, Canal())) == 2 and asyncio.run(O.envoyer_mp(tmp_path, Canal())) == 0
    assert "ton offre" in envois[0].title and "ton offre" not in envois[1].title
    assert "exemple.fr" not in str(envois[0].to_dict()) and "85 €" in str(envois[0].to_dict())


def test_une_seule_offre_par_annonce(tmp_path):
    avis(tmp_path)
    m = moteur(tmp_path, **REEL)
    texte, fini, appels = cliquer(m)
    assert appels == [8000] and fini and "c'est toi qui paies" in texte and O.etat(tmp_path, CLE) == ("envoyee", 8000)
    assert lister_negociations(tmp_path)[0]["envoye"] is True
    texte, _, appels = cliquer(m)
    assert appels == [] and "déjà partie" in texte
    O.brancher(NS(), m)
    assert O.vue(tmp_path, A.a_envoyer(tmp_path)[0]) is None


@pytest.mark.parametrize("resultat", [False, RuntimeError("page fermée")])
def test_envoi_incertain_jamais_refait(tmp_path, resultat):
    avis(tmp_path)
    m = moteur(tmp_path, **REEL)
    texte, fini, _ = cliquer(m, resultat)
    assert "Je ne sais pas" in texte and fini and O.etat(tmp_path, CLE)[0] == "incertaine"
    assert cliquer(m)[2] == []


def test_arret_du_programme_pendant_l_offre_jamais_refait(tmp_path):
    avis(tmp_path)
    O.reserver(tmp_path, CLE, 8000)
    assert cliquer(moteur(tmp_path, **REEL))[2] == []


def test_refus_avant_l_envoi_peut_etre_retente(tmp_path):
    avis(tmp_path)
    m = moteur(tmp_path, **REEL)
    texte, fini, _ = cliquer(m, O.Refus("L'annonce n'est plus disponible."))
    assert "plus disponible" in texte and not fini and O.etat(tmp_path, CLE)[0] == "annulee"
    assert cliquer(m)[2] == [8000]


def test_cinq_offres_par_jour(tmp_path):
    avis(tmp_path)
    for n in range(O.OFFRES_JOUR_MAX):
        O.reserver(tmp_path, f"vinted:600000{n}", 1000)
    texte, _, appels = cliquer(moteur(tmp_path, **REEL))
    assert appels == [] and "maximum" in texte
    O.reserver(tmp_path, CLE, 8000, maintenant=time.time() + 86400)  # le lendemain


def test_captcha_arrete_tout(tmp_path):
    avis(tmp_path)
    m = moteur(tmp_path, **REEL)
    assert cliquer(m, O.Blocage("vérification ou blocage demandé par Vinted"))[1]  # bouton désactivé
    assert reglages.pause_active(tmp_path)
    reglages.reprendre(tmp_path)
    texte, _, appels = cliquer(m)
    assert appels == [] and "24 h" in texte
    O.reserver(tmp_path, CLE, 8000, maintenant=time.time() + O.PAUSE_BLOCAGE_S + 60)


def test_refus_au_moment_du_clic(tmp_path):
    avis(tmp_path)
    m = moteur(tmp_path, **REEL)
    assert "périmé" in cliquer(m, cts=8100)[0] and "périmé" in cliquer(m, cle="vinted:999999")[0]
    assert "mode réel" in cliquer(m, simulation_affichee=True)[0]
    assert "plafond" in cliquer(moteur(tmp_path, niches_actives=["ddr5"], plafond_euros="50.00", **REEL))[0]
    for nom in ("STOP", "PAUSE"):
        (tmp_path / nom).touch()
        assert "pause ou arrêté" in cliquer(m)[0]
        (tmp_path / nom).unlink()
    import scraper_vinted

    scraper_vinted.ecrire_etat(tmp_path, dict(scraper_vinted.lire_etat(tmp_path), reprise_ts=time.time() + 60))
    assert "mis en pause" in cliquer(m)[0]
    assert O.etat(tmp_path, CLE) is None
    m.pending = True
    (tmp_path / scraper_vinted.FICHIER_ETAT).unlink()
    assert "achat est en cours" in cliquer(m)[0]


class Interaction:
    def __init__(self, uid):
        self.user, self.reponses, self.message = NS(id=uid), [], NS(edit=self._edit)
        self.response = NS(defer=self._rien, send_message=self._dire, is_done=lambda: False)
        self.followup, self.vue = NS(send=self._dire), None

    async def _rien(self, *a, **k):
        pass

    async def _dire(self, texte=None, content=None, **k):
        self.reponses.append(texte or content)

    async def _edit(self, view):
        self.vue = view


def test_proprietaire_seulement(tmp_path):
    avis(tmp_path)
    O.brancher(NS(), moteur(tmp_path))
    motif = O.Bouton.__discord_ui_compiled_template__.fullmatch(f"offre:s:{CLE}:8000")

    async def clic(uid):
        i = Interaction(uid)
        bouton = await O.Bouton.from_custom_id(i, None, motif)
        if await bouton.interaction_check(i):
            await bouton.callback(i)
        return i

    intrus = asyncio.run(clic(123))
    assert "propriétaire" in intrus.reponses[0] and lister_negociations(tmp_path) == []
    moi = asyncio.run(clic(OWNER))
    assert "Simulation" in moi.reponses[0] and moi.vue.children[0].item.disabled


def test_bouton_rebranche_au_demarrage(tmp_path):
    client = discord.Client(intents=discord.Intents.none())
    O.brancher(client, moteur(tmp_path))
    assert O.Bouton in client._connection._view_store._dynamic_items.values()


# ---------------------------------------------------------------- Page Vinted factice, dans un vrai Edge

PAGE = """<!doctype html><html><head><title>iPhone 13</title><script type="application/ld+json">%(produit)s</script></head><body>
<header>%(compte)s</header><h1>iPhone 13 128 Go</h1><p>%(bandeau)s</p><button>Acheter</button>%(ouvrir)s
<div role="dialog" id="d" hidden><label>Ton offre <input id="p" type="text"></label><button id="v">%(valider)s</button></div>
<p id="r"></p><script>
const d=document.getElementById('d'), p=document.getElementById('p');
document.querySelectorAll('.o').forEach(b=>b.onclick=()=>{%(au_clic)s});
document.getElementById('v').onclick=()=>{window.envois=(window.envois||0)+1;%(a_l_envoi)s};
</script></body></html>"""
# Coupé en deux : le mot ne doit apparaître dans la page qu'une fois le captcha affiché.
CAPTCHA = "document.body.insertAdjacentHTML('beforeend','<iframe src=\\'https://geo.captcha-deli'+'very.com/captcha/\\'>x</iframe>')"


def page_factice(**k):
    produit = {"@type": "Product", "name": "iPhone 13 128 Go", "description": "Écran fissuré.",
               "offers": {"price": k.pop("prix", "95.00"), "availability": "https://schema.org/" + k.pop("stock", "InStock")}}
    return PAGE % dict(dict(
        produit=json.dumps(produit), compte='<a href="/inbox">Messages</a>', bandeau="", valider="Proposer",
        ouvrir='<button class="o">Faire une offre</button>', au_clic="d.hidden=false",
        a_l_envoi="d.hidden=true;document.getElementById('r').textContent='Ton offre a été envoyée'"), **k)


@pytest.fixture(scope="module")
def edge():
    if sys.platform != "win32":
        pytest.skip("Edge Windows")
    playwright = pytest.importorskip("playwright.async_api")
    boucle = asyncio.new_event_loop()
    pw = boucle.run_until_complete(playwright.async_playwright().start())
    nav = boucle.run_until_complete(pw.chromium.launch(channel="msedge", headless=True))

    def jouer(html, statut=200, cts=8000):
        async def scene():
            ctx = await nav.new_context(locale="fr-FR")

            async def servir(route):  # aucune requête ne sort du PC
                if route.request.url == URL:
                    await route.fulfill(status=statut, content_type="text/html; charset=utf-8", body=html)
                else:
                    await route.abort()

            await ctx.route("**/*", servir)
            page, clics = await ctx.new_page(), []
            try:
                resultat = await O.deposer(page, dict(url=URL, cle=CLE, prix=9500), cts, lambda: clics.append(1), attente_ms=8000)
            except O.Refus as exc:
                resultat = exc
            saisi = await page.evaluate("document.getElementById('p') ? document.getElementById('p').value : ''")
            envois = await page.evaluate("window.envois || 0")
            await ctx.close()
            return resultat, envois, len(clics), saisi

        return boucle.run_until_complete(scene())

    yield jouer
    boucle.run_until_complete(nav.close())
    boucle.run_until_complete(pw.stop())
    boucle.close()


@pytest.mark.parametrize("cts,saisi", [(8000, "80"), (7950, "79,50")])
def test_edge_offre_confirmee(edge, cts, saisi):
    assert edge(page_factice(), cts=cts) == (True, 1, 1, saisi)


def test_edge_montant_sur_le_bouton(edge):
    assert edge(page_factice(valider="Proposer 80,00 €"))[:2] == (True, 1)
    assert "montant du bouton" in str(edge(page_factice(valider="Proposer 90,00 €"))[0])


def test_edge_sans_confirmation_reste_incertain(edge):
    assert edge(page_factice(a_l_envoi=""))[:3] == (False, 1, 1)


@pytest.mark.parametrize("html,statut,motif", [
    (page_factice(compte='<a href="/signup">Se connecter</a>'), 200, "pas connecté"),
    (page_factice(prix="99.00"), 200, "prix a changé"),
    (page_factice(stock="OutOfStock"), 200, "plus disponible"),
    (page_factice(bandeau="Tu as fait une offre de 70 €"), 200, "déjà une offre"),
    (page_factice(ouvrir=""), 200, "introuvable"),
    (page_factice(ouvrir='<button class="o">Faire une offre</button>' * 2), 200, "introuvable"),
    (page_factice(au_clic=""), 200, "ne s'est pas ouverte"),
    (page_factice(au_clic="d.hidden=false;p.oninput=()=>{p.value='95'}"), 200, "montant affiché"),
    (page_factice(valider="Acheter"), 200, "introuvable"),
    (page_factice(valider="Envoyer et payer"), 200, "paierait"),
], ids=["deconnecte", "prix", "vendu", "deja", "sans-bouton", "deux-boutons", "fenetre", "montant", "acheter", "payer"])
def test_edge_refuse_sans_rien_envoyer(edge, html, statut, motif):
    resultat, envois, clics, _ = edge(html, statut)
    assert isinstance(resultat, O.Refus) and not isinstance(resultat, O.Blocage) and motif in str(resultat)
    assert (envois, clics) == (0, 0)


def test_lien_hors_vinted_refuse():
    for url in ("https://www.vinted.fr.exemple.fr/items/5000201-x", "https://www.vinted.fr/items/5000202-x"):
        with pytest.raises(O.Refus, match="lien"):
            asyncio.run(O.deposer(None, dict(url=url, cle=CLE, prix=9500), 8000, None))


def test_prix_cible_illisible_ignore():
    x = dict(cle=CLE, prix=9500, avis=dict(avis="NÉGOCIER", prix_cible="80"))
    assert O.montant(x) is None and O.montant(dict(x, avis=dict(x["avis"], prix_cible=80))) == 8000


@pytest.mark.parametrize("html,statut,envois", [
    (page_factice(), 403, 0), (page_factice(), 429, 0), ("<h1>Ta session a été bloquée</h1>", 200, 0),
    (page_factice(au_clic=CAPTCHA), 200, 0), (page_factice(a_l_envoi=CAPTCHA), 200, 1),
], ids=["403", "429", "session", "captcha-fenetre", "captcha-envoi"])
def test_edge_blocage_arrete(edge, html, statut, envois):
    resultat = edge(html, statut)
    assert isinstance(resultat[0], O.Blocage) and resultat[1] == envois
