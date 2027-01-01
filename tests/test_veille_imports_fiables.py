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


def _urls_evenements(tmp_path):
    with searcher.database(tmp_path) as db:
        return [row[0] for row in db.execute("SELECT url FROM events ORDER BY id")]


def test_import_invalide_journalise_sans_bloquer_le_suivant(tmp_path):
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

    # Un rejet définitif est tracé mais ne crée aucun délai de blocage.
    etat = passerelle.lire_etat_import(tmp_path)
    assert etat["echecs_consecutifs"] == 0
    assert etat["prochain_essai_ts"] == 0.0
    assert etat["fichiers"] == {}

    # Un fichier valide déposé juste après est importé au passage suivant, sans attente.
    (inbox / "ok.json").write_text(_json_sample(), encoding="utf-8")
    res2 = passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0 + 1.0)
    assert [nom for nom, _ in res2] == ["ok.json"]
    assert res2[0][1]["nouvelles"] == 1
    assert (inbox / "traites" / "ok.json").is_file()
    assert _evenements(tmp_path) == 1


def test_delai_progressif_par_fichier_double_et_plafonne(tmp_path, monkeypatch):
    assert passerelle.delai_reprise_import(0) == 30.0
    assert passerelle.delai_reprise_import(1) == 60.0
    assert passerelle.delai_reprise_import(2) == 120.0
    assert passerelle.delai_reprise_import(10) == 600.0
    assert passerelle.delai_reprise_import(999) == 600.0

    inbox = _inbox(tmp_path)
    (inbox / "export.json").write_text(_json_sample(), encoding="utf-8")

    def lire(chemin):
        raise PermissionError("fichier verrouillé")

    monkeypatch.setattr(passerelle, "_lire_texte_inbox", lire)
    t0 = 2000.0
    passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0)
    etat = passerelle.lire_etat_import(tmp_path)
    assert etat["echecs_consecutifs"] == 0
    entree = etat["fichiers"]["export.json"]
    assert entree["tentatives"] == 1
    assert entree["prochain_essai_ts"] == pytest.approx(t0 + 30.0)

    # Avant le délai propre au fichier, il est sauté.
    assert passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0 + 10.0) == []
    passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0 + 30.0)
    entree = passerelle.lire_etat_import(tmp_path)["fichiers"]["export.json"]
    assert entree["tentatives"] == 2
    assert entree["prochain_essai_ts"] == pytest.approx(t0 + 30.0 + 60.0)

    assert passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0 + 89.0) == []
    passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0 + 90.0)
    entree = passerelle.lire_etat_import(tmp_path)["fichiers"]["export.json"]
    assert entree["tentatives"] == 3
    assert entree["prochain_essai_ts"] == pytest.approx(t0 + 90.0 + 120.0)

    monkeypatch.setattr(passerelle, "_lire_texte_inbox", lambda c: c.read_text(encoding="utf-8-sig"))
    res = passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0 + 210.0)
    assert res[0][1]["nouvelles"] == 1
    assert "export.json" not in passerelle.lire_etat_import(tmp_path)["fichiers"]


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
    entree = passerelle.lire_etat_import(tmp_path)["fichiers"]["export.json"]
    assert entree["tentatives"] == 1 and entree["prochain_essai_ts"] == pytest.approx(t0 + 30.0)

    assert passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0 + 10.0) == []
    res2 = passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0 + 30.0)
    assert res2[0][1]["nouvelles"] == 1
    assert (inbox / "traites" / "export.json").is_file()
    assert "export.json" not in passerelle.lire_etat_import(tmp_path)["fichiers"]


def test_watchdog_fichier_verrouille_en_tete_ne_bloque_pas_le_valide(tmp_path, monkeypatch):
    inbox = _inbox(tmp_path)
    verrouille = inbox / "a_verrouille.json"
    valide = inbox / "b_valide.json"
    verrouille.write_text(_json_sample(), encoding="utf-8")
    valide.write_text(
        _json_sample(url=URL[:-1] + "7", ident="2900000457"), encoding="utf-8"
    )
    vrai_lire = passerelle._lire_texte_inbox

    def lire(chemin):
        if chemin.name == "a_verrouille.json":
            raise PermissionError("fichier verrouillé")
        return vrai_lire(chemin)

    monkeypatch.setattr(passerelle, "_lire_texte_inbox", lire)
    t0 = 3500.0
    res = passerelle.importer_dossier_chatgpt(
        tmp_path, CFG_BASE, reessayer_io=True, maintenant=t0
    )
    assert [nom for nom, _ in res] == ["a_verrouille.json", "b_valide.json"]
    assert res[0][1]["ok"] is False and res[0][1]["transitoire"] is True
    assert res[1][1]["nouvelles"] == 1
    assert verrouille.is_file()
    assert not (inbox / "rejets" / "a_verrouille.json").exists()
    assert (inbox / "traites" / "b_valide.json").is_file()
    assert _urls_evenements(tmp_path) == [URL[:-1] + "7"]
    etat = passerelle.lire_etat_import(tmp_path)
    assert etat["echecs_consecutifs"] == 0
    assert etat["fichiers"]["a_verrouille.json"]["tentatives"] == 1
    assert etat["fichiers"]["a_verrouille.json"]["prochain_essai_ts"] == pytest.approx(t0 + 30.0)
    journal = _journal(tmp_path)
    assert "a_verrouille.json" in journal and "PermissionError" in journal

    # Le fichier verrouillé est sauté pendant son délai, sans lever d'exception.
    assert passerelle.importer_dossier_chatgpt(
        tmp_path, CFG_BASE, reessayer_io=True, maintenant=t0 + 10.0
    ) == []


