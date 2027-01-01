"""Fiabilité des imports ChatGPT × Leboncoin : journalisation, reprise progressive, redémarrage."""
from __future__ import annotations

import asyncio
import json
import sqlite3
from types import SimpleNamespace

import pytest

import chatgpt_lbc
import import_lbc
import passerelle_chatgpt_lbc as passerelle
import searcher

URL = "https://www.leboncoin.fr/ad/telephonie/2900000456"
CFG_BASE = {
    "proprietaire_id": 891710592568676402,
    "plafond_euros": 50,
    "niches_actives": ["iphone"],
    "leboncoin_actif": False,
}


def _json_sample(url=URL, ident="2900000456"):
    return json.dumps({
        "annonces": [{
            "url": url,
            "id": ident,
            "title": "iPhone 13 128 Go écran cassé",
            "price_cents": 8000,
            "description": "Écran fissuré, batterie 88 %, Face ID ok.",
            "city": "Lyon",
        }]
    })


def _inbox(tmp_path):
    inbox = tmp_path / passerelle.DOSSIER_INBOX_NOM
    inbox.mkdir(exist_ok=True)
    return inbox


def _journal(tmp_path):
    chemin = tmp_path / passerelle.FICHIER_JOURNAL_IMPORT
    return chemin.read_text(encoding="utf-8") if chemin.is_file() else ""


def _evenements(tmp_path):
    with searcher.database(tmp_path) as db:
        return db.execute("SELECT COUNT(*) FROM events").fetchone()[0]


def test_import_invalide_journalise_et_reprise_progressive(tmp_path):
    inbox = _inbox(tmp_path)
    (inbox / "ko.txt").write_text("aucun lien ici", encoding="utf-8")

    t0 = 1000.0
    res = passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0)
    assert res[0][0] == "ko.txt"
    assert res[0][1]["ok"] is False and res[0][1]["rejets"] == 1
    assert (inbox / "rejets" / "ko.txt").is_file()

    journal = _journal(tmp_path)
    assert "ko.txt" in journal and "ECHEC" in journal
    assert "Aucun lien d'annonce détecté" in journal

    etat = passerelle.lire_etat_import(tmp_path)
    assert etat["echecs_consecutifs"] == 1
    assert etat["prochain_essai_ts"] == pytest.approx(t0 + 30.0)
    assert "Aucun lien" in etat["derniere_erreur"]

    # Un nouveau fichier valide arrivé pendant le délai attend le prochain essai.
    (inbox / "ok.json").write_text(_json_sample(), encoding="utf-8")
    assert passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0 + 1.0) == []
    assert (inbox / "ok.json").is_file()

    # Après le délai, il est importé et l'état revient à zéro.
    res2 = passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0 + 30.0)
    assert [nom for nom, _ in res2] == ["ok.json"]
    assert res2[0][1]["nouvelles"] == 1
    assert (inbox / "traites" / "ok.json").is_file()
    etat2 = passerelle.lire_etat_import(tmp_path)
    assert etat2["echecs_consecutifs"] == 0
    assert etat2["prochain_essai_ts"] == 0.0
    assert etat2["dernier_succes_ts"] == pytest.approx(t0 + 30.0)
    assert _evenements(tmp_path) == 1


def test_delai_progressif_double_et_plafonne(tmp_path):
    assert passerelle.delai_reprise_import(0) == 30.0
    assert passerelle.delai_reprise_import(1) == 60.0
    assert passerelle.delai_reprise_import(2) == 120.0
    assert passerelle.delai_reprise_import(10) == 600.0
    assert passerelle.delai_reprise_import(999) == 600.0

    inbox = _inbox(tmp_path)
    t0 = 2000.0
    (inbox / "ko1.txt").write_text("aucun lien ici", encoding="utf-8")
    passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0)
    assert passerelle.lire_etat_import(tmp_path)["prochain_essai_ts"] == pytest.approx(t0 + 30.0)

    (inbox / "ko2.txt").write_text("toujours rien", encoding="utf-8")
    passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0 + 30.0)
    etat = passerelle.lire_etat_import(tmp_path)
    assert etat["echecs_consecutifs"] == 2
    assert etat["prochain_essai_ts"] == pytest.approx(t0 + 30.0 + 60.0)

    (inbox / "ok.json").write_text(_json_sample(), encoding="utf-8")
    assert passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0 + 31.0) == []
    res = passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0 + 90.0)
    assert res and res[0][1]["nouvelles"] == 1


