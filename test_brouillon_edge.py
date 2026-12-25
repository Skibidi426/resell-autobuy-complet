"""Brouillon Vinted dans Edge : remplissage sur clic explicite, jamais de clic du bot.

Aucun accès à Vinted : la page de vente est une copie factice servie localement.
"""
import asyncio
import contextlib
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from playwright.async_api import Error as PlaywrightError

import brouillon_vinted as B
import studio_revente as S
from test_annonces_fideles import photo_tournee
from test_revente_style_ia import RoutesReventeIA

FORMULAIRE = """<!doctype html><meta charset="utf-8"><title>Vends</title>
<input type="file" accept="image/*" multiple>
<input name="title"><textarea name="description"></textarea>
<label>Prix <input name="price" inputmode="decimal"></label>
<button onclick="note('brouillon')">Enregistrer le brouillon</button>
<button onclick="note('publier')">Ajouter</button>
<form onsubmit="note('envoi');return false"><input name="autre"></form>
<script>window.clics=[];function note(x){clics.push(x)}
document.querySelector('[type=file]').onchange=e=>{window.photos=e.target.files.length}</script>"""


def brouillon(root, photos=2, **kw):
    article = dict(titre="iPhone 13 128 Go", niche="iphone", etat="Bon état", notes="Testé. Face ID HS.",
                   prix_conseille=150, **kw)
    return S.creer_brouillon_vinted(root, article, photos=[photo_tournee()] * photos)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.addCleanup(setattr, B, "_processus", None)

    def fiche(self, ident):
        return json.loads((S.dossier_brouillon(self.root, ident) / "edge.json").read_text(encoding="utf-8"))


class Lancement(Base):
    def test_action_explicite_obligatoire(self):
        b = brouillon(self.root, photos=0)
        with patch.object(B.subprocess, "Popen") as popen:
            for refus in (False, None, 1, "oui"):
                with self.assertRaises(ValueError):
                    B.lancer(self.root, b["id"], action_explicite=refus)
            with self.assertRaises(ValueError):
                B.lancer(self.root, "../ailleurs", action_explicite=True)
            with self.assertRaises(ValueError):
                B.lancer(self.root, "inconnu", action_explicite=True)
            popen.assert_not_called()

    def test_une_seule_fenetre_et_profil_libre(self):
        b = brouillon(self.root, photos=0)
        with patch.object(B.subprocess, "Popen") as popen, patch.object(B, "profil_occupe", return_value=True):
            with self.assertRaisesRegex(ValueError, "déjà ouvert"):
                B.lancer(self.root, b["id"], action_explicite=True)
            popen.assert_not_called()
        with patch.object(B.subprocess, "Popen") as popen, patch.object(B, "profil_occupe", return_value=False):
            popen.return_value.poll.return_value = None
            self.assertEqual(B.lancer(self.root, b["id"], action_explicite=True)["etat"], "ouverture")
            with self.assertRaisesRegex(ValueError, "déjà ouvert"):
                B.lancer(self.root, b["id"], action_explicite=True)
            self.assertEqual(popen.call_count, 1)
            self.assertIn(b["id"], popen.call_args.args[0])
            popen.return_value.poll.return_value = 0
            self.assertEqual(B.etat(self.root, b["id"])["etat"], "ferme")

    def test_adresse_du_formulaire_stricte(self):
        self.assertTrue(B._formulaire("https://www.vinted.fr/items/new?ref=menu"))
        for url in ("http://www.vinted.fr/items/new", "https://www.vinted.fr.piege.example/items/new",
                    "https://piege.example/items/new", "https://www.vinted.fr/items/123"):
            self.assertFalse(B._formulaire(url), url)

    def test_le_code_ne_clique_pas_et_ne_cache_rien(self):
        source = Path(B.__file__).read_text(encoding="utf-8")
        for interdit in (".click(", ".press(", ".tap(", "dispatch_event", "requestSubmit", "AutomationControlled"):
            self.assertNotIn(interdit, source)