def test_watchdog_erreur_globale_sqlite_propage_et_journalise(tmp_path, monkeypatch):
    inbox = _inbox(tmp_path)
    fichier = inbox / "export.json"
    fichier.write_text(_json_sample(), encoding="utf-8")

    def verrou(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(import_lbc, "traiter_annonce", verrou)
    t0 = 3600.0
    with pytest.raises(sqlite3.OperationalError):
        passerelle.importer_dossier_chatgpt(
            tmp_path, CFG_BASE, reessayer_io=True, maintenant=t0
        )
    assert fichier.is_file()
    journal = _journal(tmp_path)
    assert "export.json" in journal and "database is locked" in journal
    etat = passerelle.lire_etat_import(tmp_path)
    assert etat["echecs_consecutifs"] == 1
    assert etat["prochain_essai_ts"] == pytest.approx(t0 + 30.0)


def test_encodage_illisible_archive_et_journalise_sans_delai(tmp_path):
    inbox = _inbox(tmp_path)
    (inbox / "binaire.json").write_bytes(b"\xff\xfe\x00\x00")
    res = passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=4000.0)
    assert res[0][1]["ok"] is False and res[0][1]["rejets"] == 1
    assert (inbox / "rejets" / "binaire.json").is_file()
    assert (inbox / "rejets" / "binaire.json.raison.txt").read_text(encoding="utf-8") == "Encodage UTF-8 invalide"
    journal = _journal(tmp_path)
    assert "binaire.json" in journal and "Encodage UTF-8 invalide" in journal
    etat = passerelle.lire_etat_import(tmp_path)
    assert etat["echecs_consecutifs"] == 0 and etat["prochain_essai_ts"] == 0.0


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
    entree = passerelle.lire_etat_import(tmp_path)["fichiers"]["export.json"]
    assert entree["tentatives"] == 1 and entree["prochain_essai_ts"] == pytest.approx(t0 + 30.0)

    monkeypatch.setattr(import_lbc, "traiter_annonce", vrai_traiter)
    res2 = passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0 + 30.0)
    assert res2[0][1]["nouvelles"] == 1
    assert (inbox / "traites" / "export.json").is_file()
    assert _evenements(tmp_path) == 1
    assert "export.json" not in passerelle.lire_etat_import(tmp_path)["fichiers"]


