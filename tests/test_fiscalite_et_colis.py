"""Chantier L : fiscalité URSSAF net-net, suivi colis, commandes Discord owner-only."""
from __future__ import annotations

import csv
import io
import json
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from datetime import datetime
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import discord
from discord import app_commands

import crm
from assistant_ram import Handler, Serveur
from commandes_fiscalite_colis import embed_colis, embed_urssaf, enregistrer_commandes
from fiscalite_resell import (
    PLAFOND_MICRO_BIC_EUR,
    SEUIL_FRANCHISE_TVA_EUR,
    TAUX_ACRE,
    TAUX_COTISATIONS,
    TAUX_VERSEMENT_LIBERATOIRE,
    calculer_fiscalite,
    cellule_csv,
    charger_operations,
    declaration_csv_depuis_query,
    exporter_declaration_urssaf_csv,
    payload_resume,
)
from searcher import config
from securite_discord import REFUS_PROPRIETAIRE, est_proprietaire_discord, vider_audit
from securite_vinted import FUSEAU, FuseauParisRepli, charger_fuseau_paris
from serveur_crm import traiter_get, traiter_post
from suivi_colis import (
    alertes_colis,
    charger_colis,
    enregistrer_colis,
    lister_suivi,
    nettoyer_numero,
    url_suivi,
)

PROPRIO = 891710592568676402
INTRUS = 111222333444555666
# 15 mars 2026 12:00 Europe/Paris
MAINTENANT = datetime(2026, 3, 15, 12, 0, tzinfo=FUSEAU)
JOUR = 86400.0
HEURE = 3600.0
# Bases présentes mais illisibles : texte quelconque, ou en-tête SQLite tronqué.
BASE_CORROMPUE = b"ceci n'est pas une base SQLite, juste du texte. " * 20
BASE_TRONQUEE = b"SQLite format 3\x00" + b"\x00" * 64
MOTIF_BASE_ILLISIBLE = "illisible ou occupée"


def _vente(**kwargs):
    base = dict(
        niche="ddr5",
        titre="DDR5 16Go",
        statut="vendu",
        prix_achat_cts=4000,
        frais_vinted_cts=500,
        cout_reparation_cts=0,
        prix_revente_reel_cts=10000,
        created_at=MAINTENANT.timestamp() - 2 * JOUR,
        updated_at=MAINTENANT.timestamp() - 2 * JOUR,
    )
    base.update(kwargs)
    return base


def _interaction(uid=PROPRIO):
    reponse = NS(
        defer=AsyncMock(),
        send_message=AsyncMock(),
        send_modal=AsyncMock(),
        edit_message=AsyncMock(),
    )
    reponse.is_done = lambda: False
    return NS(
        user=NS(id=uid, send=AsyncMock()),
        channel_id=21,
        guild=NS(id=1),
        guild_id=1,
        response=reponse,
        followup=NS(send=AsyncMock()),
    )


def _texte(interaction):
    if interaction.response.send_message.await_count:
        args, kwargs = interaction.response.send_message.await_args
        if args:
            return args[0]
        return kwargs.get("content") or ""
    if interaction.followup.send.await_count:
        args, kwargs = interaction.followup.send.await_args
        if args:
            return args[0]
        return kwargs.get("content") or ""
    return ""


def _lignes_csv(brut):
    """Lignes du CSV de déclaration en dictionnaires (clés = en-têtes)."""
    lignes = list(csv.reader(io.StringIO(brut.decode("utf-8-sig")), delimiter=";"))
    return [dict(zip(lignes[0], ligne)) for ligne in lignes[1:]]


def _taux_du_csv(brut):
    """Cellules de la colonne taux_cotisations des lignes total, mois et niche."""
    return [
        ligne["taux_cotisations"]
        for ligne in _lignes_csv(brut)
        if ligne["ventilation"] in ("total", "mois", "niche")
    ]


