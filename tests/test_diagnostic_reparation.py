"""Tests complets : diagnostic_reparation, embeds Discord Pépites Réparation et correctif studio_revente."""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

import discord_achat
import diagnostic_reparation as DR
import niches
import studio_revente
import style_discord


class TestDiagnosticReparation(unittest.TestCase):
    def test_pepite_iphone_13_ecran_casse_centimes(self):
        res = DR.diagnostiquer_annonce_iphone(
            "iPhone 13 128 Go écran cassé",
            "Vitre avant fissurée, Face ID OK, batterie 88%, débloqué tout opérateur, sans iCloud.",
            prix_annonce_cts=11000,
        )
        self.assertFalse(res["exclu"])
        self.assertEqual(res["modele"], "iPhone 13")
        self.assertEqual(res["stockage_go"], 128)
        self.assertEqual(res["pannes"], ["ecran"])
        self.assertIsInstance(res["prix_annonce_cts"], int)
        self.assertIsInstance(res["frais_estimes_cts"], int)
        self.assertIsInstance(res["cout_pieces_estime_cts"], int)
        self.assertIsInstance(res["cout_total_estime_cts"], int)
        self.assertIsInstance(res["prix_revente_estime_cts"], int)
        self.assertIsInstance(res["marge_nette_estimee_cts"], int)
        self.assertEqual(res["cout_pieces_estime_cts"], 7200)
        self.assertEqual(
            res["cout_total_estime_cts"],
            res["prix_annonce_cts"] + res["frais_estimes_cts"] + res["cout_pieces_estime_cts"],
        )
        self.assertLessEqual(res["cout_total_estime_cts"], 23000)
        self.assertGreaterEqual(res["marge_nette_estimee_cts"], 5500)
        self.assertGreaterEqual(res["score_confiance"], 60)
        self.assertTrue(res["est_pepite_reparation"])

    def test_detection_toutes_pannes_courantes(self):
        res = DR.diagnostiquer_annonce_iphone(
            "iPhone 12 Pro 256 Go",
            (
                "Ligne verte sur OLED HS, vitre arrière cassée, batterie 74% service, "
                "châssis plié, Face ID HS, caméra arrière floue, ne charge plus."
            ),
            prix_annonce_cts=6000,
        )
        self.assertFalse(res["exclu"])
        self.assertEqual(
            res["pannes"],
            ["ecran", "vitre_arriere", "batterie", "chassis", "face_id", "camera", "connecteur_charge"],
        )
        self.assertGreater(res["malus_revente_cts"], 0)
        self.assertLess(res["prix_revente_estime_cts"], res["prix_revente_brut_cts"])

    def test_face_id_hs_applique_malus_fort_revente(self):
        sans_face_id = DR.diagnostiquer_annonce_iphone(
            "iPhone 13 128 Go écran cassé",
            "Écran fissuré, Face ID HS, batterie 87%.",
            prix_annonce_cts=11000,
        )
        avec_face_id = DR.diagnostiquer_annonce_iphone(
            "iPhone 13 128 Go écran cassé",
            "Écran fissuré, Face ID OK, batterie 87%.",
            prix_annonce_cts=11000,
        )
        self.assertIn("face_id", sans_face_id["pannes"])
        self.assertNotIn("face_id", avec_face_id["pannes"])
        self.assertGreaterEqual(sans_face_id["malus_revente_cts"], 6500)
        self.assertLess(sans_face_id["prix_revente_estime_cts"], avec_face_id["prix_revente_estime_cts"])
        self.assertLess(sans_face_id["score_confiance"], avec_face_id["score_confiance"])

    def test_exclusions_bloquantes_fermes(self):
        cas = [
            ("iPhone 13 iCloud verrouillé", "Bloqué sur compte iCloud", "icloud"),
            ("iPhone 12 bloqué opérateur", "IMEI blacklisté SFR", "operateur_imei"),
            ("iPhone 14 pour pièces carte mère HS", "Carte mère HS suite oxydation", "carte_mere_hs"),
            ("iPhone 13 ne s'allume plus", "Vendu en l'état sans raison connue", "ne_sallume_plus"),
            ("iPhone 13 profil MDM", "MDM entreprise actif", "mdm_vole"),
        ]
        for titre, desc, code in cas:
            res = DR.diagnostiquer_annonce_iphone(titre, desc, prix_annonce_cts=7000)
            self.assertTrue(res["exclu"], titre)
            self.assertIn(code, res["raisons_exclusion"], titre)
            self.assertFalse(res["est_pepite_reparation"], titre)
            self.assertEqual(res["score_confiance"], 0, titre)

    def test_ne_sallume_plus_accepte_si_cause_batterie_explicite(self):
        res = DR.diagnostiquer_annonce_iphone(
            "iPhone 12 128 Go ne s'allume plus",
            "Ne s'allume plus car batterie HS à changer, écran intact, sans iCloud.",
            prix_annonce_cts=9000,
        )
        self.assertFalse(res["exclu"])
        self.assertEqual(res["pannes"], ["batterie"])
        self.assertTrue(res["est_pepite_reparation"])

    def test_seuils_configurables_plafond_et_marge(self):
        res = DR.diagnostiquer_annonce_iphone(
            "iPhone 13 128 Go écran cassé",
            "Écran fissuré, batterie 89%, Face ID OK.",
            prix_annonce_cts=16000,
            plafond_total_cts=23000,
            marge_min_cts=5500,
        )
        # 160€ + ~13.69€ frais + 72€ écran > 230€ -> pas pépite
        self.assertGreater(res["cout_total_estime_cts"], 23000)
        self.assertFalse(res["est_pepite_reparation"])

        res_assoupli = DR.diagnostiquer_annonce_iphone(
            "iPhone 13 128 Go écran cassé",
            "Écran fissuré, batterie 89%, Face ID OK.",
            prix_annonce_cts=16000,
            plafond_total_cts=28000,
            marge_min_cts=2000,
        )
        self.assertTrue(res_assoupli["est_pepite_reparation"])

    def test_integration_niches_analyse_iphone(self):
        cfg = {"niches_actives": ["iphone"], "plafond_euros": 230, "budget_reparation_cts": 23000}
        d = {
            "id": "99901",
            "titre": "iPhone 13 128 Go écran cassé",
            "description": "Vitre avant cassée, Face ID OK, batterie 86%, débloqué tout opérateur.",
            "prix": 110.0,
            "disponible": True,
            "url": "https://www.vinted.fr/items/99901-iphone-13",
        }
        item = niches.analyse_iphone(d, cfg)
        self.assertIn("diagnostic_reparation", item)
        self.assertEqual(item["pannes_detectees"], ["ecran"])
        self.assertTrue(item["est_pepite_reparation"])