class DansEdge(Base):
    def ouvrir(self, b, html, action, **kw):
        """Joue `executer` dans un vrai Edge sans fenêtre, tout le réseau étant intercepté."""
        vues = []

        async def scenario():
            page_html = dict(html=html)
            contexte = {}

            async def preparer(ctx):
                contexte["ctx"] = ctx

                async def servir(route):
                    vues.append(route.request.url)
                    await route.fulfill(content_type="text/html; charset=utf-8", body=page_html["html"])

                await ctx.route("**/*", servir)

            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profil:
                tache = asyncio.create_task(B.executer(self.root, b["id"], profil=Path(profil) / "Edge", headless=True,
                                                       preparer=preparer, pas=0.1, **kw))
                try:
                    await action(tache, contexte, page_html)
                finally:
                    if not tache.done() and contexte.get("ctx"):
                        # Le programme s'arrête dès la fermeture : la réponse peut se perdre.
                        with contextlib.suppress(PlaywrightError):
                            await contexte["ctx"].close()
                    resultat = await asyncio.wait_for(tache, 30)
            return resultat

        return asyncio.run(scenario()), vues

    async def attendre(self, ident, voulu, delai=30):
        fin = time.monotonic() + delai
        while time.monotonic() < fin:
            try:
                if self.fiche(ident)["etat"] == voulu:
                    return
            except (OSError, ValueError):
                pass
            await asyncio.sleep(0.05)
        self.fail(f"état {voulu} jamais atteint")

    def test_edge_remplit_sans_cliquer(self):
        b = brouillon(self.root)
        lu = {}

        async def action(tache, contexte, _):
            await self.attendre(b["id"], "pret")
            page = contexte["ctx"].pages[0]
            lu.update(await page.evaluate("""() => ({titre: document.querySelector('[name=title]').value,
              description: document.querySelector('[name=description]').value,
              prix: document.querySelector('[name=price]').value, photos: window.photos, clics: window.clics})"""))
            lu["fiche"] = self.fiche(b["id"])
            self.assertFalse(tache.done())  # la fenêtre reste à l'utilisateur

        resultat, vues = self.ouvrir(b, FORMULAIRE, action)
        self.assertEqual(resultat, "ferme")
        self.assertEqual((lu["titre"], lu["prix"], lu["photos"], lu["clics"]), (b["titre"], "150,00", 2, []))
        self.assertIn("Face ID HS", lu["description"])
        self.assertEqual(lu["fiche"]["remplis"], ["2 photo(s)", "titre", "description", "prix"])
        self.assertEqual(lu["fiche"]["a_la_main"], ["catégorie, marque et état"])
        self.assertIn("Enregistrer le brouillon", lu["fiche"]["message"])
        self.assertTrue(all(u.startswith("https://www.vinted.fr/") for u in vues), vues)

    def test_edge_attend_la_connexion_puis_remplit(self):
        b = brouillon(self.root, photos=0)

        async def action(tache, contexte, page_html):
            await self.attendre(b["id"], "attente")
            self.assertIn("Connecte-toi", self.fiche(b["id"])["message"])
            page_html["html"] = FORMULAIRE.replace("<input name=\"title\">", '<input name="title" value="Déjà écrit">')
            await contexte["ctx"].pages[0].goto(B.URL)
            await self.attendre(b["id"], "pret")
            fiche = self.fiche(b["id"])
            self.assertEqual(fiche["remplis"], ["description", "prix"])
            self.assertIn("titre (déjà rempli, pas remplacé)", fiche["a_la_main"])

        self.ouvrir(b, "<h1>Se connecter</h1>", action)
        self.assertEqual(self.fiche(b["id"])["etat"], "ferme")

    def test_edge_formulaire_inconnu_rien_d_invente(self):
        b = brouillon(self.root, photos=1)

        async def action(tache, contexte, _):
            await asyncio.wait_for(asyncio.shield(tache), 40)

        resultat, _ = self.ouvrir(b, "<h1>Nouvelle page</h1><button>Ajouter</button>", action, attente=1.0)
        self.assertEqual(resultat, "erreur")
        self.assertIn("introuvable", self.fiche(b["id"])["message"])

    def test_edge_champ_deja_rempli_garde(self):
        b = brouillon(self.root, photos=0)

        async def scenario():
            from playwright.async_api import async_playwright

            async with async_playwright() as pw:
                edge = await pw.chromium.launch(channel="msedge", headless=True)
                try:
                    page = await edge.new_page()
                    await page.set_content(FORMULAIRE.replace('<input name="price"', '<input name="cout"'))
                    await page.fill('[name="title"]', "Mon titre")
                    resultat = await B.remplir(page, b, S.dossier_brouillon(self.root, b["id"]))
                    return resultat, await page.input_value('[name="title"]')
                finally:
                    await edge.close()

        (remplis, a_la_main), titre = asyncio.run(scenario())
        self.assertEqual(titre, "Mon titre")
        self.assertEqual(remplis, ["description", "prix"])  # le prix est retrouvé par son étiquette
        self.assertIn("titre (déjà rempli, pas remplacé)", a_la_main)
        self.assertIn("photos (aucune dans le brouillon)", a_la_main)


class RouteEdge(RoutesReventeIA):
    def test_route_et_bouton_edge(self):
        from playwright.sync_api import sync_playwright

        b = brouillon(self.root, photos=0)
        chemin = f"/api/revente/brouillons/{b['id']}/edge"
        self.addCleanup(setattr, B, "_processus", None)
        with patch.object(B.subprocess, "Popen") as popen, patch.object(B, "profil_occupe", return_value=False):
            popen.return_value.poll.return_value = None
            self.assertEqual(self._req("POST", chemin, dict(action_explicite=False))[0], 400)
            popen.assert_not_called()
            with sync_playwright() as p:
                edge = p.chromium.launch(channel="msedge", headless=True)
                try:
                    page = edge.new_page()
                    page.goto(self.httpd.origin)
                    page.click('[data-tab="revente"]')
                    page.get_by_role("button", name="Remplir dans Edge").click()
                    page.locator("#brouillons").get_by_text("Ouverture d'Edge").wait_for()
                finally:
                    edge.close()
            # Playwright démarre aussi des processus : seuls les nôtres comptent.
            lances = [c for c in popen.call_args_list if b["id"] in c.args[0]]
            self.assertEqual(len(lances), 1)


# Les tests hérités sont déjà joués dans leur propre fichier.
for _nom in [n for n in dir(RoutesReventeIA) if n.startswith("test")]:
    setattr(RouteEdge, _nom, None)
del RoutesReventeIA


if __name__ == "__main__":
    unittest.main()
