"""Tests de la passerelle automatique ChatGPT Plus -> CRM + Discord (sans réseau)."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import chatgpt_lbc
import passerelle_chatgpt_lbc as passerelle

URL_LBC = "https://www.leboncoin.fr/ad/telephones_objets_connectes/2899123456"
CFG_BASE = {
    "proprietaire_id": 891710592568676402,
    "plafond_euros": 50,
    "niches_actives": ["iphone"],
    "leboncoin_actif": False,
}


def _json_sample():
    return json.dumps({
        "annonces": [{
            "url": URL_LBC,
            "id": "2899123456",
            "title": "iPhone 13 128 Go écran cassé",
            "price_cents": 8000,
            "description": "Écran fissuré, batterie 88 %, Face ID ok.",
            "city": "Lyon",
        }]
    })


def test_prompt_tache_planifiee_present_et_complet():
    res = chatgpt_lbc.generer_prompt_veille_chatgpt(CFG_BASE)
    assert "prompt_tache_planifiee" in res
    tache = res["prompt_tache_planifiee"]
    assert "tâche planifiée" in tache.lower()
    assert "Leboncoin" in tache
    assert "Achat manuel uniquement" in tache
    assert '"annonces":[]' in tache


def test_est_message_chatgpt_lbc():
    assert passerelle.est_message_chatgpt_lbc("!lbc test") is True
    assert passerelle.est_message_chatgpt_lbc(f"Voici une offre : {URL_LBC}") is True
    assert passerelle.est_message_chatgpt_lbc(_json_sample()) is True
    assert passerelle.est_message_chatgpt_lbc("Bonjour, comment ça va ?") is False
    assert passerelle.est_message_chatgpt_lbc("") is False


def test_traiter_texte_vers_crm_et_embeds(tmp_path):
    res = passerelle.traiter_texte_vers_crm_et_embeds(tmp_path, CFG_BASE, _json_sample())
    assert res["bilan"]["nouvelles"] == 1
    assert "Achat manuel uniquement" in res["resume_discord"]
    if res["bilan"]["rentables"] > 0:
        assert len(res["embeds"]) == 1


def test_importer_dossier_chatgpt_traite_et_archive(tmp_path):
    inbox = tmp_path / passerelle.DOSSIER_INBOX_NOM
    inbox.mkdir()
    (inbox / "export_ok.json").write_text(_json_sample(), encoding="utf-8")
    (inbox / "export_ko.txt").write_text("aucun lien ici", encoding="utf-8")

    resultats = passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE)
    noms = [n for n, _ in resultats]
    assert noms == ["export_ko.txt", "export_ok.json"]
    assert (inbox / "traites" / "export_ok.json").is_file()
    assert (inbox / "rejets" / "export_ko.txt").is_file()


def test_gerer_message_discord_fail_closed_proprietaire(tmp_path):
    envoyes = []

    class FauxCanal:
        guild = None
        async def send(self, content=None, embed=None):
            envoyes.append((content, embed))

    msg_intrus = SimpleNamespace(
        author=SimpleNamespace(id=111111111, bot=False),
        channel=FauxCanal(),
        content=_json_sample(),
        attachments=[],
    )
    assert asyncio.run(passerelle.gerer_message_discord(msg_intrus, tmp_path, CFG_BASE)) is False
    assert envoyes == []

    msg_owner = SimpleNamespace(
        author=SimpleNamespace(id=891710592568676402, bot=False),
        channel=FauxCanal(),
        content=_json_sample(),
        attachments=[],
    )
    assert asyncio.run(passerelle.gerer_message_discord(msg_owner, tmp_path, CFG_BASE)) is True
    assert len(envoyes) >= 1
    assert "Import ChatGPT × Leboncoin" in envoyes[0][0]


def test_canal_autorise_fail_closed_et_limite_512_ko(tmp_path):
    assert passerelle._canal_autorise(None, proprietaire_id=891710592568676402) is False
    salon_etranger = SimpleNamespace(name="veille-chatgpt-lbc", guild=SimpleNamespace(owner_id=999))
    assert passerelle._canal_autorise(salon_etranger, proprietaire_id=891710592568676402) is False
    salon_ok = SimpleNamespace(name="veille-chatgpt-lbc", guild=SimpleNamespace(owner_id=891710592568676402))
    assert passerelle._canal_autorise(salon_ok, proprietaire_id=891710592568676402) is True

    envoyes = []
    class FauxCanal:
        guild = None
        async def send(self, content=None, embed=None):
            envoyes.append((content, embed))
    msg_geant = SimpleNamespace(
        author=SimpleNamespace(id=891710592568676402, bot=False),
        channel=FauxCanal(),
        content="!lbc " + ("a" * (chatgpt_lbc.MAX_OCTETS + 50)),
        attachments=[],
    )
    assert asyncio.run(passerelle.gerer_message_discord(msg_geant, tmp_path, CFG_BASE)) is False
    assert envoyes == []
