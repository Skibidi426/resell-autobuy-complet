"""Chercheur Leboncoin : lecture, contrat d'entrée, refus anti-bot et verrou anti-achat.

Aucun accès réseau : toute connexion hors de ce PC fait échouer le test. Les pages
sont synthétiques ; le format réel reste à confirmer sur une page enregistrée.
"""
from __future__ import annotations

import asyncio
import json
import os
import queue
import shutil
import socket
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock

import discord
import pytest

import argus_vinted
import articles_autop
import assistant_ram
import crm
import discord_achat
import flux_crm
import leboncoin_searcher as L
import pilote
import plateformes as P
import radar_tendances
import rapport_nuit
import reglages
import searcher
import simulateur_croissance
from achat import Achat
from horaires_scan import PARIS

URL = "https://www.leboncoin.fr/ad/informatique/2345678901"
URL_IPHONE = "https://www.leboncoin.fr/ad/telephones_objets_connectes/2345678902"
URL_VINTED = "https://www.vinted.fr/items/42"
PHOTO = "https://img.leboncoin.fr/api/v1/lbcpb1/images/ab/cd/ef.jpg?rule=ad-large"
# Script DataDome ordinaire : présent sur une page normale, ce n'est pas un refus.
SCRIPT_DATADOME = '<script src="https://js.datadome.co/tags.js" async></script>'
PAGE_BLOCAGE = (
    "<html><head><title>leboncoin.fr</title></head><body>"
    "<p>Please enable JS and disable any ad blocker</p>"
    "<script>var dd={'rt':'c','host':'geo.captcha-delivery.com'}</script></body></html>"
)


@pytest.fixture(autouse=True)
def hors_ligne(monkeypatch, tmp_path):
    connecter = socket.socket.connect

    def local_seulement(self, adresse):
        if isinstance(adresse, tuple) and adresse[0] not in ("127.0.0.1", "::1", "localhost"):
            raise AssertionError(f"Accès réseau interdit pendant les tests : {adresse[0]}")
        return connecter(self, adresse)

    monkeypatch.setattr(socket.socket, "connect", local_seulement)
    monkeypatch.setattr(reglages, "FICHIER", tmp_path / "reglages.json")
    monkeypatch.setattr(L.time, "sleep", lambda s: None)


@pytest.fixture
def root(tmp_path):
    dossier = tmp_path / "donnees"
    dossier.mkdir()
    return dossier


def cfg(**valeurs):
    base = dict(searcher.config(), dry_run=True, niches_actives=["ddr5", "iphone"])
    base.update(leboncoin_actif=True, **valeurs)
    return base


