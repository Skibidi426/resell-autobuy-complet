"""Chantier J : owner-only Discord, quota 2 autocops/jour, cadence anti-ban."""
from __future__ import annotations

import asyncio
import json
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import discord
from discord import app_commands

from assistant_ram import Handler, Serveur
from salon_autocop import (
    ConfirmationLimiteAutocop,
    ModalLimiteAutocop,
    PanneauAutocop,
    SalonAutocop,
    enregistrer_commandes as enregistrer_autocop,
)
from salon_reglages import SalonReglages, SaisieMontant, enregistrer_commandes as enregistrer_reglages
from searcher import config
from securite_discord import (
    REFUS_PROPRIETAIRE,
    AUDIT_REFUS,
    brancher_arbre,
    cfg_pour_garde,
    est_proprietaire_discord,
    garde_interaction,
    garde_message,
    vider_audit,
)
from securite_vinted import (
    FUSEAU,
    FuseauParisRepli,
    autoriser_autocop_journalier,
    autoriser_checkout_reel,
    charger_fuseau_paris,
    definir_jitter,
    definir_limite_autocop,
    delai_payer_ms,
    delai_ui_ms,
    detecter_signal_antibot,
    jitter_ms,
    limite_autocop_jour,
    max_checkouts_jour,
    noter_autocop,
    noter_checkout,
    payload_securite,
    signaler_pause_antibot,
    verifier_profil_recherche_anonyme,
)
from serveur_crm import traiter_get
from vinted_searcher import verifier_isolation_profils

PROPRIO = 891710592568676402
INTRUS = 111222333444555666
PARIS = FUSEAU


def _interaction(uid=PROPRIO, guild=True):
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
        guild=NS(id=1) if guild else None,
        guild_id=1 if guild else None,
        response=reponse,
        followup=NS(send=AsyncMock()),
        edit_original_response=AsyncMock(),
        message=None,
    )


def _texte(i):
    appel = i.followup.send.await_args or i.response.send_message.await_args
    if not appel:
        return ""
    return appel.kwargs.get("content") or (appel.args[0] if appel.args else "")


