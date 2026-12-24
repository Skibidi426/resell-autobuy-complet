"""Régressions du parcours et de la mémoire des annonces, sur de fausses pages.

Aucun navigateur, aucun réseau : `FakeBuyPage` répond à la place de Vinted.
"""
import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import vinted_searcher as vs
from achat import Achat
from searcher import config, database, ingest
from test_vinted_perf import ITEM, FakeBuyPage, FakeContext


class PageLente(FakeBuyPage):
    """Recap ouvert ou rendu après un délai, mesuré sur une horloge simulée."""

    def __init__(self, horloge, ouverture=0, rendu=0, **scenario):
        super().__init__(scenario)
        self.horloge, self.ouverture, self.rendu = horloge, ouverture, rendu

    async def wait_for_url(self, *args, **kwargs):
        if self.ouverture:
            self.horloge["t"] += 8
            raise TimeoutError
        await super().wait_for_url()

    async def evaluate(self, script, arg=None):
        if self.ouverture and self.horloge["t"] >= self.ouverture and not self.gotos[1:]:
            self.url = "https://www.vinted.fr/checkout?purchase_id=1"
        if "captcha-delivery" in script and "header--login-button" not in script:
            return bool(self.scenario.get("captcha")) and "/checkout" in self.url
        if isinstance(arg, dict) and "prix" in arg:
            if arg.get("payer") and self.scenario.get("clic_puis_navigation"):
                self.pay_calls += 1
                self.url = "https://www.vinted.fr/payment/3ds"
                raise RuntimeError("Execution context was destroyed")
            if self.horloge["t"] < self.rendu:
                return None
        return await super().evaluate(script, arg)


class Parcours(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = dict(config(), dry_run=False, autorisation_plateforme=True,
                        point_relais=["Relais d'essai — 1 rue du Test"])
        ingest(self.root, ITEM, self.cfg)
        with database(self.root) as db:
            ident, data, ts = db.execute("SELECT id,data,ts FROM events").fetchone()
        self.x = dict(json.loads(data), id=ident, ts=ts)
        self.horloge = {"t": 0.0}

    def commander(self, page):
        moteur = Achat(self.root, self.cfg, page)
        moteur.pw_context = FakeContext([page])
        moteur.notifier = AsyncMock()
        dormir = asyncio.sleep

        async def sommeil(delai):
            self.horloge["t"] += delai
            await dormir(0)

        async def lancer():
            try:
                return await moteur.execute(self.x)
            except RuntimeError as exc:
                return repr(exc)

        with patch("asyncio.sleep", sommeil):
            return moteur, asyncio.run(lancer())

    def test_recapitulatif_ouvert_apres_70_secondes(self):
        """Délai déjà observé sur Vinted ; l'attente était tombée à 40 s."""
        moteur, r = self.commander(PageLente(self.horloge, ouverture=70))
        self.assertIn("Paiement demandé", r)

    def test_recapitulatif_lent_a_s_afficher(self):
        moteur, r = self.commander(PageLente(self.horloge, rendu=15))
        self.assertIn("Paiement demandé", r)

    def test_attente_bornee_en_temps_reel(self):
        """Limitée en nombre de lectures, elle durait 50 s au lieu de 20 sur un PC chargé."""
        page = PageLente(self.horloge, rendu=10_000)
        lectures = []

        async def lente(script, arg=None, vrai=page.evaluate):
            if isinstance(arg, dict) and "prix" in arg:
                lectures.append(1)
                self.horloge["t"] += 0.5
            return await vrai(script, arg)

        page.evaluate = lente
        with patch("achat.time.monotonic", lambda: self.horloge["t"]):
            _, r = self.commander(page)
        self.assertIn("non vérifiable", r)
        self.assertLess(self.horloge["t"], 22)

    def test_la_page_a_valider_reste_ouverte(self):
        """L'alerte demandait une validation manuelle, puis Edge quittait la page."""
        page = PageLente(self.horloge, captcha=True)
        moteur, r = self.commander(page)
        self.assertIn("Vérification", r)
        self.assertIn("/checkout", page.url)
        self.assertEqual(page.pay_calls, 0)
        self.assertFalse(moteur.pending)

    def test_clic_payer_suivi_d_une_navigation(self):
        """Clic parti mais réponse perdue : la commande reste engagée, Edge sur la banque."""
        page = PageLente(self.horloge, clic_puis_navigation=True)
        moteur, _ = self.commander(page)
        self.assertEqual(page.pay_calls, 1)
        self.assertIn("/payment", page.url)
        self.assertTrue(moteur.pending)


class Memoire(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_ancien_fichier_importe_une_seule_fois(self):
        """Les 4000 anciennes annonces étaient réimportées à chaque lecture."""
        ids = [str(9_000_000_000 + n) for n in range(4000)]
        (self.root / "vinted_vus.json").write_text(json.dumps(ids), encoding="utf-8")
        with patch.object(vs, "lire_json", wraps=vs.lire_json) as lire:
            self.assertEqual(vs._deja_vus(self.root), set(ids))
            debut = time.perf_counter()
            for n in range(96):
                self.assertFalse(vs.doit_revoir(self.root, ids[n], "5.00"))
            self.assertLess(time.perf_counter() - debut, 5)
        self.assertEqual(lire.call_count, 1)

    def test_passe_rapide_avec_beaucoup_d_annonces_vues(self):
        with database(self.root) as db:
            db.executemany("INSERT INTO vinted_vus VALUES(?,?,?)",
                           [(str(n), 100, 0.0) for n in range(1, 4001)])
        with patch.object(vs, "lire_catalogue_page", lambda *a, **k: []):
            debut = time.perf_counter()
            vs.produire_une_fois(self.root, {}, None)
        self.assertLess(time.perf_counter() - debut, 1)

    def test_prix_de_fiche_different_du_catalogue(self):
        """Une fiche plus chère que le catalogue passait pour une baisse à chaque passe."""
        catalogue = [dict(id="7", url="https://www.vinted.fr/items/7", titre="t",
                          prix="38.00", description="")]
        fiches = []

        def fiche(page, url):
            fiches.append(url)
            return dict(titre="RAM DDR5 16 Go", description="ok", prix="40.00", disponible=True)

        with (
            patch.object(vs, "lire_catalogue_page", lambda *a, **k: catalogue),
            patch.object(vs, "lire_fiche_page", fiche),
        ):
            for _ in range(3):
                vs.produire_une_fois(self.root, dict(intervalle_recherche_s=0), None)
            self.assertEqual(len(fiches), 1)
            catalogue[0]["prix"] = "35.00"
            vs.produire_une_fois(self.root, dict(intervalle_recherche_s=0), None)
        self.assertEqual(len(fiches), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
