"""Chaîne Vinted de bout en bout : page du navigateur, dépôt, analyse, alerte, avis, CRM. Sans réseau."""
import asyncio
import json
import time
from types import SimpleNamespace as NS

import discord
import pytest

import achat
import avis_claude as A
import discord_achat
import reglages
import salon_annonces
import scraper_vinted as V
import searcher
import vinted_searcher as vs
from assistant_ram import history
from flux_crm import payload_flux_annonces

CFG = dict(searcher.config(), niches_actives=["ddr5", "iphone"], source_annonces="vinted", dry_run=True,
           proprietaire_id=1, mp_id=10, ia_active=False)
PHOTOS = [f"https://images1.vinted.net/t/{i}/f800/{i}.jpg" for i in range(3)]
RAPPORT = dict(avis="ACHETER", note=8, justification="Bonne base.", modele="Modèle lu", etat="Conforme aux photos")
FIN = "Dernière ligne de la description."


def article(ident, titre, prix, description):
    # Description plus longue que les extraits des cartes Discord : elle doit rester entière ensuite.
    return dict(id=ident, titre=titre, prix=prix, description=f"{description}\n{'Envoi soigné. ' * 45}{FIN}")


IPHONE = article("5000001", "iPhone 13 128 Go écran cassé", "72.00",
                 "Écran fissuré, tout le reste fonctionne. Face ID OK. Batterie 88 %.")
DDR5 = article("5000002", "Kit RAM DDR5 16 Go (2x8 Go) 5600 MHz", "45.00",
               "Kit de deux barrettes DIMM Corsair Vengeance, testées et fonctionnelles.")


class Navigateur:
    """Page Edge factice. « js » : ce que rendent les scripts de lecture ; « html » : le repli Python."""

    def __init__(self, annonce, mode):
        self.a, self.mode, self.url = annonce, mode, ""

    def goto(self, url, **k):
        self.url = url
        return NS(status=200)

    def content(self):
        a = self.a
        if "/catalog" in self.url:
            return (f'<div data-testid="grid-item"><a href="/items/{a["id"]}-x" title="{a["titre"]}"></a>'
                    f'<p data-testid="product--price-text">{a["prix"]} €</p></div>')
        produit = {"@type": "Product", "name": a["titre"], "description": a["description"], "image": PHOTOS,
                   "offers": {"price": a["prix"], "availability": "https://schema.org/InStock"}}
        return (f'<h1>{a["titre"]}</h1><script type="application/ld+json">{json.dumps(produit)}</script>'
                '<script>{"login":"lea_vend","feedback_count":37,"feedback_reputation":0.98}</script>')

    def evaluate(self, script):
        a = self.a
        if script == vs.ETAT_PAGE:
            return "ok"
        if script == vs.EXTRAIRE_CATALOGUE and self.mode == "js":
            return [dict(id=a["id"], url=f"{vs.VINTED}/items/{a['id']}", titre=a["titre"], prix=a["prix"],
                         photos=PHOTOS[:1])]
        if script == vs.LIRE_FICHE and self.mode == "js":
            return dict(titre=a["titre"], description=a["description"], prix=a["prix"], disponible=True,
                        vendeur="lea_vend", avis_vendeur=37, note_vendeur=4.9, photos=PHOTOS, photo_urls=PHOTOS)
        return None


class MP:
    id, type, recipient = 10, discord.ChannelType.private, NS(id=1)

    def __init__(self):
        self.envois = []

    async def send(self, content=None, **k):
        self.envois.append(dict(k, content=content, id=100 + len(self.envois)))
        return NS(id=self.envois[-1]["id"])

    def alertes(self):
        return [e for e in self.envois if e["content"] == "<@1>"]


@pytest.fixture(autouse=True)
def hors_ligne(monkeypatch):
    """Aucune attente ni relecture des réglages du dépôt ; tout appel d'achat est noté puis refusé."""
    appels = []
    for nom in ("execute", "executer_autocop"):
        async def achat_interdit(*a, _nom=nom, **k):
            appels.append(_nom)
            raise AssertionError("achat appelé")
        monkeypatch.setattr(achat.Achat, nom, achat_interdit)
    monkeypatch.setattr(vs, "_pause", lambda *a, **k: True)
    monkeypatch.setattr(reglages, "relire", lambda cfg: True)
    yield
    assert not appels


