"""Routes Leboncoin du CRM et alertes Discord associées (sans réseau)."""
from __future__ import annotations

import json
import sqlite3
import sys
import types
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

import embed_alerte_iphone
import routes_leboncoin
import serveur_crm

URL_LBC = "https://www.leboncoin.fr/ad/telephone/1234567890"
URL_VINTED = "https://www.vinted.fr/items/555001-iphone-13"


class FauxHandler:
    def __init__(self, root, cfg=None, command="GET"):
        self.server = SimpleNamespace(root=Path(root), cfg=dict(cfg or {}))
        self.command = command
        self.reponses = []

    def reply(self, obj, code=200, content_type=None, entetes=None):
        self.reponses.append((obj, code))

    def _qs(self):
        return {}

    @property
    def dernier(self):
        return self.reponses[-1]


def _sans_chatgpt_lbc(monkeypatch):
    monkeypatch.setitem(sys.modules, "chatgpt_lbc", None)


def _faux_module(monkeypatch, **fonctions):
    module = types.ModuleType("chatgpt_lbc")
    for nom, fonction in fonctions.items():
        setattr(module, nom, fonction)
    monkeypatch.setitem(sys.modules, "chatgpt_lbc", module)
    return module


def _annonce(url=URL_LBC, **valeurs):
    annonce = {
        "niche": "iphone",
        "titre": "iPhone 13 128 Go écran cassé",
        "description": "Écran cassé, fonctionne parfaitement.",
        "prix": 8000,
        "url": url,
        "vendeur": "Camille",
        "note_vendeur": 4.8,
        "avis_vendeur": 12,
        "photo": "https://img.leboncoin.fr/a.jpg" if "leboncoin" in url else "",
        "rentabilite": {
            "statut": "confirmee",
            "profit": 92.5,
            "revente": 220.0,
            "prix": 80.0,
            "frais": 5.0,
            "reparations": 42.0,
            "detail_pieces": [{"piece": "ecran", "cout": 42.0}],
            "pepite": True,
            "suspect": False,
            "modele": "iPhone 13",
            "stockage_go": 128,
            "motifs": ["bonne affaire confirmee"],
            "risques": [],
            "classification": {
                "pannes": ["ecran"],
                "batterie_pct": 88,
                "etat_cosmetique": "ecran casse",
                "stockage_go": 128,
            },
        },
    }
    annonce.update(valeurs)
    return annonce


# ---------------------------------------------------------------- GET routes


def test_statut_fallback_sans_chatgpt_lbc(tmp_path, monkeypatch):
    _sans_chatgpt_lbc(monkeypatch)
    handler = FauxHandler(tmp_path, {"leboncoin_actif": True})

    assert routes_leboncoin.gerer_get(handler, "/api/leboncoin/statut", tmp_path) is True
    payload, code = handler.dernier
    assert code == 200
    assert set(payload) == {
        "leboncoin_actif", "collecteur_direct", "inbox", "dernieres_annonces",
        "veille_active", "dernier_heartbeat", "redemarrages", "scraper_leboncoin",
    }
    assert payload["leboncoin_actif"] is True
    assert payload["collecteur_direct"] is True
    assert payload["dernieres_annonces"] == []
    assert isinstance(payload["inbox"], dict)
    json.dumps(payload, ensure_ascii=False)

    handler_inactif = FauxHandler(tmp_path, {"leboncoin_actif": False})
    routes_leboncoin.gerer_get(handler_inactif, "/api/leboncoin/statut", tmp_path)
    assert handler_inactif.dernier[0]["leboncoin_actif"] is False