def test_erreur_temporaire_laisse_le_fichier_et_retente(tmp_path, monkeypatch):
    inbox = _inbox(tmp_path)
    fichier = inbox / "export.json"
    fichier.write_text(_json_sample(), encoding="utf-8")
    vrai_lire = passerelle._lire_texte_inbox
    appels = {"n": 0}

    def lire(chemin):
        appels["n"] += 1
        if appels["n"] == 1:
            raise PermissionError("fichier verrouillé")
        return vrai_lire(chemin)

    monkeypatch.setattr(passerelle, "_lire_texte_inbox", lire)
    t0 = 3000.0
    res = passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0)
    assert res[0][1]["transitoire"] is True and res[0][1]["rejets"] == 0
    assert fichier.is_file()
    assert not (inbox / "rejets" / "export.json").exists()
    journal = _journal(tmp_path)
    assert "export.json" in journal and "PermissionError" in journal and "transitoire=oui" in journal
    assert passerelle.lire_etat_import(tmp_path)["echecs_consecutifs"] == 1

    assert passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0 + 10.0) == []
    res2 = passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0 + 30.0)
    assert res2[0][1]["nouvelles"] == 1
    assert (inbox / "traites" / "export.json").is_file()
    assert passerelle.lire_etat_import(tmp_path)["echecs_consecutifs"] == 0


def test_reessayer_io_propage_erreur_os_et_journalise(tmp_path, monkeypatch):
    inbox = _inbox(tmp_path)
    fichier = inbox / "export.json"
    fichier.write_text(_json_sample(), encoding="utf-8")

    def lire(chemin):
        raise PermissionError("verrou")

    monkeypatch.setattr(passerelle, "_lire_texte_inbox", lire)
    with pytest.raises(PermissionError):
        passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, reessayer_io=True, maintenant=100.0)
    assert fichier.is_file()
    journal = _journal(tmp_path)
    assert "export.json" in journal and "PermissionError" in journal and "transitoire=oui" in journal
    assert passerelle.lire_etat_import(tmp_path)["echecs_consecutifs"] == 1

    # Le watchdog garde son propre backoff : reessayer_io n'est pas bloqué par l'état local.
    monkeypatch.setattr(passerelle, "_lire_texte_inbox", lambda c: c.read_text(encoding="utf-8-sig"))
    res = passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, reessayer_io=True, maintenant=101.0)
    assert res[0][1]["nouvelles"] == 1
    assert (inbox / "traites" / "export.json").is_file()


def test_encodage_illisible_archive_et_journalise(tmp_path):
    inbox = _inbox(tmp_path)
    (inbox / "binaire.json").write_bytes(b"\xff\xfe\x00\x00")
    res = passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=4000.0)
    assert res[0][1]["ok"] is False and res[0][1]["rejets"] == 1
    assert (inbox / "rejets" / "binaire.json").is_file()
    assert (inbox / "rejets" / "binaire.json.raison.txt").read_text(encoding="utf-8") == "Encodage UTF-8 invalide"
    journal = _journal(tmp_path)
    assert "binaire.json" in journal and "Encodage UTF-8 invalide" in journal
    assert passerelle.lire_etat_import(tmp_path)["echecs_consecutifs"] == 1


def test_sqlite_verrouille_est_transitoire_puis_reprise(tmp_path, monkeypatch):
    inbox = _inbox(tmp_path)
    fichier = inbox / "export.json"
    fichier.write_text(_json_sample(), encoding="utf-8")
    vrai_traiter = import_lbc.traiter_annonce

    def verrou(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(import_lbc, "traiter_annonce", verrou)
    t0 = 5000.0
    res = passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0)
    assert res[0][1]["transitoire"] is True and res[0][1]["rejets"] == 0
    assert fichier.is_file()
    assert not (inbox / "rejets" / "export.json").exists()
    journal = _journal(tmp_path)
    assert "export.json" in journal and "database is locked" in journal and "transitoire=oui" in journal
    assert passerelle.lire_etat_import(tmp_path)["echecs_consecutifs"] == 1

    monkeypatch.setattr(import_lbc, "traiter_annonce", vrai_traiter)
    res2 = passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0 + 30.0)
    assert res2[0][1]["nouvelles"] == 1
    assert (inbox / "traites" / "export.json").is_file()
    assert _evenements(tmp_path) == 1


