"""Report Studio vers le formulaire Vinted : fermé par défaut, fausse page seulement."""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import brouillon_vinted
import studio_chatgpt as SC
from fichiers import lire_json
from tests.test_studio_chatgpt import Base, _b64, _jpeg


class ReportFerme(Base):
    def pret_relu(self):
        ident = self.demande()
        SC.enregistrer_resultat(self.root, ident, {"reponse_collee": "Titre : iPhone 13\nDescription : Écran cassé.\nPrix : 150 €"})
        SC.ajouter_couverture(self.root, ident, _b64(_jpeg((300, 400), (200, 180, 40))))
        bid = SC.creer_brouillon_local(self.root, ident)["brouillon"]["id"]
        SC.valider_relecture(self.root, ident, bid)
        return ident, bid

    def test_dry_run_ou_drapeau_coupe_n_ouvre_pas_edge(self):
        ident, bid = self.pret_relu()
        with patch("brouillon_vinted.lancer", side_effect=AssertionError("Edge ne doit pas s'ouvrir")):
            with self.assertRaises(SC.StudioErreur):
                SC.reporter_vers_vinted(self.root, ident, bid, {"dry_run": True}, action_explicite=True)
            (self.root / "studio_chatgpt_reglages.json").write_text('{"report_vinted": true}', encoding="utf-8")
            with self.assertRaises(SC.StudioErreur):
                SC.reporter_vers_vinted(self.root, ident, bid, {"dry_run": True}, action_explicite=True)
            (self.root / "studio_chatgpt_reglages.json").write_text('{"report_vinted": false}', encoding="utf-8")
            with self.assertRaises(SC.StudioErreur):
                SC.reporter_vers_vinted(self.root, ident, bid, {"dry_run": False}, action_explicite=True)

    def test_brouillon_non_relu_refuse(self):
        ident = self.demande()
        SC.enregistrer_resultat(self.root, ident, {"reponse_collee": "Titre : iPhone 13\nDescription : Écran cassé.\nPrix : 150 €"})
        bid = SC.creer_brouillon_local(self.root, ident)["brouillon"]["id"]
        (self.root / "studio_chatgpt_reglages.json").write_text('{"report_vinted": true}', encoding="utf-8")
        with patch("brouillon_vinted.lancer", side_effect=AssertionError("Edge ne doit pas s'ouvrir")):
            with self.assertRaises(SC.StudioErreur):
                SC.reporter_vers_vinted(self.root, ident, bid, {"dry_run": False}, action_explicite=True)

    def test_clic_explicite_prepare_sans_publier(self):
        ident, bid = self.pret_relu()
        (self.root / "studio_chatgpt_reglages.json").write_text('{"report_vinted": true}', encoding="utf-8")
        with patch("brouillon_vinted.lancer", return_value={"etat": "ouverture", "message": "Ouverture d'Edge…"}) as lancer:
            out = SC.reporter_vers_vinted(self.root, ident, bid, {"dry_run": False}, action_explicite=True)
        lancer.assert_called_once_with(self.root, bid, action_explicite=True)
        self.assertFalse(out["publication_auto"])
        garde = lire_json(self.root / "brouillons_vinted" / bid / "annonce.json")
        self.assertFalse(garde["publie"])
        self.assertEqual(garde["photos"][0]["fichier"], "studio_01.jpg")


class VerrouVinted(unittest.TestCase):
    def test_report_refuse_si_le_verrou_est_pris(self):
        import acces_vinted
        import studio_revente

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        brouillon = studio_revente.creer_brouillon_vinted(root, dict(titre="iPhone 13", prix_conseille=150))
        with acces_vinted.essayer(root) as libre:
            self.assertTrue(libre)
            etat = asyncio.run(brouillon_vinted.executer(root, brouillon["id"], profil=root / "Edge-test", headless=True, attente=0.2))
        self.assertEqual(etat, "erreur")
        self.assertIn("accès Vinted", lire_json(root / "brouillons_vinted" / brouillon["id"] / "edge.json")["message"])


class FaussePage(unittest.TestCase):
    def test_remplir_met_la_couverture_en_premier_sans_cliquer(self):
        from playwright.async_api import async_playwright

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        dossier = Path(tmp.name)
        (dossier / "studio_01.jpg").write_bytes(_jpeg((40, 50), (200, 180, 40)))
        (dossier / "studio_02.jpg").write_bytes(_jpeg((40, 50), (20, 40, 80)))
        brouillon = dict(
            titre="iPhone 13",
            description="Écran cassé.",
            prix_conseille=150,
            photos=[dict(fichier="studio_01.jpg"), dict(fichier="studio_02.jpg")],
        )
        html = """<!doctype html><html><body>
        <input name="title"><textarea name="description"></textarea><input name="price">
        <input type="file" multiple>
        <button type="button" id="publier">Ajouter</button>
        <script>window.clics = 0; document.getElementById('publier').onclick = () => { window.clics += 1; };</script>
        </body></html>"""

        async def scenario():
            async with async_playwright() as pw:
                nav = await pw.chromium.launch(channel="msedge", headless=True)
                page = await nav.new_page()
                await page.set_content(html)
                remplis, _ = await brouillon_vinted.remplir(page, brouillon, dossier)
                valeurs = dict(
                    titre=await page.input_value('input[name="title"]'),
                    description=await page.input_value('textarea[name="description"]'),
                    prix=await page.input_value('input[name="price"]'),
                    fichiers=await page.eval_on_selector('input[type="file"]', "e => [...e.files].map(f => f.name)"),
                    clics=await page.evaluate("window.clics"),
                )
                await nav.close()
                return remplis, valeurs

        remplis, valeurs = asyncio.run(scenario())
        self.assertIn("titre", remplis)
        self.assertEqual(valeurs["titre"], "iPhone 13")
        self.assertEqual(valeurs["description"], "Écran cassé.")
        self.assertEqual(valeurs["fichiers"], ["studio_01.jpg", "studio_02.jpg"])
        self.assertEqual(valeurs["clics"], 0)


if __name__ == "__main__":
    unittest.main()
