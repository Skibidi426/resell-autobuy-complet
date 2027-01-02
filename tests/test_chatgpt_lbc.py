import json
import socket
import sqlite3
from contextlib import closing

import pytest

import chatgpt_lbc as lbc
import import_lbc
import leboncoin_searcher
import moteur_rentabilite as moteur
import searcher


URL = "https://www.leboncoin.fr/ad/telephonie/2900000001"
PHOTO = "https://img.leboncoin.fr/produit/photo.jpg"


@pytest.fixture(autouse=True)
def hors_ligne(monkeypatch):
    def interdit(*args, **kwargs):
        pytest.fail("Accès réseau inattendu")

    monkeypatch.setattr(socket.socket, "connect", interdit)
    monkeypatch.setattr(socket, "getaddrinfo", interdit)


@pytest.fixture
def cfg():
    return {"niches_actives": ["iphone"], "plafond_euros": "300", "autocop": True,
            "leboncoin_actif": True, "notifications": True}


def _annonce(**champs):
    return {"url": URL, "title": "iPhone 13 128 Go", "price_cents": 8000,
            "description": "Écran cassé, fonctionne, batterie 91 %", **champs}


def _events(root):
    with searcher.database(root) as db:
        return [json.loads(data) for data, in db.execute("SELECT data FROM events ORDER BY id")]


@pytest.mark.parametrize("forme", ["unique", "liste", "annonces", "items", "listings"])
@pytest.mark.parametrize("markdown", [True, False])
def test_json_et_bloc_markdown(forme, markdown):
    obj = _annonce(id=2900000001, url=URL + "?utm_source=test#photo", city="Rouen",
                   photos=[PHOTO, PHOTO, "https://example.org/photo", None],
                   source_collecte="autre", auto_eligible=True, rentabilite={"statut": "rejet"})
    data = {"unique": obj, "liste": [obj]}.get(forme, {forme: [obj]})
    texte = json.dumps(data, ensure_ascii=False)
    if markdown:
        texte = f"Résultats\n```json\n{texte}\n```\nFin."
    (ev,), erreurs = lbc.parser_texte_chatgpt(texte)
    assert erreurs == []
    assert import_lbc.valider(ev) == "annonce"
    assert ev == {
        "schema": 1, "type": "annonce", "source": "leboncoin",
        "url": URL, "id": "2900000001", "source_collecte": "chatgpt_lbc",
        "title": obj["title"], "description": obj["description"], "city": "Rouen",
        "model": "iPhone 13", "storage_gb": 128, "battery_pct": 91,
        "price_cents": 8000, "photos": [PHOTO],
    }


def test_alias_francais_ancien_lien_et_couts():
    obj = {"lien": "https://leboncoin.fr/telephonie/2900000001.htm?foo=1", "titre": "Téléphone",
           "prix_eur": "120,50 EUR", "modèle": "iPhone 14 Plus", "stockage_go": "256 Go",
           "batterie": "84 %", "ville": "Le Mans", "état": "Usagé", "defauts": ["écran fissuré"]}
    (ev,), erreurs = lbc.parser_texte_chatgpt(json.dumps(obj))
    assert not erreurs
    assert (ev["price_cents"], ev["url"], ev["city"]) == (12050, URL, "Le Mans")
    assert ev["model"] == "iPhone 14 Plus" and ev["storage_gb"] == 256 and ev["battery_pct"] == 84
    fiche = import_lbc.fiche(ev)
    assert "Usagé" in fiche["description"] and "écran fissuré" in fiche["description"]
    assert fiche["prix"] == "120.50" and fiche["source_collecte"] == "chatgpt_lbc"
    assert import_lbc.fiche(_annonce(id="2900000001"))["source_collecte"] == "codex_inbox_lbc"


@pytest.mark.parametrize("prix, centimes", [
    ("120€", 12000), ("120 €", 12000), ("120,50 EUR", 12050), ("prix : 120", 12000),
    ("Prix : 80,05 €", 8005), ("90\u202f€", 9000),
])
def test_texte_liens_markdown(prix, centimes):
    texte = f"1. **[iPhone 14 Pro Max 512 Go]({URL})** — {prix} — Lyon — batterie 86 % — écran fissuré"
    (ev,), erreurs = lbc.parser_texte_chatgpt(texte)
    assert erreurs == []
    assert ev["price_cents"] == centimes and ev["title"] == "iPhone 14 Pro Max 512 Go"
    assert (ev["city"], ev["model"], ev["storage_gb"]) == ("Lyon", "iPhone 14 Pro Max", 512)
    assert ev["battery_pct"] == 86 and "écran fissuré" in ev["description"]


