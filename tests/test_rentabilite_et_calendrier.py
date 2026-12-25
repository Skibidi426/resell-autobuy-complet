"""Chantier Q : rentabilité horaire €/h, calendrier Vinted, Discord owner-only."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfoNotFoundError

import discord
from discord import app_commands

import crm
from assistant_ram import Handler, Serveur
from calendrier_publication import (
    ESPACEMENT_MIN_MIN,
    MAX_PUBLICATIONS_JOUR,
    calculer_calendrier,
    classer_article,
    jitter_minutes,
    payload_calendrier,
    pics_du_jour,
)
from commandes_planning_horaire import (
    embed_planning,
    embed_taux_horaire,
    enregistrer_commandes,
)
from rentabilite_horaire import (
    BAREME_MINUTES,
    calculer_rentabilite,
    charger_temps,
    enregistrer_temps,
    payload_horaire,
)
from searcher import config
from securite_discord import REFUS_PROPRIETAIRE, est_proprietaire_discord, vider_audit
from securite_vinted import FUSEAU, FuseauParisRepli, charger_fuseau_paris
from serveur_crm import traiter_get, traiter_post

PROPRIO = 891710592568676402
INTRUS = 111222333444555666
# Mercredi 18 mars 2026, 12:00 Europe/Paris.
MAINTENANT = datetime(2026, 3, 18, 12, 0, tzinfo=FUSEAU)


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


def _vente(ident, titre, niche, achat, vente, statut="vendu", pieces=0, notes="", jours=3):
    created = (MAINTENANT - timedelta(days=jours)).timestamp()
    return dict(
        id=ident,
        titre=titre,
        niche=niche,
        statut=statut,
        notes=notes,
        prix_achat_cts=int(round(achat * 100)),
        cout_reparation_cts=int(round(pieces * 100)),
        frais_vinted_cts=0,
        prix_revente_reel_cts=int(round(vente * 100)),
        created_at=created,
        updated_at=MAINTENANT.timestamp(),
    )


VENTES = [
    _vente(1, "DDR5 16Go", "ddr5", 40, 70),
    _vente(2, "iPhone 13 batterie", "iphone", 180, 280, pieces=20, notes="batterie"),
    _vente(3, "iPhone 12 écran", "iphone", 90, 160, pieces=50, notes="écran cassé"),
]


def _stock(ident, titre, niche, statut, jours, achat=40):
    created = (MAINTENANT - timedelta(days=jours)).timestamp()
    return dict(
        id=ident,
        titre=titre,
        niche=niche,
        statut=statut,
        prix_achat_cts=int(round(achat * 100)),
        created_at=created,
        updated_at=created,
    )


STOCK_CAL = [
    _stock(11, "DDR5 prête", "ddr5", "recu", 1),
    _stock(12, "iPhone 13 prêt", "iphone", "recu", 2),
    _stock(13, "DDR5 en ligne 10j", "ddr5", "en_vente", 10),
    _stock(14, "iPhone en ligne 9j", "iphone", "en_vente", 9),
    _stock(15, "DDR5 récente", "ddr5", "en_vente", 2),
    _stock(16, "iPhone réparation", "iphone", "en_reparation", 4),
    _stock(17, "DDR5 vendue", "ddr5", "vendu", 1),
    _stock(18, "DDR5 prête 2", "ddr5", "recu", 1),
    _stock(19, "iPhone 14 prêt", "iphone", "recu", 1),
]


class RentabiliteHoraire(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.chemin = self.root / "temps_lots.json"

    def test_bareme_taux_net_et_net_net(self):
        self.assertEqual(BAREME_MINUTES["ram_ddr5"], 12)
        self.assertEqual(BAREME_MINUTES["iphone_batterie"], 25)
        self.assertEqual(BAREME_MINUTES["iphone_ecran"], 35)
        self.assertEqual(BAREME_MINUTES["iphone_vitre_arriere"], 50)
        self.assertEqual(BAREME_MINUTES["iphone_complet"], 65)
        self.assertEqual(BAREME_MINUTES["autre"], 20)
        payload = calculer_rentabilite(
            inventaire=VENTES, temps={"lots": {}}, maintenant=MAINTENANT
        )
        ram = payload["niches"]["ram_ddr5"]
        iphone = payload["niches"]["iphone_repare"]
        glob = payload["global_"]
        self.assertEqual(ram["nb_ventes"], 1)
        self.assertEqual(ram["profit_net_eur"], 30.0)
        self.assertAlmostEqual(ram["heures"], 12 / 60.0, places=4)
        self.assertEqual(ram["taux_horaire_net"], 150.0)
        urssaf_ram = round(70.0 * 0.0, 2)
        self.assertEqual(ram["urssaf_eur"], urssaf_ram)
        self.assertEqual(ram["profit_net_net_eur"], round(30.0 - urssaf_ram, 2))
        self.assertEqual(
            ram["taux_horaire_net_net"],
            round((30.0 - urssaf_ram) / (12 / 60.0), 2),
        )
        self.assertEqual(payload["taux_urssaf"], 0.0)
        self.assertEqual(ram["profit_moyen_flip_eur"], 30.0)
        self.assertEqual(iphone["nb_ventes"], 2)
        self.assertEqual(payload["types_reparation"]["iphone_batterie"]["nb_ventes"], 1)
        self.assertEqual(payload["types_reparation"]["iphone_ecran"]["nb_ventes"], 1)
        self.assertEqual(glob["nb_ventes"], 3)
        self.assertEqual(glob["taux_horaire_net"], glob["taux_horaire_net_net"])
        self.assertIn(payload["niche_plus_rentable"], ("ram_ddr5", "iphone_repare"))
        self.assertEqual(payload["classement_niches"][0]["niche"], payload["niche_plus_rentable"])
        self.assertEqual(payload["ventes"][0]["source_temps"], "bareme")

    def test_saisie_temps_reel_atomique_chemin_configurable(self):
        with crm.database(self.root) as db:
            db.execute(
                """INSERT INTO inventaire(
                    niche,titre,prix_achat_cts,frais_vinted_cts,cout_reparation_cts,
                    prix_revente_estime_cts,prix_revente_reel_cts,statut,notes,
                    created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    "ddr5",
                    "DDR5 16Go",
                    4000,
                    0,
                    0,
                    7000,
                    7000,
                    "vendu",
                    "",
                    MAINTENANT.timestamp(),
                    MAINTENANT.timestamp(),
                ),
            )
        fiche = enregistrer_temps(
            {"lot_id": 1, "minutes": 18, "type_reparation": "ram_ddr5"},
            root=self.root,
            chemin=self.chemin,
            maintenant=MAINTENANT,
        )
        self.assertTrue(fiche["ok"])
        self.assertEqual(fiche["minutes"], 18)
        self.assertTrue(self.chemin.is_file())
        self.assertFalse(self.chemin.with_name(self.chemin.name + ".tmp").is_file())
        brut = json.loads(self.chemin.read_text(encoding="utf-8"))
        self.assertEqual(brut["lots"]["1"]["minutes"], 18)
        encore = enregistrer_temps(
            {"id": 1, "minutes": 15},
            root=self.root,
            chemin=self.chemin,
            maintenant=MAINTENANT,
        )
        self.assertEqual(encore["minutes"], 15)
        stock = charger_temps(chemin=self.chemin)
        self.assertEqual(stock["lots"]["1"]["minutes"], 15)
        payload = payload_horaire(
            self.root, cfg=config(), chemin=self.chemin, maintenant=MAINTENANT
        )
        self.assertEqual(payload["global"]["nb_ventes"], 1)
        self.assertAlmostEqual(payload["global"]["heures"], 15 / 60.0, places=4)
        self.assertEqual(payload["ventes"][0]["source_temps"], "saisie_reelle")
        self.assertEqual(payload["ventes"][0]["minutes"], 15)
        with self.assertRaises(ValueError):
            enregistrer_temps({"lot_id": 1, "minutes": 0}, root=self.root, chemin=self.chemin)
        with self.assertRaises(ValueError):
            enregistrer_temps({"lot_id": 99, "minutes": 10}, root=self.root, chemin=self.chemin)
        with self.assertRaises(ValueError):
            enregistrer_temps("pas-un-dict", root=self.root, chemin=self.chemin)

    def test_crm_absent_et_payload_flags(self):
        vide = payload_horaire(self.root / "absent", cfg=config(), maintenant=MAINTENANT)
        self.assertTrue(vide["ok"])
        self.assertEqual(vide["global"]["nb_ventes"], 0)
        self.assertTrue(vide["dry_run"])
        self.assertEqual(vide["source_annonces"], "dossier")
        self.assertFalse(vide["autocop"])
        self.assertEqual(vide["fuseau"], "Europe/Paris")

    def test_fuseau_paris_sans_tzdata(self):
        with patch("zoneinfo.ZoneInfo", side_effect=ZoneInfoNotFoundError("Europe/Paris")):
            fuseau = charger_fuseau_paris()
        self.assertIsInstance(fuseau, FuseauParisRepli)