class TestEmbedsDiscordReparation(unittest.TestCase):
    def test_embed_pepite_reparation_enrichi(self):
        x = {
            "niche": "iphone",
            "titre": "iPhone 13 128 Go écran cassé",
            "description": "Écran fissuré, batterie 88%, Face ID OK, sans iCloud.",
            "prix": 11000,
            "url": "https://www.vinted.fr/items/123456-iphone-13",
        }
        e = style_discord.embed_pepite_reparation(x, action="Vérifier et acheter")
        self.assertIn("🔥 Pépite réparation", e.title)
        noms_champs = [f.name for f in e.fields]
        self.assertIn("🔧 Pannes détectées", noms_champs)
        self.assertIn("🧩 Coût pièces estimé", noms_champs)
        self.assertIn("💳 Coût tout compris", noms_champs)
        self.assertIn("🏷️ Revente estimée", noms_champs)
        self.assertIn("💰 Marge nette estimée", noms_champs)
        valeurs = {f.name: f.value for f in e.fields}
        self.assertIn("Écran", valeurs["🔧 Pannes détectées"])
        self.assertIn("230.00 € max", valeurs["💳 Coût tout compris"])

    def test_embed_autobuy_alerte_iphone_enrichi_et_ddr5_intact(self):
        x_ram = {
            "niche": "ddr5",
            "titre": "Corsair DDR5 32 Go",
            "description": "Kit testé OK",
            "go": 32,
            "format": "DIMM",
            "prix": 6500,
        }
        e_ram = style_discord.embed_autobuy_alerte(x_ram, {"dry_run": True}, "Simulation")
        self.assertEqual(len(e_ram.fields), 0)
        self.assertNotIn("Pépite réparation", e_ram.title)

        x_ip = {
            "niche": "iphone",
            "modele": "iPhone 13",
            "go": 128,
            "titre": "iPhone 13 128 Go écran cassé",
            "description": "Vitre avant fissurée, batterie 90%, Face ID OK.",
            "prix": 11000,
        }
        e_ip = style_discord.embed_autobuy_alerte(x_ip, {"dry_run": True}, "Simulation")
        self.assertIn("🔥 Pépite réparation", e_ip.title)
        self.assertGreaterEqual(len(e_ip.fields), 5)

    def test_notify_discord_enrichit_alerte_iphone(self):
        envoyes = []

        class FakeMsg:
            id = 42

        class FakeChannel:
            async def send(self, content="", embed=None, view=None, allowed_mentions=None):
                envoyes.append((content, embed, view))
                return FakeMsg()

        class FakeEngine:
            def __init__(self, root):
                self.root = root
                self.cfg = {"proprietaire_id": 123, "dry_run": True, "plafond_euros": 230, "budget_reparation_cts": 23000}

            def valid(self, x):
                return True

        with tempfile.TemporaryDirectory() as td:
            eng = FakeEngine(Path(td))
            ch = FakeChannel()
            x = {
                "id": "ip1",
                "ts": 0,
                "niche": "iphone",
                "modele": "iPhone 13",
                "go": 128,
                "titre": "iPhone 13 128 Go écran cassé",
                "description": "Écran fissuré, batterie 88%, Face ID OK.",
                "prix": 8000,
                "url": "https://www.vinted.fr/items/123456-iphone-13",
            }
            asyncio.run(discord_achat.notify(ch, eng, x))
            self.assertEqual(len(envoyes), 1)
            embed = envoyes[0][1]
            self.assertIn("BONNE AFFAIRE iPhone 13 128 Go", embed.title)
            self.assertTrue(x.get("est_pepite_reparation"))