def test_statut_fallback_lit_sqlite_proprement(tmp_path, monkeypatch):
    _sans_chatgpt_lbc(monkeypatch)
    with sqlite3.connect(tmp_path / "ram.sqlite") as db:
        db.execute("CREATE TABLE events(id INTEGER PRIMARY KEY, data TEXT)")
        db.execute(
            "INSERT INTO events(data) VALUES(?)",
            (json.dumps({"url": URL_LBC, "titre": "iPhone 13", "prix": 8000,
                         "plateforme": "leboncoin", "source_collecte": "chatgpt_lbc"}),
             ),
        )
        db.execute(
            "INSERT INTO events(data) VALUES(?)",
            (json.dumps({"url": URL_VINTED, "titre": "Vinted", "prix": 9000}),),
        )
        db.execute("CREATE TABLE inbox_lbc(id TEXT PRIMARY KEY)")
        db.execute("INSERT INTO inbox_lbc(id) VALUES('1')")
        db.execute(
            "CREATE TABLE inbox_lbc_etat("
            "id INTEGER PRIMARY KEY, captcha_ouvert INTEGER, dernier_passage_ts REAL, "
            "traites INTEGER, rejets INTEGER)"
        )
        db.execute("INSERT INTO inbox_lbc_etat VALUES(1, 1, 1234.5, 4, 2)")

    handler = FauxHandler(tmp_path, {"leboncoin_actif": True})
    routes_leboncoin.gerer_get(handler, "/api/leboncoin/statut", tmp_path)
    payload, code = handler.dernier
    assert code == 200
    assert len(payload["dernieres_annonces"]) == 1
    assert payload["dernieres_annonces"][0]["url"] == URL_LBC
    assert payload["dernieres_annonces"][0]["source_collecte"] == "chatgpt_lbc"
    assert payload["inbox"] == {
        "en_attente": 1,
        "traites": 4,
        "rejets": 2,
        "captcha_ouvert": True,
        "dernier_passage_ts": 1234.5,
    }


def test_prompt_fallback_sans_chatgpt_lbc(tmp_path, monkeypatch):
    _sans_chatgpt_lbc(monkeypatch)
    handler = FauxHandler(tmp_path, {"marge_min_eur": 55})

    assert routes_leboncoin.gerer_get(handler, "/api/leboncoin/prompt", tmp_path) is True
    payload, code = handler.dernier
    assert code == 200
    assert set(payload) == {"prompt", "marge_min_eur", "modeles_couverts"}
    assert payload["marge_min_eur"] == 55.0
    assert "iPhone 13 Pro" in payload["modeles_couverts"]
    assert "Leboncoin" in payload["prompt"]
    assert "55" in payload["prompt"]
    assert "achat automatique" in payload["prompt"].lower()
    json.dumps(payload, ensure_ascii=False)


def test_get_delegue_a_chatgpt_lbc(tmp_path, monkeypatch):
    appels = []

    def statut(racine, cfg):
        appels.append(("statut", Path(racine), dict(cfg)))
        return {"ok": "statut"}

    def prompt(cfg):
        appels.append(("prompt", dict(cfg)))
        return {"ok": "prompt"}

    _faux_module(
        monkeypatch,
        statut_veille_leboncoin=statut,
        generer_prompt_veille_chatgpt=prompt,
    )
    handler = FauxHandler(tmp_path, {"leboncoin_actif": True, "marge_min_eur": 40})

    assert routes_leboncoin.gerer_get(handler, "/api/leboncoin/statut", tmp_path)
    payload_s, code_s = handler.dernier
    assert code_s == 200
    assert payload_s["ok"] == "statut"
    assert payload_s["veille_active"] is False
    assert payload_s["dernier_heartbeat"] is None
    assert payload_s["redemarrages"] == 0
    assert isinstance(payload_s["scraper_leboncoin"], dict)
    assert routes_leboncoin.gerer_get(handler, "/api/leboncoin/prompt", tmp_path)
    assert handler.dernier == ({"ok": "prompt"}, 200)
    assert appels == [
        ("statut", tmp_path, {"leboncoin_actif": True, "marge_min_eur": 40}),
        ("prompt", {"leboncoin_actif": True, "marge_min_eur": 40, "_root": tmp_path}),
    ]


def test_get_inconnu_et_routes_existantes_non_interceptees(tmp_path, monkeypatch):
    _sans_chatgpt_lbc(monkeypatch)
    handler = FauxHandler(tmp_path, {"leboncoin_actif": False, "plafond_euros": 50, "niches_actives": ["iphone"]})
    for chemin in (
        "/api/leboncoin/etat",
        "/api/leboncoin/validation",
        "/api/leboncoin/inconnu",
        "/api/autre",
    ):
        assert routes_leboncoin.gerer_get(handler, chemin, tmp_path) is False
    assert handler.reponses == []


# ---------------------------------------------------------------- POST routes