class CalendrierPublication(unittest.TestCase):
    def test_pics_semaine_et_weekend(self):
        mercredi = datetime(2026, 3, 18, 12, 0, tzinfo=FUSEAU)
        samedi = datetime(2026, 3, 21, 12, 0, tzinfo=FUSEAU)
        self.assertEqual(pics_du_jour(mercredi), ((18, 21),))
        self.assertEqual(pics_du_jour(samedi), ((10, 12), (17, 21)))

    def test_classement_pret_et_republication(self):
        action, _ = classer_article(STOCK_CAL[0], MAINTENANT)
        self.assertEqual(action, "publication")
        action, jours = classer_article(STOCK_CAL[2], MAINTENANT)
        self.assertEqual(action, "republication")
        self.assertGreater(jours, 7)
        action, _ = classer_article(STOCK_CAL[4], MAINTENANT)
        self.assertIsNone(action)
        action, _ = classer_article(STOCK_CAL[5], MAINTENANT)
        self.assertIsNone(action)
        action, _ = classer_article(STOCK_CAL[6], MAINTENANT)
        self.assertIsNone(action)

    def test_planning_7_jours_espacement_humain_reproductible(self):
        cal = calculer_calendrier(inventaire=STOCK_CAL, maintenant=MAINTENANT)
        self.assertTrue(cal["ok"])
        self.assertEqual(cal["fuseau"], "Europe/Paris")
        self.assertEqual(cal["jours"], 7)
        self.assertEqual(len(cal["planning"]), 7)
        self.assertEqual(cal["max_publications_jour"], MAX_PUBLICATIONS_JOUR)
        self.assertGreaterEqual(cal["nb_eligibles"], 5)
        self.assertGreater(cal["nb_creneaux"], 0)
        self.assertTrue(cal["anti_rafale"])
        self.assertFalse(cal["publication_auto"])
        for jour in cal["planning"]:
            self.assertLessEqual(jour["nb"], MAX_PUBLICATIONS_JOUR)
        precedents = None
        for creneau in cal["creneaux"]:
            quand = datetime.fromisoformat(creneau["quand"])
            self.assertGreaterEqual(quand, MAINTENANT)
            heure = quand.hour + quand.minute / 60.0
            if quand.weekday() >= 5:
                dans_pic = (10 <= heure < 12) or (17 <= heure < 21)
            else:
                dans_pic = 18 <= heure < 21
            self.assertTrue(dans_pic, msg=creneau)
            if precedents is not None:
                delta = (quand - precedents).total_seconds() / 60.0
                self.assertGreaterEqual(delta, ESPACEMENT_MIN_MIN)
            precedents = quand
            self.assertGreaterEqual(creneau["jitter_min"], 0)
            self.assertLessEqual(creneau["jitter_min"], 12)
        encore = calculer_calendrier(inventaire=STOCK_CAL, maintenant=MAINTENANT)
        self.assertEqual(
            [c["quand"] for c in cal["creneaux"]],
            [c["quand"] for c in encore["creneaux"]],
        )
        self.assertEqual(jitter_minutes("abc"), jitter_minutes("abc"))
        self.assertNotEqual(jitter_minutes("abc"), jitter_minutes("abd") or -1)

    def test_payload_calendrier_flags_et_48h(self):
        payload = payload_calendrier(
            inventaire=STOCK_CAL, cfg=config(), maintenant=MAINTENANT
        )
        self.assertTrue(payload["dry_run"])
        self.assertEqual(payload["source_annonces"], "dossier")
        self.assertFalse(payload["autocop"])
        self.assertIn("creneaux_48h", payload)
        for creneau in payload["creneaux_48h"]:
            quand = datetime.fromisoformat(creneau["quand"])
            self.assertLessEqual(quand, MAINTENANT + timedelta(hours=48))

    def test_fuseau_paris_sans_tzdata(self):
        with patch("zoneinfo.ZoneInfo", side_effect=ZoneInfoNotFoundError("Europe/Paris")):
            fuseau = charger_fuseau_paris()
        self.assertIsInstance(fuseau, FuseauParisRepli)


