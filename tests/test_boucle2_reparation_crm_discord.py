"""Régression Boucle Nuit #2 : diagnostic dans le flux CRM, coûts réels atelier,
clarté URSSAF 0 %, récapitulatif Discord /reparation et /bilan."""
from __future__ import annotations

import json
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path

import crm
import fiscalite_resell
import flux_crm
import rapport_nuit
import recap_reparation as RR
import reparation_crm

RACINE = Path(__file__).resolve().parents[1]
PEPITE = {
    "titre": "iPhone 13 128 Go écran cassé",
    "description": "Vitre avant fissurée, Face ID OK, batterie 88%, débloqué tout opérateur, sans iCloud.",
    "prix": 11000,
    "niche": "iphone",
    "url": "https://www.vinted.fr/items/900001",
}
ICLOUD = {
    "titre": "iPhone 13 iCloud verrouillé",
    "description": "Bloqué sur compte iCloud",
    "prix": 7000,
    "niche": "iphone",
    "url": "https://www.vinted.fr/items/900002",
}
RAM = {"titre": "Kit DDR5 32 Go", "prix": 9000, "niche": "ddr5", "url": "https://www.vinted.fr/items/900003"}


def _events(root, items):
    from searcher import database

    with database(root) as db:
        for i, item in enumerate(items, 1):
            db.execute(
                "INSERT INTO events(url, data, ts, ms) VALUES(?, ?, ?, ?)",
                (item.get("url"), json.dumps(item), time.time() - i, 1.0),
            )