def quand(minutes=5):
    return (datetime.now(PARIS) - timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S")


def ad(ident=2345678901, minutes=5, **valeurs):
    base = dict(
        list_id=ident,
        subject="RAM DDR5 16 Go SO-DIMM",
        body="Barrette testée, fonctionne parfaitement.",
        price=[40],
        price_cents=4000,
        url=f"https://www.leboncoin.fr/ad/informatique/{ident}",
        status="active",
        images=dict(thumb_url="https://img.leboncoin.fr/mini.jpg", urls=[PHOTO]),
        location=dict(city="Évreux", zipcode="27000", lat=49.02, lng=1.15),
        owner=dict(name="Camille", type="private", user_id="secret"),
        first_publication_date=quand(minutes),
    )
    base.update(valeurs)
    return {k: v for k, v in base.items() if v is not None}


def ad_iphone(**valeurs):
    base = dict(
        subject="iPhone 13 128 Go écran cassé",
        body="Écran cassé, sinon le téléphone fonctionne parfaitement. Batterie 90 %.",
        price=[70],
        price_cents=7000,
        url=URL_IPHONE,
    )
    base.update(valeurs)
    return ad(2345678902, **base)


def page(*ads, chemin="searchData", tete=""):
    recherche = dict(total=len(ads), ads=list(ads))
    props = {"searchData": recherche} if chemin == "searchData" else {"initialProps": {"searchData": recherche}}
    data = json.dumps({"props": {"pageProps": props}}, ensure_ascii=False)
    return (
        f"<html><head>{tete}</head><body>"
        f'<script id="__NEXT_DATA__" type="application/json">{data}</script></body></html>'
    )


class FausseReponse:
    def __init__(self, status=200, headers=None):
        self.status, self.headers = status, headers or {}


class FaussePage:
    """Page Playwright simulée. `reponses` : (statut, html[, en-têtes]) ou exception."""

    def __init__(self, *reponses, captcha=False, arrivee=None):
        self.reponses, self.captcha, self.arrivee = list(reponses), captcha, arrivee
        self.demandes, self.html, self.url = [], "", ""

    def goto(self, url, **_):
        self.demandes.append(url)
        reponse = self.reponses.pop(0)
        if isinstance(reponse, Exception):
            raise reponse
        statut, self.html, *reste = reponse
        self.url = self.arrivee or url
        return FausseReponse(statut, *reste)

    def evaluate(self, _):
        return self.captcha

    def content(self):
        return self.html

    @contextmanager
    def ouvrir(self):
        yield self


def importer(root, donnees, config=None):
    searcher.ingest(root, donnees, config or cfg())
    with searcher.database(root) as db:
        ident, data, ts = db.execute("SELECT id,data,ts FROM events ORDER BY id DESC LIMIT 1").fetchone()
    return dict(json.loads(data), id=ident, ts=ts)


def fiche(annonce=None):
    return L.fiche_vers_json(L.lire_annonce(annonce or ad()))


def entrees(root):
    return [json.loads(f.read_text("utf-8")) for f in sorted((root / "entree").glob("*.json"))]


# ------------------------------------------------------------------ URL et photos


@pytest.mark.parametrize("url", [
    URL,
    URL + "/",
    URL + ".htm",
    URL + "?utm=1#photos",
    "https://leboncoin.fr/ad/informatique/2345678901",
    "https://WWW.LEBONCOIN.FR/ad/informatique/2345678901",
])
def test_url_leboncoin_canonique(url):
    assert P.canonical_leboncoin(url) == URL
    assert P.canonical_annonce(url) == URL


@pytest.mark.parametrize("url", [
    None, "", 42,
    "http://www.leboncoin.fr/ad/informatique/2345678901",
    "https://leboncoin.fr.evil.com/ad/informatique/2345678901",
    "https://evilleboncoin.fr/ad/informatique/2345678901",
    "https://m.leboncoin.fr/ad/informatique/2345678901",
    "https://user:mdp@www.leboncoin.fr/ad/informatique/2345678901",
    "https://www.leboncoin.fr@evil.com/ad/informatique/2345678901",
    "https://www.vinted.fr@www.leboncoin.fr/ad/informatique/2345678901",
    "https://www.leboncoin.fr:8443/ad/informatique/2345678901",
    "https://www.leboncoin.fr:443/ad/informatique/2345678901",
    "https://www.leboncoin.fr\\@evil.com/ad/informatique/2345678901",
    "https://www.leboncoin.fr/ad/informatique/abc",
    "https://www.leboncoin.fr/ad/informatique/012",
    "https://www.leboncoin.fr/ad/informatique/٢٣٤",
    "https://www.leboncoin.fr/ad/2345678901",
    "https://www.leboncoin.fr/ad/../recherche/2345678901",
    "https://www.leboncoin.fr/recherche?text=ddr5",
    URL + "/autre",
    URL + "\n",
    " " + URL,
    URL + '?x="><script>',
    "javascript:alert(1)//www.leboncoin.fr/ad/informatique/1",
])
def test_url_leboncoin_refusee(url):
    with pytest.raises(ValueError):
        P.canonical_leboncoin(url)
    with pytest.raises(ValueError):
        P.canonical_annonce(url)


def test_validation_vinted_reste_stricte():
    assert P.canonical_annonce(URL_VINTED + "-ram?x=1") == URL_VINTED
    for url in (URL, "https://www.vinted.be/items/42", "https://www.vinted.fr/member/42"):
        with pytest.raises(ValueError):
            searcher.canonical(url)


def test_plateforme_deduite_de_l_hote():
    assert P.plateforme_url(URL_VINTED) == "vinted"
    assert P.plateforme_url(URL_VINTED + "?u=leboncoin.fr") == "vinted"
    assert P.plateforme_url(URL) == "leboncoin"
    assert P.plateforme_url("https://www.vinted.fr@www.leboncoin.fr/ad/x/1") == "leboncoin"
    assert P.plateforme_url("https://leboncoin.fr.evil.com/ad/x/1") == ""


def test_photos_leboncoin_uniquement():
    assert P.photo_leboncoin(PHOTO) == PHOTO
    assert P.photo_leboncoin("//img.leboncoin.fr/a.jpg") == "https://img.leboncoin.fr/a.jpg"
    assert P.photo_leboncoin("https://leboncoin.fr/a.jpg")
    for mauvaise in (
        "http://img.leboncoin.fr/a.jpg", "https://img.leboncoin.fr.evil.com/a.jpg",
        "https://evilleboncoin.fr/a.jpg", "https://x@img.leboncoin.fr/a.jpg",
        "https://img.leboncoin.fr:8443/a.jpg", "https://images1.vinted.net/a.jpg",
        "data:image/png;base64,AA", "https://img.leboncoin.fr/logo.svg", "https://.leboncoin.fr/a.jpg", None,
    ):
        assert P.photo_leboncoin(mauvaise) == "", mauvaise
    assert len(P.photos_leboncoin([f"https://img.leboncoin.fr/{i}.jpg" for i in range(20)])) == 8


# ------------------------------------------------------------------ Lecture de page


@pytest.mark.parametrize("chemin", ["searchData", "initialProps"])
def test_lecture_et_tri_du_plus_recent_au_plus_ancien(chemin):
    html = page(ad(11, 90), ad(12, 3), ad(13, 40), chemin=chemin, tete=SCRIPT_DATADOME)
    annonces = L.extraire_annonces(html)
    assert [a["id"] for a in annonces] == ["12", "13", "11"]
    a = annonces[0]
    assert a["prix_centimes"] == 4000 and type(a["prix_centimes"]) is int
    assert a["localisation"] == "Évreux 27000"
    assert a["photos"] == [PHOTO]
    assert a["vendeur"] == "Camille"


def test_lecture_autre_chemin_et_json_brut():
    donnees = json.dumps({"x": [{"y": {"ads": [ad()]}}]})
    assert [a["url"] for a in L.extraire_annonces(donnees)] == [URL]


@pytest.mark.parametrize("champs, attendu", [
    (dict(price_cents=1999), 1999),
    (dict(price_cents=None, price=[40]), 4000),
    (dict(price_cents=None, price=40.5), 4050),
    (dict(price_cents=None, price="1 200,50 €"), 120050),
    (dict(price_cents=None, price=[]), None),
    (dict(price_cents=None, price=None), None),
    (dict(price_cents=0, price=[0]), None),
    (dict(price_cents=True, price=True), None),
    (dict(price_cents=None, price="à débattre"), None),
    (dict(price_cents=-5, price=[-5]), None),
])
def test_prix_en_centimes_entiers(champs, attendu):
    assert L.lire_annonce(ad(**champs))["prix_centimes"] == attendu


def test_champs_manquants_toleres():
    minimale = dict(list_id=7, subject="DDR5", url="/ad/informatique/7", price=[30])
    a = L.lire_annonce(minimale)
    payload = L.fiche_vers_json(a)
    assert payload["url"] == "https://www.leboncoin.fr/ad/informatique/7"
    assert payload["photo"] == "" and "photos" not in payload
    assert "vendeur" not in payload and "localisation" not in payload
    assert payload["description"]
    for cassee in (None, [], {}, dict(minimale, subject=""), dict(minimale, list_id=8),
                   dict(minimale, url="https://evil.com/ad/x/7")):
        assert L.lire_annonce(cassee) is None
    for bizarre in (dict(images=[1]), dict(location="Paris"), dict(owner=[]), dict(attributes={"a": 1})):
        assert L.lire_annonce(ad(**bizarre))


def test_note_vendeur_si_disponible():
    attributs = [dict(key="rating_score", value="0.96"), dict(key="rating_count", value="12")]
    payload = fiche(ad(attributes=attributs))
    assert payload["note_vendeur"] == 4.8 and payload["avis_vendeur"] == 12


def test_contrat_json_exact():
    assert fiche() == {
        "url": URL,
        "plateforme": "leboncoin",
        "titre": "RAM DDR5 16 Go SO-DIMM",
        "description": "Barrette testée, fonctionne parfaitement.",
        "disponible": True,
        "prix": "40.00",
        "vendeur": "Camille",
        "localisation": "Évreux 27000",
        "photo": PHOTO,
        "photos": [PHOTO],
        "photo_urls": [PHOTO],
    }
    assert fiche(ad(status="sold"))["disponible"] is False
    for mauvais in (None, 0, 10_000_000):
        with pytest.raises(ValueError):
            L.fiche_vers_json(dict(L.lire_annonce(ad()), prix_centimes=mauvais))


def test_page_inconnue_n_est_jamais_zero_annonce():
    assert L.extraire_annonces(page()) == []  # recherche réellement vide
    for html in ("", "<html></html>", '<script id="__NEXT_DATA__">{cassé</script>', page({"list_id": 1})):
        with pytest.raises(L.FormatInattendu):
            L.extraire_annonces(html)
    with pytest.raises(L.RefusLeboncoin) as refus:
        L.extraire_annonces(PAGE_BLOCAGE)
    assert not isinstance(refus.value, L.FormatInattendu)


def test_entrees_malformees_ne_font_pas_perdre_les_valides():
    html = page(
        None, "cassé", ["liste"],
        ad(101, attributes=[{"key": ["rating_score"], "value": "5"}, None, "x"]),
        ad(102, attributes=[
            {"key": "rating_score", "value": True},
            {"key": "rating_count", "value": True},
        ]),
        ad(103, attributes=[
            {"key": "rating_score", "value": 10**400},
            {"key": "rating_count", "value": "7"},
        ]),
        ad(
            104,
            list_id=" ", ad_id=104,
            subject=" \t", title="RAM DDR5 16 Go SO-DIMM",
            body="  ", description="Barrette testée, fonctionne parfaitement.",
            location={"city": ["Paris"], "city_label": "Évreux", "zipcode": 27000},
            owner={"name": ["Camille"]},
        ),
        ad(105, subject={"texte": "iPhone 13"}, title="RAM DDR5 16 Go SO-DIMM", body=["iCloud"]),
    )
    annonces = L.extraire_annonces(html)
    par_id = {a["id"]: a for a in annonces}
    assert set(par_id) == {"101", "102", "103", "104", "105"}
    assert par_id["101"]["note_vendeur"] is None
    assert par_id["102"]["note_vendeur"] is None and par_id["102"]["avis_vendeur"] is None
    assert par_id["103"]["note_vendeur"] is None and par_id["103"]["avis_vendeur"] == 7

    assert L.lire_annonce(ad(106, attributes=[{"key": "rating_count", "value": float("inf")}]))[
        "avis_vendeur"
    ] is None

    a104 = par_id["104"]
    assert (a104["titre"], a104["description"]) == (
        "RAM DDR5 16 Go SO-DIMM", "Barrette testée, fonctionne parfaitement."
    )
    assert (a104["localisation"], a104["vendeur"]) == ("Évreux 27000", "")
    assert (par_id["105"]["titre"], par_id["105"]["description"]) == ("RAM DDR5 16 Go SO-DIMM", "")

    # La fiche normalisée traverse les vrais filtres hors ligne, toujours en achat manuel.
    x = searcher.analyse(L.fiche_vers_json(a104), cfg(niches_actives=["ddr5"]))
    assert (x["motif"], x["niche"], x["localisation"]) == ("", "ddr5", "Évreux 27000")
    assert x["blocage_autocop"] is True and x["mode_achat"] == "manuel"
    with pytest.raises(L.FormatInattendu):
        L.extraire_annonces(["pas", "du", "texte"])


# ------------------------------------------------------------------ Dépôt


def test_dedoublonnage_persistant_et_baisse_de_prix(root):
    def deposer(**valeurs):
        return L.deposer(root, L.extraire_annonces(page(ad(**valeurs))))

    assert deposer() == 1
    assert deposer() == 0
    assert deposer(price_cents=4500) == 0
    assert deposer(price_cents=3500) == 1
    assert L.prix_vu(root, 2345678901) == (True, 3500)
    assert [e["prix"] for e in entrees(root)] == ["40.00", "35.00"]
    assert not list((root / "entree").glob("*.tmp"))


def test_premier_passage_ne_submerge_pas(root):
    annonces = L.extraire_annonces(page(*[ad(100 + i, i + 1) for i in range(15)], ad(999, 600)))
    assert L.deposer(root, annonces) == 10
    # Les 10 plus récentes, la plus récente écrite en dernier (affichée en tête du flux).
    assert [e["url"].rsplit("/", 1)[1] for e in entrees(root)] == [str(100 + i) for i in reversed(range(10))]
    assert L.deposer(root, annonces) == 5
    assert L.prix_vu(root, 999) == (True, 4000)  # ancienne : mémorisée, pas déposée


def test_annonce_sans_prix_reste_a_revoir(root):
    assert L.deposer(root, L.extraire_annonces(page(ad(price_cents=None, price=None)))) == 0
    assert L.prix_vu(root, 2345678901) == (False, None)
    assert L.deposer(root, L.extraire_annonces(page(ad()))) == 1


def test_depot_entrees_malformees_et_doublons_du_lot(root):
    base = L.lire_annonce(ad())
    for mauvaise in (None, [], "x"):
        with pytest.raises(ValueError):
            L.fiche_vers_json(mauvaise)
    for champ, valeur in (("description", 42), ("titre", ["DDR5"]), ("disponible", "false")):
        with pytest.raises(ValueError):
            L.fiche_vers_json(dict(base, **{champ: valeur}))
    assert L.fiche_vers_json(dict(base, description="   "))["description"] == "Description à lire sur le site."
    muettes = L.fiche_vers_json(dict(base, note_vendeur=float("nan"), avis_vendeur=True))
    assert "note_vendeur" not in muettes and "avis_vendeur" not in muettes

    # Sous-lot isolé : les entrées non-dictionnaire et le doublon de prix ne comptent pas double.
    lot = root / "lot"
    assert L.deposer(lot, [None, "x", {}, base, dict(base)]) == 1
    assert len(list((lot / "entree").glob("*.json"))) == 1
    # Un doublon plus cher ne masque pas une baisse présente dans le même lot.
    assert L.deposer(lot, [dict(base, prix_centimes=4500), dict(base, prix_centimes=3500)]) == 1
    assert L.prix_vu(lot, base["id"]) == (True, 3500)

    sans_prix = L.lire_annonce(ad(price_cents=None, price=None))
    depot = root / "principal"
    assert L.deposer(depot, [None, sans_prix, dict(base, description="  "), base]) == 1
    assert L.deposer(depot, [base]) == 0  # dédoublonnage persistant inchangé
    searcher.scan(depot, cfg())
    assert not list((depot / "entree").glob("*.erreur"))
    assert len(list((depot / "entree").glob("*.traite"))) == 1


def test_depot_jusqu_au_flux_crm(root):
    L.deposer(root, L.extraire_annonces(page(ad(), ad_iphone())))
    searcher.scan(root, cfg())
    assert not list((root / "entree").glob("*.erreur"))
    assert len(list((root / "entree").glob("*.traite"))) == 2
    flux = {a["niche"]: a for a in flux_crm.payload_flux_annonces(root, cfg(), {"niche": "tous"})["annonces"]}
    assert set(flux) == {"ddr5", "iphone"}
    for niche, url in (("ddr5", URL), ("iphone", URL_IPHONE)):
        a = flux[niche]
        assert a["url"] == url and a["plateforme"] == "leboncoin"
        assert a["photo"] == PHOTO and a["localisation"] == "Évreux 27000"
        assert a["admissible"], a["raison_rejet"]
    assert flux["ddr5"]["prix"] == 40.0 and flux["iphone"]["prix"] == 70.0


def test_flux_vinted_inchange_et_urls_douteuses_videes():
    item = dict(url=URL_VINTED, titre="DDR5", prix=4000, photo="https://images1.vinted.net/a.jpg")
    a = flux_crm.normaliser_annonce(1, dict(item, plateforme="leboncoin"))
    assert (a["plateforme"], a["url"], a["photo"]) == ("vinted", URL_VINTED, item["photo"])
    faux = flux_crm.normaliser_annonce(1, dict(item, url="https://www.leboncoin.fr:81/ad/x/1"))
    assert faux["url"] == "" and faux["photo"] == ""


def test_csp_ouvre_seulement_les_images_leboncoin():
    directives = dict(d.strip().split(" ", 1) for d in assistant_ram.CSP.split(";"))
    assert "https://*.leboncoin.fr" in directives["img-src"].split()
    assert [n for n, v in directives.items() if "leboncoin" in v] == ["img-src"]


def test_import_fichier_sans_reseau_ni_activation(root, tmp_path, capsys):
    source = tmp_path / "page.html"
    source.write_text(page(ad(minutes=5000)), encoding="utf-8")
    assert L.main(["--fichier", str(source), "--root", str(root)]) == L.CODE_OK
    assert "1 fiche(s) déposée(s)" in capsys.readouterr().out
    assert len(entrees(root)) == 1
    assert "leboncoin" not in crm.lire_sante(root)  # aucun voyant ajouté
    source.write_text(PAGE_BLOCAGE, encoding="utf-8")
    assert L.main(["--fichier", str(source), "--root", str(root)]) == L.CODE_ERREUR


def test_import_manuel_doublon_sans_prix_stable(root, tmp_path):
    source = tmp_path / "page.html"
    source.write_text(page(
        ad(price_cents=None, price=None),
        ad(2345678903, minutes=30),
        ad(price_cents=3800, price=[38]),
    ), encoding="utf-8")
    assert L.importer_fichier(root, source) == (2, 2)
    assert L.importer_fichier(root, source) == (2, 0)
    assert len(list((root / "entree").glob("*.json"))) == 2

    searcher.scan(root, cfg())
    assert not list((root / "entree").glob("*.erreur"))
    assert len(list((root / "entree").glob("*.traite"))) == 2
    with searcher.database(root) as db:
        lignes = [json.loads(r[0]) for r in db.execute("SELECT data FROM events")]
    assert {x["url"]: x["prix"] for x in lignes} == {
        URL: 3800,
        "https://www.leboncoin.fr/ad/informatique/2345678903": 4000,
    }
    for x in lignes:
        assert x["plateforme"] == "leboncoin" and x["mode_achat"] == "manuel"
        assert x["blocage_autocop"] is True


# ------------------------------------------------------------------ Verrou anti-achat


@pytest.mark.parametrize("menteuse", ["vinted", "leboncoin", "", None, 3])
def test_verrou_d_apres_l_url_pas_le_champ(root, menteuse):
    x = importer(root, dict(fiche(), plateforme=menteuse))
    assert x["plateforme"] == "leboncoin" and x["mode_achat"] == "manuel"
    assert x["blocage_autocop"] is True and not x["motif"]
    assert "auto_eligible" not in x
    v = importer(root, dict(fiche(), url=URL_VINTED, plateforme=menteuse))
    assert v["url"] == URL_VINTED
    assert "plateforme" not in v and "mode_achat" not in v and "localisation" not in v


def test_verrou_survit_au_scoring_et_aux_regles(root, monkeypatch):
    import regles_autocop

    def enrichir(_root, item):
        item.update(decision_regle="autocop", blocage_autocop=False)

    monkeypatch.setattr(regles_autocop, "enrichir_annonce", enrichir)
    fiable = dict(fiche(), note_vendeur=4.9, avis_vendeur=80, vendeur="alice")
    x = importer(root, fiable)
    assert (x["decision_regle"], x["blocage_autocop"]) == ("alerte", True)
    # /etat réanalyse la fiche puis relance les règles : le verrou doit tenir.
    ligne = assistant_ram.history(root, cfg=cfg())[0]
    assert (ligne["decision_regle"], ligne["blocage_autocop"], ligne["plateforme"]) == ("alerte", True, "leboncoin")
    assert ligne["localisation"] == "Évreux 27000"
    assert crm.lister_flux(root)[0]["decision"] not in ("autocop", "autobuy")


def test_jamais_d_auto_eligible(root):
    pilote.sauvegarder(root, dict(arme=True, confirme=True, budget_euros=200, plafond_euros="150.00", regles=[]))
    c = cfg(autocop=True, niches_actives=["ddr5"])
    chere = dict(fiche(), prix="90.00")
    x = importer(root, chere, c)
    assert x["motif"] == "Prix hors budget" and "auto_eligible" not in x
    assert "auto_eligible" in importer(root, dict(chere, url=URL_VINTED), c)  # témoin


def test_moteur_refuse_le_mode_auto(root):
    c = cfg(niches_actives=["ddr5"], autocop=True)
    x = importer(root, dict(fiche(), note_vendeur=4.9, avis_vendeur=80), c)
    moteur = Achat(root, c)
    assert moteur.valid(x)
    moteur.mode_auto = True
    assert not moteur.valid(x)


def _veiller(root, donnees, monkeypatch, demandes=()):
    """Fait tourner discord_achat.watch avec pilote armé et règle correspondante."""
    monkeypatch.setattr(reglages, "relire", lambda c: True)
    pilote.sauvegarder(root, dict(
        arme=True, confirme=True, budget_euros=200, plafond_euros="100.00",
        regles=[pilote.analyser_reference("ddr5 ram 16go en dessous de 70€")],
    ))
    c = cfg(niches_actives=["ddr5"], autocop=True, proprietaire_id=11, mp_id=22)
    file = queue.Queue()
    for demande in demandes:
        file.put(demande)

    async def scenario():
        moteur = Achat(root, c)
        moteur.execute = AsyncMock(return_value="Simulation")
        moteur.panneaux = Obj(signaler=AsyncMock(), cop=None)
        moteur.trace = AsyncMock()
        canal = Obj(id=22, type=discord.ChannelType.private, recipient=Obj(id=11),
                    send=AsyncMock(return_value=Obj(id=77)))
        tache = asyncio.create_task(discord_achat.watch(
            Obj(wait_until_ready=AsyncMock()), moteur, time.time() - 1, canal, autobuy_queue=file))
        await asyncio.sleep(0.1)
        if donnees:
            await asyncio.to_thread(searcher.ingest, root, donnees, c)
        await asyncio.sleep(0.6)
        (root / "STOP").touch()
        await asyncio.wait_for(tache, 10)
        return moteur, canal

    return asyncio.run(scenario())


FIABLE = dict(vendeur="alice", note_vendeur=4.9, avis_vendeur=80)


def test_watch_alerte_sans_bouton_et_sans_achat(root, monkeypatch):
    moteur, canal = _veiller(root, dict(fiche(), **FIABLE), monkeypatch)
    moteur.execute.assert_not_called()
    assert canal.send.await_count == 2  # message de démarrage, puis l'alerte
    envoi = canal.send.await_args_list[1].kwargs
    assert "view" not in envoi
    carte = envoi["embed"]
    assert carte.url == URL and "Leboncoin" in carte.title
    assert "Achat manuel — Leboncoin" in carte.description and URL in carte.description
    assert "AUTOBUY" not in carte.title + carte.description


def test_watch_vinted_temoin_garde_bouton_et_autocop(root, monkeypatch):
    moteur, canal = _veiller(root, dict(fiche(), url=URL_VINTED, **FIABLE), monkeypatch)
    moteur.execute.assert_awaited()
    envoi = canal.send.await_args_list[1].kwargs
    assert [b.label for b in envoi["view"].children] == ["AUTOBUY · simulation"]


def test_file_crm_refusee_hors_vinted(root, monkeypatch):
    menteuse = dict(id=1, titre="x", prix=4000, plateforme="vinted")
    moteur, _ = _veiller(root, None, monkeypatch, [
        dict(menteuse, url=URL), dict(menteuse), dict(menteuse, url="https://www.vinted.fr@leboncoin.fr/ad/x/1"),
    ])
    moteur.execute.assert_not_called()


def test_file_crm_vinted_temoin(root, monkeypatch):
    moteur, _ = _veiller(root, None, monkeypatch, [dict(id=1, titre="x", prix=4000, url=URL_VINTED)])
    moteur.execute.assert_awaited_once()


@pytest.mark.parametrize("url", [URL, "https://www.vinted.fr@www.leboncoin.fr/ad/x/1"])
def test_autobuy_crm_refuse_leboncoin(root, url):
    file = queue.Queue()
    demande = dict(url=url, prix=40, confirme=True, plateforme="vinted")
    for simulation in (True, False):
        c = cfg(dry_run=simulation, autorisation_plateforme=True)
        assert flux_crm.traiter_autobuy(root, c, demande, autobuy_queue=file)[1] == 400
    assert file.empty()


def test_interface_autobuy_reserve_a_vinted():
    js = (searcher.ROOT / "static" / "app.js").read_text("utf-8")
    carte = js[js.index("function creerCarteFlux"):js.index("function majCompteurFlux")]
    vinted, leboncoin = carte.split("} else if (lienLeboncoin) {")
    assert "if (lienVinted) {" in vinted and "api/crm/autobuy" in vinted
    assert "autobuy'" not in leboncoin and "btnBuy" not in leboncoin


def test_alerte_article_avec_lien_leboncoin(root):
    (root / "articles_autop.json").write_text(
        json.dumps(articles_autop.analyser("ram ddr5 sous 60")), encoding="utf-8")
    canal = Obj(send=AsyncMock())
    panneau = articles_autop.Articles(Obj(root=root, owner=1), canal, lambda *_: True)
    assert asyncio.run(panneau.signaler(importer(root, fiche())))
    assert URL in canal.send.await_args.args[0]


@pytest.mark.parametrize("url", [
    "https://www.leboncoin.fr/recherche?text=ram", "https://img.leboncoin.fr/ad/informatique/1",
])
def test_alerte_article_gardee_si_lien_leboncoin_invalide(root, url):
    (root / "articles_autop.json").write_text(
        json.dumps(articles_autop.analyser("ram ddr5 sous 60")), encoding="utf-8")
    canal = Obj(send=AsyncMock())
    panneau = articles_autop.Articles(Obj(root=root, owner=1), canal, lambda *_: True)
    assert asyncio.run(panneau.signaler(dict(importer(root, fiche()), url=url)))
    canal.send.assert_awaited_once()
    texte = canal.send.await_args.args[0]
    assert "40.00 €" in texte and "leboncoin" not in texte


def test_radar_ignore_leboncoin(root):
    importer(root, fiche())
    # Flux CRM sans fiche Vinted : le repli sur events ne doit pas les ramener.
    assert radar_tendances.charger_observations_crm(root) == []
    importer(root, dict(fiche(), url=URL_VINTED))
    importer(root, fiche(ad_iphone()))
    lire = radar_tendances.charger_observations_crm
    assert [r["url"] for r in lire(root)] == [URL_VINTED]
    assert [r["url"] for r in lire(root, limite=1)] == [URL_VINTED]
    with crm.database(root) as db:
        db.execute("DELETE FROM flux_annonces")
    assert [r["url"] for r in lire(root, limite=1)] == [URL_VINTED]  # repli events


def test_simulateur_ignore_leboncoin(root):
    lire = simulateur_croissance.charger_annonces_recentes
    importer(root, fiche())
    # events sans fiche Vinted : le repli sur le flux CRM ne doit pas les ramener.
    assert lire(root) == []
    importer(root, dict(fiche(), url=URL_VINTED))
    importer(root, fiche(ad_iphone()))
    assert [r["url"] for r in lire(root, limite=1)] == [URL_VINTED]
    with searcher.database(root) as db:
        db.execute("DELETE FROM events")
    assert [r["url"] for r in lire(root, limite=1)] == [URL_VINTED]  # repli flux CRM


def test_argus_et_bilan_ignorent_leboncoin(root):
    importer(root, fiche())
    assert argus_vinted._lire_flux(root, 50) == []
    x = importer(root, dict(fiche(), url=URL_VINTED))
    assert [r["url"] for r in argus_vinted._lire_flux(root, 50)] == [URL_VINTED]
    sain = dict(titre="RAM", blocage_autocop=True, **FIABLE)
    assert rapport_nuit._bloque_vendeur(dict(sain, url=URL_VINTED))
    assert not rapport_nuit._bloque_vendeur(dict(sain, url=URL, plateforme="leboncoin"))
    assert x["url"] == URL_VINTED


# ------------------------------------------------------------------ Recherche et débit


def test_requetes_des_niches_actives_seulement():
    # Leboncoin : uniquement les iPhone écran cassé 12–14 Pro Max, sans le 12 mini, quelle que soit la niche.
    assert L.recherches(cfg(niches_actives=["ddr5"])) == L.recherches(cfg())
    toutes = L.recherches(cfg())
    assert len(toutes) == 11 and all(n == "iphone" and q.endswith(" écran cassé") for n, q in toutes)
    assert not any("12 mini" in q for _, q in toutes)
    url = L.url_recherche(cfg(plafond_euros="50.00"), "ddr5", "ram ddr5")
    assert url == "https://www.leboncoin.fr/recherche?text=ram+ddr5&price=10-50&sort=time&order=desc"


def test_chaque_niche_cherchee_a_un_prix_minimum():
    # Une niche sans prix minimum arrêterait le chercheur sur une KeyError.
    assert set(L.REQUETES) == set(L.PRIX_MIN_EUROS)


def test_recherche_ddr4_seulement_si_active():
    assert "ddr4" not in {n for n, _ in L.recherches(cfg())}
    seule = L.recherches(cfg(niches_actives=["ddr4"]))
    assert seule and all(n == "iphone" for n, _ in seule)
    toutes = L.recherches(cfg(niches_actives=["ddr5", "ddr4", "iphone"]))
    # iPhone actif : uniquement les recherches « écran cassé », sans DDR.
    assert {n for n, _ in toutes} == {"iphone"}
    assert toutes and all("écran cassé" in q for _, q in toutes)
    assert any(q.startswith("iphone 14 pro max") for _, q in toutes)
    url = L.url_recherche(cfg(plafond_euros="50.00"), "ddr4", "ddr4 sodimm")
    assert url == "https://www.leboncoin.fr/recherche?text=ddr4+sodimm&price=10-50&sort=time&order=desc"
    # Plafond sous le prix minimum : la fourchette reste valide.
    assert "price=5-5&" in L.url_recherche(cfg(plafond_euros="5.00"), "ddr4", "ram ddr4")


def test_annonce_ddr4_deposee_sans_achat_automatique(root):
    config = cfg(niches_actives=["ddr4"], format_ram="tous", capacites=[16, 32])
    p = FaussePage((200, page(ad(subject="RAM DDR4 16 Go SO-DIMM", price=[25], price_cents=2500))))
    code, _ = L.une_fois(root, config, p.ouvrir)
    assert code == L.CODE_OK and "iphone" in p.demandes[0]
    # Une fiche DDR4 déposée (import manuel) reste traitée comme DDR4.
    L.importer_fichier(root, _page_ddr4(root))
    x = importer(root, entrees(root)[0], config)
    assert x["niche"] == "ddr4" and x["plateforme"] == "leboncoin"
    assert not x["motif"] and x["blocage_autocop"] is True


def test_debit_poli():
    jour = [L.intervalle(15.0) for _ in range(200)]
    nuit = [L.intervalle(3.0) for _ in range(200)]
    assert 180 <= min(jour) and max(jour) <= 300 and len(set(jour)) > 100
    assert 180 <= min(nuit) and max(nuit) <= 300


@pytest.mark.parametrize("valeur, attendu", [
    ("120", 120), ("9999999", 86400), ("", 0), (None, 0), ("bientôt", 0), ("-5", 0), ("²", 0),
    ("Thu, 01 Jan 1970 00:10:00 GMT", 600),
])
def test_retry_after(valeur, attendu):
    assert L.lire_retry_after(valeur, maintenant=0) == attendu


# ------------------------------------------------------------------ Refus anti-bot


def test_passe_reussie_note_la_sante(root):
    p = FaussePage((200, page(ad(), tete=SCRIPT_DATADOME)))
    code, message = L.une_fois(root, cfg(), p.ouvrir)
    assert code == L.CODE_OK and "1 fiche" in message
    assert len(p.demandes) == 1 and len(entrees(root)) == 1
    sante = crm.lire_sante(root)["leboncoin"]
    assert sante["statut"] == "ok" and "1 annonce(s) lue(s), 1 dépôt(s)" in sante["detail"]
    # Relancé aussitôt : le débit minimal est tenu, sans aucun accès.
    code, message = L.une_fois(root, cfg(), p.ouvrir)
    assert code == L.CODE_PAUSE and "Trop tôt" in message and len(p.demandes) == 1


# Réponse /recherche observée en lecture seule, réduite aux marqueurs publics.
# Aucun identifiant de vérification ni cookie conservé.
REFUS_REEL = (
    403,
    "<title>leboncoin.fr</title><p>Please enable JS and disable any ad blocker</p>"
    "<script>var dd={'host':'captcha-delivery.com'}</script>",
    {"content-type": "text/html;charset=utf-8"},
)


@pytest.mark.parametrize("reponse, verification", [
    (REFUS_REEL, True),
    ((403, "Forbidden", {"retry-after": "7200"}), False),
])
def test_diagnostic_403_et_import_manuel_crm(root, reponse, verification):
    p = FaussePage(reponse)
    assert L.une_fois(root, cfg(), p.ouvrir)[0] == L.CODE_PAUSE
    assert len(p.demandes) == 1
    for detail in (crm.lire_sante(root)["leboncoin"]["detail"],
                   crm.lister_alertes(root)[0]["texte"]):
        assert "HTTP 403" in detail and "accès refusé" in detail
        assert ("anti-bot" in detail) == verification
        assert "python leboncoin_searcher.py --fichier page.html" in detail
    if not verification:
        assert L.attente_due(root) > 7100


@pytest.mark.parametrize("reponse, options, motif", [
    ((403, PAGE_BLOCAGE), {}, "HTTP 403"),
    ((429, ""), {}, "HTTP 429"),
    ((200, PAGE_BLOCAGE), {}, "anti-bot"),
    ((200, page(ad())), dict(captcha=True), "CAPTCHA"),
    ((200, page(ad())), dict(arrivee="https://auth.leboncoin.fr/login"), "redirection"),
    ((200, "<html></html>"), {}, "introuvables"),
])
def test_refus_met_en_pause_sans_insister(root, reponse, options, motif):
    p = FaussePage(reponse, **options)
    code, _ = L.une_fois(root, cfg(), p.ouvrir)
    assert code == L.CODE_PAUSE and len(p.demandes) == 1 and not entrees(root)
    sante = crm.lire_sante(root)["leboncoin"]
    assert sante["statut"] == "ko" and motif in sante["detail"]
    assert "leboncoin" in crm.lister_alertes(root)[0]["composant"]
    if motif in ("HTTP 403", "anti-bot", "CAPTCHA"):
        assert (root / "alertes_vinted.jsonl").exists()  # Discord prévenu : validation requise
    else:
        assert not (root / "alertes_vinted.jsonl").exists()
    # La pause est en base : un nouveau lancement ne lit rien.
    assert L.attente_due(root) > 14 * 60
    assert L.une_fois(root, cfg(), p.ouvrir)[0] == L.CODE_PAUSE and len(p.demandes) == 1


def test_retry_after_prolonge_la_pause(root):
    p = FaussePage((429, "", {"retry-after": "7200"}))
    L.une_fois(root, cfg(), p.ouvrir)
    assert L.attente_due(root) > 7100


def test_trois_refus_arretent_jusqu_a_reprise_humaine(root, capsys):
    p = FaussePage(*[(429, "")] * 3, (200, page(ad())))
    attentes = []
    for _ in range(3):
        L.maj_etat(root, reprise_ts=0, dernier_appel_ts=0)
        L.une_fois(root, cfg(), p.ouvrir)
        attentes.append(L.attente_due(root))
    assert attentes[0] < attentes[1] < attentes[2]
    L.maj_etat(root, reprise_ts=time.time() + 500, dernier_appel_ts=0)
    assert "--reprendre" in L.une_fois(root, cfg(), p.ouvrir)[1]
    assert "reprise manuelle" in crm.lire_sante(root)["leboncoin"]["detail"]
    # --reprendre lève l'arrêt, jamais la pause en cours.
    assert L.main(["--reprendre", "--root", str(root)]) == L.CODE_OK
    assert "Trop tôt" in L.une_fois(root, cfg(), p.ouvrir)[1] and len(p.demandes) == 3
    L.maj_etat(root, reprise_ts=0)
    assert L.une_fois(root, cfg(), p.ouvrir)[0] == L.CODE_OK
    assert L.lire_etat(root)["refus"] == 0


def test_panne_reseau_est_ko_sans_compter_comme_refus(root):
    p = FaussePage(TimeoutError("30 s"))
    assert L.une_fois(root, cfg(), p.ouvrir)[0] == L.CODE_ERREUR
    assert crm.lire_sante(root)["leboncoin"]["statut"] == "ko"
    assert L.lire_etat(root)["refus"] == 0


# ------------------------------------------------------------------ Activation, boucle, santé


def test_desactive_par_defaut(root, monkeypatch):
    assert searcher.config()["leboncoin_actif"] is False
    monkeypatch.setattr(L, "ouvrir_navigateur", lambda: pytest.fail("navigateur ouvert"))
    for action in ("--once", "--loop"):
        assert L.main([action, "--root", str(root)]) == L.CODE_DESACTIVE
    assert list(root.iterdir()) == []


@pytest.mark.parametrize("valeur", ['"true"', "1"])
def test_reglage_strictement_booleen(tmp_path, monkeypatch, valeur):
    texte = (searcher.ROOT / "config.toml").read_text("utf-8")
    monkeypatch.setattr(searcher, "ROOT", tmp_path)
    fichier = tmp_path / "config.toml"
    fichier.write_text(texte.replace("leboncoin_actif = false", f"leboncoin_actif = {valeur}"), "utf-8")
    with pytest.raises(ValueError):
        searcher.config()
    # Un config.toml d'avant cette version reste valide, et désactivé.
    fichier.write_text(texte.replace("leboncoin_actif = false", ""), "utf-8")
    assert searcher.config()["leboncoin_actif"] is False


def test_aucun_demarrage_automatique():
    for module in ("searcher", "discord_achat", "connecter", "assistant_ram", "service_panneaux"):
        assert "leboncoin_searcher" not in (searcher.ROOT / f"{module}.py").read_text("utf-8")


def test_boucle_pause_reprise_et_stop(root, monkeypatch):
    p = FaussePage(*[(200, page(ad(i, 5))) for i in range(1, 5)])
    monkeypatch.setattr(L, "attente_due", lambda *_: 0.0)
    monkeypatch.setattr(L, "intervalle", lambda: 0.05)
    statuts = []
    noter = L.noter_sante
    monkeypatch.setattr(L, "noter_sante", lambda r, s, d: (statuts.append(s), noter(r, s, d)))
    (root / "PAUSE").touch()

    def dormir(_):
        if statuts and statuts[-1] == "pause":
            assert not p.demandes  # aucune lecture pendant la pause
            (root / "PAUSE").unlink(missing_ok=True)
            monkeypatch.setattr(L.time, "monotonic", lambda t=time.monotonic: t() + 100)
        if len(p.demandes) >= 2:
            (root / "STOP").touch()

    code, message = L.boucle(root, cfg(), p.ouvrir, dormir, charger=cfg)
    assert code == L.CODE_OK and "STOP" in message
    assert 2 <= len(p.demandes) <= 4
    assert statuts[0] == "pause" and "ok" in statuts and statuts[-1] == "ko"
    assert set(statuts) <= {"ok", "ko", "pause"}


def test_boucle_s_arrete_si_desactivee_ou_refusee_trois_fois(root, monkeypatch):
    p = FaussePage(*[(403, "")] * 5)
    monkeypatch.setattr(L, "attente_due", lambda *_: 0.0)

    def dormir(_):
        # Un 403 exige une validation manuelle : la boucle attend sans relire.
        if L.lire_etat(root)["validation_requise"]:
            (root / "STOP").touch()

    assert L.boucle(root, cfg(), p.ouvrir, dormir, charger=cfg)[0] == L.CODE_OK
    assert len(p.demandes) == 2  # 1 lecture refusée + 1 ouverture de la fenêtre de validation
    assert "price=" not in p.demandes[1]
    assert L.lire_etat(root)["validation_requise"] == 1
    assert "validation requise" in crm.lire_sante(root)["leboncoin"]["detail"]
    (root / "STOP").unlink()
    L.maj_etat(root, arret=0, validation_requise=0)
    inactif = dict(cfg(), leboncoin_actif=False)
    assert L.boucle(root, cfg(), p.ouvrir, charger=lambda: inactif)[0] == L.CODE_DESACTIVE
    assert len(p.demandes) == 2  # désactivé : aucune lecture


def test_un_seul_chercheur_a_la_fois(root):
    with L.verrou(root):
        with pytest.raises(L.DejaLance):
            with L.verrou(root):
                pass
    with L.verrou(root):
        pass


def test_sante_visible_seulement_si_utile(root):
    assert "leboncoin" not in crm.sante_composants(root)
    assert "leboncoin" not in crm.overview(root, searcher.config())["sante"]
    assert crm.overview(root, cfg())["sante"]["leboncoin"]["statut"] == "ko"
    for statut in ("ok", "pause"):
        L.noter_sante(root, statut, "x")
        assert crm.sante_composants(root)["leboncoin"]["statut"] == statut
        with crm.database(root) as db:
            db.execute("UPDATE sante SET heartbeat=heartbeat-600 WHERE composant='leboncoin'")
        assert crm.sante_composants(root)["leboncoin"]["statut"] == "ko"
    with pytest.raises(ValueError):
        L.noter_sante(root, "inconnu", "")


def test_profil_edge_dedie(tmp_path, monkeypatch):
    import edge_projet

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(edge_projet, "PROFIL", str(tmp_path / "Resell-Autobuy" / "Edge"))
    assert L.verifier_isolation().name == "Edge-Leboncoin"
    for mauvais in ("Edge", "Edge-Recherche", "Edge/sous-dossier", ""):
        with pytest.raises(RuntimeError):
            L.verifier_isolation(tmp_path / "Resell-Autobuy" / mauvais)


@pytest.mark.skipif(os.name != "nt" and not shutil.which("microsoft-edge"), reason="Edge absent")
def test_edge_reel_sur_page_locale(tmp_path, root, monkeypatch):
    """Vrai Edge, hors ligne : la page de recherche est servie par le test."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    demandes = []

    def servir(route):
        demandes.append(route.request.url)
        if "/recherche?" in route.request.url:
            return route.fulfill(content_type="text/html; charset=utf-8", body=page(ad()))
        return route.abort()

    @contextmanager
    def ouvrir():
        with L.ouvrir_navigateur() as p:
            p.context.set_offline(True)
            p.context.route("**/*", servir)
            yield p

    code, message = L.une_fois(root, cfg(), ouvrir)
    assert code == L.CODE_OK, message
    assert entrees(root)[0]["localisation"] == "Évreux 27000"
    assert sum("/recherche?" in u for u in demandes) == 1
    assert (tmp_path / "Resell-Autobuy" / "Edge-Leboncoin").is_dir()

# ------------------------------------------------------------------ Session validée (LBC-03)


class PageValidation(FaussePage):
    def __init__(self, html, fermee_apres=None):
        super().__init__()
        self.html = html
        self.url = "https://www.leboncoin.fr/recherche?text=iphone"
        self.fermee_apres = fermee_apres
        self.lectures = 0

    def goto(self, url, **_):
        self.demandes.append(url)
        return FausseReponse(200)

    def is_closed(self):
        self.lectures += 1
        return self.fermee_apres is not None and self.lectures > self.fermee_apres

    @contextmanager
    def ouvrir(self):
        yield self


def _alertes(root):
    chemin = root / "alertes_vinted.jsonl"
    if not chemin.is_file():
        return []
    return [json.loads(l) for l in chemin.read_text(encoding="utf-8").splitlines() if l.strip()]


def test_403_exige_validation_et_previent_discord_une_fois(root):
    p = FaussePage((403, ""), (200, page(ad())))
    code, message = L.une_fois(root, cfg(), p.ouvrir)
    assert code == L.CODE_PAUSE
    etat = L.lire_etat(root)
    assert etat["validation_requise"] == 1 and etat["arret"] == 1
    assert "validation requise" in crm.lire_sante(root)["leboncoin"]["detail"]
    alertes = _alertes(root)
    assert len(alertes) == 1 and "validation requise" in alertes[0]["texte"]
    # Rien ne reprend avant une nouvelle validation, même si la pause est écoulée.
    L.maj_etat(root, reprise_ts=0, dernier_appel_ts=0)
    code, message = L.une_fois(root, cfg(), p.ouvrir)
    assert code == L.CODE_PAUSE and "Validation requise" in message
    assert len(p.demandes) == 1
    assert L.main(["--reprendre", "--root", str(root)]) == L.CODE_PAUSE
    assert L.lire_etat(root)["validation_requise"] == 1
    assert len(_alertes(root)) == 1


def test_captcha_affiche_exige_validation(root):
    p = FaussePage((200, page(ad())), captcha=True)
    L.une_fois(root, cfg(), p.ouvrir)
    assert L.lire_etat(root)["validation_requise"] == 1


def test_validation_manuelle_relance_la_collecte(root):
    L.une_fois(root, cfg(), FaussePage((403, "")).ouvrir)
    assert L.lire_etat(root)["validation_requise"] == 1
    assert L.lire_etat(root)["derniere_validation_ts"] is None
    fermee = PageValidation("<html>Please enable JS and disable any ad blocker</html>", fermee_apres=2)
    assert L.valider_session(root, fermee.ouvrir, dormir=lambda _: None) == L.CODE_PAUSE
    assert L.lire_etat(root)["validation_requise"] == 1
    assert L.lire_etat(root)["derniere_validation_ts"] is None
    ok = PageValidation(page(ad_iphone()))
    assert L.valider_session(root, ok.ouvrir, dormir=lambda _: None) == L.CODE_OK
    etat = L.lire_etat(root)
    assert etat["derniere_validation_ts"] > 0
    assert etat["validation_requise"] == 0 and etat["arret"] == 0
    L.maj_etat(root, dernier_appel_ts=0)
    suite = FaussePage((200, page(ad_iphone())))
    assert L.une_fois(root, cfg(), suite.ouvrir)[0] == L.CODE_OK
    assert "iphone" in suite.demandes[0]


def test_quota_horaire(root):
    maintenant = time.time()
    for i in range(L.MAX_PAGES_HEURE):
        L.noter_acces(root, maintenant - 100 - i)
    assert L.attente_quota(root, maintenant) > 3000
    assert L.attente_due(root, maintenant) > 3000
    assert L.attente_quota(root, maintenant + 3600) == 0


# ------------------------------------------------------------------ Accès restreint (sonde 2 h)


RESTREINT = "<html><body><h1>Accès temporairement restreint</h1></body></html>"


def test_acces_restreint_ne_demande_pas_de_validation(root):
    p = FaussePage((403, RESTREINT))
    with pytest.raises(L.AccesRestreint):
        L.passe(root, cfg(), p)
    etat = L.lire_etat(root)
    assert etat["restreint"] == 1
    assert etat["validation_requise"] == 0
    assert etat["prochaine_sonde_ts"] > time.time() + 3600
    assert not (root / "alertes_vinted.jsonl").exists()
    assert L.etat_crm(root, cfg())["statut"] == "restreint"


def test_ancien_motif_restreint_attend_la_sonde(root):
    L.maj_etat(root, motif="acces restreint - pause 6h", reprise_ts=time.time() + 6 * 3600)
    etat = L.lire_etat(root)
    assert etat["restreint"] == 1
    # Première sonde 2 h après le blocage, pas tout de suite.
    assert time.time() + 3600 < etat["prochaine_sonde_ts"] < time.time() + 3 * 3600


def test_sonde_restreint_une_fois_puis_attend(root, monkeypatch):
    L.maj_etat(root, restreint=1, motif="accès restreint", prochaine_sonde_ts=time.time() - 1,
               validation_requise=0, arret=0)
    p = FaussePage((403, RESTREINT), (403, RESTREINT))
    vus = []

    def dormir(_):
        vus.append(len(p.demandes))
        if len(p.demandes) >= 1 and len(vus) >= 2:
            (root / "STOP").touch()

    code, _ = L.boucle(root, cfg(), p.ouvrir, dormir, charger=cfg)
    assert code == L.CODE_OK
    assert len(p.demandes) == 1
    etat = L.lire_etat(root)
    assert etat["restreint"] == 1 and etat["validation_requise"] == 0
    assert etat["prochaine_sonde_ts"] > time.time() + 3600


def test_sonde_ok_reprend_en_mode_lent(root):
    L.maj_etat(root, restreint=1, motif="accès restreint", prochaine_sonde_ts=time.time() - 1)
    p = FaussePage((200, page(ad())))
    L.passe(root, cfg(), p)
    etat = L.lire_etat(root)
    assert etat["restreint"] == 0 and etat["motif"] == ""


def test_sonde_captcha_passe_en_validation(root):
    L.maj_etat(root, restreint=1, motif="accès restreint", prochaine_sonde_ts=time.time() - 1)
    p = FaussePage((200, "<html>captcha</html>"), captcha=True)
    with pytest.raises(L.RefusLeboncoin):
        L.passe(root, cfg(), p)
    etat = L.lire_etat(root)
    assert etat["validation_requise"] == 1


def test_mode_lent_configurable():
    cfg_lent = cfg(leboncoin_lent_min_s=240, leboncoin_lent_max_s=360)
    valeurs = [L.intervalle(cfg=cfg_lent) for _ in range(50)]
    assert 240 <= min(valeurs) and max(valeurs) <= 360
    assert L.delai_sonde(cfg(leboncoin_sonde_restreint_s=10800)) == 10800
    assert L.delai_sonde({}) == 7200


def _page_ddr4(root):
    chemin = Path(root) / "ddr4.html"
    chemin.write_text(page(ad(id=987654, subject="RAM DDR4 16 Go SO-DIMM", price=[25], price_cents=2500)), encoding="utf-8")
    return chemin


def test_recherches_par_cycle_fenetre_glissante():
    c = cfg(leboncoin_recherches_par_cycle=4)
    premiers = [q for _, q in L.recherches(c, 0)]
    suivants = [q for _, q in L.recherches(c, 4)]
    assert len(premiers) == 4 and len(suivants) == 4 and not set(premiers) & set(suivants)
    vus = set()
    for r in range(0, 12, 4):
        vus |= {q for _, q in L.recherches(c, r)}
    assert len(vus) == 11


def test_captcha_resolu_sort_de_restreint(root):
    L.maj_etat(root, restreint=1, validation_requise=1, motif="CAPTCHA affiché")
    p = FaussePage((200, page(ad())))
    assert L._attendre_validation_humaine(root, lambda _: None, ouvrir=p.ouvrir) is True
    etat = L.lire_etat(root)
    assert etat["restreint"] == 0 and etat["validation_requise"] == 0
