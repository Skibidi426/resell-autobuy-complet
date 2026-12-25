"""Chantier O : objectifs mensuels, étiquettes Code 128 SVG, commandes Discord owner-only."""
from __future__ import annotations

import json
import math
import tempfile
import threading
import unittest
from datetime import datetime
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfoNotFoundError

import discord
from discord import app_commands

import crm
from assistant_ram import Handler, Serveur
from commandes_objectifs_etiquettes import (
    barre_progression,
    embed_etiquette,
    embed_objectifs,
    enregistrer_commandes,
    lien_etiquette,
)
from etiquettes_stock import (
    START_B,
    STOP,
    LotIntrouvable,
    charger_lot,
    fiche_depuis_lot,
    filtrer_ascii_code128,
    generer_html_etiquette,
    generer_svg_code128,
    modules_code128b,
    normaliser_code_lot,
    payload_html_lot,
    valeurs_code128b,
)
from objectifs_resell import (
    bornes_mois,
    calculer_progression,
    charger_objectifs,
    definir_objectifs,
    payload_definir,
    payload_progression,
)
from searcher import config
from securite_discord import REFUS_PROPRIETAIRE, est_proprietaire_discord, vider_audit
from securite_vinted import FUSEAU, FuseauParisRepli, charger_fuseau_paris
from serveur_crm import traiter_get, traiter_post

PROPRIO = 891710592568676402
INTRUS = 111222333444555666
# 15 mars 2026 12:00 Europe/Paris — milieu de mois (31 jours).
MAINTENANT = datetime(2026, 3, 15, 12, 0, tzinfo=FUSEAU)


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


def _vente(ident, titre, niche, achat, vente, quand, pieces=0, frais=0, statut="vendu"):
    return dict(
        id=ident,
        titre=titre,
        niche=niche,
        statut=statut,
        prix_achat_cts=int(round(achat * 100)),
        cout_reparation_cts=int(round(pieces * 100)),
        frais_vinted_cts=int(round(frais * 100)),
        prix_revente_reel_cts=int(round(vente * 100)),
        prix_revente_estime_cts=int(round(vente * 100)),
        updated_at=quand.timestamp(),
        created_at=quand.timestamp(),
    )


VENTES_MARS = [
    _vente(1, "DDR5 16Go", "ddr5", 40, 70, datetime(2026, 3, 5, 10, 0, tzinfo=FUSEAU)),
    _vente(
        2,
        "iPhone 13 128Go",
        "iphone",
        200,
        320,
        datetime(2026, 3, 10, 18, 0, tzinfo=FUSEAU),
        pieces=40,
    ),
    _vente(3, "DDR5 32Go février", "ddr5", 50, 90, datetime(2026, 2, 20, 12, 0, tzinfo=FUSEAU)),
    _vente(
        4,
        "DDR5 en vente",
        "ddr5",
        30,
        0,
        datetime(2026, 3, 12, 9, 0, tzinfo=FUSEAU),
        statut="en_vente",
    ),
]
VENTES_MARS[-1]["prix_revente_reel_cts"] = None