def chaine(root, monkeypatch, annonce, canal, mode="js"):
    """Une passe du scraper, l'analyse, puis un tour de la vraie boucle Discord."""
    depart, tours = time.time(), []
    etat = V.lire_etat(root)
    bilan = V.une_passe(root, CFG, Navigateur(annonce, mode), etat)
    searcher.scan(root, CFG)
    assert not list((root / "entree").glob("*.erreur"))

    def fresh(racine, apres):
        tours.append(1)
        if len(tours) == 1:
            return searcher.fresh(racine, apres)
        (racine / "STOP").touch()
        return []

    async def pret():
        pass

    monkeypatch.setattr(discord_achat, "fresh", fresh)
    moteur = achat.Achat(root, dict(CFG))
    asyncio.run(discord_achat.watch(NS(wait_until_ready=pret), moteur, depart, canal))
    (root / "STOP").unlink()
    return bilan


def relire_et_envoyer(root, canal):
    x = A.prendre(root)
    A.rediger(root, x["cle"], RAPPORT)
    assert asyncio.run(A.envoyer(NS(), root, canal)) == 1
    return x


@pytest.mark.parametrize("mode", ["js", "html"])
@pytest.mark.parametrize("annonce,niche", [(IPHONE, "iphone"), (DDR5, "ddr5")], ids=["iphone", "ddr5"])
def test_bonne_affaire_de_la_page_au_crm(tmp_path, monkeypatch, annonce, niche, mode):
    canal, centimes = MP(), int(float(annonce["prix"]) * 100)
    assert chaine(tmp_path, monkeypatch, annonce, canal, mode)["depots"] == 1
    attendu = dict(titre=annonce["titre"], prix=centimes, vendeur="lea_vend", avis_vendeur=37, note_vendeur=4.9,
                   photos=PHOTOS, niche=niche)

    (fiche,) = history(tmp_path)
    assert {k: fiche.get(k) for k in attendu} == attendu
    assert fiche["motif"] == "" and fiche["description"] == annonce["description"]

    (alerte,) = canal.alertes()
    carte = json.dumps(alerte["embed"].to_dict(), ensure_ascii=False)
    assert annonce["titre" if niche == "ddr5" else "prix"].split(".")[0] in carte

    x = relire_et_envoyer(tmp_path, canal)
    assert {k: x.get(k) for k in attendu} == attendu
    assert x["description"] == annonce["description"] and x["description"].endswith(FIN)
    if niche == "iphone":
        assert x["batterie_pct"] == 88 and x["rentabilite"]["statut"] == "confirmee"
    assert canal.envois[-1]["reference"].message_id == alerte["id"]

    assert history(tmp_path)[0]["avis_claude"]["avis"] == "ACHETER"
    flux = payload_flux_annonces(tmp_path, CFG)
    (carte_crm,) = flux["annonces"]
    assert (carte_crm["prix"], carte_crm["photo"], carte_crm["vendeur_note"], carte_crm["vendeur_avis"]) == (
        centimes / 100, PHOTOS[0], 4.9, 37)
    assert carte_crm["description"] == annonce["description"] and carte_crm["admissible"]
    assert flux["avis_claude"][carte_crm["url"]]["note"] == 8


@pytest.mark.parametrize("annonce", [
    article("5000003", IPHONE["titre"], "72.00", "Écran fissuré. iCloud bloqué, compte non déconnecté."),
    article("5000004", "iPhone 13 écran cassé", "72.00", "Attention, vente de la photo du téléphone uniquement."),
    article("5000005", IPHONE["titre"], "200.00", "Écran fissuré, tout le reste fonctionne."),
    dict(DDR5, id="5000006", prix="70.00"),
], ids=["icloud", "photo", "iphone-trop-cher", "ddr5-trop-cher"])
def test_piege_ou_trop_cher_ni_alerte_ni_avis(tmp_path, monkeypatch, annonce):
    canal = MP()
    assert chaine(tmp_path, monkeypatch, annonce, canal)["depots"] == 1
    (fiche,) = history(tmp_path)
    assert fiche["motif"] or fiche["rentabilite"]["statut"] != "confirmee"
    assert not canal.alertes() and A.prendre(tmp_path) is None