def test_lot_partiellement_importe_garde_le_fichier_pour_les_echecs_temporaires(tmp_path, monkeypatch):
    inbox = _inbox(tmp_path)
    fichier = inbox / "lot.json"
    lot = {"annonces": [
        {"url": URL, "id": "2900000456", "title": "iPhone 13 128 Go écran cassé",
         "price_cents": 8000, "description": "Écran fissuré, batterie 88 %.", "city": "Lyon"},
        {"url": URL[:-1] + "7", "id": "2900000457", "title": "iPhone 14 128 Go écran cassé",
         "price_cents": 12000, "description": "Écran fissuré, batterie 91 %.", "city": "Lille"},
    ]}
    fichier.write_text(json.dumps(lot), encoding="utf-8")
    vrai_traiter = import_lbc.traiter_annonce

    def traiter(root, cfg, ev):
        if ev["url"].endswith("2900000457"):
            raise sqlite3.OperationalError("database is locked")
        return vrai_traiter(root, cfg, ev)

    monkeypatch.setattr(import_lbc, "traiter_annonce", traiter)
    t0 = 5500.0
    res = passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0)
    assert res[0][1]["transitoire"] is True and res[0][1]["ok"] is False
    assert len(res[0][1]["details"]) == 1
    assert fichier.is_file() and not (inbox / "traites" / "lot.json").exists()
    assert _evenements(tmp_path) == 1

    monkeypatch.setattr(import_lbc, "traiter_annonce", vrai_traiter)
    res2 = passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0 + 30.0)
    assert res2[0][1]["details"] and len(res2[0][1]["details"]) == 2
    assert {d["resultat"] for d in res2[0][1]["details"]} == {"mise_a_jour", "nouvelle"}
    assert (inbox / "traites" / "lot.json").is_file()
    # Le réimport est idempotent : l'annonce déjà traitée crée un événement silencieux.
    assert _evenements(tmp_path) == 3
    assert passerelle.lire_etat_import(tmp_path)["echecs_consecutifs"] == 0


def test_redemarrage_sans_doublon(tmp_path):
    inbox = _inbox(tmp_path)
    (inbox / "export.json").write_text(_json_sample(), encoding="utf-8")
    t0 = 6000.0
    res = passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0)
    assert res[0][1]["nouvelles"] == 1
    assert (inbox / "traites" / "export.json").is_file()
    assert _evenements(tmp_path) == 1

    # Redémarrage simulé : l'état persistant et l'archive empêchent tout rejeu.
    assert passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0 + 1.0) == []
    assert _evenements(tmp_path) == 1
    assert passerelle.lire_etat_import(tmp_path)["dernier_succes_ts"] == pytest.approx(t0)


def test_message_discord_invalide_journalise_sans_fuite(tmp_path):
    envoyes = []

    class FauxCanal:
        guild = None

        async def send(self, content=None, embed=None):
            envoyes.append((content, embed))

    msg = SimpleNamespace(
        author=SimpleNamespace(id=891710592568676402, bot=False),
        channel=FauxCanal(),
        content="!lbc aucun lien ici, contenu prive ne doit pas fuiter",
        attachments=[],
    )
    assert asyncio.run(passerelle.gerer_message_discord(msg, tmp_path, CFG_BASE)) is True
    assert envoyes and "Import ChatGPT × Leboncoin" in envoyes[0][0]
    journal = _journal(tmp_path)
    assert "message_discord" in journal and "Aucun lien d'annonce détecté" in journal
    assert "contenu prive" not in journal


def test_fichier_trop_gros_journalise(tmp_path):
    inbox = _inbox(tmp_path)
    (inbox / "enorme.txt").write_bytes(b"x" * (chatgpt_lbc.MAX_OCTETS + 1))
    res = passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=7000.0)
    assert res[0][1]["rejets"] == 1
    assert (inbox / "rejets" / "enorme.txt").is_file()
    assert "enorme.txt" in _journal(tmp_path)
    assert "trop volumineux" in _journal(tmp_path)