class ObjectifsProgression(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.chemin = self.root / "objectifs_resell.json"

    def test_definir_persiste_json_atomique(self):
        fiche = definir_objectifs(
            dict(
                objectif_profit_net=200,
                objectif_ca=800,
                objectif_flips=8,
                objectif_roi_pct=30,
            ),
            root=self.root,
            chemin=self.chemin,
            maintenant=MAINTENANT,
        )
        self.assertTrue(fiche["ok"])
        self.assertEqual(fiche["objectif_profit_net"], 200.0)
        self.assertEqual(fiche["objectif_flips"], 8)
        self.assertTrue(self.chemin.is_file())
        relu = charger_objectifs(self.root, self.chemin)
        self.assertEqual(relu["objectif_ca"], 800.0)
        self.assertEqual(relu["fuseau"], "Europe/Paris")
        self.assertFalse((self.chemin.parent / (self.chemin.name + ".tmp")).is_file())

    def test_refuse_objectifs_negatifs(self):
        with self.assertRaises(ValueError):
            definir_objectifs(dict(objectif_profit_net=-1), chemin=self.chemin)
        with self.assertRaises(ValueError):
            definir_objectifs(dict(objectif_flips=-2), chemin=self.chemin)

    def test_progression_projection_avance_retard(self):
        objectifs = dict(
            objectif_profit_net=200.0,
            objectif_ca=800.0,
            objectif_flips=8,
            objectif_roi_pct=30.0,
        )
        prog = calculer_progression(objectifs, VENTES_MARS, maintenant=MAINTENANT)
        # Mars : DDR5 +30 €, iPhone +80 € ; février et en_vente exclus.
        self.assertEqual(prog["realise"]["flips"], 2)
        self.assertEqual(prog["realise"]["profit_net_eur"], 110.0)
        self.assertEqual(prog["realise"]["ca_eur"], 390.0)
        self.assertEqual(prog["realise"]["profit_moyen_eur"], 55.0)
        self.assertAlmostEqual(prog["progression"]["profit_net_pct"], 55.0)
        self.assertAlmostEqual(prog["progression"]["ca_pct"], 48.75)
        self.assertAlmostEqual(prog["progression"]["flips_pct"], 25.0)

        bornes = bornes_mois(MAINTENANT)
        self.assertEqual(bornes["jours_dans_mois"], 31)
        self.assertEqual(bornes["mois"], "2026-03")
        fraction = bornes["fraction_ecoulee"]
        attendu = 200.0 * fraction
        self.assertAlmostEqual(prog["rythme"]["profit_net"]["attendu"], round(attendu, 2))
        avance = 110.0 - attendu
        self.assertAlmostEqual(prog["rythme"]["avance_retard_eur"], round(avance, 2))
        rythme_jour = 200.0 / 31
        self.assertAlmostEqual(
            prog["rythme"]["avance_retard_jours"], round(avance / rythme_jour, 2)
        )
        # 15 mars 12:00 : fraction ~ 14,5/31 ≈ 0,468 → 110 € déjà au-dessus du rythme.
        self.assertEqual(prog["rythme"]["statut"], "avance")
        self.assertGreater(prog["rythme"]["avance_retard_eur"], 0)

        proj = 110.0 / fraction
        self.assertAlmostEqual(prog["projection"]["profit_net_eur"], round(proj, 2))
        self.assertTrue(prog["projection"]["atteint_profit"])
        reste = 200.0 - 110.0
        self.assertEqual(prog["plan_action"]["flips_restants"], int(math.ceil(reste / 55.0)))
        self.assertEqual(prog["meilleur_flip"]["titre"], "iPhone 13 128Go")
        self.assertEqual(prog["meilleur_flip"]["profit_eur"], 80.0)
        self.assertEqual(prog["meilleure_niche"]["niche"], "iphone")
        self.assertEqual(prog["fuseau"], "Europe/Paris")

    def test_retard_si_cadence_insuffisante(self):
        objectifs = dict(objectif_profit_net=1000.0, objectif_ca=0, objectif_flips=0, objectif_roi_pct=0)
        ventes = [
            _vente(1, "DDR5 16Go", "ddr5", 40, 50, datetime(2026, 3, 4, 10, 0, tzinfo=FUSEAU)),
        ]
        prog = calculer_progression(objectifs, ventes, maintenant=MAINTENANT)
        self.assertEqual(prog["realise"]["profit_net_eur"], 10.0)
        self.assertEqual(prog["rythme"]["statut"], "retard")
        self.assertLess(prog["rythme"]["avance_retard_eur"], 0)
        self.assertLess(prog["rythme"]["avance_retard_jours"], 0)
        self.assertFalse(prog["projection"]["atteint_profit"])

    def test_payload_lit_crm_sqlite(self):
        definir_objectifs(
            dict(objectif_profit_net=200, objectif_ca=800, objectif_flips=8, objectif_roi_pct=30),
            root=self.root,
            maintenant=MAINTENANT,
        )
        quand = datetime(2026, 3, 8, 11, 0, tzinfo=FUSEAU).timestamp()
        with crm.database(self.root) as db:
            db.execute(
                """INSERT INTO inventaire(
                    niche,titre,prix_achat_cts,frais_vinted_cts,cout_reparation_cts,
                    prix_revente_estime_cts,prix_revente_reel_cts,statut,notes,
                    created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                ("ddr5", "DDR5 16Go", 4000, 0, 0, 7000, 7000, "vendu", "", quand, quand),
            )
        payload = payload_progression(self.root, cfg=config(), maintenant=MAINTENANT)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["realise"]["flips"], 1)
        self.assertEqual(payload["realise"]["profit_net_eur"], 30.0)
        self.assertTrue(payload["dry_run"])

    def test_fuseau_paris_sans_tzdata(self):
        with patch("zoneinfo.ZoneInfo", side_effect=ZoneInfoNotFoundError("Europe/Paris")):
            fuseau = charger_fuseau_paris()
        self.assertIsInstance(fuseau, FuseauParisRepli)
        bornes = bornes_mois(MAINTENANT)
        self.assertEqual(bornes["fuseau"], "Europe/Paris")


class EtiquettesCode128(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_filtre_ascii_et_code_lot(self):
        self.assertEqual(filtrer_ascii_code128("RSL-0042"), "RSL-0042")
        self.assertEqual(filtrer_ascii_code128("RSL-0042\n€"), "RSL-0042")
        self.assertEqual(normaliser_code_lot("  RSL-0042  "), "RSL-0042")
        with self.assertRaises(ValueError):
            normaliser_code_lot("€€")
        with self.assertRaises(ValueError):
            normaliser_code_lot("")

    def test_code128_svg_valide_checksum_et_motifs(self):
        texte, valeurs = valeurs_code128b("RSL-0042")
        self.assertEqual(texte, "RSL-0042")
        self.assertEqual(valeurs[0], START_B)
        self.assertEqual(valeurs[-1], STOP)
        checksum = START_B
        for i, val in enumerate(valeurs[1:-2], start=1):
            checksum += i * val
        self.assertEqual(valeurs[-2], checksum % 103)
        # Contrôle manuel Start B + RSL-0042.
        attendu = (
            START_B
            + 1 * (ord("R") - 32)
            + 2 * (ord("S") - 32)
            + 3 * (ord("L") - 32)
            + 4 * (ord("-") - 32)
            + 5 * (ord("0") - 32)
            + 6 * (ord("0") - 32)
            + 7 * (ord("4") - 32)
            + 8 * (ord("2") - 32)
        ) % 103
        self.assertEqual(valeurs[-2], attendu)

        _t, _v, bits = modules_code128b("RSL-0042")
        self.assertTrue(bits.startswith("0" * 10))
        self.assertTrue(bits.endswith("0" * 10))
        self.assertIn("11010010000", bits)  # Start B
        self.assertTrue(bits.replace("0", "").replace("1", "") == "")

        svg = generer_svg_code128("RSL-0042")
        self.assertTrue(svg.lstrip().startswith("<svg"))
        self.assertIn('xmlns="http://www.w3.org/2000/svg"', svg)
        self.assertIn("<rect", svg)
        self.assertIn("RSL-0042", svg)
        self.assertIn("</svg>", svg)
        self.assertNotIn("<script", svg.lower())

    def test_svg_et_html_anti_xss(self):
        svg = generer_svg_code128('RSL-<script>alert(1)</script>')
        self.assertNotIn("<script>", svg)
        self.assertIn("&lt;script&gt;", svg)
        fiche = dict(
            code_lot="RSL-0042",
            titre='RAM <img src=x onerror=alert(1)>',
            defaut_specs='<b>casse</b> & "xss"',
            cout_achat_eur=40,
            cout_pieces_eur=0,
            prix_cible_eur=70,
            marge_nette_eur=30,
            date_entree="05/03/2026 10:00",
            identifiant='"><script>x</script>',
            statut="en_vente",
        )
        html = generer_html_etiquette(fiche, maintenant=MAINTENANT)
        self.assertIn("<!DOCTYPE html>", html)
        self.assertIn("@media print", html)
        self.assertIn("A4", html)
        self.assertNotIn("<img src=x", html)
        self.assertNotIn("<script>x</script>", html)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", html)
        self.assertIn("&lt;b&gt;casse&lt;/b&gt;", html)
        self.assertIn("&quot;&gt;&lt;script&gt;x&lt;/script&gt;", html)
        self.assertIn("RSL-0042", html)
        self.assertIn("<svg", html)

    def test_fiche_lot_crm_et_html(self):
        quand = datetime(2026, 3, 2, 9, 30, tzinfo=FUSEAU).timestamp()
        with crm.database(self.root) as db:
            cur = db.execute(
                """INSERT INTO inventaire(
                    niche,titre,prix_achat_cts,frais_vinted_cts,cout_reparation_cts,
                    prix_revente_estime_cts,statut,notes,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (
                    "iphone",
                    "iPhone 13 128Go",
                    18000,
                    0,
                    4500,
                    32000,
                    "en_reparation",
                    "écran OLED HS IMEI: 490154203237518",
                    quand,
                    quand,
                ),
            )
            ident = cur.lastrowid
        item = charger_lot(self.root, ident)
        fiche = fiche_depuis_lot(item)
        self.assertEqual(fiche["code_lot"], f"RSL-{ident:04d}")
        self.assertEqual(fiche["cout_achat_eur"], 180.0)
        self.assertEqual(fiche["cout_pieces_eur"], 45.0)
        self.assertEqual(fiche["prix_cible_eur"], 320.0)
        self.assertEqual(fiche["marge_nette_eur"], 95.0)
        self.assertEqual(fiche["identifiant"], "490154203237518")
        html, _f = payload_html_lot(self.root, ident, maintenant=MAINTENANT)
        self.assertIn("iPhone 13 128Go", html)
        self.assertIn("490154203237518", html)
        self.assertIn(fiche["code_lot"], html)
        with self.assertRaises(LotIntrouvable):
            charger_lot(self.root, 9999)


class RoutesHttp(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        quand = datetime(2026, 3, 8, 11, 0, tzinfo=FUSEAU).timestamp()
        with crm.database(self.root) as db:
            db.execute(
                """INSERT INTO inventaire(
                    niche,titre,prix_achat_cts,frais_vinted_cts,cout_reparation_cts,
                    prix_revente_estime_cts,prix_revente_reel_cts,statut,notes,
                    created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    "ddr5",
                    'DDR5 <b>16Go</b>',
                    4000,
                    0,
                    0,
                    7500,
                    None,
                    "en_vente",
                    "SO-DIMM 5600",
                    quand,
                    quand,
                ),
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

    def test_routes_objectifs_et_etiquettes(self):
        payload, code = traiter_get("/api/objectifs/progression", self.root, config())
        self.assertEqual(code, 200)
        self.assertTrue(payload["ok"])
        code, body, ctype = self._req(
            "POST",
            "/api/objectifs/definir",
            dict(
                objectif_profit_net=250,
                objectif_ca=900,
                objectif_flips=10,
                objectif_roi_pct=28,
            ),
        )
        self.assertEqual(code, 200)
        self.assertIn("application/json", ctype)
        fiche = json.loads(body)
        self.assertTrue(fiche["ok"])
        self.assertEqual(fiche["objectif_profit_net"], 250.0)
        code, body, ctype = self._req("GET", "/api/objectifs/progression")
        self.assertEqual(code, 200)
        prog = json.loads(body)
        self.assertEqual(prog["objectifs"]["objectif_ca"], 900.0)
        self.assertTrue(prog["dry_run"])
        defini = payload_definir(
            dict(objectif_flips=12), root=self.root, cfg=config()
        )
        self.assertEqual(defini["objectif_flips"], 12)
        traite = traiter_post(
            "/api/objectifs/definir",
            dict(objectif_roi_pct=22),
            self.root,
            config(),
        )
        self.assertEqual(traite[1], 200)
        code, _, _ = self._req("GET", "/api/objectifs/inconnu")
        self.assertEqual(code, 404)
        _, code404 = traiter_get("/api/objectifs/inconnu", self.root, config())
        self.assertEqual(code404, 404)

        code, body, ctype = self._req("GET", "/api/stock/etiquette.svg?code=RSL-0042")
        self.assertEqual(code, 200)
        self.assertIn("image/svg+xml", ctype)
        svg = body.decode("utf-8")
        self.assertIn("<svg", svg)
        self.assertIn("RSL-0042", svg)
        code, body, ctype = self._req(
            "GET", "/api/stock/etiquette.svg?code=RSL-%3Cscript%3E"
        )
        self.assertEqual(code, 200)
        svg_xss = body.decode("utf-8")
        self.assertNotIn("<script>", svg_xss)
        self.assertIn("&lt;script&gt;", svg_xss)

        code, body, ctype = self._req("GET", "/api/stock/etiquette.html?id=1")
        self.assertEqual(code, 200)
        self.assertIn("text/html", ctype)
        html = body.decode("utf-8")
        self.assertIn("RSL-0001", html)
        self.assertIn("&lt;b&gt;16Go&lt;/b&gt;", html)
        self.assertNotIn("<b>16Go</b>", html)
        self.assertIn("SO-DIMM 5600", html)
        code, _, _ = self._req("GET", "/api/stock/etiquette.html?id=999")
        self.assertEqual(code, 404)
        code, _, _ = self._req("GET", "/api/stock/etiquette.svg?code=")
        self.assertEqual(code, 400)

        # Routes historiques toujours joignables.
        code, _, _ = self._req("GET", "/api/systeme/sante")
        self.assertEqual(code, 200)
        code, _, _ = self._req("GET", "/api/stock/kanban")
        self.assertEqual(code, 200)
        code, _, _ = self._req("GET", "/api/stock/repricing")
        self.assertEqual(code, 200)

    def test_host_refuse(self):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        conn.request("GET", "/api/objectifs/progression", headers={"Host": "evil.example"})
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
        quand = datetime(2026, 3, 8, 11, 0, tzinfo=FUSEAU).timestamp()
        with crm.database(self.root) as db:
            db.execute(
                """INSERT INTO inventaire(
                    niche,titre,prix_achat_cts,frais_vinted_cts,cout_reparation_cts,
                    prix_revente_estime_cts,statut,notes,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                ("ddr5", "DDR5 16Go", 4000, 0, 0, 7000, "en_vente", "DIMM", quand, quand),
            )

    async def test_embeds_et_enregistrement(self):
        definir_objectifs(
            dict(objectif_profit_net=200, objectif_ca=800, objectif_flips=8, objectif_roi_pct=30),
            root=self.root,
            maintenant=MAINTENANT,
        )
        prog = payload_progression(
            self.root, cfg=config(), ventes=VENTES_MARS, maintenant=MAINTENANT
        )
        carte = embed_objectifs(prog)
        self.assertIsInstance(carte, discord.Embed)
        self.assertIn("objectifs", carte.title.lower())
        self.assertIn("█", barre_progression(55))
        self.assertEqual(len(barre_progression(0)), 12)
        fiche = fiche_depuis_lot(charger_lot(self.root, 1))
        carte_e = embed_etiquette(fiche, lien_etiquette(1, config()))
        self.assertIn("atelier", carte_e.title.lower())
        self.assertIn("/api/stock/etiquette.html?id=1", lien_etiquette(1, {"port": 47832}))

        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        tree = enregistrer_commandes(client, PROPRIO, self.root, lambda: config())
        self.assertIsNotNone(tree.get_command("objectifs"))
        self.assertIsNotNone(tree.get_command("etiquette"))
        encore = enregistrer_commandes(client, PROPRIO, self.root, lambda: config())
        self.assertIs(encore.get_command("objectifs"), tree.get_command("objectifs"))
        await client.close()

    async def test_objectifs_et_etiquette_refusent_intrus_fail_closed(self):
        cfg = dict(config(), proprietaire_id=PROPRIO, proprietaire_discord_id=PROPRIO)
        self.assertTrue(est_proprietaire_discord(PROPRIO, cfg))
        self.assertFalse(est_proprietaire_discord(INTRUS, cfg))
        self.assertFalse(est_proprietaire_discord(PROPRIO, {"proprietaire_id": 0}))

        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        enregistrer_commandes(client, PROPRIO, self.root, lambda: cfg)
        objectifs = client.tree.get_command("objectifs")
        etiquette = client.tree.get_command("etiquette")

        intrus = _interaction(INTRUS)
        await objectifs.callback(intrus)
        self.assertEqual(_texte(intrus), REFUS_PROPRIETAIRE)
        intrus2 = _interaction(INTRUS)
        await etiquette.callback(intrus2, 1)
        self.assertEqual(_texte(intrus2), REFUS_PROPRIETAIRE)

        ok = _interaction(PROPRIO)
        await objectifs.callback(ok)
        self.assertNotEqual(_texte(ok), REFUS_PROPRIETAIRE)
        ok.response.send_message.assert_awaited()
        kwargs = ok.response.send_message.await_args.kwargs
        self.assertIn("embed", kwargs)

        ok2 = _interaction(PROPRIO)
        await etiquette.callback(ok2, 1)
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
        cmd = client.tree.get_command("objectifs")
        i = _interaction(PROPRIO)
        await cmd.callback(i)
        self.assertEqual(_texte(i), REFUS_PROPRIETAIRE)
        cmd2 = client.tree.get_command("etiquette")
        i2 = _interaction(PROPRIO)
        await cmd2.callback(i2, 1)
        self.assertEqual(_texte(i2), REFUS_PROPRIETAIRE)
        await client.close()

    async def test_connecter_enregistre_les_commandes(self):
        from connecter import enregistrer_commandes_objectifs_etiquettes

        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        enregistrer_commandes_objectifs_etiquettes(
            client, PROPRIO, self.root, lambda: config()
        )
        self.assertIsNotNone(client.tree.get_command("objectifs"))
        self.assertIsNotNone(client.tree.get_command("etiquette"))
        await client.close()


if __name__ == "__main__":
    unittest.main()