def test_lot_partiellement_importe_rejoue_seulement_les_manquantes(tmp_path, monkeypatch):
    inbox = _inbox(tmp_path)
    fichier = inbox / "lot.json"
    url2 = URL[:-1] + "7"
    lot = {"annonces": [
        {"url": URL, "id": "2900000456", "title": "iPhone 13 128 Go écran cassé",
         "price_cents": 8000, "description": "Écran fissuré, batterie 88 %.", "city": "Lyon"},
        {"url": url2, "id": "2900000457", "title": "iPhone 14 128 Go écran cassé",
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
    entree = passerelle.lire_etat_import(tmp_path)["fichiers"]["lot.json"]
    assert entree["ids_traites"] == ["2900000456"]

    monkeypatch.setattr(import_lbc, "traiter_annonce", vrai_traiter)
    res2 = passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0 + 30.0)
    # Seule l'annonce manquante est rejouée : pas de nouvel événement pour la première.
    assert res2[0][1]["details"] and len(res2[0][1]["details"]) == 1
    assert res2[0][1]["details"][0]["id"] == "2900000457"
    assert res2[0][1]["details"][0]["resultat"] == "nouvelle"
    assert (inbox / "traites" / "lot.json").is_file()
    assert _evenements(tmp_path) == 2
    assert _urls_evenements(tmp_path) == [URL, url2]
    assert "lot.json" not in passerelle.lire_etat_import(tmp_path)["fichiers"]


def test_watchdog_lot_partiel_sqlite_conserve_ids_avant_relance(tmp_path, monkeypatch):
    inbox = _inbox(tmp_path)
    fichier = inbox / "lot.json"
    url2 = URL[:-1] + "7"
    lot = {"annonces": [
        {"url": URL, "id": "2900000456", "title": "iPhone 13 128 Go écran cassé",
         "price_cents": 8000, "description": "Écran fissuré, batterie 88 %.", "city": "Lyon"},
        {"url": url2, "id": "2900000457", "title": "iPhone 14 128 Go écran cassé",
         "price_cents": 12000, "description": "Écran fissuré, batterie 91 %.", "city": "Lille"},
    ]}
    fichier.write_text(json.dumps(lot), encoding="utf-8")
    vrai_traiter = import_lbc.traiter_annonce

    def traiter(root, cfg, ev):
        if ev["url"] == url2:
            raise sqlite3.OperationalError("database is locked")
        return vrai_traiter(root, cfg, ev)

    monkeypatch.setattr(import_lbc, "traiter_annonce", traiter)
    t0 = 5900.0
    with pytest.raises(sqlite3.OperationalError) as excinfo:
        passerelle.importer_dossier_chatgpt(
            tmp_path, CFG_BASE, reessayer_io=True, maintenant=t0
        )
    assert getattr(excinfo.value, "ids_traites", []) == ["2900000456"]
    assert fichier.is_file() and _evenements(tmp_path) == 1
    etat = passerelle.lire_etat_import(tmp_path)
    entree = etat["fichiers"]["lot.json"]
    assert entree["ids_traites"] == ["2900000456"]
    assert entree["prochain_essai_ts"] == 0.0
    assert etat["echecs_consecutifs"] == 1

    # Le watchdog relance immédiatement : seule la seconde annonce est importée.
    monkeypatch.setattr(import_lbc, "traiter_annonce", vrai_traiter)
    res = passerelle.importer_dossier_chatgpt(
        tmp_path, CFG_BASE, reessayer_io=True, maintenant=t0 + 1.0
    )
    assert len(res[0][1]["details"]) == 1
    assert res[0][1]["details"][0]["id"] == "2900000457"
    assert res[0][1]["details"][0]["resultat"] == "nouvelle"
    assert (inbox / "traites" / "lot.json").is_file()
    assert _evenements(tmp_path) == 2
    assert _urls_evenements(tmp_path) == [URL, url2]
    assert "lot.json" not in passerelle.lire_etat_import(tmp_path)["fichiers"]


def test_archivage_traites_en_echec_conserve_les_ids_deja_importes(tmp_path, monkeypatch):
    inbox = _inbox(tmp_path)
    fichier = inbox / "export.json"
    fichier.write_text(_json_sample(), encoding="utf-8")
    vrai_archiver = passerelle._archiver_fichier
    echecs = {"n": 0}

    def archiver(chemin, cible, raison=None):
        if cible.name == "traites" and echecs["n"] == 0:
            echecs["n"] += 1
            raise PermissionError("destination verrouillée")
        return vrai_archiver(chemin, cible, raison)

    monkeypatch.setattr(passerelle, "_archiver_fichier", archiver)
    t0 = 5800.0
    res = passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0)
    assert res[0][1]["transitoire"] is True
    assert fichier.is_file() and _evenements(tmp_path) == 1
    entree = passerelle.lire_etat_import(tmp_path)["fichiers"]["export.json"]
    assert entree["ids_traites"] == ["2900000456"]
    assert entree["prochain_essai_ts"] == pytest.approx(t0 + 30.0)

    # Au second passage, l'annonce déjà importée n'est pas rejouée.
    res2 = passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0 + 30.0)
    assert res2[0][1]["details"] == []
    assert (inbox / "traites" / "export.json").is_file()
    assert _evenements(tmp_path) == 1
    assert "export.json" not in passerelle.lire_etat_import(tmp_path)["fichiers"]


def test_erreur_globale_sqlite_non_watchdog_comptee_une_fois(tmp_path, monkeypatch):
    inbox = _inbox(tmp_path)
    (inbox / "a.json").write_text(_json_sample(), encoding="utf-8")
    (inbox / "b.json").write_text(
        _json_sample(url=URL[:-1] + "7", ident="2900000457"), encoding="utf-8"
    )
    appels = {"n": 0}

    def indisponible(*args, **kwargs):
        appels["n"] += 1
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(passerelle.chatgpt_lbc, "importer_depuis_texte", indisponible)
    t0 = 5900.0
    res = passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=t0)
    assert len(res) == 1 and appels["n"] == 1
    etat = passerelle.lire_etat_import(tmp_path)
    assert etat["echecs_consecutifs"] == 1
    assert etat["prochain_essai_ts"] == pytest.approx(t0 + 30.0)
    assert (inbox / "a.json").is_file() and (inbox / "b.json").is_file()


