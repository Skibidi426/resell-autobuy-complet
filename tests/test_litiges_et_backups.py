"""Chantier N : dossiers litige Vinted, backup CRM SHA-256, commandes Discord owner-only."""
from __future__ import annotations

import json
import sqlite3
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import discord
from discord import app_commands

import crm
from assistant_ram import Handler, Serveur
from backup_crm import (
    creer_snapshot,
    est_fichier_autorise,
    lister_backups,
    payload_backups,
    payload_creer_backup,
    sha256_fichier,
    verifier_snapshot,
)
from commandes_litiges_backup import embed_backup, embed_litiges, enregistrer_commandes
from dossier_litige import (
    enregistrer_dossier,
    export_html,
    lister_dossiers,
    luhn_valide,
    payload_dossiers,
    score_completude,
    texte_reponse_vinted,
    valider_imei,
)
from searcher import config
from securite_discord import REFUS_PROPRIETAIRE, est_proprietaire_discord, vider_audit
from securite_vinted import FUSEAU, FuseauParisRepli, charger_fuseau_paris
from serveur_crm import traiter_get, traiter_post

PROPRIO = 891710592568676402
INTRUS = 111222333444555666
MAINTENANT = datetime(2026, 3, 15, 18, 0, tzinfo=FUSEAU)
IMEI_OK = "490154203237518"
IMEI_KO = "490154203237519"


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


def _checklist_complete():
    return {
        "photo_identifiant": True,
        "photo_test_fonctionnel": True,
        "photo_emballage_etiquette": True,
        "video_fermeture": True,
    }


def _dossier_iphone(**kwargs):
    base = dict(
        reference_lot="LOT-42",
        titre="iPhone 13 128 Go",
        categorie="iphone",
        identifiant_materiel=IMEI_OK,
        poids_grammes=412,
        numero_suivi="6A12345678901",
        transporteur="colissimo",
        numero_commande="CMD-9988",
        checklist=_checklist_complete(),
        statut="pret_expedition",
    )
    base.update(kwargs)
    return base


class ImeiEtScore(unittest.TestCase):
    def test_luhn_imei_valide_et_invalide(self):
        self.assertTrue(luhn_valide(IMEI_OK))
        self.assertEqual(valider_imei(IMEI_OK), IMEI_OK)
        self.assertEqual(valider_imei("49 015420 323751 8"), IMEI_OK)
        self.assertFalse(luhn_valide(IMEI_KO))
        with self.assertRaises(ValueError):
            valider_imei(IMEI_KO)
        with self.assertRaises(ValueError):
            valider_imei("12345")
        with self.assertRaises(ValueError):
            valider_imei("abcdefghijklmno")
        with self.assertRaises(ValueError):
            valider_imei("4901542032375180")

    def test_score_completude_partiel_puis_complet(self):
        vide = score_completude({})
        self.assertEqual(vide, 0)
        partiel = score_completude(
            dict(
                identifiant_materiel=IMEI_OK,
                poids_grammes=400,
                checklist={"photo_identifiant": True},
            )
        )
        self.assertGreater(partiel, 0)
        self.assertLess(partiel, 100)
        complet = score_completude(_dossier_iphone())
        self.assertEqual(complet, 100)

    def test_fuseau_paris_sans_tzdata(self):
        from zoneinfo import ZoneInfoNotFoundError

        with patch("zoneinfo.ZoneInfo", side_effect=ZoneInfoNotFoundError("Europe/Paris")):
            fuseau = charger_fuseau_paris()
        self.assertIsInstance(fuseau, FuseauParisRepli)
        self.assertEqual(fuseau.tzname(datetime(2026, 1, 15)), "CET")
        self.assertEqual(fuseau.tzname(datetime(2026, 7, 15)), "CEST")