def test_import_texte_et_annonces(tmp_path, monkeypatch):
    appels = []

    def importer(racine, cfg, texte):
        appels.append((Path(racine), dict(cfg), texte))
        return {"ok": True, "texte": texte}

    _faux_module(monkeypatch, importer_depuis_texte=importer)
    cfg = {"leboncoin_actif": True}
    handler = FauxHandler(tmp_path, cfg, command="POST")

    assert routes_leboncoin.gerer_post(
        handler, "/api/leboncoin/import", {"texte": " iPhone 13 écran cassé "}, tmp_path
    )
    payload, code = handler.dernier
    assert code == 200 and payload["texte"] == " iPhone 13 écran cassé "
    assert appels[-1] == (tmp_path, cfg, " iPhone 13 écran cassé ")

    annonces = [{"titre": "iPhone 13", "prix": 80, "url": URL_LBC}]
    assert routes_leboncoin.gerer_post(
        handler, "/api/leboncoin/import", {"annonces": annonces}, tmp_path
    )
    payload, code = handler.dernier
    assert code == 200
    assert json.loads(payload["texte"]) == annonces
    assert "iPhone 13" in payload["texte"]


@pytest.mark.parametrize("corps", [
    {"texte": ""},
    {"texte": "   \n"},
    {"texte": 42},
    {"annonces": []},
    {"annonces": {"pas": "une liste"}},
    {"annonces": "x"},
    {},
    None,
    "pas un objet",
    ["liste"],
])
def test_import_invalide_renvoie_400(tmp_path, monkeypatch, corps):
    appels = []

    def importer(*args):
        appels.append(args)
        return {"ok": True}

    _faux_module(monkeypatch, importer_depuis_texte=importer)
    handler = FauxHandler(tmp_path, {"leboncoin_actif": True}, command="POST")
    assert routes_leboncoin.gerer_post(handler, "/api/leboncoin/import", corps, tmp_path)
    payload, code = handler.dernier
    assert code == 400 and "error" in payload
    assert appels == []


