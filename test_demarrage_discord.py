"""Démarrage complet des deux bots en simulation, sur un faux Discord local.

Le vrai client discord.py se connecte à 127.0.0.1 : aucun jeton, aucun message
réel, aucun accès à Vinted, aucun achat.
"""
import asyncio
import json
import logging
import random
import socket
import tempfile
import time
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import acces_discord
import assistant_ram
import discord_achat
import reglages
import searcher
import service_panneaux
import session_discord
import veille_watchdog
import vinted_searcher
from faux_discord import INTRUS, JETON, faux_discord

RAM = dict(
    url="https://www.vinted.fr/items/4242-ram",
    titre="RAM DDR5 16 Go SO-DIMM",
    description="Fonctionne parfaitement",
    disponible=True,
    prix="40.00",
)


class Erreurs(logging.Handler):
    def __init__(self, niveau):
        super().__init__(niveau)
        self.lignes = []

    def emit(self, ligne):
        self.lignes.append(ligne.getMessage())


def tableau_sans_navigateur(root, cfg, ouvrir, pret, moteur=None, file_achat=None):
    assistant_ram.serve(root, cfg, False, pret, moteur, file_achat)


def port_libre():
    """Hors de la plage où le système pioche pour toute connexion (49152 et plus
    sous Windows, 32768 et plus sous Linux) : un port libre rendu là peut être
    repris par un autre programme avant le démarrage du tableau."""
    for port in random.sample(range(20_000, 32_000), 50):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise AssertionError("Aucun port libre")


async def attendre(condition, message, delai=20):
    fin = time.monotonic() + delai
    while time.monotonic() < fin:
        if condition():
            return
        await asyncio.sleep(0.02)
    raise AssertionError(message)