class DossiersLitige(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.chemin = self.root / "dossiers_litige.json"

    def _enr(self, **kwargs):
        return enregistrer_dossier(
            kwargs, root=self.root, chemin=self.chemin, maintenant=MAINTENANT
        )

    def test_iphone_enregistre_imei_luhn_et_score(self):
        fiche = self._enr(**_dossier_iphone())
        self.assertEqual(fiche["identifiant_materiel"], IMEI_OK)
        self.assertEqual(fiche["type_identifiant"], "imei")
        self.assertEqual(fiche["score_completude"], 100)
        self.assertTrue(fiche["complet"])
        self.assertEqual(fiche["fuseau"], "Europe/Paris")
        self.assertIn("+", fiche["maj_at"])
        self.assertTrue(fiche["checklist"]["photo_identifiant"]["present"])
        self.assertTrue(fiche["checklist"]["video_fermeture"]["horodatage"])
        stock = lister_dossiers(self.root, chemin=self.chemin, maintenant=MAINTENANT)
        self.assertEqual(stock["nb"], 1)
        self.assertEqual(stock["nb_incomplets"], 0)

    def test_imei_invalide_refuse(self):
        with self.assertRaises(ValueError):
            self._enr(**_dossier_iphone(identifiant_materiel=IMEI_KO))
        self.assertFalse(self.chemin.exists())

    def test_ram_serie_et_dossier_incomplet(self):
        fiche = self._enr(
            reference_lot="RAM-7",
            titre="DDR5 16 Go",
            categorie="ram_ddr5",
            identifiant_materiel="SN-DDR5-ABC123",
            poids_grammes=86,
            checklist={"photo_identifiant": True},
        )
        self.assertEqual(fiche["type_identifiant"], "serie")
        self.assertLess(fiche["score_completude"], 100)
        self.assertFalse(fiche["complet"])
        stock = lister_dossiers(self.root, chemin=self.chemin)
        self.assertEqual(stock["nb_incomplets"], 1)

    def test_texte_vinted_et_html_anti_xss(self):
        xss = '<script>alert("xss")</script>'
        fiche = self._enr(
            **_dossier_iphone(
                titre=xss,
                notes="note",
                statut="litige_ouvert",
            )
        )
        texte = texte_reponse_vinted(fiche, maintenant=MAINTENANT)
        self.assertIn("CMD-9988", texte)
        self.assertIn(IMEI_OK, texte)
        self.assertIn("412 g", texte)
        self.assertIn("Europe/Paris", texte)
        self.assertIn("Photo de l'identifiant", texte)
        self.assertIn("18:00", texte.replace("18:00:00", "18:00"))
        html = export_html(fiche, maintenant=MAINTENANT)
        self.assertTrue(html.lower().startswith("<!doctype html>"))
        self.assertNotIn("<script>alert", html)
        self.assertIn("&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;", html)
        self.assertIn(IMEI_OK, html)
        self.assertIn("412", html)
        self.assertNotIn("<script>", html.replace("<!DOCTYPE html>", ""))

    def test_mise_a_jour_conserve_id(self):
        fiche = self._enr(**_dossier_iphone(checklist={"photo_identifiant": True}))
        self.assertLess(fiche["score_completude"], 100)
        maj = self._enr(id=fiche["id"], checklist=_checklist_complete(), statut="expedie")
        self.assertEqual(maj["id"], fiche["id"])
        self.assertEqual(maj["score_completude"], 100)
        self.assertEqual(maj["statut"], "expedie")
        self.assertEqual(lister_dossiers(self.root, chemin=self.chemin)["nb"], 1)


class BackupCrm(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.dest = self.root / "sauvegardes"
        with crm.database(self.root) as db:
            db.execute(
                "INSERT INTO inventaire(niche, titre, statut, created_at, updated_at) "
                "VALUES ('iphone', 'iPhone 13', 'vendu', 1, 1)"
            )
        (self.root / "regles_autocop.json").write_text('{"regles":[]}', encoding="utf-8")
        (self.root / "quota_autocop_jour.json").write_text('{"n":0}', encoding="utf-8")
        (self.root / "suivi_colis.json").write_text('{"colis":[]}', encoding="utf-8")
        (self.root / "stock_pieces.json").write_text('{"articles":[]}', encoding="utf-8")
        (self.root / "dossiers_litige.json").write_text('{"dossiers":[]}', encoding="utf-8")
        (self.root / "journal_checkout.json").write_text("{}", encoding="utf-8")
        (self.root / "config.toml").write_text("dry_run = true\n", encoding="utf-8")
        (self.root / ".env").write_text("TOKEN=secret\n", encoding="utf-8")
        (self.root / "api_token.json").write_text('{"token":"abc"}', encoding="utf-8")
        (self.root / "cookies.json").write_text('{"cookie":"xyz"}', encoding="utf-8")
        edge = self.root / "Edge"
        edge.mkdir()
        (edge / "Cookies").write_text("nope", encoding="utf-8")
        (self.root / "profils_edge").mkdir()
        (self.root / "profils_edge" / "session.json").write_text("{}", encoding="utf-8")

    def test_backup_sqlite_sha256_et_exclusion_secrets(self):
        snap = creer_snapshot(self.root, dest=self.dest, garder=10, maintenant=MAINTENANT)
        self.assertTrue(snap["ok"])
        self.assertEqual(snap["sqlite_integrity"], "ok")
        dossier = Path(snap["dossier"])
        self.assertTrue((dossier / "crm.sqlite").is_file())
        self.assertTrue((dossier / "manifest.json").is_file())
        self.assertTrue((dossier / "regles_autocop.json").is_file())
        self.assertTrue((dossier / "dossiers_litige.json").is_file())
        self.assertFalse((dossier / "config.toml").exists())
        self.assertFalse((dossier / ".env").exists())
        self.assertFalse((dossier / "api_token.json").exists())
        self.assertFalse((dossier / "cookies.json").exists())
        self.assertFalse((dossier / "Edge").exists())
        noms = [e["nom"] for e in snap["fichiers"]]
        self.assertIn("crm.sqlite", noms)
        self.assertNotIn("config.toml", noms)
        for entree in snap["manifeste"]["fichiers"]:
            cible = dossier / entree["nom"]
            self.assertEqual(entree["sha256"], sha256_fichier(cible))
            self.assertEqual(entree["taille"], cible.stat().st_size)
        controle = verifier_snapshot(dossier)
        self.assertTrue(controle["ok"])
        self.assertEqual(controle["sqlite"], "ok")
        db = sqlite3.connect(str(dossier / "crm.sqlite"))
        try:
            n = db.execute("SELECT count(*) FROM inventaire").fetchone()[0]
            self.assertEqual(n, 1)
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        finally:
            db.close()
        # Fichier source toujours accessible (connexions fermées, Windows).
        encore = sqlite3.connect(str(self.root / "crm.sqlite"))
        try:
            self.assertEqual(encore.execute("SELECT count(*) FROM inventaire").fetchone()[0], 1)
        finally:
            encore.close()

    def test_verification_detecte_alteration(self):
        snap = creer_snapshot(self.root, dest=self.dest, maintenant=MAINTENANT)
        cible = Path(snap["dossier"]) / "regles_autocop.json"
        cible.write_text('{"regles":[1]}', encoding="utf-8")
        controle = verifier_snapshot(snap["dossier"])
        self.assertFalse(controle["ok"])
        self.assertTrue(any("SHA-256" in e for e in controle["erreurs"]))

    def test_rotation_garde_n_snapshots(self):
        for i in range(5):
            creer_snapshot(
                self.root,
                dest=self.dest,
                garder=3,
                maintenant=MAINTENANT + timedelta(seconds=i),
            )
        liste = lister_backups(self.root, dest=self.dest, verifier=True)
        self.assertEqual(liste["nb"], 3)
        self.assertTrue(all(s.get("integrite_ok") for s in liste["snapshots"]))

    def test_liste_blanche_refuse_secrets(self):
        self.assertFalse(est_fichier_autorise(self.root / "config.toml", racine=self.root))
        self.assertFalse(est_fichier_autorise(self.root / ".env", racine=self.root))
        self.assertFalse(est_fichier_autorise(self.root / "api_token.json", racine=self.root))
        self.assertFalse(est_fichier_autorise(self.root / "cookies.json", racine=self.root))
        self.assertFalse(
            est_fichier_autorise(self.root / "Edge" / "Cookies", racine=self.root)
        )
        self.assertTrue(est_fichier_autorise(self.root / "crm.sqlite", racine=self.root))
        self.assertTrue(
            est_fichier_autorise(self.root / "dossiers_litige.json", racine=self.root)
        )


class RoutesHttp(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        with crm.database(self.root) as db:
            db.execute(
                "INSERT INTO inventaire(niche, titre, statut, created_at, updated_at) "
                "VALUES ('ddr5', 'DDR5 16Go', 'en_vente', 1, 1)"
            )
        (self.root / "config.toml").write_text("secret=1\n", encoding="utf-8")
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

    def test_routes_litiges_et_backups(self):
        payload, code = traiter_get("/api/litiges/dossiers", self.root, config())
        self.assertEqual(code, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["nb"], 0)
        code, body, ctype = self._req(
            "POST",
            "/api/litiges/enregistrer",
            _dossier_iphone(titre='RAM <b>xss</b>'),
        )
        self.assertEqual(code, 200)
        self.assertIn("application/json", ctype)
        fiche = json.loads(body)
        self.assertTrue(fiche["ok"])
        self.assertEqual(fiche["score_completude"], 100)
        ident = fiche["id"]
        code, body, ctype = self._req("GET", "/api/litiges/dossiers")
        self.assertEqual(code, 200)
        liste = json.loads(body)
        self.assertEqual(liste["nb"], 1)
        self.assertTrue(liste["dry_run"])
        code, body, ctype = self._req("GET", f"/api/litiges/export?id={ident}")
        self.assertEqual(code, 200)
        self.assertIn("text/html", ctype)
        html = body.decode("utf-8")
        self.assertIn("&lt;b&gt;xss&lt;/b&gt;", html)
        self.assertNotIn("<b>xss</b>", html)
        with self.assertRaises(ValueError):
            traiter_post(
                "/api/litiges/enregistrer",
                _dossier_iphone(identifiant_materiel=IMEI_KO),
                self.root,
                config(),
            )
        code, _, _ = self._req(
            "POST",
            "/api/litiges/enregistrer",
            _dossier_iphone(identifiant_materiel=IMEI_KO),
        )
        self.assertEqual(code, 400)
        code, _, _ = self._req("GET", "/api/litiges/inconnu")
        self.assertEqual(code, 404)

        payload, code = traiter_get("/api/systeme/backups", self.root, config())
        self.assertEqual(code, 200)
        self.assertEqual(payload["nb"], 0)
        code, body, ctype = self._req("POST", "/api/systeme/backups/creer", {})
        self.assertEqual(code, 201)
        snap = json.loads(body)
        self.assertTrue(snap["ok"])
        self.assertGreaterEqual(snap["nb_fichiers"], 1)
        self.assertGreater(snap["taille_totale"], 0)
        noms = [e["nom"] for e in snap["fichiers"]]
        self.assertIn("crm.sqlite", noms)
        self.assertNotIn("config.toml", noms)
        code, body, ctype = self._req("GET", "/api/systeme/backups")
        self.assertEqual(code, 200)
        backups = json.loads(body)
        self.assertEqual(backups["nb"], 1)
        self.assertTrue(backups["snapshots"][0]["integrite_ok"])
        cree = payload_creer_backup(self.root, cfg=config())
        self.assertTrue(cree["ok"])
        liste = payload_backups(self.root, cfg=config())
        self.assertGreaterEqual(liste["nb"], 2)
        # Routes historiques toujours joignables.
        code, _, _ = self._req("GET", "/api/systeme/sante")
        self.assertEqual(code, 200)
        code, _, _ = self._req("GET", "/api/stock/kanban")
        self.assertEqual(code, 200)

    def test_host_refuse(self):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        conn.request("GET", "/api/litiges/dossiers", headers={"Host": "evil.example"})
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
        enregistrer_dossier(
            _dossier_iphone(checklist={"photo_identifiant": True}),
            root=self.root,
        )
        resume = payload_dossiers(self.root, cfg=config())
        carte = embed_litiges(resume)
        self.assertIsInstance(carte, discord.Embed)
        self.assertIn("litiges", carte.title.lower())
        with crm.database(self.root):
            pass
        snap = payload_creer_backup(self.root, cfg=config())
        carte_b = embed_backup(snap, lister_backups(self.root, verifier=False))
        self.assertIn("SHA-256", carte_b.title)

        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        tree = enregistrer_commandes(client, PROPRIO, self.root, lambda: config())
        self.assertIsNotNone(tree.get_command("litige"))
        self.assertIsNotNone(tree.get_command("backup"))
        encore = enregistrer_commandes(client, PROPRIO, self.root, lambda: config())
        self.assertIs(encore.get_command("litige"), tree.get_command("litige"))
        await client.close()

    async def test_litige_et_backup_refusent_intrus_fail_closed(self):
        cfg = dict(config(), proprietaire_id=PROPRIO, proprietaire_discord_id=PROPRIO)
        self.assertTrue(est_proprietaire_discord(PROPRIO, cfg))
        self.assertFalse(est_proprietaire_discord(INTRUS, cfg))
        self.assertFalse(est_proprietaire_discord(PROPRIO, {"proprietaire_id": 0}))

        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        enregistrer_commandes(client, PROPRIO, self.root, lambda: cfg)
        litige = client.tree.get_command("litige")
        backup = client.tree.get_command("backup")

        intrus = _interaction(INTRUS)
        await litige.callback(intrus)
        self.assertEqual(_texte(intrus), REFUS_PROPRIETAIRE)
        intrus2 = _interaction(INTRUS)
        await backup.callback(intrus2)
        self.assertEqual(_texte(intrus2), REFUS_PROPRIETAIRE)

        ok = _interaction(PROPRIO)
        await litige.callback(ok)
        self.assertNotEqual(_texte(ok), REFUS_PROPRIETAIRE)
        ok.response.send_message.assert_awaited()
        kwargs = ok.response.send_message.await_args.kwargs
        self.assertIn("embed", kwargs)

        with crm.database(self.root):
            pass
        ok2 = _interaction(PROPRIO)
        await backup.callback(ok2)
        self.assertNotEqual(_texte(ok2), REFUS_PROPRIETAIRE)
        await client.close()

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
        cmd = client.tree.get_command("litige")
        i = _interaction(PROPRIO)
        await cmd.callback(i)
        self.assertEqual(_texte(i), REFUS_PROPRIETAIRE)
        cmd2 = client.tree.get_command("backup")
        i2 = _interaction(PROPRIO)
        await cmd2.callback(i2)
        self.assertEqual(_texte(i2), REFUS_PROPRIETAIRE)
        await client.close()

    async def test_connecter_enregistre_les_commandes(self):
        from connecter import enregistrer_commandes_litiges_backup

        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        enregistrer_commandes_litiges_backup(
            client, PROPRIO, self.root, lambda: config()
        )
        self.assertIsNotNone(client.tree.get_command("litige"))
        self.assertIsNotNone(client.tree.get_command("backup"))
        await client.close()


if __name__ == "__main__":
    unittest.main()