def test_troncature_apres_filtrage_des_fichiers_differes(tmp_path, monkeypatch):
    inbox = _inbox(tmp_path)
    for nom in ("a.json", "b.json", "c.json"):
        (inbox / nom).write_text(_json_sample(), encoding="utf-8")
    etat = passerelle.lire_etat_import(tmp_path)
    etat["fichiers"] = {
        "a.json": {"tentatives": 1, "prochain_essai_ts": 8030.0},
        "b.json": {"tentatives": 1, "prochain_essai_ts": 8030.0},
    }
    passerelle._ecrire_etat_import(tmp_path, etat)
    monkeypatch.setattr(passerelle, "MAX_FICHIERS_PAR_PASSE", 2)
    res = passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=8000.0)
    assert [nom for nom, _ in res] == ["c.json"]
    assert (inbox / "traites" / "c.json").is_file()
    assert (inbox / "a.json").is_file() and (inbox / "b.json").is_file()
    assert set(passerelle.lire_etat_import(tmp_path)["fichiers"]) == {"a.json", "b.json"}


def test_watchdog_integrity_error_rejet_definitif_sans_redemarrage(tmp_path, monkeypatch):
    inbox = _inbox(tmp_path)
    (inbox / "a.json").write_text(_json_sample(), encoding="utf-8")
    (inbox / "b.json").write_text(
        _json_sample(url=URL[:-1] + "7", ident="2900000457"), encoding="utf-8"
    )
    vrai_traiter = import_lbc.traiter_annonce

    def traiter(root, cfg, ev):
        if ev["url"] == URL:
            raise sqlite3.IntegrityError("contrainte invalide")
        return vrai_traiter(root, cfg, ev)

    monkeypatch.setattr(import_lbc, "traiter_annonce", traiter)
    t0 = 8100.0
    res = passerelle.importer_dossier_chatgpt(
        tmp_path, CFG_BASE, reessayer_io=True, maintenant=t0
    )
    assert res[0][1]["rejets"] == 1 and res[1][1]["nouvelles"] == 1
    assert (inbox / "rejets" / "a.json").is_file()
    assert (inbox / "traites" / "b.json").is_file()
    assert "IntegrityError" in _journal(tmp_path)
    etat = passerelle.lire_etat_import(tmp_path)
    assert etat["echecs_consecutifs"] == 0 and etat["prochain_essai_ts"] == 0.0
    assert etat["fichiers"] == {}


def test_file_not_found_entre_listing_et_lecture_ignore_sans_backoff(tmp_path, monkeypatch):
    inbox = _inbox(tmp_path)
    (inbox / "a.json").write_text(_json_sample(), encoding="utf-8")
    (inbox / "b.json").write_text(
        _json_sample(url=URL[:-1] + "7", ident="2900000457"), encoding="utf-8"
    )
    etat = passerelle.lire_etat_import(tmp_path)
    etat["fichiers"] = {"a.json": {"tentatives": 1, "prochain_essai_ts": 8200.0}}
    passerelle._ecrire_etat_import(tmp_path, etat)
    vrai_lire = passerelle._lire_texte_inbox

    def lire(chemin):
        if chemin.name == "a.json":
            raise FileNotFoundError(chemin)
        return vrai_lire(chemin)

    monkeypatch.setattr(passerelle, "_lire_texte_inbox", lire)
    res = passerelle.importer_dossier_chatgpt(
        tmp_path, CFG_BASE, reessayer_io=True, maintenant=8300.0
    )
    assert [nom for nom, _ in res] == ["b.json"]
    assert (inbox / "traites" / "b.json").is_file()
    assert "a.json" not in passerelle.lire_etat_import(tmp_path)["fichiers"]
    assert "a.json" not in _journal(tmp_path)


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


def test_fichier_trop_gros_journalise_sans_delai(tmp_path):
    inbox = _inbox(tmp_path)
    (inbox / "enorme.txt").write_bytes(b"x" * (chatgpt_lbc.MAX_OCTETS + 1))
    res = passerelle.importer_dossier_chatgpt(tmp_path, CFG_BASE, maintenant=7000.0)
    assert res[0][1]["rejets"] == 1
    assert (inbox / "rejets" / "enorme.txt").is_file()
    assert "enorme.txt" in _journal(tmp_path)
    assert "trop volumineux" in _journal(tmp_path)
    etat = passerelle.lire_etat_import(tmp_path)
    assert etat["echecs_consecutifs"] == 0 and etat["prochain_essai_ts"] == 0.0