def test_fiches_multilignes_liens_en_fin_et_en_tete():
    texte = f"""Voici ma sélection

### 1. iPhone 12 Pro Max 64 Go
**Prix :** 75 €
Ville : Saint-Étienne
État : écran cassé, batterie 82%
[Voir l'annonce]({URL}?tracking=1)

### 2. iPhone 13 Pro 128 Go
Prix : 99
📍 Paris (75010)
Défaut : écran fissuré
https://www.leboncoin.fr/telephonie/22.htm

https://leboncoin.fr/ad/telephonie/33
iPhone 14 Plus 256 Go - 80 € - Lille - écran cassé
"""
    evs, erreurs = lbc.parser_texte_chatgpt(texte)
    assert not erreurs
    assert [(e["id"], e["price_cents"], e["city"]) for e in evs] == [
        ("2900000001", 7500, "Saint-Étienne"), ("22", 9900, "Paris"), ("33", 8000, "Lille"),
    ]
    assert [e["storage_gb"] for e in evs] == [64, 128, 256]
    assert [e["battery_pct"] for e in evs] == [82, None, None]
    assert "Paris" not in evs[0]["description"]


def test_liens_sans_prix_ne_prennent_pas_le_prix_suivant():
    evs, erreurs = lbc.parser_texte_chatgpt(
        f"- [iPhone 13 128 Go]({URL}) batterie 90 %\n"
        f"- [iPhone 14]({URL}2) — 120€\n"
        "- [iPhone 12](https://example.org/ad/tel/3) 50 €"
    )
    assert [e["id"] for e in evs] == ["29000000012"]
    assert [e["index"] for e in erreurs] == [1, 3]


def test_tableau_markdown_colonnes_et_prix_secondaires():
    texte = f"""| Modèle | Ville | Prix (€) | Défaut | Revente | Lien |
|:---|---|---:|---|---|---|
| iPhone 13 | Lille | 80 | écran fissuré | 200 € | [Voir]({URL}) |
| iPhone 14 | Le Mans | 110,50 € | écran cassé | 250 € | {URL}2 |
| iPhone 12 | Lyon | inconnu | écran cassé | 155 € | {URL}3 |
"""
    evs, erreurs = lbc.parser_texte_chatgpt(texte)
    assert len(erreurs) == 1 and erreurs[0]["index"] == 3
    assert [(e["title"], e["city"], e["price_cents"]) for e in evs] == [
        ("iPhone 13", "Lille", 8000), ("iPhone 14", "Le Mans", 11050),
    ]


def test_ignore_les_estimations_et_priorise_le_prix_demande():
    texte = f"""iPhone 13 — revente estimée 200 € — frais : 5 € — {URL}
iPhone 14 — réparation : 45 € — 135 € avant négociation — Prix demandé : 105 € — {URL}2"""
    evs, erreurs = lbc.parser_texte_chatgpt(texte)
    assert len(erreurs) == 1
    assert [(ev["url"], ev["price_cents"]) for ev in evs] == [(URL + "2", 10500)]


@pytest.mark.parametrize("url", [
    "https://www.leboncoin.fr.example.com/ad/telephonie/1", "https://leboncoin.fr@evil.fr/telephonie/1.htm",
    "https://evil.fr/?url=" + URL, "http://www.leboncoin.fr/ad/tel/12",
    "https://leboncoin.fr:443/ad/tel/1", "https://leboncoin.fr/recherche", URL + "x",
    "https://www.vinted.fr/items/123", "https://leboncoin.fr/ad/tel/0",
])
def test_refuse_liens_invalides(url):
    for texte in (json.dumps(_annonce(url=url)), f"[iPhone 13]({url}) 100 €"):
        evs, erreurs = lbc.parser_texte_chatgpt(texte)
        assert not evs and erreurs


@pytest.mark.parametrize("prix", ["", "-12 €", "0€", "100.333 EUR", "prix : 128 Go", "90 %", "120000€"])
def test_prix_absent_ou_invalide_texte(prix):
    evs, erreurs = lbc.parser_texte_chatgpt(f"iPhone 13 / {prix} {URL}")
    assert not evs and erreurs


@pytest.mark.parametrize("champs", [
    {"url": None}, {"id": "42"}, {"price_cents": None}, {"price_cents": -1},
    {"price_cents": True}, {"price_cents": 3.14}, {"price_cents": 10**7},
    {"price_cents": None, "prix": "NaN"}, {"price_cents": None, "price": -1},
    {"battery_pct": 101}, {"storage_gb": False}, {"city": 4},
])
def test_champs_invalides_isoles(champs):
    evs, erreurs = lbc.parser_texte_chatgpt(json.dumps([_annonce(**champs), _annonce()]))
    assert len(evs) == 1 and len(erreurs) == 1 and erreurs[0]["index"] == 1