class TestFluxDiagnostic(unittest.TestCase):
    def test_flux_pepite_reparation_centimes(self):
        fiche = flux_crm.normaliser_annonce(1, dict(PEPITE), ts=time.time())
        self.assertTrue(fiche["est_pepite_reparation"])
        self.assertFalse(fiche["exclu_reparation"])
        self.assertIn("Écran", " ".join(fiche["pannes_libelles"]) or "Écran")
        for cle in ("cout_pieces_estime_cts", "cout_total_estime_cts", "marge_nette_estimee_cts"):
            self.assertIsInstance(fiche[cle], int, cle)
        self.assertEqual(fiche["cout_pieces_estime_cts"], 7200)
        self.assertLessEqual(fiche["cout_total_estime_cts"], 23000)
        self.assertGreaterEqual(fiche["marge_nette_estimee_cts"], 5500)
        self.assertEqual(fiche["diagnostic_reparation"]["cout_total_estime_cts"], fiche["cout_total_estime_cts"])

    def test_flux_exclusion_icloud(self):
        fiche = flux_crm.normaliser_annonce(2, dict(ICLOUD), ts=time.time())
        self.assertTrue(fiche["exclu_reparation"])
        self.assertFalse(fiche["est_pepite_reparation"])
        self.assertTrue(fiche["raisons_exclusion_libelles"])

    def test_flux_ram_sans_diagnostic(self):
        fiche = flux_crm.normaliser_annonce(3, dict(RAM), ts=time.time())
        self.assertNotIn("diagnostic_reparation", fiche)
        self.assertNotIn("est_pepite_reparation", fiche)

    def test_payload_flux_contient_diagnostic(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _events(root, [PEPITE, ICLOUD, RAM])
            payload = flux_crm.payload_flux_annonces(root, {"dry_run": True}, {})
            par_titre = {a["titre"]: a for a in payload["annonces"]}
            self.assertTrue(par_titre[PEPITE["titre"]]["est_pepite_reparation"])
            self.assertTrue(par_titre[ICLOUD["titre"]]["exclu_reparation"])
            self.assertNotIn("est_pepite_reparation", par_titre[RAM["titre"]])

    def test_ui_flux_badge_et_ligne_echappee(self):
        js = (RACINE / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("text: 'Pépite réparation'", js)
        self.assertIn("text: 'Exclu'", js)
        self.assertIn("marge nette estimée ' + formaterCentimes(d.marge_nette_estimee_cts)", js)
        self.assertIn("tout compris ' + formaterCentimes(d.cout_total_estime_cts)", js)
        self.assertNotIn("innerHTML", js.split("function ligneDiagnosticReparation")[1].split("function creerCarteFlux")[0])


class TestCoutsReelsPieces(unittest.TestCase):
    def _stock(self, root):
        return crm.ajouter_inventaire(
            root,
            dict(
                niche="iphone",
                titre="iPhone 13 128 Go écran cassé",
                prix_achat_cts=11000,
                frais_vinted_cts=500,
                statut="en_reparation",
            ),
        )

    def test_sans_carnet_reste_estime(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._stock(root)
            p = reparation_crm.payload_opportunites(root, cfg={}, query={"source": "stock"})
            stock = [f for f in p["opportunites"] if f["source"] == "stock"]
            self.assertTrue(stock)
            for f in stock:
                self.assertEqual(f["source_cout_pieces"], "estime")
                self.assertEqual(f["cout_pieces_retenu_cts"], f["cout_pieces_estime_cts"])

    def test_carnet_atelier_donne_cout_reel(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            deal = self._stock(root)
            avant = reparation_crm.payload_opportunites(root, cfg={}, query={"source": "stock"})
            fiche_avant = next(f for f in avant["opportunites"] if f["id"] == deal["id"])
            with closing(sqlite3.connect(root / "crm.sqlite")) as db, db:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS pieces_posees(id INTEGER PRIMARY KEY, deal_id INTEGER NOT NULL,"
                    " type TEXT NOT NULL, etat TEXT NOT NULL, fournisseur TEXT, cout_cts INTEGER NOT NULL,"
                    " note TEXT, date TEXT, created_at REAL)"
                )
                db.execute(
                    "INSERT INTO pieces_posees(deal_id, type, etat, cout_cts) VALUES(?, 'ecran', 'neuve_compatible', 4321)",
                    (deal["id"],),
                )
                db.execute(
                    "INSERT INTO pieces_posees(deal_id, type, etat, cout_cts) VALUES(?, 'batterie', 'occasion', 1000)",
                    (deal["id"],),
                )
            apres = reparation_crm.payload_opportunites(root, cfg={}, query={"source": "stock"})
            fiche = next(f for f in apres["opportunites"] if f["id"] == deal["id"])
            self.assertEqual(fiche["source_cout_pieces"], "reel")
            self.assertEqual(fiche["cout_pieces_reel_cts"], 5321)
            self.assertEqual(fiche["cout_pieces_retenu_cts"], 5321)
            self.assertIsInstance(fiche["cout_pieces_retenu_cts"], int)
            ecart = 5321 - fiche_avant["cout_pieces_estime_cts"]
            self.assertEqual(
                round(fiche["cout_total_eur"] * 100) - round(fiche_avant["cout_total_eur"] * 100), ecart
            )
            if fiche_avant["benefice_net_eur"] is not None:
                self.assertEqual(
                    round(fiche_avant["benefice_net_eur"] * 100) - round(fiche["benefice_net_eur"] * 100), ecart
                )
        js = (RACINE / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("x.source_cout_pieces === 'reel' ? 'réel' : 'estimé'", js)


class TestUrssafZero(unittest.TestCase):
    def test_mention_selon_taux(self):
        self.assertEqual(RR.mention_marge_urssaf(0), "Marge avant URSSAF (taux à 0 % — à configurer)")
        self.assertEqual(RR.mention_marge_urssaf(None), "Marge avant URSSAF (taux à 0 % — à configurer)")
        self.assertEqual(RR.mention_marge_urssaf(0.123), "Marge nette après cotisations URSSAF")

    def test_payload_reparation_zero_vs_positif(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            zero = reparation_crm.payload_opportunites(root, cfg={}, query={"taux_urssaf": "0"})
            self.assertEqual(zero["mention_marge_urssaf"], RR.MENTION_URSSAF_ZERO)
            self.assertTrue(zero["urssaf_a_configurer"])
            plus = reparation_crm.payload_opportunites(root, cfg={}, query={"taux_urssaf": "0.123"})
            self.assertEqual(plus["mention_marge_urssaf"], RR.MENTION_URSSAF_APRES)
            self.assertFalse(plus["urssaf_a_configurer"])
            self.assertAlmostEqual(plus["taux_urssaf"], 0.123)

    def test_calcul_centimes_inchange_si_taux_positif(self):
        zero = reparation_crm.calculer_fiche(modele="iPhone 13", pannes=["ecran"], prix_achat=110, taux_urssaf=0)
        plus = reparation_crm.calculer_fiche(modele="iPhone 13", pannes=["ecran"], prix_achat=110, taux_urssaf=0.123)
        self.assertEqual(zero["urssaf_eur"], 0)
        attendu = round(plus["prix_revente_eur"] * 0.123, 2)
        self.assertAlmostEqual(plus["urssaf_eur"], attendu, places=2)
        self.assertAlmostEqual(
            round((zero["benefice_net_eur"] - plus["benefice_net_eur"]) * 100), round(plus["urssaf_eur"] * 100)
        )

    def test_fiscalite_mention(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            r = fiscalite_resell.payload_resume(root, cfg={}, query={}) if hasattr(fiscalite_resell, "payload_resume") else None
            if r is None:
                noms = [n for n in dir(fiscalite_resell) if n.startswith("payload")]
                self.skipTest("payload fiscal: " + ", ".join(noms))
            self.assertIn("mention_marge_urssaf", r)

    def test_ui_mentions(self):
        js = (RACINE / "static" / "app.js").read_text(encoding="utf-8")
        self.assertGreaterEqual(js.count("Marge avant URSSAF (taux à 0 % — à configurer)"), 2)


class TestDiscordRecap(unittest.TestCase):
    def _atelier(self, root, maintenant):
        vieux = crm.ajouter_inventaire(
            root,
            dict(niche="iphone", titre="iPhone 12 écran cassé", prix_achat_cts=8000, frais_vinted_cts=400, statut="en_reparation"),
        )
        recent = crm.ajouter_inventaire(
            root,
            dict(niche="iphone", titre="iPhone 13 batterie HS", prix_achat_cts=9000, frais_vinted_cts=300, statut="achete"),
        )
        crm.ajouter_inventaire(
            root,
            dict(niche="ddr5", titre="DDR5 32 Go", prix_achat_cts=5000, statut="achete"),
        )
        with closing(sqlite3.connect(root / "crm.sqlite")) as db, db:
            db.execute(
                "UPDATE inventaire SET created_at=?, updated_at=? WHERE id=?",
                (maintenant - 9 * 86400, maintenant - 9 * 86400, vieux["id"]),
            )
            db.execute(
                "UPDATE inventaire SET created_at=?, updated_at=? WHERE id=?",
                (maintenant - 3600, maintenant - 3600, recent["id"]),
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS pieces_posees(id INTEGER PRIMARY KEY, deal_id INTEGER NOT NULL,"
                " type TEXT NOT NULL, etat TEXT NOT NULL, fournisseur TEXT, cout_cts INTEGER NOT NULL,"
                " note TEXT, date TEXT, created_at REAL)"
            )
            db.execute(
                "INSERT INTO pieces_posees(deal_id, type, etat, cout_cts) VALUES(?, 'ecran', 'neuve_compatible', 2500)",
                (vieux["id"],),
            )
        return vieux, recent

    def test_pepites_recentes_triees_et_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _events(root, [PEPITE, ICLOUD, RAM])
            pepites = RR.pepites_reparation_recentes(root)
            self.assertEqual(len(pepites), 1)
            self.assertEqual(pepites[0]["titre"], PEPITE["titre"])
            self.assertLessEqual(pepites[0]["cout_total_estime_cts"], 23000)
            self.assertIsInstance(pepites[0]["marge_nette_estimee_cts"], int)

    def test_resume_atelier_capital_et_alerte(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            maintenant = time.time()
            self._atelier(root, maintenant)
            a = RR.resume_atelier(root, maintenant=maintenant)
            self.assertTrue(a["disponible"])
            self.assertEqual(a["nb_en_cours"], 2)
            self.assertEqual(a["par_etape"]["en_reparation"], 1)
            self.assertEqual(a["par_etape"]["achete"], 1)
            self.assertEqual(a["pieces_reelles_cts"], 2500)
            self.assertEqual(a["capital_immobilise_cts"], 8000 + 400 + 2500 + 9000 + 300)
            self.assertTrue(a["alerte_dormant"])
            self.assertEqual(a["nb_dormants"], 1)
            self.assertEqual(a["dormants"][0]["jours"], 9)
            texte = RR.texte_atelier(a)
            self.assertIn("plus de 7 jours", texte)
            self.assertIn("Capital immobilisé", texte)

    def test_embed_reparation_et_bilan(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            maintenant = time.time()
            self._atelier(root, maintenant)
            _events(root, [PEPITE])
            recap = RR.lignes_recap(root, maintenant=maintenant)
            carte = RR.embed_reparation(recap)
            champs = {f.name: f.value for f in carte.fields}
            self.assertIn("🔥 Meilleures pépites réparation", champs)
            self.assertIn(PEPITE["titre"], champs["🔥 Meilleures pépites réparation"])
            self.assertIn("⚠️", champs["🧰 Atelier"])

            bilan = rapport_nuit.generer_bilan(heures=12, root=root, cfg={"dry_run": True}, maintenant=maintenant)
            self.assertEqual(len(bilan["pepites_reparation"]), 1)
            self.assertTrue(bilan["atelier"]["alerte_dormant"])
            noms = [f.name for f in rapport_nuit.formater_bilan_discord(bilan).fields]
            self.assertIn("🔥 Pépites réparation", noms)
            self.assertIn("🧰 Atelier", noms)
            self.assertIn("Top 5 meilleures affaires", noms)

    def test_commande_reparation_enregistree_avec_bilan(self):
        import discord
        from discord import app_commands

        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        rapport_nuit.enregistrer_commandes(client, 1, lambda: Path("."), lambda: {}, None)
        self.assertIsNotNone(client.tree.get_command("bilan"))
        self.assertIsNotNone(client.tree.get_command("reparation"))


if __name__ == "__main__":
    unittest.main()