def test_import_taille_limite_512_ko(tmp_path, monkeypatch):
    _faux_module(monkeypatch, importer_depuis_texte=lambda *_: {"ok": True})
    handler = FauxHandler(tmp_path, {}, command="POST")
    limite = routes_leboncoin.MAX_IMPORT_OCTETS
    assert limite == 512 * 1024

    routes_leboncoin.gerer_post(
        handler, "/api/leboncoin/import", {"texte": "a" * limite}, tmp_path
    )
    assert handler.dernier[1] == 200

    routes_leboncoin.gerer_post(
        handler, "/api/leboncoin/import", {"texte": "a" * (limite + 1)}, tmp_path
    )
    assert handler.dernier[1] == 400
    # Les caractères multi-octets comptent en octets UTF-8.
    routes_leboncoin.gerer_post(
        handler, "/api/leboncoin/import", {"texte": "é" * (limite // 2 + 1)}, tmp_path
    )
    assert handler.dernier[1] == 400


def test_import_sans_module_renvoie_503_propre(tmp_path, monkeypatch):
    _sans_chatgpt_lbc(monkeypatch)
    handler = FauxHandler(tmp_path, {}, command="POST")
    assert routes_leboncoin.gerer_post(
        handler, "/api/leboncoin/import", {"texte": "iPhone 13"}, tmp_path
    )
    payload, code = handler.dernier
    assert code == 503 and "error" in payload


def test_apercu_embed_retourne_le_dict_discord(tmp_path, monkeypatch):
    _sans_chatgpt_lbc(monkeypatch)
    handler = FauxHandler(tmp_path, {}, command="POST")
    annonce = _annonce()

    assert routes_leboncoin.gerer_post(
        handler, "/api/leboncoin/apercu-embed", annonce, tmp_path
    )
    payload, code = handler.dernier
    assert code == 200
    assert isinstance(payload, dict)
    assert payload["url"] == URL_LBC
    assert "Leboncoin · Achat manuel" in payload["description"]
    assert URL_LBC in payload["description"]
    assert any(f["name"] == "🔧 Coût réparation estimé" for f in payload["fields"])
    json.dumps(payload, ensure_ascii=False)

    # Variante enveloppée {annonce: {...}}.
    routes_leboncoin.gerer_post(
        handler, "/api/leboncoin/apercu-embed", {"annonce": annonce}, tmp_path
    )
    assert handler.dernier[1] == 200
    assert handler.dernier[0]["title"] == payload["title"]


def test_apercu_embed_accepte_dict_ou_objet_a_to_dict(tmp_path, monkeypatch):
    monkeypatch.setattr(
        embed_alerte_iphone,
        "embed",
        lambda annonce, racine=None: {"title": annonce.get("titre", "")},
    )
    handler = FauxHandler(tmp_path, {}, command="POST")
    routes_leboncoin.gerer_post(
        handler, "/api/leboncoin/apercu-embed", {"titre": "Test dict"}, tmp_path
    )
    assert handler.dernier == ({"title": "Test dict"}, 200)

    monkeypatch.setattr(
        embed_alerte_iphone,
        "embed",
        lambda annonce, racine=None: SimpleNamespace(to_dict=lambda: {"ok": True}),
    )
    routes_leboncoin.gerer_post(
        handler, "/api/leboncoin/apercu-embed", {"titre": "Test objet"}, tmp_path
    )
    assert handler.dernier == ({"ok": True}, 200)

    routes_leboncoin.gerer_post(handler, "/api/leboncoin/apercu-embed", [], tmp_path)
    assert handler.dernier[1] == 400


def test_post_inconnu_renvoie_false(tmp_path, monkeypatch):
    _sans_chatgpt_lbc(monkeypatch)
    handler = FauxHandler(tmp_path, {}, command="POST")
    for chemin in ("/api/leboncoin/etat", "/api/leboncoin/validation", "/api/leboncoin/x"):
        assert routes_leboncoin.gerer_post(handler, chemin, {}, tmp_path) is False
    assert handler.reponses == []


# ---------------------------------------------------------------- Hook serveur_crm


def test_hook_serveur_crm_get_et_post(tmp_path, monkeypatch):
    _sans_chatgpt_lbc(monkeypatch)
    handler = FauxHandler(tmp_path, {"leboncoin_actif": False, "plafond_euros": 50, "niches_actives": ["iphone"]})

    assert serveur_crm.routes_get(handler, "/api/leboncoin/statut") is True
    payload, code = handler.dernier
    assert code == 200 and "dernieres_annonces" in payload

    assert serveur_crm.routes_get(handler, "/api/leboncoin/prompt") is True
    assert handler.dernier[1] == 200 and "prompt" in handler.dernier[0]

    handler.command = "POST"
    assert serveur_crm.routes_post(
        handler, "/api/leboncoin/apercu-embed", _annonce()
    ) is True
    assert handler.dernier[1] == 200 and "title" in handler.dernier[0]


def test_routes_leboncoin_existantes_inchangees(tmp_path, monkeypatch):
    _sans_chatgpt_lbc(monkeypatch)
    monkeypatch.setattr(
        serveur_crm,
        "_validation_lbc",
        lambda server, lancer=False: {
            "validation_en_cours": bool(lancer),
            "code_validation": None if lancer else 0,
        },
    )
    handler = FauxHandler(tmp_path, {"leboncoin_actif": False, "plafond_euros": 50, "niches_actives": ["iphone"]})

    assert serveur_crm.routes_get(handler, "/api/leboncoin/etat") is True
    payload, code = handler.dernier
    assert code == 200
    assert "statut" in payload and "validation_en_cours" in payload
    assert "dernieres_annonces" not in payload

    handler.command = "POST"
    assert serveur_crm.routes_post(handler, "/api/leboncoin/validation", {}) is True
    payload, code = handler.dernier
    assert code == 202
    assert payload == {"validation_en_cours": True, "code_validation": None}


# ---------------------------------------------------------------- Alertes Discord


def test_embed_leboncoin_affiche_plateforme_et_metriques():
    d = embed_alerte_iphone.construire(
        _annonce(), quand=datetime(2026, 12, 31, 10, 0)
    )
    champs = {f["name"]: f["value"] for f in d["fields"]}
    texte = "\n".join([
        d["title"], d["description"], d["footer"],
        *[f"{f['name']} {f['value']}" for f in d["fields"]],
    ])

    assert "Leboncoin" in d["title"]
    assert "Leboncoin · Achat manuel" in d["description"]
    assert "Leboncoin · Achat manuel" in d["footer"]
    assert d["url"] == URL_LBC and URL_LBC in d["description"]
    assert "💵 Prix : 80 €" in d["description"]
    assert "Coût réparation estimé" in texte and "42 €" in texte
    assert "Revente" in texte and "220 €" in texte
    assert "Marge nette estimée" in texte and "92,50 €" in texte
    assert "aucun achat automatique" in d["description"].lower()
    assert "le bot n'achète rien sur ce site" in d["description"]
    assert "AUTOBUY" not in texte
    assert champs["🔧 Coût réparation estimé"] == "42 €"
    assert champs["💰 Marge nette estimée"] == "~92,50 €"


def test_embed_vinted_affiche_vinted_et_les_memes_metriques():
    d = embed_alerte_iphone.construire(
        _annonce(url=URL_VINTED),
        quand=datetime(2026, 12, 31, 10, 0),
    )
    champs = {f["name"]: f["value"] for f in d["fields"]}
    texte = "\n".join([
        d["title"], d["description"], d["footer"],
        *[f"{f['name']} {f['value']}" for f in d["fields"]],
    ])

    assert d["title"] == "🔥 PÉPITE iPhone 13 128 Go · 80 €"
    assert "Vinted" in d["description"]
    assert d["url"] == URL_VINTED and URL_VINTED in d["description"]
    assert "Leboncoin" not in d["description"]
    assert "Leboncoin" not in d["footer"]
    assert "42 €" in texte and "220 €" in texte and "92,50 €" in texte
    assert champs["🔧 Coût réparation estimé"] == "42 €"
    assert champs["💰 Marge nette estimée"] == "~92,50 €"
    assert d["footer"].startswith(embed_alerte_iphone.PIED)


def test_embed_source_chatgpt_lbc_badge_et_footer():
    d = embed_alerte_iphone.construire(
        _annonce(plateforme="leboncoin", source_collecte="chatgpt_lbc"),
        quand=datetime(2026, 12, 31, 10, 0),
    )
    assert "ChatGPT × Leboncoin · Manuel" in d["description"]
    assert "ChatGPT × Leboncoin · Manuel" in d["footer"]
    assert "Leboncoin · Achat manuel" in d["footer"]
    assert "aucun achat automatique" in d["description"].lower()


def test_integration_reelle_avec_chatgpt_lbc(tmp_path):
    """Vérifie bout-en-bout les routes statut, prompt et import avec le vrai module chatgpt_lbc."""
    handler = FauxHandler(tmp_path, {"leboncoin_actif": False, "plafond_euros": 50, "niches_actives": ["iphone"]})

    assert routes_leboncoin.gerer_get(handler, "/api/leboncoin/statut", tmp_path) is True
    statut, code = handler.dernier
    assert code == 200
    assert statut["leboncoin_actif"] is False
    assert "inbox" in statut and "dernieres_annonces" in statut

    assert routes_leboncoin.gerer_get(handler, "/api/leboncoin/prompt", tmp_path) is True
    prompt_res, code = handler.dernier
    assert code == 200
    assert "Leboncoin" in prompt_res["prompt"]
    assert prompt_res["marge_min_eur"] > 0

    annonce_json = json.dumps({
        "annonces": [{
            "url": URL_LBC,
            "id": "1234567890",
            "title": "iPhone 13 128 Go écran cassé",
            "price_cents": 8000,
            "description": "Écran fissuré, batterie 88 %, Face ID ok.",
            "city": "Lyon",
        }]
    })
    assert routes_leboncoin.gerer_post(
        handler, "/api/leboncoin/import", {"texte": annonce_json}, tmp_path
    ) is True
    bilan, code = handler.dernier
    assert code == 200
    assert bilan["ok"] is True
    assert bilan["nouvelles"] == 1

def test_apercu_embed_rejette_enveloppe_invalide_et_vide(tmp_path):
    handler = FauxHandler(tmp_path, {}, command="POST")
    assert routes_leboncoin.gerer_post(handler, "/api/leboncoin/apercu-embed", {}, tmp_path)
    assert handler.dernier[1] == 400
    assert routes_leboncoin.gerer_post(
        handler, "/api/leboncoin/apercu-embed", {"annonce": "invalide"}, tmp_path
    )
    assert handler.dernier[1] == 400


def test_lire_json_rejette_corps_brut_superieur_a_512_ko(tmp_path):
    handler = FauxHandler(tmp_path, {}, command="POST")
    brut = b'{"x":"' + (b"a" * (routes_leboncoin.MAX_IMPORT_OCTETS + 10)) + b'"}'
    assert routes_leboncoin.gerer_post(handler, "/api/leboncoin/import", brut, tmp_path)
    assert handler.dernier[1] == 400


def test_est_leboncoin_verifie_nom_hote():
    assert routes_leboncoin._est_leboncoin({"url": "https://www.leboncoin.fr/ad/telephone/1"}) is True
    assert routes_leboncoin._est_leboncoin({"url": "https://evil.example/leboncoin.fr/ad/1"}) is False