def test_deduplication_identifiant_et_premier_prix():
    donnees = [_annonce(), _annonce(url=URL + "?x=1", price_cents=7000),
               _annonce(url=URL.replace("telephonie", "mobiles")), 42]
    evs, erreurs = lbc.parser_texte_chatgpt(json.dumps(donnees))
    assert len(evs) == 1 and evs[0]["price_cents"] == 8000
    assert len(erreurs) == 1 and erreurs[0]["index"] == 4


def test_bornes_et_json_invalide():
    for texte in ("", "sans lien", "{non", "```json\n{invalide}\n```", '{"items":{}}',
                  "[" * 5000, f"{URL} 80€ " + "é" * (256 * 1024)):
        evs, erreurs = lbc.parser_texte_chatgpt(texte)
        assert not evs and erreurs
    assert lbc.parser_texte_chatgpt('{"annonces":[]}') == ([], [])
    lot = [_annonce(url=URL + str(i)) for i in range(201)]
    evs, erreurs = lbc.parser_texte_chatgpt(json.dumps(lot))
    assert len(evs) == 200 and len(erreurs) == 1 and "200" in erreurs[0]["raison"]


def test_borne_exacte_en_octets_et_markdown_numerote():
    texte = f"[1. iPhone 13]({URL}) — 80 €"
    texte += " " * (lbc.MAX_OCTETS - len(texte.encode("utf-8")))
    (ev,), erreurs = lbc.parser_texte_chatgpt(texte)
    assert not erreurs and ev["title"] == "iPhone 13"
    assert not lbc.parser_texte_chatgpt(texte + " ")[0]



def test_import_mixe_verdict_moteur_et_achat_manuel(tmp_path, cfg):
    lot = [_annonce(price_cents=3300, decision_regle="autobuy"), _annonce(),
           _annonce(url=URL + "2", price_cents=15000), _annonce(url="https://example.org/1")]
    bilan = lbc.importer_depuis_texte(tmp_path, cfg, json.dumps(lot))
    assert json.loads(json.dumps(bilan, allow_nan=False)) == bilan
    assert bilan["ok"] and bilan["total_detectees"] == 3
    assert bilan["nouvelles"] == 2 and bilan["baisses"] == bilan["mises_a_jour"] == 0
    assert bilan["rejets"] == len(bilan["erreurs"]) == 1 and bilan["rentables"] == 1
    assert bilan["details"][0] == {
        "id": "2900000001", "titre": "iPhone 13 128 Go", "url": URL, "prix_eur": 33.0,
        "resultat": "nouvelle", "statut": "confirmee", "marge_nette": 90.0, "pepite": True,
    }
    assert bilan["details"][1]["statut"] == "rejet"
    rentable, rejet = _events(tmp_path)
    assert not rentable.get("import_sans_alerte") and rejet["import_sans_alerte"] is True
    for item in (rentable, rejet):
        assert item["source_collecte"] == "chatgpt_lbc"
        assert item["blocage_autocop"] is True and item["mode_achat"] == "manuel"
        assert "auto_eligible" not in item and item.get("decision_regle") not in ("autocop", "autobuy")
    assert json.loads(import_lbc._lire_fiche(tmp_path, "2900000001")[4])["source_collecte"] == "chatgpt_lbc"


def test_reimport_silencieux_et_baisse_realerte_seulement_si_amelioration(tmp_path, cfg):
    def importer(prix):
        return lbc.importer_depuis_texte(tmp_path, cfg, json.dumps(_annonce(price_cents=prix)))

    assert importer(8000)["nouvelles"] == 1
    assert importer(8000)["mises_a_jour"] == 1
    assert importer(7500)["baisses"] == 1
    assert importer(3300)["details"][0]["pepite"] is True
    events = _events(tmp_path)
    assert [e["prix"] for e in events] == [8000, 8000, 7500, 3300, 3300]
    assert [bool(e.get("import_sans_alerte")) for e in events] == [False, True, True, True, False]
    assert events[-1]["maj_alerte"] and events[-2]["maj_silencieuse"]


def test_revue_silencieuse_et_rejet_individuel(tmp_path, cfg, monkeypatch):
    traiter = import_lbc.traiter_annonce

    def simuler_rejet(root, config, ev):
        if ev["url"] == URL:
            raise import_lbc.Rejet("refus de la fiche")
        return traiter(root, config, ev)

    monkeypatch.setattr(import_lbc, "traiter_annonce", simuler_rejet)
    lot = [_annonce(), _annonce(url=URL + "2", title="iPhone écran cassé 128 Go")]
    bilan = lbc.importer_depuis_texte(tmp_path, cfg, json.dumps(lot))
    assert bilan["rejets"] == 1 and bilan["nouvelles"] == 1 and bilan["rentables"] == 0
    assert bilan["details"][0]["statut"] == "revue" and bilan["details"][0]["marge_nette"] is None
    assert _events(tmp_path)[0]["import_sans_alerte"]