class RoutesHttp(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        quand = (MAINTENANT - timedelta(days=10)).timestamp()
        with crm.database(self.root) as db:
            db.execute(
                """INSERT INTO inventaire(
                    niche,titre,prix_achat_cts,frais_vinted_cts,cout_reparation_cts,
                    prix_revente_estime_cts,prix_revente_reel_cts,statut,notes,
                    created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                ("ddr5", "DDR5 16Go", 4000, 0, 0, 7000, 7000, "vendu", "", quand, quand),
            )
            db.execute(
                """INSERT INTO inventaire(
                    niche,titre,prix_achat_cts,frais_vinted_cts,cout_reparation_cts,
                    prix_revente_estime_cts,statut,notes,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                ("ddr5", "DDR5 stock", 4200, 0, 0, 7000, "en_vente", "", quand, quand),
            )
            db.execute(
                """INSERT INTO inventaire(
                    niche,titre,prix_achat_cts,frais_vinted_cts,cout_reparation_cts,
                    prix_revente_estime_cts,statut,notes,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                ("iphone", "iPhone 13 reçu", 15000, 0, 2000, 24000, "recu", "", quand, quand),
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

    def test_routes_horaire_temps_et_calendrier(self):
        payload, code = traiter_get("/api/rentabilite/horaire", self.root, config())
        self.assertEqual(code, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["global"]["nb_ventes"], 1)
        code, body, ctype = self._req("GET", "/api/rentabilite/horaire")
        self.assertEqual(code, 200)
        self.assertIn("application/json", ctype)
        horaire = json.loads(body)
        self.assertEqual(horaire["niches"]["ram_ddr5"]["nb_ventes"], 1)
        self.assertTrue(horaire["dry_run"])
        code, _, _ = self._req("GET", "/api/rentabilite/inconnu")
        self.assertEqual(code, 404)
        _, code404 = traiter_get("/api/rentabilite/inconnu", self.root, config())
        self.assertEqual(code404, 404)

        code, body, ctype = self._req(
            "POST", "/api/rentabilite/temps", {"lot_id": 1, "minutes": 18}
        )
        self.assertEqual(code, 200)
        self.assertIn("application/json", ctype)
        fiche = json.loads(body)
        self.assertTrue(fiche["ok"])
        self.assertEqual(fiche["minutes"], 18)
        traite = traiter_post(
            "/api/rentabilite/temps",
            {"lot_id": 1, "minutes": 16},
            self.root,
            config(),
        )
        self.assertEqual(traite[1], 200)
        self.assertEqual(traite[0]["minutes"], 16)
        code, body, _ = self._req("GET", "/api/rentabilite/horaire")
        horaire = json.loads(body)
        self.assertEqual(horaire["ventes"][0]["minutes"], 16)
        self.assertEqual(horaire["ventes"][0]["source_temps"], "saisie_reelle")
        code, body, _ = self._req(
            "POST", "/api/rentabilite/temps", {"lot_id": 1, "minutes": 0}
        )
        self.assertEqual(code, 400)

        payload, code = traiter_get("/api/revente/calendrier", self.root, config())
        self.assertEqual(code, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["jours"], 7)
        code, body, ctype = self._req("GET", "/api/revente/calendrier")
        self.assertEqual(code, 200)
        self.assertIn("application/json", ctype)
        cal = json.loads(body)
        self.assertTrue(cal["anti_rafale"])
        self.assertGreaterEqual(cal["nb_eligibles"], 1)
        self.assertFalse(cal["publication_auto"])
        code, _, _ = self._req("GET", "/api/systeme/sante")
        self.assertEqual(code, 200)
        code, _, _ = self._req("GET", "/api/capital/allocation")
        self.assertEqual(code, 200)

    def test_host_refuse(self):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        conn.request("GET", "/api/rentabilite/horaire", headers={"Host": "evil.example"})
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
        quand = (MAINTENANT - timedelta(days=10)).timestamp()
        with crm.database(self.root) as db:
            db.execute(
                """INSERT INTO inventaire(
                    niche,titre,prix_achat_cts,frais_vinted_cts,cout_reparation_cts,
                    prix_revente_estime_cts,prix_revente_reel_cts,statut,notes,
                    created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                ("ddr5", "DDR5 16Go", 4000, 0, 0, 7000, 7000, "vendu", "", quand, quand),
            )
            db.execute(
                """INSERT INTO inventaire(
                    niche,titre,prix_achat_cts,frais_vinted_cts,cout_reparation_cts,
                    prix_revente_estime_cts,statut,notes,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                ("ddr5", "DDR5 prête", 4200, 0, 0, 7000, "recu", "", quand, quand),
            )

    async def test_embeds_et_enregistrement(self):
        horaire = payload_horaire(self.root, cfg=config(), maintenant=MAINTENANT)
        carte = embed_taux_horaire(horaire)
        self.assertIsInstance(carte, discord.Embed)
        self.assertIn("horaire", carte.title.lower())
        cal = payload_calendrier(self.root, cfg=config(), maintenant=MAINTENANT)
        carte_p = embed_planning(cal)
        self.assertIn("planning", carte_p.title.lower())

        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        tree = enregistrer_commandes(client, PROPRIO, self.root, lambda: config())
        self.assertIsNotNone(tree.get_command("taux-horaire"))
        self.assertIsNotNone(tree.get_command("planning"))
        encore = enregistrer_commandes(client, PROPRIO, self.root, lambda: config())
        self.assertIs(encore.get_command("taux-horaire"), tree.get_command("taux-horaire"))
        await client.close()

    async def test_taux_et_planning_refusent_intrus_fail_closed(self):
        cfg = dict(config(), proprietaire_id=PROPRIO, proprietaire_discord_id=PROPRIO)
        self.assertTrue(est_proprietaire_discord(PROPRIO, cfg))
        self.assertFalse(est_proprietaire_discord(INTRUS, cfg))
        self.assertFalse(est_proprietaire_discord(PROPRIO, {"proprietaire_id": 0}))

        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        enregistrer_commandes(client, PROPRIO, self.root, lambda: cfg)
        taux = client.tree.get_command("taux-horaire")
        planning = client.tree.get_command("planning")

        intrus = _interaction(INTRUS)
        await taux.callback(intrus)
        self.assertEqual(_texte(intrus), REFUS_PROPRIETAIRE)
        intrus2 = _interaction(INTRUS)
        await planning.callback(intrus2)
        self.assertEqual(_texte(intrus2), REFUS_PROPRIETAIRE)

        ok = _interaction(PROPRIO)
        await taux.callback(ok)
        self.assertNotEqual(_texte(ok), REFUS_PROPRIETAIRE)
        ok.response.send_message.assert_awaited()
        kwargs = ok.response.send_message.await_args.kwargs
        self.assertIn("embed", kwargs)

        ok2 = _interaction(PROPRIO)
        await planning.callback(ok2)
        self.assertNotEqual(_texte(ok2), REFUS_PROPRIETAIRE)
        kwargs2 = ok2.response.send_message.await_args.kwargs
        self.assertIn("embed", kwargs2)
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
        cmd = client.tree.get_command("taux-horaire")
        i = _interaction(PROPRIO)
        await cmd.callback(i)
        self.assertEqual(_texte(i), REFUS_PROPRIETAIRE)
        cmd2 = client.tree.get_command("planning")
        i2 = _interaction(PROPRIO)
        await cmd2.callback(i2)
        self.assertEqual(_texte(i2), REFUS_PROPRIETAIRE)
        await client.close()

    async def test_connecter_enregistre_les_commandes(self):
        from connecter import enregistrer_commandes_planning_horaire

        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        enregistrer_commandes_planning_horaire(
            client, PROPRIO, self.root, lambda: config()
        )
        self.assertIsNotNone(client.tree.get_command("taux-horaire"))
        self.assertIsNotNone(client.tree.get_command("planning"))
        await client.close()


if __name__ == "__main__":
    unittest.main()