@pytest.mark.parametrize("annonce,baisse", [(IPHONE, "64.00"), (DDR5, "40.00")], ids=["iphone", "ddr5"])
def test_pas_de_seconde_alerte_sauf_baisse_de_prix(tmp_path, monkeypatch, annonce, baisse):
    canal = MP()
    chaine(tmp_path, monkeypatch, annonce, canal)
    assert chaine(tmp_path, monkeypatch, annonce, canal)["depots"] == 0
    assert len(canal.alertes()) == 1
    relire_et_envoyer(tmp_path, canal)

    moins_cher = dict(annonce, prix=baisse)
    assert chaine(tmp_path, monkeypatch, moins_cher, canal)["depots"] == 1
    assert len(canal.alertes()) == 2
    x = relire_et_envoyer(tmp_path, canal)
    assert x["prix"] == int(float(baisse) * 100) and round(x["baisse_pct"]) == 11
    assert "baisse de 11 %" in json.dumps(salon_annonces.carte(x).to_dict(), ensure_ascii=False)
    assert canal.envois[-1]["reference"].message_id == canal.alertes()[1]["id"]

    # La même fiche redéposée au même prix (texte retouché) ne rappelle pas.
    vs.ecrire_annonce(tmp_path, vs.fiche_vers_json(f"{vs.VINTED}/items/{annonce['id']}", moins_cher))
    searcher.scan(tmp_path, CFG)
    assert len(canal.alertes()) == 2

    # Republiée sous un autre numéro, au prix déjà annoncé, elle ne rappelle pas.
    republication = dict(moins_cher, id=str(int(annonce["id"]) + 80))
    chaine(tmp_path, monkeypatch, republication, canal)
    assert len(canal.alertes()) == 2


def test_vendeur_inconnu_pas_de_second_ping_mais_un_avis(tmp_path, monkeypatch):
    canal, lire = MP(), vs.fiche_vers_json
    monkeypatch.setattr(vs, "fiche_vers_json", lambda *a, **k: {c: v for c, v in lire(*a, **k).items() if c != "vendeur"})
    chaine(tmp_path, monkeypatch, IPHONE, canal)
    relire_et_envoyer(tmp_path, canal)
    chaine(tmp_path, monkeypatch, dict(IPHONE, id="5000011"), canal)
    assert len(canal.alertes()) == 1
    assert relire_et_envoyer(tmp_path, canal)["url"].split("/items/")[1].startswith("5000011")


@pytest.mark.parametrize("titre", ["Kit RAM DDR5 16 Go (2x8) 5600 MHz", "Kit RAM DDR5 2x8 5600 MHz"])
def test_capacite_a_verifier_alerte_sans_bouton_jamais_achetee(tmp_path, monkeypatch, titre):
    annonce, canal = dict(DDR5, titre=titre), MP()
    chaine(tmp_path, monkeypatch, annonce, canal)
    (alerte,) = canal.alertes()
    assert "view" not in alerte and "Capacité à vérifier" in json.dumps(alerte["embed"].to_dict(), ensure_ascii=False)
    (fiche,) = history(tmp_path)
    assert fiche["motif"].startswith("Capacité à vérifier") and fiche["blocage_autocop"] and fiche["go"] == 0
    assert not payload_flux_annonces(tmp_path, CFG)["annonces"][0]["admissible"]
    moteur = achat.Achat(tmp_path, dict(CFG))
    assert not moteur.valid(dict(fiche, ts=time.time()))
    assert relire_et_envoyer(tmp_path, canal)["capacite_a_verifier"] == "2x8"
    chaine(tmp_path, monkeypatch, annonce, canal)
    assert len(canal.alertes()) == 1


@pytest.mark.parametrize("titre,description", [
    ("Kit RAM DDR5 2x4 5600 MHz", DDR5["description"]), ("RAM DDR5 32 Go (2x8)", DDR5["description"]),
    ("Kit RAM DDR5 2x8 HS", DDR5["description"]), ("Kit RAM DDR5 2x8", "Je vends la boîte vide uniquement, sans les barrettes."),
])
def test_capacite_douteuse_hors_cible_sans_alerte(tmp_path, monkeypatch, titre, description):
    canal = MP()
    chaine(tmp_path, monkeypatch, dict(DDR5, titre=titre, description=description), canal)
    assert not canal.alertes()