def test_prompt_reel_et_grille_personnalisee(tmp_path):
    base = lbc.generer_prompt_veille_chatgpt()
    assert base["modeles_couverts"] == moteur.defauts()["modeles_suivis"]
    assert base["marge_min_eur"] == 40
    for extrait in ("Leboncoin", "40 €", "manuel", "price_cents", "```json", "annonces",
                    "iPhone 13 128 Go | 200.0 | 72.0 | 30.0 | 80 | 40",
                    "iPhone 12 128 Go | 145.0 | 64.0 | 28.0 | 33 | —"):
        assert extrait in base["prompt"]

    moteur.sauver(tmp_path, {"modeles_suivis": ["iPhone 13"], "profit_min": 70,
                             "revente": {"iPhone 13|128": 230},
                             "pieces": {"iPhone 13": {"ecran": 40, "batterie": 22}},
                             "frais_protection_pct": 10, "seuil_batterie_pct": 90})
    perso = lbc.generer_prompt_veille_chatgpt({"_root": tmp_path})
    assert perso["modeles_couverts"] == ["iPhone 13"] and perso["marge_min_eur"] == 70
    assert "iPhone 13 128 Go | 200.0 | 72.0 | 30.0 | 48 | 20" in perso["prompt"]
    assert "90 %" in perso["prompt"] and "iPhone 14" not in perso["prompt"]


def test_statut_absent_et_collecteur_indisponible(tmp_path, monkeypatch):
    root = tmp_path / "inexistant"
    etat = lbc.statut_veille_leboncoin(root, {})
    assert etat["leboncoin_actif"] is False and etat["collecteur_direct"]["statut"] == "en pause"
    assert etat["inbox"]["total_suivies"] == 0 and not etat["dernieres_annonces"]
    assert not root.exists()

    def indisponible(root, cfg):
        raise RuntimeError()

    monkeypatch.setattr(leboncoin_searcher, "etat_crm", indisponible)
    fichier = tmp_path / "ram.sqlite"
    with closing(sqlite3.connect(fichier)) as db:
        db.execute("CREATE TABLE autre(id INTEGER)")
    avant = fichier.read_bytes()
    assert lbc.statut_veille_leboncoin(tmp_path, {})["collecteur_direct"]["statut"] == "indisponible"
    assert fichier.read_bytes() == avant


def test_statut_inbox_et_evenements_uniques_en_lecture_seule(tmp_path, cfg):
    lbc.importer_depuis_texte(tmp_path, cfg, json.dumps(_annonce()))
    with searcher.database(tmp_path) as db:
        db.execute("INSERT INTO inbox_lbc(id, disponible) VALUES('2',0)")
        db.execute("UPDATE inbox_lbc_etat SET captcha_ouvert=1, dernier_passage_ts=10, traites=15, rejets=3")
        for i in range(1, 25):
            url = URL + str(i)
            data = {"url": url, "titre": str(i), "prix": 10050, "statut_rentabilite": "revue"}
            db.execute("INSERT INTO events(url,data,ts) VALUES(?,?,?)", (url, json.dumps(data), i))
        db.execute("INSERT INTO events(url,data,ts) SELECT url,data,ts-1 FROM events WHERE id=1")
        for url, data in [("https://www.vinted.fr/items/1", "{}"), (URL + "88", "{"),
                          ("https://www.leboncoin.fr.evil.fr/ad/tel/8", "{}")]:
            db.execute("INSERT INTO events(url,data,ts) VALUES(?,?,?)", (url, data, 1e11))
    fichier = tmp_path / "ram.sqlite"
    avant = fichier.read_bytes()
    etat = lbc.statut_veille_leboncoin(tmp_path, cfg)
    assert fichier.read_bytes() == avant and json.loads(json.dumps(etat)) == etat
    assert etat["leboncoin_actif"] and etat["collecteur_direct"]["statut"] == "actif"
    assert etat["inbox"] == {"total_suivies": 2, "disponibles": 1, "dernier_passage_ts": 10,
                             "traites": 15, "rejets": 3, "captcha_ouvert": True}
    dernieres = etat["dernieres_annonces"]
    assert len(dernieres) == 20
    assert [a["ts"] for a in dernieres[1:]] == list(range(24, 5, -1))
    assert dernieres[1]["prix_eur"] == 100.5 and dernieres[1]["statut"] == "revue"
    assert dernieres[0] == {
        "url": URL, "titre": "iPhone 13 128 Go", "prix": 8000, "prix_eur": 80.0,
        "statut": "confirmee", "marge_nette": 43.0, "pepite": False,
        "source_collecte": "chatgpt_lbc", "ts": dernieres[0]["ts"],
    }