class OwnerOnlyDiscord(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        vider_audit()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = dict(config(), proprietaire_id=PROPRIO, proprietaire_discord_id=PROPRIO)
        self.salon_reglages = SalonReglages(
            self.root, PROPRIO, self.cfg, None, lambda *_: True
        )
        self.salon_autocop = SalonAutocop(
            self.root, PROPRIO, self.cfg, None, lambda *_: True, mp=NS(send=AsyncMock(), id=33)
        )

    def test_fail_closed_sans_proprietaire(self):
        self.assertFalse(est_proprietaire_discord(PROPRIO, {}))
        self.assertFalse(est_proprietaire_discord(PROPRIO, {"proprietaire_id": 0}))
        self.assertFalse(est_proprietaire_discord(PROPRIO, {"proprietaire_discord_id": 0}))
        self.assertFalse(est_proprietaire_discord(None, self.cfg))

    def test_proprietaire_accepte_intrus_refuse(self):
        self.assertTrue(est_proprietaire_discord(PROPRIO, self.cfg))
        self.assertFalse(est_proprietaire_discord(INTRUS, self.cfg))
        self.assertTrue(
            est_proprietaire_discord(PROPRIO, {"proprietaire_discord_id": PROPRIO})
        )

    def test_fallback_env_discord_owner_id(self):
        import os

        ancien = os.environ.get("DISCORD_OWNER_ID")
        os.environ["DISCORD_OWNER_ID"] = str(PROPRIO)
        try:
            self.assertTrue(est_proprietaire_discord(PROPRIO, {}))
            self.assertFalse(est_proprietaire_discord(INTRUS, {}))
        finally:
            if ancien is None:
                os.environ.pop("DISCORD_OWNER_ID", None)
            else:
                os.environ["DISCORD_OWNER_ID"] = ancien

    async def test_commande_slash_refuse_intrus(self):
        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        enregistrer_reglages(client, lambda: self.salon_reglages)
        cmd = client.tree.get_command("statut")
        i = _interaction(INTRUS)
        await cmd.callback(i)
        self.assertEqual(_texte(i), REFUS_PROPRIETAIRE)
        self.assertTrue(any(e["user_id"] == INTRUS for e in AUDIT_REFUS))
        ok = _interaction(PROPRIO)
        await cmd.callback(ok)
        self.assertNotEqual(_texte(ok), REFUS_PROPRIETAIRE)
        await client.close()

    async def test_arbre_global_refuse_intrus(self):
        client = discord.Client(intents=discord.Intents.none())
        tree = app_commands.CommandTree(client)
        brancher_arbre(tree, self.cfg)
        i = _interaction(INTRUS)
        self.assertFalse(await tree.interaction_check(i))
        self.assertEqual(_texte(i), REFUS_PROPRIETAIRE)
        ok = _interaction(PROPRIO)
        self.assertTrue(await tree.interaction_check(ok))
        await client.close()

    async def test_bouton_reglages_refuse_intrus(self):
        i = _interaction(INTRUS)
        await self.salon_reglages.bouton(i, "pause")
        self.assertEqual(_texte(i), REFUS_PROPRIETAIRE)
        self.assertFalse((self.root / "PAUSE").exists())
        ok = _interaction(PROPRIO)
        await self.salon_reglages.bouton(ok, "pause")
        self.assertTrue((self.root / "PAUSE").exists())

    async def test_modal_reglages_refuse_intrus(self):
        modal = SaisieMontant(self.salon_reglages, "budget_jour", "Budget")
        i = _interaction(INTRUS)
        await modal.on_submit(i)
        self.assertEqual(_texte(i), REFUS_PROPRIETAIRE)

    async def test_vue_autocop_et_modal_refusent_intrus(self):
        vue = PanneauAutocop(self.salon_autocop)
        i = _interaction(INTRUS)
        self.assertFalse(await vue.interaction_check(i))
        self.assertEqual(_texte(i), REFUS_PROPRIETAIRE)
        modal = ModalLimiteAutocop(self.salon_autocop)
        i2 = _interaction(INTRUS)
        await modal.on_submit(i2)
        self.assertEqual(_texte(i2), REFUS_PROPRIETAIRE)
        self.assertIsNone(self.salon_autocop.pending_limite)

    async def test_commandes_revente_et_serveur_refusent_intrus(self):
        from studio_revente import enregistrer_commandes as enregistrer_revente
        from style_discord import enregistrer_commandes as enregistrer_serveur

        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        enregistrer_revente(client, PROPRIO, self.root)
        enregistrer_serveur(client, PROPRIO)
        brouillon = client.tree.get_command("revente").get_command("brouillon")
        styliser = client.tree.get_command("serveur").get_command("styliser")
        i = _interaction(INTRUS)
        await brouillon.callback(i, "DDR5 16 Go")
        self.assertEqual(_texte(i), REFUS_PROPRIETAIRE)
        i.response.defer.assert_not_called()
        i2 = _interaction(INTRUS)
        await styliser.callback(i2)
        self.assertEqual(_texte(i2), REFUS_PROPRIETAIRE)
        i2.response.defer.assert_not_called()
        self.assertTrue(any(e["user_id"] == INTRUS for e in AUDIT_REFUS))
        await client.close()

    async def test_bilan_proprietaire_id_zero_reste_fail_closed_sans_repli(self):
        import os
        from rapport_nuit import enregistrer_commandes as enregistrer_bilan
        from securite_discord import id_proprietaire_discord

        ancien = os.environ.pop("DISCORD_OWNER_ID", None)
        self.addCleanup(
            lambda: os.environ.__setitem__("DISCORD_OWNER_ID", ancien)
            if ancien is not None
            else None
        )
        cfg_zero = dict(config(), proprietaire_id=0, proprietaire_discord_id=0)
        self.assertIsNone(id_proprietaire_discord(cfg_zero))
        self.assertFalse(est_proprietaire_discord(PROPRIO, cfg_zero))
        self.assertFalse(est_proprietaire_discord(PROPRIO, {"proprietaire_id": "abc"}))
        self.assertFalse(est_proprietaire_discord(PROPRIO, cfg_pour_garde(cfg_zero, 0)))
        self.assertFalse(est_proprietaire_discord(PROPRIO, cfg_pour_garde(cfg_zero, None)))

        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        enregistrer_bilan(client, 0, self.root, lambda: cfg_zero)
        cmd = client.tree.get_command("bilan")
        i = _interaction(PROPRIO)
        await cmd.callback(i)
        self.assertEqual(_texte(i), REFUS_PROPRIETAIRE)
        await client.close()

    async def test_bilan_repli_owner_si_proprietaire_id_zero(self):
        from rapport_nuit import enregistrer_commandes as enregistrer_bilan

        cfg_zero = dict(config(), proprietaire_id=0, proprietaire_discord_id=0)
        garde = cfg_pour_garde(cfg_zero, PROPRIO)
        self.assertTrue(est_proprietaire_discord(PROPRIO, garde))
        self.assertFalse(est_proprietaire_discord(INTRUS, garde))

        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        enregistrer_bilan(client, PROPRIO, self.root, lambda: cfg_zero)
        cmd = client.tree.get_command("bilan")
        intrus = _interaction(INTRUS)
        await cmd.callback(intrus)
        self.assertEqual(_texte(intrus), REFUS_PROPRIETAIRE)
        ok = _interaction(PROPRIO)
        await cmd.callback(ok)
        self.assertNotEqual(_texte(ok), REFUS_PROPRIETAIRE)
        await client.close()

    async def test_commande_autocop_refuse_intrus(self):
        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        enregistrer_autocop(client, lambda: self.salon_autocop)
        cmd = client.tree.get_command("autocop")
        lister = next(c for c in cmd.commands if c.name == "lister")
        i = _interaction(INTRUS)
        await lister.callback(i)
        self.assertEqual(_texte(i), REFUS_PROPRIETAIRE)
        await client.close()

    async def test_mp_refuse_intrus(self):
        message = NS(
            author=NS(id=INTRUS, bot=False),
            channel=NS(id=33, send=AsyncMock()),
            guild=None,
            content="autocop lister",
        )
        self.assertFalse(
            await garde_message(message, self.cfg, action="mp", owner_repli=PROPRIO)
        )
        message.channel.send.assert_awaited()
        self.assertEqual(message.channel.send.await_args.args[0], REFUS_PROPRIETAIRE)
        proprio = NS(
            author=NS(id=PROPRIO, bot=False),
            channel=NS(id=33, send=AsyncMock()),
            guild=None,
            content="ok",
        )
        self.assertTrue(
            await garde_message(proprio, self.cfg, action="mp", owner_repli=PROPRIO)
        )

    async def test_garde_interaction_fail_closed(self):
        i = _interaction(PROPRIO)
        self.assertFalse(await garde_interaction(i, {}, action="test"))
        self.assertEqual(_texte(i), REFUS_PROPRIETAIRE)


class QuotaAutocop(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = dict(config(), max_autocops_par_jour=2)
        self.jour = datetime(2026, 12, 24, 10, 0, tzinfo=PARIS)

    def test_defaut_deux_blocage_troisieme(self):
        self.assertEqual(limite_autocop_jour(self.root, self.cfg, self.jour), 2)
        for n in range(2):
            garde = autoriser_autocop_journalier(
                self.root, self.cfg, {"id": 100 + n}, self.jour
            )
            self.assertTrue(garde["ok"], garde)
            noter_autocop(self.root, {"id": 100 + n}, cfg=self.cfg, maintenant=self.jour)
        bloque = autoriser_autocop_journalier(
            self.root, self.cfg, {"id": 103}, self.jour
        )
        self.assertFalse(bloque["ok"])
        self.assertIn("Quota quotidien atteint (2/2)", bloque["alerte"])
        self.assertIn("protection anti-ban active", bloque["alerte"])

    def test_reset_changement_de_jour_paris(self):
        noter_autocop(self.root, {"id": 1}, cfg=self.cfg, maintenant=self.jour)
        noter_autocop(self.root, {"id": 2}, cfg=self.cfg, maintenant=self.jour)
        self.assertFalse(
            autoriser_autocop_journalier(self.root, self.cfg, maintenant=self.jour)["ok"]
        )
        lendemain = self.jour + timedelta(days=1)
        garde = autoriser_autocop_journalier(
            self.root, self.cfg, {"id": 3}, lendemain
        )
        self.assertTrue(garde["ok"])
        self.assertEqual(garde["utilises"], 0)

    def test_persistance_json(self):
        noter_autocop(self.root, {"id": 42, "url": "https://www.vinted.fr/items/42"}, cfg=self.cfg, maintenant=self.jour)
        fichier = self.root / "quota_autocop_jour.json"
        self.assertTrue(fichier.is_file())
        data = json.loads(fichier.read_text(encoding="utf-8"))
        self.assertEqual(data["jour"], "2026-12-24")
        self.assertEqual(data["autocops"][0]["annonce_id"], "42")
        self.assertIn("ts", data["autocops"][0])
        relu = autoriser_autocop_journalier(self.root, self.cfg, maintenant=self.jour)
        self.assertEqual(relu["utilises"], 1)

    def test_limite_bornee(self):
        self.assertEqual(definir_limite_autocop(self.root, 99, self.cfg, self.jour), 10)
        self.assertEqual(definir_limite_autocop(self.root, -3, self.cfg, self.jour), 0)

    def test_fuseau_repli_sans_tzdata(self):
        import securite_vinted as S
        from zoneinfo import ZoneInfoNotFoundError

        repli = FuseauParisRepli()
        hiver = datetime(2026, 1, 15, 12, 0, tzinfo=repli)
        ete = datetime(2026, 7, 15, 12, 0, tzinfo=repli)
        self.assertEqual(hiver.utcoffset(), timedelta(hours=1))
        self.assertEqual(ete.utcoffset(), timedelta(hours=2))
        self.assertEqual(hiver.tzname(), "CET")
        self.assertEqual(ete.tzname(), "CEST")
        self.assertEqual(repli.fromutc(datetime(2026, 1, 15, 11, 0, tzinfo=repli)).hour, 12)
        self.assertEqual(repli.fromutc(datetime(2026, 7, 15, 10, 0, tzinfo=repli)).hour, 12)
        with patch.object(S, "charger_fuseau_paris", wraps=S.charger_fuseau_paris):
            with patch("zoneinfo.ZoneInfo", side_effect=ZoneInfoNotFoundError("Europe/Paris")):
                fuseau = charger_fuseau_paris()
        self.assertIsInstance(fuseau, FuseauParisRepli)
        jour = datetime(2026, 12, 24, 23, 30, tzinfo=fuseau)
        from securite_vinted import jour_local

        self.assertEqual(jour_local(jour), "2026-12-24")
        self.assertEqual(
            autoriser_autocop_journalier(self.root, self.cfg, maintenant=jour)["ok"],
            True,
        )


class ConfirmationLimiteMp(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        vider_audit()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = dict(config(), proprietaire_id=PROPRIO, max_autocops_par_jour=2)
        self.mp = NS(send=AsyncMock(), id=33)
        self.salon = SalonAutocop(
            self.root, PROPRIO, self.cfg, None, lambda *_: True, mp=self.mp
        )

    async def test_modal_n_applique_pas_sans_mp(self):
        modal = ModalLimiteAutocop(self.salon)
        modal.valeur._value = "4"
        i = _interaction(PROPRIO)
        await modal.on_submit(i)
        self.mp.send.assert_awaited()
        self.assertEqual(limite_autocop_jour(self.root, self.cfg), 2)
        self.assertIsNotNone(self.salon.pending_limite)
        self.assertIn("message privé", _texte(i).lower())

    async def test_valider_proprietaire_applique(self):
        i = _interaction(PROPRIO)
        await self.salon.demander_limite(i, 5)
        vue = self.salon.pending_limite
        self.assertIsInstance(vue, ConfirmationLimiteAutocop)
        ok = _interaction(PROPRIO, guild=False)
        await vue._decider(ok, True)
        self.assertEqual(limite_autocop_jour(self.root, self.cfg), 5)
        self.assertEqual(max_checkouts_jour(self.cfg, self.root), 5)
        self.assertEqual(self.cfg["max_checkouts_par_jour"], 5)
        self.assertIsNone(self.salon.pending_limite)

    async def test_intrus_ne_peut_pas_valider(self):
        i = _interaction(PROPRIO)
        await self.salon.demander_limite(i, 4)
        vue = self.salon.pending_limite
        intrus = _interaction(INTRUS, guild=False)
        self.assertFalse(await vue.interaction_check(intrus))
        await vue._decider(intrus, True)
        self.assertEqual(limite_autocop_jour(self.root, self.cfg), 2)

    async def test_confirmation_expiree(self):
        i = _interaction(PROPRIO)
        await self.salon.demander_limite(i, 3)
        vue = self.salon.pending_limite
        vue.limit = time.monotonic() - 1
        ok = _interaction(PROPRIO, guild=False)
        await vue._decider(ok, True)
        self.assertEqual(limite_autocop_jour(self.root, self.cfg), 2)

    async def test_bouton_panneau_present(self):
        vue = PanneauAutocop(self.salon)
        labels = [getattr(c, "label", "") for c in vue.children]
        self.assertTrue(any("Limite autocop / jour" in (l or "") for l in labels))


class CadenceAntiBan(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = dict(
            config(),
            cooldown_checkout_s=180,
            max_checkouts_par_heure=2,
            max_checkouts_par_jour=2,
        )
        self.t0 = datetime(2026, 12, 24, 12, 0, tzinfo=PARIS)

    def tearDown(self):
        definir_jitter(None)

    def test_jitter_borne_et_variable(self):
        definir_jitter(True)
        valeurs = [jitter_ms(180, 480) for _ in range(40)]
        self.assertTrue(all(180 <= v <= 480 for v in valeurs))
        self.assertGreater(len(set(valeurs)), 1)
        payers = [delai_payer_ms() for _ in range(20)]
        self.assertTrue(all(350 <= v <= 850 for v in payers))
        uis = [delai_ui_ms() for _ in range(20)]
        self.assertTrue(all(180 <= v <= 480 for v in uis))

    def test_jitter_desactive_en_tests(self):
        definir_jitter(None)
        self.assertEqual(jitter_ms(180, 480), 0)
        self.assertEqual(delai_ui_ms(), 0)

    def test_refus_sans_paiement_ne_declenche_pas_le_cooldown(self):
        # Un essai refusé avant Payer n'écrit rien : le suivant reste autorisé.
        self.assertTrue(
            autoriser_checkout_reel(
                self.root, {"id": 42, "vendeur": "alice"}, self.cfg, self.t0
            )["ok"]
        )
        self.assertFalse((self.root / "quota_autocop_jour.json").exists())
        encore = autoriser_checkout_reel(
            self.root, {"id": 42, "vendeur": "alice"}, self.cfg, self.t0
        )
        self.assertTrue(encore["ok"])
        noter_checkout(
            self.root, {"id": 42, "vendeur": "alice"}, self.cfg, self.t0, statut="paiement"
        )
        bloque = autoriser_checkout_reel(
            self.root, {"id": 42, "vendeur": "alice"}, self.cfg, self.t0
        )
        self.assertFalse(bloque["ok"])

    def test_cooldown_inter_checkout(self):
        annonce = {"id": 7, "vendeur": "alice"}
        self.assertTrue(autoriser_checkout_reel(self.root, annonce, self.cfg, self.t0)["ok"])
        noter_checkout(self.root, annonce, self.cfg, self.t0)
        trop_tot = autoriser_checkout_reel(
            self.root, {"id": 8, "vendeur": "bob"}, self.cfg, self.t0 + timedelta(seconds=30)
        )
        self.assertFalse(trop_tot["ok"])
        self.assertIn("Cooldown", trop_tot["motif"])
        plus_tard = autoriser_checkout_reel(
            self.root,
            {"id": 8, "vendeur": "bob"},
            self.cfg,
            self.t0 + timedelta(seconds=181),
        )
        self.assertTrue(plus_tard["ok"])

    def test_doublon_annonce_et_vendeur(self):
        noter_checkout(self.root, {"id": 7, "vendeur": "alice"}, self.cfg, self.t0)
        meme = autoriser_checkout_reel(
            self.root, {"id": 7, "vendeur": "autre"}, self.cfg, self.t0 + timedelta(seconds=10)
        )
        self.assertFalse(meme["ok"])
        vendeur = autoriser_checkout_reel(
            self.root, {"id": 9, "vendeur": "alice"}, self.cfg, self.t0 + timedelta(seconds=10)
        )
        self.assertFalse(vendeur["ok"])

    def test_limite_mp_aligne_plafond_checkout_jour(self):
        cfg = dict(self.cfg, cooldown_checkout_s=0, max_checkouts_par_heure=2)
        definir_limite_autocop(self.root, 3, cfg, self.t0)
        self.assertEqual(limite_autocop_jour(self.root, cfg, self.t0), 3)
        self.assertEqual(max_checkouts_jour(cfg, self.root, self.t0), 3)
        for n, vendeur in enumerate(("a", "b", "c"), start=1):
            instant = self.t0 + timedelta(seconds=n)
            self.assertTrue(
                autoriser_checkout_reel(
                    self.root, {"id": n, "vendeur": vendeur}, cfg, instant
                )["ok"]
            )
            noter_checkout(
                self.root, {"id": n, "vendeur": vendeur}, cfg, instant
            )
        bloque = autoriser_checkout_reel(
            self.root, {"id": 4, "vendeur": "d"}, cfg, self.t0 + timedelta(seconds=10)
        )
        self.assertFalse(bloque["ok"])
        self.assertIn("3/3", bloque["motif"])

        definir_limite_autocop(self.root, 1, cfg, self.t0)
        # Le compteur du jour reste, donc 3 checkouts déjà faits bloquent à 1.
        encore = autoriser_checkout_reel(
            self.root, {"id": 9, "vendeur": "z"}, cfg, self.t0 + timedelta(seconds=20)
        )
        self.assertFalse(encore["ok"])

        autre = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(autre, ignore_errors=True))
        definir_limite_autocop(autre, 1, cfg, self.t0)
        self.assertTrue(
            autoriser_checkout_reel(autre, {"id": 1, "vendeur": "a"}, cfg, self.t0)["ok"]
        )
        noter_checkout(autre, {"id": 1, "vendeur": "a"}, cfg, self.t0)
        second = autoriser_checkout_reel(
            autre, {"id": 2, "vendeur": "b"}, cfg, self.t0 + timedelta(seconds=5)
        )
        self.assertFalse(second["ok"])
        self.assertIn("1/1", second["motif"])
        snap = payload_securite(autre, cfg, self.t0)
        self.assertEqual(snap["max_autocops_par_jour"], 1)
        self.assertEqual(snap["max_checkouts_par_jour"], 1)

    def test_plafond_horaire(self):
        noter_checkout(self.root, {"id": 1, "vendeur": "a"}, self.cfg, self.t0)
        noter_checkout(
            self.root, {"id": 2, "vendeur": "b"}, self.cfg, self.t0 + timedelta(seconds=200)
        )
        bloque = autoriser_checkout_reel(
            self.root,
            {"id": 3, "vendeur": "c"},
            self.cfg,
            self.t0 + timedelta(seconds=400),
        )
        self.assertFalse(bloque["ok"])
        self.assertTrue(
            "horaire" in bloque["motif"].lower() or "quotidien" in bloque["motif"].lower()
        )

    def test_pause_captcha_et_429(self):
        self.assertEqual(detecter_signal_antibot(statut=429), "http_429")
        self.assertEqual(detecter_signal_antibot("iframe captcha-delivery.com"), "captcha")
        self.assertEqual(detecter_signal_antibot("challenge 3DS"), "3ds")
        signaler_pause_antibot(self.root, "Pause anti-ban : captcha", self.cfg, self.t0)
        bloque = autoriser_checkout_reel(
            self.root, {"id": 1}, self.cfg, self.t0 + timedelta(seconds=5)
        )
        self.assertFalse(bloque["ok"])
        self.assertIn("captcha", bloque["motif"].lower())
        quota = autoriser_autocop_journalier(self.root, self.cfg, maintenant=self.t0)
        self.assertFalse(quota["ok"])

    def test_searcher_refuse_profil_personnel(self):
        perso = self.root / "Edge"
        perso.mkdir()
        with self.assertRaises(RuntimeError) as cm:
            verifier_profil_recherche_anonyme(perso, perso)
        self.assertIn("personnel", str(cm.exception).lower())
        with self.assertRaises(RuntimeError):
            verifier_isolation_profils(perso, perso)
        recherche = self.root / "Edge-Recherche"
        recherche.mkdir()
        self.assertTrue(verifier_profil_recherche_anonyme(recherche, perso))
        self.assertTrue(verifier_isolation_profils())


class RouteSecurite(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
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

    def test_traiter_get_sans_fichier(self):
        payload, code = traiter_get("/api/securite/vinted", self.root, config())
        self.assertEqual(code, 200)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["lecture_seule"])
        self.assertEqual(payload["max_autocops_par_jour"], 2)
        self.assertFalse(payload["fichier_present"])
        inconnu, code404 = traiter_get("/api/securite/inconnu", self.root, config())
        self.assertEqual(code404, 404)

    def test_http_200(self):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        conn.request(
            "GET",
            "/api/securite/vinted",
            headers={"Host": f"127.0.0.1:{self.httpd.server_port}"},
        )
        resp = conn.getresponse()
        body = json.loads(resp.read())
        conn.close()
        self.assertEqual(resp.status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["max_autocops_par_jour"], 2)
        self.assertIn("profil_humain_anti_ban", body)

    def test_payload_sans_racine_reelle(self):
        snap = payload_securite(self.root / "absent", config())
        self.assertTrue(snap["ok"])
        self.assertEqual(snap["max_autocops_par_jour"], 2)


if __name__ == "__main__":
    unittest.main()
