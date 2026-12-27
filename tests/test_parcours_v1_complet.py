"""Parcours local d'un téléphone, de la détection à la marge réalisée."""

import asyncio
import json
import socket
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

import annonces_revente
import crm
import flux_crm
import reparation_crm
import searcher
from achat import Achat


@pytest.fixture
def iphone():
    return dict(
        url="https://www.vinted.fr/items/130013",
        titre="iPhone 13 128 Go écran cassé",
        description="Écran cassé, fonctionne, batterie 86 %.",
        prix="110.37", disponible=True, vendeur="alice", note_vendeur=4.9, avis_vendeur=80,
    )


@pytest.fixture
def racine():
    with TemporaryDirectory() as dossier:
        yield Path(dossier)


@pytest.fixture
def boucle():
    # Windows crée une paire de sockets locales à l'initialisation d'asyncio.
    loop = asyncio.new_event_loop()
    try:
        yield loop
    finally:
        loop.close()


def test_parcours_v1_complet(racine, monkeypatch, iphone, boucle):
    def interdit(*args, **kwargs):
        pytest.fail("Accès réseau ou navigateur pendant la simulation")

    monkeypatch.setattr(socket.socket, "connect", interdit)
    monkeypatch.setattr(socket, "getaddrinfo", interdit)
    monkeypatch.setattr(Achat, "assurer_page", interdit)
    cfg = dict(dry_run=True, autorisation_plateforme=False, autocop=False,
               niches_actives=["iphone"], plafond_euros=200, capacites=[16, 32])
    achat, port, pieces, frais, vente = 11037, 489, 6273, 571, 25999

    assert searcher.ingest(racine, iphone, cfg)
    annonce, = flux_crm.payload_flux_annonces(racine, cfg)["annonces"]
    assert annonce["admissible"]  # 110,37 EUR : profit 50,23 EUR >= 40 EUR
    assert annonce["url"] == iphone["url"]
    assert annonce["prix"] == 110.37
    with searcher.database(racine) as db:
        brut, ts = db.execute("SELECT data, ts FROM events WHERE id=?", (annonce["id"],)).fetchone()
    item = dict(json.loads(brut), id=annonce["id"], ts=ts)
    assert item["modele"] == "iPhone 13"
    assert item["prix"] == achat
    assert "ecran" in item["pannes"]

    resultat = boucle.run_until_complete(Achat(racine, cfg).execute(item))
    assert resultat.startswith("Simulation uniquement"), resultat
    with searcher.database(racine) as db:
        assert db.execute("SELECT count(*) FROM orders").fetchone()[0] == 0
    # CLD-01 : la simulation enregistre elle-même une seule ligne de stock.
    ligne, = crm.lister_inventaire(racine)
    assert ligne["statut"] == "achete" and ligne["prix_achat_cts"] == achat

    # Saisir le total livré fictif (port + frais) sur cette même ligne, sans doublon.
    deal = crm.modifier_inventaire(racine, ligne["id"], dict(frais_vinted_cts=port + frais))
    assert len(crm.lister_inventaire(racine)) == 1
    ident = deal["id"]
    assert deal["statut"] == "achete"
    assert deal["frais_vinted_cts"] == port + frais
    fiche, = reparation_crm.collecter_opportunites(
        racine, cfg, query={"source": "stock"}
    )["opportunites"]
    assert fiche["url"] == annonce["url"]
    assert "ecran_casse" in fiche["pannes"]
    repare = crm.modifier_inventaire(racine, ident, dict(
        statut="en_reparation", cout_reparation_cts=pieces,
    ))
    assert repare["statut"] == "en_reparation"
    assert repare["cout_total_cts"] == achat + port + pieces + frais
    texte = annonces_revente.generer_annonce_complete(dict(
        repare, modele=fiche["modele"], stockage_go=fiche["stockage_go"],
        qc=dict(icloud=True, tactile=True, charge=True),
    ))
    assert texte["pret_a_publier"] and not texte["publication_auto"]
    assert "iPhone 13" in texte["vinted"]["titre"]
    offre = crm.modifier_inventaire(racine, ident, dict(statut="en_vente"))
    assert offre["statut"] == "en_vente"
    assert offre["marge_realisee_cts"] == 0
    crm.modifier_inventaire(racine, ident, dict(
        statut="vendu", plateforme_vente="vinted", prix_revente_reel_cts=vente,
    ))
    vendu, = crm.lister_inventaire(racine)
    assert vendu["id"] == ident and vendu["statut"] == "vendu"
    attendu = vente - (achat + port + pieces + frais)
    assert vendu["marge_realisee_cts"] == attendu
    assert crm.pnl([vendu])["pnl_realise_cts"] == attendu