class FiscaliteCalculs(unittest.TestCase):
    def test_urssaf_defaut_0_et_net_net(self):
        ops = [
            _vente(
                prix_achat_cts=4000,
                frais_vinted_cts=500,
                cout_reparation_cts=1500,
                prix_revente_reel_cts=10000,
            )
        ]
        out = calculer_fiscalite(operations=ops, periode="tout", maintenant=MAINTENANT)
        self.assertEqual(out["ca_encaisse_cts"], 10000)
        self.assertEqual(out["cotisations_cts"], 0)
        self.assertEqual(out["versement_liberatoire_cts"], 0)
        self.assertEqual(out["total_urssaf_cts"], 0)
        # 100 - 40 - 15 - 5 - 0 = 40,00
        self.assertEqual(out["benefice_net_net_cts"], 4000)
        self.assertAlmostEqual(out["marge_nette_pct"], 40.00, places=2)
        self.assertEqual(out["taux_cotisations"], 0.0)
        self.assertEqual(out["taux_urssaf"], 0.0)
        self.assertTrue(out["taux_configurable"])
        self.assertEqual(out["par_niche"][0]["niche"], "ram_ddr5")
        self.assertEqual(out["par_niche"][0]["nb_ventes"], 1)

    def test_taux_configure_12_3_et_acre_6_2(self):
        ops = [_vente(prix_revente_reel_cts=10000, prix_achat_cts=0, frais_vinted_cts=0)]
        std = calculer_fiscalite(
            operations=ops,
            periode="tout",
            maintenant=MAINTENANT,
            taux_urssaf=TAUX_COTISATIONS,
        )
        self.assertEqual(std["cotisations_cts"], 1230)
        self.assertEqual(std["taux_cotisations"], TAUX_COTISATIONS)
        acre = calculer_fiscalite(
            operations=ops,
            periode="tout",
            acre=1,
            maintenant=MAINTENANT,
            taux_urssaf=TAUX_ACRE,
        )
        self.assertEqual(acre["taux_cotisations"], TAUX_ACRE)
        self.assertEqual(acre["cotisations_cts"], 620)
        self.assertTrue(acre["acre"])

    def test_versement_liberatoire_1_pct(self):
        ops = [_vente(prix_revente_reel_cts=10000, prix_achat_cts=0, frais_vinted_cts=0)]
        out = calculer_fiscalite(
            operations=ops,
            periode="tout",
            acre=0,
            versement_liberatoire=1,
            maintenant=MAINTENANT,
        )
        self.assertEqual(out["cotisations_cts"], 0)
        self.assertEqual(out["versement_liberatoire_cts"], 100)
        self.assertEqual(out["total_urssaf_cts"], 100)
        self.assertEqual(TAUX_VERSEMENT_LIBERATOIRE, 0.010)

    def test_ignore_non_vendus_et_filtre_periode(self):
        mars = MAINTENANT.timestamp()
        fevrier = datetime(2026, 2, 10, 12, 0, tzinfo=FUSEAU).timestamp()
        ops = [
            _vente(updated_at=mars, created_at=mars, prix_revente_reel_cts=8000),
            _vente(
                niche="iphone",
                titre="iPhone 12",
                updated_at=fevrier,
                created_at=fevrier,
                prix_revente_reel_cts=20000,
                cout_reparation_cts=3000,
            ),
            _vente(statut="en_vente", prix_revente_reel_cts=None, prix_achat_cts=1000),
        ]
        mois = calculer_fiscalite(
            operations=ops, periode="2026-03", maintenant=MAINTENANT
        )
        self.assertEqual(mois["nb_ventes"], 1)
        self.assertEqual(mois["ca_encaisse_cts"], 8000)
        tout = calculer_fiscalite(operations=ops, periode="tout", maintenant=MAINTENANT)
        self.assertEqual(tout["nb_ventes"], 2)
        niches = {f["niche"]: f["nb_ventes"] for f in tout["par_niche"]}
        self.assertEqual(niches["ram_ddr5"], 1)
        self.assertEqual(niches["iphone_repare"], 1)
        trimestre = calculer_fiscalite(
            operations=ops, periode="2026-T1", maintenant=MAINTENANT
        )
        self.assertEqual(trimestre["nb_ventes"], 2)
        annee = calculer_fiscalite(
            operations=ops, periode="annee", maintenant=MAINTENANT
        )
        self.assertEqual(annee["periode"], "2026")
        self.assertEqual(annee["nb_ventes"], 2)

    def test_plafond_micro_bic_et_tva(self):
        ops = [_vente(prix_revente_reel_cts=9_000_000)]  # 90 000 €
        out = calculer_fiscalite(operations=ops, periode="annee", maintenant=MAINTENANT)
        self.assertEqual(out["ca_annuel_eur"], 90000.0)
        self.assertGreater(out["seuil_franchise_tva"]["progression_pct"], 100.0)
        self.assertTrue(out["seuil_franchise_tva"]["depasse"])
        self.assertFalse(out["plafond_micro_bic"]["depasse"])
        self.assertEqual(out["plafond_micro_bic"]["plafond_eur"], PLAFOND_MICRO_BIC_EUR)
        self.assertEqual(out["seuil_franchise_tva"]["plafond_eur"], SEUIL_FRANCHISE_TVA_EUR)
        self.assertAlmostEqual(
            out["plafond_micro_bic"]["progression_pct"],
            round(90000 / 203100 * 100, 2),
            places=2,
        )

    def test_csv_plafond_micro_bic_reel_selon_annee(self):
        for annee, plafond in (("2025", "plafond 188700 EUR"), ("2026", "plafond 203100 EUR")):
            with self.subTest(annee=annee):
                brut = exporter_declaration_urssaf_csv(
                    operations=[], periode=annee, maintenant=MAINTENANT
                )
                texte = brut.decode("utf-8-sig")
                self.assertIn(plafond, texte)
                autre = "plafond 188700 EUR" if annee == "2026" else "plafond 203100 EUR"
                self.assertNotIn(autre, texte)

    def test_cas_limites_fiscalite(self):
        # Aucune vente : pas de division par zéro, plafonds à zéro utilisé.
        vide = calculer_fiscalite(operations=[], periode="annee", maintenant=MAINTENANT)
        self.assertEqual(vide["ca_encaisse_cts"], 0)
        self.assertEqual(vide["marge_nette_pct"], 0.0)
        self.assertEqual(vide["plafond_micro_bic"]["reste_eur"], PLAFOND_MICRO_BIC_EUR)
        self.assertEqual(vide["seuil_franchise_tva"]["reste_eur"], SEUIL_FRANCHISE_TVA_EUR)
        # Montant négatif ramené à zéro (jamais de CA négatif).
        negatif = calculer_fiscalite(
            operations=[_vente(prix_revente_reel_cts=-5000)],
            periode="tout",
            maintenant=MAINTENANT,
        )
        self.assertEqual(negatif["ca_encaisse_cts"], 0)
        # ACRE cochée sans taux configuré : le repère 6,2 % n'est jamais appliqué d'office.
        ops = [_vente(prix_revente_reel_cts=10000, prix_achat_cts=0, frais_vinted_cts=0)]
        acre = calculer_fiscalite(
            operations=ops, periode="tout", acre=1, maintenant=MAINTENANT
        )
        self.assertTrue(acre["acre"])
        self.assertEqual(acre["cotisations_cts"], 0)
        self.assertEqual(acre["taux_cotisations"], 0.0)
        self.assertEqual(acre["reperes_taux"], {"standard": TAUX_COTISATIONS, "acre": TAUX_ACRE})
        # Arrondi au centime entier : 1,00 € à 12,3 % = 12,3 centimes → 12 centimes.
        centimes = calculer_fiscalite(
            operations=[_vente(prix_revente_reel_cts=100, prix_achat_cts=0, frais_vinted_cts=0)],
            periode="tout",
            maintenant=MAINTENANT,
            taux_urssaf=TAUX_COTISATIONS,
        )
        self.assertEqual(centimes["cotisations_cts"], 12)
        # Plafond micro-BIC 2026 : exactement au plafond n'est pas un dépassement, un centime au-dessus oui.
        exact = calculer_fiscalite(
            operations=[_vente(prix_revente_reel_cts=20_310_000)],
            periode="2026",
            maintenant=MAINTENANT,
        )
        self.assertEqual(exact["plafond_micro_bic"]["plafond_eur"], 203100.0)
        self.assertFalse(exact["plafond_micro_bic"]["depasse"])
        self.assertEqual(exact["plafond_micro_bic"]["reste_eur"], 0.0)
        depasse = calculer_fiscalite(
            operations=[_vente(prix_revente_reel_cts=20_310_001)],
            periode="2026",
            maintenant=MAINTENANT,
        )
        self.assertTrue(depasse["plafond_micro_bic"]["depasse"])
        # Changement d'année : 2025 garde l'ancien plafond et ne compte pas les ventes 2026.
        vente_2026 = _vente(
            prix_revente_reel_cts=20_310_000,
            date_vente=datetime(2026, 3, 15, 12, 0, tzinfo=FUSEAU).timestamp(),
        )
        avant = calculer_fiscalite(
            operations=[vente_2026], periode="2025", maintenant=MAINTENANT
        )
        self.assertEqual(avant["plafond_micro_bic"]["plafond_eur"], 188700.0)
        self.assertEqual(avant["ca_annuel_eur"], 0.0)
        self.assertFalse(avant["plafond_micro_bic"]["depasse"])

    def test_lecture_crm_sqlite(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        crm.ajouter_inventaire(
            root,
            dict(
                niche="iphone",
                titre="iPhone 13 réparé",
                prix_achat_cts=15000,
                frais_vinted_cts=600,
                cout_reparation_cts=4500,
                prix_revente_estime_cts=28000,
                statut="achete",
            ),
        )
        crm.modifier_inventaire(
            root, 1, dict(statut="vendu", prix_revente_reel_cts=28000)
        )
        out = calculer_fiscalite(root=root, periode="tout", maintenant=MAINTENANT)
        self.assertEqual(out["nb_ventes"], 1)
        self.assertEqual(out["ca_encaisse_cts"], 28000)
        self.assertEqual(out["cout_pieces_cts"], 4500)
        niche = {f["niche"]: f for f in out["par_niche"]}
        self.assertEqual(niche["iphone_repare"]["nb_ventes"], 1)

    def test_csv_bom_et_anti_injection(self):
        self.assertEqual(cellule_csv("=CMD()"), "'=CMD()")
        self.assertEqual(cellule_csv("+1+1"), "'+1+1")
        self.assertEqual(cellule_csv("-2+3"), "'-2+3")
        self.assertEqual(cellule_csv("@SUM(A1)"), "'@SUM(A1)")
        ops = [_vente(titre="=HYPERLINK(\"http://evil\")")]
        brut = exporter_declaration_urssaf_csv(
            operations=ops, periode="tout", maintenant=MAINTENANT
        )
        self.assertEqual(brut[:3], b"\xef\xbb\xbf")
        texte = brut.decode("utf-8-sig")
        self.assertIn("ca_encaisse_eur", texte)
        self.assertIn(";", texte.splitlines()[0])
        for ligne in texte.splitlines():
            for cellule in ligne.split(";"):
                if cellule:
                    self.assertNotIn(cellule[:1], "=+-@")
        self.assertIn("0.000", texte)
        # La période demandée est validée : une formule n'entre pas dans le CSV.
        with self.assertRaises(ValueError):
            calculer_fiscalite(operations=ops, periode="=1+1", maintenant=MAINTENANT)

    def test_csv_taux_cotisations_exact(self):
        ops = [_vente(prix_revente_reel_cts=10000, prix_achat_cts=0, frais_vinted_cts=0)]
        # 6,25 % : la cellule vaut 0.0625 (jamais 0.062, arrondi) et la cotisation suit : 6,25 €.
        for saisie in (0.0625, 6.25, "6,25"):
            with self.subTest(saisie=saisie):
                brut = exporter_declaration_urssaf_csv(
                    operations=ops, periode="tout", taux_urssaf=saisie, maintenant=MAINTENANT
                )
                self.assertEqual(set(_taux_du_csv(brut)), {"0.0625"})
                [total] = [l for l in _lignes_csv(brut) if l["ventilation"] == "total"]
                self.assertEqual(total["cotisations_eur"], "6.25")
        # Les autres taux gardent leur valeur exacte dans la colonne.
        for taux, attendu in (
            (TAUX_ACRE, "0.0620"),
            (TAUX_COTISATIONS, "0.1230"),
            (0.0, "0.0000"),
            (0.123456, "0.123456"),
        ):
            with self.subTest(taux=taux):
                brut = exporter_declaration_urssaf_csv(
                    operations=ops, periode="tout", taux_urssaf=taux, maintenant=MAINTENANT
                )
                self.assertEqual(set(_taux_du_csv(brut)), {attendu})


class LectureBaseCrm(unittest.TestCase):
    """Base absente : 0 vente. Base présente mais illisible : une erreur, jamais 0 €."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def _enregistrer_une_vente(self):
        fiche = crm.ajouter_inventaire(
            self.root,
            dict(niche="ddr5", titre="DDR5 16Go", prix_achat_cts=4000, prix_revente_estime_cts=10000),
        )
        crm.modifier_inventaire(
            self.root, fiche["id"], dict(statut="vendu", prix_revente_reel_cts=10000)
        )

    def test_base_absente_zero_vente_sans_erreur(self):
        self.assertEqual(charger_operations(self.root), [])
        out = calculer_fiscalite(root=self.root, periode="tout", maintenant=MAINTENANT)
        self.assertTrue(out["ok"])
        self.assertEqual((out["nb_ventes"], out["ca_encaisse_cts"], out["total_urssaf_cts"]), (0, 0, 0))
        resume = payload_resume(self.root, query=dict(periode="tout"), cfg=config())
        self.assertEqual(resume["nb_ventes"], 0)
        brut = exporter_declaration_urssaf_csv(root=self.root, periode="tout", maintenant=MAINTENANT)
        self.assertEqual(brut[:3], b"\xef\xbb\xbf")
        # La base absente n'est pas créée pour l'occasion.
        self.assertFalse((self.root / "crm.sqlite").exists())

    def test_base_corrompue_erreur_explicite(self):
        # Une vente existe : un résumé à 0 € la ferait disparaître de la déclaration.
        self._enregistrer_une_vente()
        self.assertEqual(len(charger_operations(self.root)), 1)
        lectures = (
            charger_operations,
            lambda racine: calculer_fiscalite(root=racine, periode="tout", maintenant=MAINTENANT),
            lambda racine: payload_resume(racine, query=dict(periode="tout"), cfg=config()),
            lambda racine: exporter_declaration_urssaf_csv(
                root=racine, periode="tout", maintenant=MAINTENANT
            ),
            lambda racine: declaration_csv_depuis_query(racine, query=dict(periode="tout")),
        )
        for octets in (BASE_CORROMPUE, BASE_TRONQUEE):
            with self.subTest(octets=octets[:20]):
                (self.root / "crm.sqlite").write_bytes(octets)
                for lecture in lectures:
                    with self.assertRaisesRegex(ValueError, MOTIF_BASE_ILLISIBLE) as contexte:
                        lecture(self.root)
                    # L'erreur SQLite d'origine reste attachée, pour le journal.
                    self.assertIsInstance(contexte.exception.__cause__, sqlite3.Error)

    def test_base_verrouillee_erreur_explicite(self):
        self._enregistrer_une_vente()
        # Un autre programme tient la base : SQLite attend son délai de 5 s puis renonce
        # (le test dure quelques secondes).
        with closing(sqlite3.connect(self.root / "crm.sqlite", isolation_level=None)) as autre:
            autre.execute("BEGIN EXCLUSIVE")
            try:
                with self.assertRaisesRegex(ValueError, MOTIF_BASE_ILLISIBLE):
                    charger_operations(self.root)
            finally:
                autre.execute("ROLLBACK")
        # Verrou levé : la vente est toujours là.
        self.assertEqual(len(charger_operations(self.root)), 1)


class SuiviColisFonctions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.chemin = self.root / "suivi_colis.json"

    def test_urls_officielles_et_nettoyage(self):
        self.assertEqual(
            url_suivi("mondial_relay", "12 345 678"),
            "https://www.mondialrelay.fr/suivi-de-colis/?numeroExpedition=12345678",
        )
        self.assertIn("vintedgo.com", url_suivi("vinted_go", "1700000000000001"))
        self.assertIn(
            "chronoshop2shop.fr",
            url_suivi("chronopost_shop2shop", "XM042616779TS"),
        )
        self.assertIn("laposte.fr", url_suivi("colissimo", "6A12345678901"))
        self.assertIn(
            "relaiscolis.com/colis/suivre?num_colis=CC200000000401",
            url_suivi("relais_colis", "CC200000000401"),
        )
        self.assertEqual(url_suivi("autre", "ABC12345"), "")
        with self.assertRaises(ValueError):
            nettoyer_numero("12/34?x=1")
        with self.assertRaises(ValueError):
            url_suivi("mondial_relay", "ABC")
        with self.assertRaises(ValueError):
            url_suivi("inconnu", "12345678")

    def test_alertes_retard_et_relais(self):
        maintenant = MAINTENANT.timestamp()
        non_depose = dict(
            statut="etiquette_creee",
            statut_depuis=maintenant - 49 * HEURE,
        )
        transit = dict(
            statut="en_transit",
            statut_depuis=maintenant - 8 * JOUR,
        )
        relais = dict(
            statut="disponible_relais",
            statut_depuis=maintenant - 6 * JOUR,
        )
        ok = dict(
            statut="disponible_relais",
            statut_depuis=maintenant - 2 * JOUR,
        )
        self.assertEqual(alertes_colis(non_depose, maintenant=maintenant)[0]["type"], "non_depose")
        self.assertEqual(alertes_colis(transit, maintenant=maintenant)[0]["type"], "transit_long")
        self.assertEqual(alertes_colis(relais, maintenant=maintenant)[0]["type"], "relais_trop_long")
        self.assertEqual(alertes_colis(ok, maintenant=maintenant), [])

    def test_persistance_atomique_et_mise_a_jour(self):
        fiche = enregistrer_colis(
            dict(
                transporteur="mondial_relay",
                numero="12345678",
                sens="entrant",
                titre="RAM DDR5",
                statut="etiquette_creee",
            ),
            root=self.root,
            chemin=self.chemin,
            maintenant=MAINTENANT,
        )
        self.assertTrue(self.chemin.is_file())
        self.assertFalse(self.chemin.with_name(self.chemin.name + ".tmp").is_file())
        self.assertEqual(fiche["url_suivi"].count("12345678"), 1)
        maj = enregistrer_colis(
            dict(id=fiche["id"], statut="en_transit"),
            root=self.root,
            chemin=self.chemin,
            maintenant=MAINTENANT,
        )
        self.assertEqual(maj["statut"], "en_transit")
        stock = charger_colis(chemin=self.chemin)
        self.assertEqual(len(stock["colis"]), 1)
        brut = json.loads(self.chemin.read_text(encoding="utf-8"))
        self.assertEqual(brut["colis"][0]["numero"], "12345678")
        suivi = lister_suivi(chemin=self.chemin, maintenant=MAINTENANT)
        self.assertEqual(suivi["nb"], 1)
        self.assertEqual(suivi["compteurs"]["en_transit"], 1)
        self.assertEqual(suivi["par_sens"]["entrant"], 1)

    def test_fuseau_paris_sans_tzdata(self):
        fuseau = charger_fuseau_paris()
        self.assertIsNotNone(fuseau)
        self.assertTrue(FUSEAU is not None)
        repli = FuseauParisRepli()
        hiver = datetime(2026, 1, 15, 12, 0, tzinfo=repli)
        ete = datetime(2026, 7, 15, 12, 0, tzinfo=repli)
        self.assertEqual(hiver.utcoffset().total_seconds(), 3600)
        self.assertEqual(ete.utcoffset().total_seconds(), 7200)


class RoutesHttp(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        crm.ajouter_inventaire(
            self.root,
            dict(
                niche="ddr5",
                titre="DDR5 HTTP",
                prix_achat_cts=4000,
                frais_vinted_cts=500,
                cout_reparation_cts=0,
                prix_revente_estime_cts=10000,
                statut="achete",
            ),
        )
        crm.modifier_inventaire(
            self.root, 1, dict(statut="vendu", prix_revente_reel_cts=10000)
        )
        self.httpd = Serveur(("127.0.0.1", 0), Handler)
        self.httpd.origin = f"http://127.0.0.1:{self.httpd.server_port}"
        self.httpd.instance = "test"
        self.httpd.root = self.root
        self.httpd.cfg = dict(config(), port=self.httpd.server_port)
        self.httpd.worker = NS(is_alive=lambda: True)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)

    def _stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)

    def _req(self, method, path, body=None):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        headers = {"Host": f"127.0.0.1:{self.httpd.server_port}"}
        data = None
        if method != "GET":
            headers["Origin"] = self.httpd.origin
            headers["Content-Type"] = "application/json"
            data = json.dumps(body or {}).encode("utf-8")
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        brut = resp.read()
        ctype = resp.getheader("Content-Type")
        conn.close()
        return resp.status, brut, ctype

    def test_payload_et_routes_fiscalite(self):
        payload, code = traiter_get(
            "/api/fiscalite/resume?periode=tout", self.root, config()
        )
        self.assertEqual(code, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["ca_encaisse_cts"], 10000)
        self.assertEqual(payload["cotisations_cts"], 0)
        self.assertEqual(payload["taux_urssaf"], 0.0)
        acre, _ = traiter_get(
            "/api/fiscalite/resume?periode=tout&acre=1", self.root, config()
        )
        self.assertEqual(acre["cotisations_cts"], 0)
        self.assertTrue(acre["acre"])
        code, body, ctype = self._req("GET", "/api/fiscalite/resume?periode=tout&vl=1")
        self.assertEqual(code, 200)
        self.assertIn("application/json", ctype)
        data = json.loads(body)
        self.assertEqual(data["versement_liberatoire_cts"], 100)
        self.assertTrue(data["dry_run"])
        code, body, ctype = self._req("GET", "/api/fiscalite/declaration.csv?periode=tout")
        self.assertEqual(code, 200)
        self.assertIn("text/csv", ctype)
        self.assertEqual(body[:3], b"\xef\xbb\xbf")
        self.assertIn(b"ca_encaisse_eur", body)
        # La colonne taux porte le taux exact : 6,25 % s'écrit 0.0625.
        code, body, _ = self._req("GET", "/api/fiscalite/declaration.csv?periode=tout&taux=6.25")
        self.assertEqual(code, 200)
        self.assertEqual(set(_taux_du_csv(body)), {"0.0625"})
        code, _, _ = self._req("GET", "/api/fiscalite/inconnu")
        self.assertEqual(code, 404)
        # Routes historiques toujours joignables.
        code, _, _ = self._req("GET", "/api/stock/kanban")
        self.assertEqual(code, 200)
        code, _, _ = self._req("GET", "/api/compta/export.csv")
        self.assertEqual(code, 200)

    def test_routes_colis_get_post(self):
        code, body, _ = self._req(
            "POST",
            "/api/colis/enregistrer",
            dict(
                transporteur="colissimo",
                numero="6A12345678901",
                sens="sortant",
                titre="Vente iPhone",
                statut="en_transit",
            ),
        )
        self.assertEqual(code, 200)
        fiche = json.loads(body)
        self.assertTrue(fiche["ok"])
        self.assertIn("laposte.fr", fiche["url_suivi"])
        code, body, ctype = self._req("GET", "/api/colis/suivi")
        self.assertEqual(code, 200)
        self.assertIn("application/json", ctype)
        suivi = json.loads(body)
        self.assertEqual(suivi["nb"], 1)
        self.assertEqual(suivi["par_sens"]["sortant"], 1)
        payload, code = traiter_post(
            "/api/colis/enregistrer",
            dict(
                id=fiche["id"],
                statut="disponible_relais",
            ),
            self.root,
            config(),
        )
        self.assertEqual(code, 200)
        self.assertEqual(payload["statut"], "disponible_relais")
        code, body, _ = self._req(
            "POST",
            "/api/colis/enregistrer",
            dict(transporteur="mondial_relay", numero="pas bon!", sens="entrant"),
        )
        self.assertEqual(code, 400)
        code, _, _ = self._req("GET", "/api/colis/inconnu")
        self.assertEqual(code, 404)

    def test_base_corrompue_refusee_en_400(self):
        # Ni résumé ni CSV à 0 € : la base illisible est refusée, avec son motif.
        (self.root / "crm.sqlite").write_bytes(BASE_CORROMPUE)
        for chemin in ("/api/fiscalite/resume?periode=tout", "/api/fiscalite/declaration.csv?periode=tout"):
            with self.subTest(chemin=chemin):
                code, body, ctype = self._req("GET", chemin)
                self.assertEqual(code, 400)
                self.assertIn("application/json", ctype)
                self.assertIn(MOTIF_BASE_ILLISIBLE, json.loads(body)["error"])

    def test_host_refuse(self):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        conn.request("GET", "/api/fiscalite/resume", headers={"Host": "evil.example"})
        resp = conn.getresponse()
        resp.read()
        conn.close()
        self.assertEqual(resp.status, 403)


class CommandesDiscord(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        vider_audit()
        self.addCleanup(vider_audit)

    async def test_embeds_et_enregistrement(self):
        resume = payload_resume(
            self.root,
            query=dict(periode="tout"),
            cfg=config(),
            operations=[_vente()],
        )
        # payload_resume lit le CRM ; on construit l'embed depuis un calcul direct.
        from fiscalite_resell import calculer_fiscalite

        carte = embed_urssaf(
            calculer_fiscalite(operations=[_vente()], periode="tout", maintenant=MAINTENANT)
        )
        self.assertIsInstance(carte, discord.Embed)
        self.assertIn("URSSAF", carte.title)
        noms = [f.name for f in carte.fields]
        self.assertIn("CA encaissé", noms)
        self.assertIn("Bénéfice net-net", noms)
        suivi = lister_suivi(root=self.root, maintenant=MAINTENANT)
        carte_colis = embed_colis(suivi)
        self.assertIn("colis", carte_colis.title.lower())

        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        tree = enregistrer_commandes(client, PROPRIO, self.root, lambda: config())
        self.assertIsNotNone(tree.get_command("urssaf"))
        self.assertIsNotNone(tree.get_command("colis"))
        encore = enregistrer_commandes(client, PROPRIO, self.root, lambda: config())
        self.assertIs(encore.get_command("urssaf"), tree.get_command("urssaf"))
        await client.close()
        self.assertTrue(resume["ok"])

    async def test_urssaf_et_colis_refusent_intrus_fail_closed(self):
        cfg = dict(config(), proprietaire_id=PROPRIO, proprietaire_discord_id=PROPRIO)
        self.assertTrue(est_proprietaire_discord(PROPRIO, cfg))
        self.assertFalse(est_proprietaire_discord(INTRUS, cfg))
        self.assertFalse(est_proprietaire_discord(PROPRIO, {"proprietaire_id": 0}))

        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        enregistrer_commandes(client, PROPRIO, self.root, lambda: cfg)
        urssaf = client.tree.get_command("urssaf")
        colis = client.tree.get_command("colis")

        intrus = _interaction(INTRUS)
        await urssaf.callback(intrus, "annee", 0, 0)
        self.assertEqual(_texte(intrus), REFUS_PROPRIETAIRE)
        intrus2 = _interaction(INTRUS)
        await colis.callback(intrus2)
        self.assertEqual(_texte(intrus2), REFUS_PROPRIETAIRE)

        ok = _interaction(PROPRIO)
        await urssaf.callback(ok, "tout", 0, 0)
        self.assertNotEqual(_texte(ok), REFUS_PROPRIETAIRE)
        ok.response.send_message.assert_awaited()
        kwargs = ok.response.send_message.await_args.kwargs
        self.assertIn("embed", kwargs)

        ok2 = _interaction(PROPRIO)
        await colis.callback(ok2)
        self.assertNotEqual(_texte(ok2), REFUS_PROPRIETAIRE)
        await client.close()

    async def test_urssaf_base_corrompue_repond_indisponible(self):
        # Un message d'indisponibilité, jamais un embed à 0 vente et 0,00 €.
        (self.root / "crm.sqlite").write_bytes(BASE_CORROMPUE)
        cfg = dict(config(), proprietaire_id=PROPRIO, proprietaire_discord_id=PROPRIO)
        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        enregistrer_commandes(client, PROPRIO, self.root, lambda: cfg)
        interaction = _interaction(PROPRIO)
        await client.tree.get_command("urssaf").callback(interaction, "tout", 0, 0)
        await client.close()
        self.assertEqual(_texte(interaction), "Résumé URSSAF indisponible pour le moment.")
        self.assertNotIn("embed", interaction.response.send_message.await_args.kwargs)

    async def test_proprietaire_absent_refuse_tout_le_monde(self):
        import os

        ancien = os.environ.pop("DISCORD_OWNER_ID", None)
        self.addCleanup(
            lambda: os.environ.__setitem__("DISCORD_OWNER_ID", ancien)
            if ancien is not None
            else None
        )
        cfg_zero = dict(config(), proprietaire_id=0, proprietaire_discord_id=0)
        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        enregistrer_commandes(client, 0, self.root, lambda: cfg_zero)
        cmd = client.tree.get_command("urssaf")
        i = _interaction(PROPRIO)
        await cmd.callback(i, "annee", 0, 0)
        self.assertEqual(_texte(i), REFUS_PROPRIETAIRE)
        await client.close()

    async def test_connecter_enregistre_les_commandes(self):
        from connecter import enregistrer_commandes_fiscalite_colis

        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        enregistrer_commandes_fiscalite_colis(client, PROPRIO, self.root, lambda: config())
        self.assertIsNotNone(client.tree.get_command("urssaf"))
        self.assertIsNotNone(client.tree.get_command("colis"))
        await client.close()


if __name__ == "__main__":
    unittest.main()