class Demarrage(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.racine = Path(tmp.name)
        self.root = self.racine / "simulation"
        self.cfg = dict(searcher.config(), port=port_libre())
        self.assertTrue(self.cfg["dry_run"])
        self.assertEqual(self.cfg["source_annonces"], "dossier")
        # Le superviseur détaché survit au moteur. Ses processus sont testés
        # séparément par tests/test_veille_watchdog.py.
        lanceur = patch.object(veille_watchdog, "lancer", autospec=True)
        self.lancer_veille = lanceur.start()
        self.addCleanup(lanceur.stop)
        coffre = NS(get_password=lambda *_: JETON, set_password=lambda *_: self.fail("écriture"))
        for cible, nom, valeur in (
            (reglages, "FICHIER", self.racine / "reglages.json"),
            (session_discord, "ROOT", self.racine),
            (service_panneaux, "ROOT", self.racine),
            (discord_achat, "ROOT", self.racine),
            # Sinon le moteur prend le vrai port, occupé si le bot tourne déjà.
            (discord_achat, "config", lambda: dict(searcher.config(), port=self.cfg["port"])),
            (discord_achat, "serve", tableau_sans_navigateur),
            (discord_achat.private_channel, "__defaults__", (lambda *_: "proprio_test",)),
            (acces_discord, "WinVaultKeyring", lambda: coffre),
        ):
            p = patch.object(cible, nom, valeur)
            p.start()
            self.addCleanup(p.stop)

    def deposer(self, **modifs):
        entree = self.root / "entree"
        entree.mkdir(parents=True, exist_ok=True)
        tmp = entree / f"{time.time_ns()}.tmp"
        tmp.write_text(json.dumps(dict(RAM, **modifs)), encoding="utf-8")
        tmp.rename(tmp.with_suffix(".json"))

    @asynccontextmanager
    async def bot(self, module, arret, pret):
        erreurs = Erreurs(logging.ERROR)
        logging.getLogger().addHandler(erreurs)
        self.addCleanup(logging.getLogger().removeHandler, erreurs)
        async with faux_discord() as faux:
            tache = asyncio.create_task(module.main())
            try:
                await attendre(lambda: tache.done() or pret(faux), "Le bot n'a pas démarré", 90)
                if tache.done():
                    tache.result()
                    self.fail("Le bot s'est arrêté au démarrage")
                yield faux, tache
                self.assertFalse(tache.done(), "Le bot s'est arrêté pendant le test")
                self.assertEqual(faux.refus, [])
                # discord.py journalise les exceptions des boutons et des commandes.
                self.assertEqual(erreurs.lignes, [])
            finally:
                (self.root / arret).touch()
                try:
                    await asyncio.wait_for(asyncio.gather(tache, return_exceptions=True), 25)
                finally:
                    tache.cancel()

    def service(self):
        return self.bot(service_panneaux, "STOP_PANNEAUX",
                        lambda f: any(s["name"] == "reglages" for s in f.salons.values())
                        and f.dans("reglages")
                        and {c["name"] for c in f.commandes} >= {"reglages", "statut"})

    def moteur(self):
        return self.bot(discord_achat, "STOP",
                        lambda f: any("Veille DDR5 prête" in m["content"] for m in f.dans("mp"))
                        and {c["name"] for c in f.commandes} >= {"reglages", "statut", "autocop", "revente", "serveur", "bilan", "negociation", "multicompte"})

    async def accorder(self, faux, r):
        """Accepte la confirmation privée demandée par la réponse r."""
        self.assertIn("Confirme en message privé", r["texte"])
        return await faux.cliquer("mp", "Confirmer")

    async def test_service_panneaux(self):
        async with self.service() as (faux, tache):
            await attendre(
                lambda: {c["name"] for c in faux.commandes} >= {"reglages", "statut"},
                "Commandes /reglages et /statut non publiées",
            )
            self.assertEqual({c["name"] for c in faux.commandes}, {"reglages", "statut"})
            # Même application Discord : les commandes du bot iPhone restent en place.
            self.assertEqual(faux.globales, [dict(name="stats")])
            for nom, texte in (("autocop", "Règles automatiques"), ("autop", "Mes articles"),
                               ("reglages", "Salon de réglages")):
                self.assertIn(texte, faux.dans(nom)[0]["content"])
            r = await faux.commande("statut")
            self.assertIn("Simulation", r["texte"])
            r = await faux.commande("statut", qui=INTRUS)
            self.assertIn("refusé", r["texte"])

            r = await faux.cliquer("autop", "Ajouter un article")
            r = await faux.remplir("autop", r["modale"], "iPhone 14 Pro parfait état sous 200")
            self.assertIn("iphone 14 pro", r["texte"])
        self.assertIsNone(tache.exception())

    async def test_commandes_reglage(self):
        async with self.service() as (faux, _):
            for sous, options, attendu in (
                ("voir", {}, "Salon de réglages"),
                ("plafond", dict(montant="42,50"), "Plafond article · 42.50 €"),
                ("livre", dict(montant="45"), "Plafond livré · 45.00 €"),
                ("budget", dict(montant="120"), "120.00 €"),
                ("format", dict(valeur="sodimm"), "`sodimm`"),
                ("source", dict(valeur="dossier"), "`dossier`"),
                ("dry_run", dict(actif=True), "Simulation"),
                ("pause", {}, "Pause"),
                ("reprendre", {}, "En cours"),
            ):
                with self.subTest(sous=sous):
                    r = await faux.commande("reglages", sous, **options)
                    if "montant" in options:
                        r = await self.accorder(faux, r)
                    self.assertIn(attendu, r["texte"])
            sauve = json.loads(reglages.FICHIER.read_text(encoding="utf-8"))
            self.assertEqual(sauve["plafond_euros"], "42.50")
            self.assertEqual(sauve["format_ram"], "sodimm")
            self.assertIn("42.50 €", faux.dans("reglages")[0]["content"])

            for montant in ("abc", "49.99", "5000"):
                with self.subTest(montant=montant):
                    r = await faux.commande("reglages", "plafond", montant=montant)
                    self.assertTrue(r["texte"], "aucune réponse à la commande")
                    self.assertNotIn("enregistré", r["texte"])
                    self.assertNotIn("Confirme", r["texte"])

            r = await faux.commande("reglages", "filtre", action="ajouter", mot="rgb")
            self.assertIn("Mots exclus · rgb", r["texte"])
            r = await faux.commande("reglages", "filtre", action="ajouter", mot="corsair", liste="mots_inclus")
            self.assertIn("Mots obligatoires · corsair", r["texte"])
            r = await faux.commande("reglages", "filtre", action="liste")
            self.assertIn("rgb", r["texte"])
            r = await faux.commande("reglages", "filtre", action="retirer", mot="RGB")
            self.assertIn("Mots exclus · aucun", r["texte"])
            r = await faux.commande("reglages", "filtre", action="ajouter", mot="rgb", qui=INTRUS)
            self.assertIn("refusé", r["texte"])
            self.assertEqual(searcher.config()["mots_exclus"], [])

    async def test_boutons_et_modales(self):
        async with self.service() as (faux, _):
            for libelle, valeurs, attendu in (
                ("Plafond article", ["38"], "Plafond article · 38.00 €"),
                ("Plafond livré", ["44"], "Plafond livré · 44.00 €"),
                ("Budget jour", ["90"], "90.00 €"),
                ("Mots-clés", ["corsair", "rgb gaming, kit incomplet"], "rgb gaming, kit incomplet"),
            ):
                with self.subTest(libelle=libelle):
                    r = await faux.cliquer("reglages", libelle)
                    self.assertIsNotNone(r["modale"], faux.refus)
                    r = await faux.remplir("reglages", r["modale"], *valeurs)
                    if libelle != "Mots-clés":
                        r = await self.accorder(faux, r)
                    self.assertIn(attendu, r["texte"])
            for libelle, attendu in (("Format DIMM", "`dimm`"), ("Format SO-DIMM", "`sodimm`"),
                                     ("Format any", "`any`"), ("Simulation", "Simulation"),
                                     ("Source dossier", "`dossier`"), ("Pause", "Pause"),
                                     ("Reprendre", "En cours")):
                with self.subTest(libelle=libelle):
                    r = await faux.cliquer("reglages", libelle)
                    self.assertIn(attendu, r["texte"])
            r = await faux.cliquer("reglages", "Pause", qui=INTRUS)
            self.assertIn("refusé", r["texte"])
            self.assertFalse((self.root / "PAUSE").exists())

            for libelle in ("Mode réel", "Source Vinted"):
                with self.subTest(libelle=libelle):
                    r = await faux.cliquer("reglages", libelle)
                    self.assertIn("message privé", r["texte"])
                    await faux.cliquer("mp", "Annuler")
            cfg = searcher.config()
            self.assertTrue(cfg["dry_run"])
            self.assertEqual(cfg["source_annonces"], "dossier")

    async def test_alerte_article_du_service(self):
        self.root.mkdir()
        regle = dict(produit="iphone 14 pro", etat="parfait etat", limite=20000)
        (self.root / "articles_autop.json").write_text(json.dumps([regle]), encoding="utf-8")
        # Laissé par le dernier arrêt du moteur : le service restait muet.
        (self.root / "STOP").touch()
        async with self.service() as (faux, _):
            await asyncio.sleep(1.2)
            self.deposer(titre="iPhone 14 Pro", description="Parfait état", prix="150")
            await attendre(lambda: len(faux.dans("autop")) == 2, "Alerte article absente")
            self.assertIn("150.00 €", faux.dans("autop")[1]["content"])

            # Vinted bloque la recherche : le service prévient, comme le moteur.
            await asyncio.to_thread(vinted_searcher.alerter_blocage, "URGENT · Vinted bloqué (HTTP 429)")
            await attendre(lambda: "HTTP 429" in faux.dans("autocop")[-1]["content"], "Blocage non signalé")
            r = await faux.commande("statut")
            self.assertIn("HTTP 429", r["texte"])

    async def test_moteur_en_simulation(self):
        async with self.moteur() as (faux, _):
            self.lancer_veille.assert_called_once_with(self.root, simulation=True)
            await attendre(lambda: not (self.root / "STOP").exists(), "STOP présent")
            self.deposer()
            await attendre(lambda: any(m["embeds"] for m in faux.dans("mp")), "Alerte DDR5 absente")
            self.assertIn("16 Go", faux.dans("mp")[-1]["embeds"][0]["title"])
            r = await faux.cliquer("mp", "AUTOBUY · simulation")
            self.assertIn("Simulation uniquement", r["texte"])

            # MP refusé (403) : l'alerte est perdue, le bot continue.
            faux.pannes = 1
            self.deposer(url="https://www.vinted.fr/items/4243")
            await attendre(lambda: faux.refus, "Panne non atteinte")
            faux.refus.clear()
            avant = len(faux.dans("mp"))
            self.deposer(url="https://www.vinted.fr/items/4244")
            await attendre(lambda: len(faux.dans("mp")) > avant, "Le bot ne signale plus rien")

            r = await self.accorder(faux, await faux.commande("reglages", "budget", montant="60"))
            self.assertIn("60.00 €", r["texte"])
            r = await faux.commande("statut")
            self.assertIn("En cours", r["texte"])
            self.assertIn("RAM · RAM DDR5 16 Go SO-DIMM · 40.00 €", r["texte"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