class TestStudioReventeNotesPrivees(unittest.TestCase):
    def test_notes_internes_deal_crm_ne_fuient_jamais(self):
        deal_crm = {
            "id": 42,
            "statut": "en_stock",
            "date_achat": "2026-12-25",
            "niche": "iphone",
            "titre": "iPhone 13 128 Go",
            "prix_achat_cts": 9500,
            "cout_reparation_cts": 4500,
            "prix_revente_estime_cts": 28000,
            "notes": "Acheté 95€ à Karim 0612345678, négo dure, marge visée 130€ !",
            "notes_internes": "SECRET_INTERNE_CRM_99",
            "notes_privees": "IBAN FR76 3000 1007",
        }
        annonce = studio_revente.generer_annonce_revente(deal_crm)
        tout = annonce["titre"] + "\n" + annonce["description"] + "\n" + " ".join(annonce["a_confirmer"])
        for secret in ("Karim", "0612345678", "95€", "130€", "SECRET_INTERNE_CRM_99", "FR76", "négo"):
            self.assertNotIn(secret, tout)

    def test_lignes_internes_et_contacts_filtres_dans_notes_directes(self):
        notes_mixtes = (
            "Écran neuf et batterie changée, article testé.\n"
            "[INTERNE] Acheté 80€ sur LBC, vendeur lucas@example.com 06 11 22 33 44\n"
            "Note interne : marge visée 75€\n"
            "Vendu avec boîte d'origine."
        )
        annonce = studio_revente.generer_annonce_revente(
            dict(niche="iphone", titre="iPhone 12 128 Go", notes=notes_mixtes)
        )
        desc = annonce["description"]
        self.assertIn("boîte d'origine", desc)
        for secret in ("[INTERNE]", "80€", "lucas@example.com", "06 11 22 33 44", "marge visée", "Note interne"):
            self.assertNotIn(secret, desc)

    def test_brouillon_vinted_ne_stocke_pas_notes_internes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            deal = {
                "id": 7,
                "statut": "en_stock",
                "niche": "ddr5",
                "titre": "DDR5 32 Go DIMM",
                "notes": "SECRET_DEAL_INTERNE_42 acheté 40€",
                "notes_publiques": "Kit testé et fonctionnel",
            }
            b = studio_revente.creer_brouillon_vinted(root, deal)
            self.assertNotIn("SECRET_DEAL_INTERNE_42", b["description"])
            self.assertIn("Kit testé", b["description"])
            apercu = (root / "brouillons_vinted" / b["id"] / "apercu.html").read_text(encoding="utf-8")
            self.assertNotIn("SECRET_DEAL_INTERNE_42", apercu)


if __name__ == "__main__":
    unittest.main()
