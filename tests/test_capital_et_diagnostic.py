"""Chantier P : allocation du capital, diagnostic iPhone 14 points, Discord owner-only."""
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
from allocation_capital import (
    CONCENTRATION_MAX,
    calculer_allocation,
    indice_liquidite,
    payload_allocation,
    plan_achat_jour,
    repartir_budget,
    reserve_securite,
)
from assistant_ram import Handler, Serveur
from commandes_capital_diagnostic import (
    embed_capital,
    embed_diagnostic,
    enregistrer_commandes,
)
from diagnostic_iphone import (
    POINTS,
    DiagnosticIntrouvable,
    calculer_grade,
    charger_diagnostics,
    enregistrer_diagnostic,
    fiche_html,
    lister_diagnostics,
    payload_diagnostics,
    statut_qualite,
    texte_annonce_vinted,
    trouver_diagnostic,
)
from searcher import config
from securite_discord import REFUS_PROPRIETAIRE, est_proprietaire_discord, vider_audit
from securite_vinted import FUSEAU, FuseauParisRepli, charger_fuseau_paris
from serveur_crm import traiter_get, traiter_post

PROPRIO = 891710592568676402
INTRUS = 111222333444555666
MAINTENANT = datetime(2026, 3, 15, 12, 0, tzinfo=FUSEAU)
IMEI_OK = "490154203237518"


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


def _item(ident, titre, niche, achat, statut, jours, vente=None, pieces=0):
    created = (MAINTENANT - timedelta(days=jours)).timestamp()
    fiche = dict(
        id=ident,
        titre=titre,
        niche=niche,
        statut=statut,
        prix_achat_cts=int(round(achat * 100)),
        cout_reparation_cts=int(round(pieces * 100)),
        frais_vinted_cts=0,
        created_at=created,
        updated_at=MAINTENANT.timestamp(),
    )
    if vente is not None:
        fiche["prix_revente_reel_cts"] = int(round(vente * 100))
    return fiche


INVENTAIRE = [
    _item(1, "DDR5 16Go", "ddr5", 40, "vendu", 4, vente=70),
    _item(2, "iPhone 13", "iphone", 180, "vendu", 10, vente=280, pieces=40),
    _item(3, "DDR5 stock", "ddr5", 42, "en_vente", 3),
    _item(4, "iPhone stock", "iphone", 150, "en_reparation", 18, pieces=20),
]

CFG_ALLOC = dict(
    budget_jour="50.00",
    plafond_euros="50.00",
    max_autocops_par_jour=2,
    dry_run=True,
    source_annonces="dossier",
    autocop=False,
)


def _points(**kw):
    data = {cle: True for cle in POINTS}
    data.update(kw)
    return data


def _diag(**kw):
    base = dict(
        id="diagiphone0001",
        modele="iPhone 13",
        imei=IMEI_OK,
        batterie_pct=92,
        etat_cosmetique="excellent",
        points=_points(),
    )
    base.update(kw)
    return base


class AllocationCapital(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_reserve_repartition_plan_et_liquidite(self):
        self.assertEqual(reserve_securite(500), 90.0)
        self.assertEqual(reserve_securite(100), 25.0)
        alloc = calculer_allocation(
            INVENTAIRE,
            budget_libre=400,
            capital_total=612,
            cfg=CFG_ALLOC,
            maintenant=MAINTENANT,
        )
        self.assertTrue(alloc["ok"])
        self.assertEqual(alloc["fuseau"], "Europe/Paris")
        treso = alloc["tresorerie"]
        self.assertEqual(treso["budget_libre_eur"], 400.0)
        self.assertEqual(treso["capital_immobilise_eur"], 212.0)
        self.assertEqual(treso["capital_total_eur"], 612.0)
        self.assertEqual(treso["capital_dormant_eur"], 170.0)
        self.assertEqual(treso["reserve_securite_eur"], 110.16)
        self.assertEqual(treso["budget_investissable_eur"], 289.84)
        ram = alloc["niches"]["ram_ddr5"]
        iphone = alloc["niches"]["iphone_repare"]
        self.assertEqual(ram["nb_stock"], 1)
        self.assertEqual(ram["nb_vendus"], 1)
        self.assertEqual(ram["rotation_jours"], 4.0)
        self.assertEqual(ram["roi_pct"], 75.0)
        self.assertEqual(iphone["roi_pct"], 27.27)
        self.assertEqual(iphone["capital_dormant_eur"], 170.0)
        parts = alloc["repartition"]["parts"]
        self.assertLessEqual(parts["ram_ddr5"], CONCENTRATION_MAX * 100.0)
        self.assertLessEqual(parts["iphone_repare"], CONCENTRATION_MAX * 100.0)
        self.assertEqual(parts["ram_ddr5"], 70.0)
        self.assertEqual(parts["iphone_repare"], 30.0)
        self.assertTrue(alloc["repartition"]["anti_concentration"])
        plan = alloc["plan_achat"]
        self.assertEqual(plan["max_autocops_par_jour"], 2)
        self.assertEqual(plan["nb_achats_recommandes"], 2)
        self.assertEqual(len(plan["achats"]), 2)
        self.assertTrue(all(a["niche"] == "ram_ddr5" for a in plan["achats"]))
        self.assertEqual(plan["achats"][0]["budget_max_unitaire_eur"], 50.0)
        self.assertEqual(alloc["indice_liquidite"], 52)
        codes = {a["code"] for a in alloc["alertes"]}
        self.assertIn("stock_dormant", codes)
        self.assertGreater(alloc["jours_stock_moyens"], 0)

    def test_liquidite_haute_sans_stock_et_basse_si_dormant(self):
        vide = calculer_allocation(
            [], budget_libre=200, capital_total=200, cfg=CFG_ALLOC, maintenant=MAINTENANT
        )
        self.assertEqual(vide["indice_liquidite"], 100)
        self.assertEqual(vide["tresorerie"]["capital_immobilise_eur"], 0.0)
        self.assertEqual(vide["alertes"], [])
        self.assertEqual(vide["plan_achat"]["nb_achats_recommandes"], 2)
        dormant = calculer_allocation(
            [_item(9, "DDR5 oubliée", "ddr5", 80, "en_vente", 20)],
            budget_libre=20,
            capital_total=100,
            cfg=CFG_ALLOC,
            maintenant=MAINTENANT,
        )
        self.assertLess(dormant["indice_liquidite"], 40)
        codes = {a["code"] for a in dormant["alertes"]}
        self.assertIn("stock_dormant", codes)
        self.assertIn("liquidite_basse", codes)
        self.assertEqual(
            indice_liquidite(200, 200, 0, 0, 0),
            100,
        )
        self.assertLess(indice_liquidite(20, 100, 80, 20, 80), 40)

    def test_plan_respecte_plafond_deux_achats(self):
        stats = {
            "ram_ddr5": {"rotation_jours": 5},
            "iphone_repare": {"rotation_jours": 12},
        }
        plan = plan_achat_jour(
            {"ram_ddr5": 20, "iphone_repare": 10}, cfg=CFG_ALLOC, stats=stats
        )
        self.assertEqual(plan["nb_achats_recommandes"], 0)
        plan2 = plan_achat_jour(
            {"ram_ddr5": 90, "iphone_repare": 130}, cfg=CFG_ALLOC, stats=stats
        )
        self.assertLessEqual(plan2["nb_achats_recommandes"], 2)
        self.assertEqual(plan2["nb_achats_recommandes"], 2)
        niches = {a["niche"] for a in plan2["achats"]}
        self.assertTrue(niches <= {"ram_ddr5", "iphone_repare"})

    def test_repartition_anti_concentration_si_poids_extremes(self):
        stats = {
            "ram_ddr5": {"roi_pct": 90, "rotation_jours": 2},
            "iphone_repare": {"roi_pct": 10, "rotation_jours": 20},
        }
        rep = repartir_budget(200, stats)
        self.assertEqual(rep["parts"]["ram_ddr5"], 70.0)
        self.assertEqual(rep["parts"]["iphone_repare"], 30.0)
        self.assertAlmostEqual(sum(rep["budgets_eur"].values()), 200.0)

    def test_payload_lit_crm_sqlite_et_query(self):
        quand = (MAINTENANT - timedelta(days=5)).timestamp()
        with crm.database(self.root) as db:
            db.execute(
                """INSERT INTO inventaire(
                    niche,titre,prix_achat_cts,frais_vinted_cts,cout_reparation_cts,
                    prix_revente_estime_cts,statut,notes,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                ("ddr5", "DDR5 16Go", 4000, 0, 0, 7000, "en_vente", "", quand, quand),
            )
        payload = payload_allocation(
            self.root,
            cfg=config(),
            query={"budget_libre": "180", "capital_total": "220"},
            maintenant=MAINTENANT,
        )
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["tresorerie"]["budget_libre_eur"], 180.0)
        self.assertEqual(payload["tresorerie"]["capital_total_eur"], 220.0)
        self.assertEqual(payload["tresorerie"]["capital_immobilise_eur"], 40.0)
        self.assertTrue(payload["dry_run"])
        self.assertEqual(payload["source_annonces"], "dossier")
        self.assertFalse(payload["autocop"])
        vide = payload_allocation(self.root / "absent", cfg=config(), maintenant=MAINTENANT)
        self.assertEqual(vide["stock_nb"], 0)

    def test_fuseau_paris_sans_tzdata(self):
        with patch("zoneinfo.ZoneInfo", side_effect=ZoneInfoNotFoundError("Europe/Paris")):
            fuseau = charger_fuseau_paris()
        self.assertIsInstance(fuseau, FuseauParisRepli)
        alloc = calculer_allocation([], maintenant=MAINTENANT, cfg=CFG_ALLOC)
        self.assertEqual(alloc["fuseau"], "Europe/Paris")


class DiagnosticIphone(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.chemin = self.root / "diagnostics_iphone.json"

    def test_icloud_off_bloque_la_revente(self):
        self.assertEqual(statut_qualite(_points()), "pret_revente")
        self.assertEqual(statut_qualite(_points(icloud_off=False)), "a_reprendre")
        self.assertEqual(statut_qualite(_points(charge_port=False)), "a_reprendre")
        fiche = enregistrer_diagnostic(
            _diag(points=_points(icloud_off=False), batterie_pct=95),
            root=self.root,
            chemin=self.chemin,
            maintenant=MAINTENANT,
        )
        self.assertEqual(fiche["statut"], "a_reprendre")
        self.assertEqual(fiche["grade"], "C")
        self.assertIn("icloud_off", fiche["points_bloquants_echoues"])
        self.assertIn("suspendue", fiche["texte_vinted"].lower())
        self.assertTrue(self.chemin.is_file())
        self.assertFalse((self.chemin.parent / (self.chemin.name + ".tmp")).is_file())

    def test_calcul_grade_a_plus_a_b_c(self):
        self.assertEqual(calculer_grade(_points(), 92, "excellent"), "A+")
        self.assertEqual(calculer_grade(_points(true_tone=False), 88, "tres_bon"), "A")
        for panne in ("cameras", "micros_hp", "wifi_bt", "boutons", "vibreur"):
            self.assertEqual(calculer_grade(_points(**{panne: False}), 92, "excellent"), "B", panne)
        self.assertEqual(calculer_grade(_points(), 82, "bon"), "B")
        self.assertEqual(calculer_grade(_points(), 70, "bon"), "C")
        self.assertEqual(calculer_grade(_points(icloud_off=False), 99, "excellent"), "C")
        fiche = enregistrer_diagnostic(
            _diag(), root=self.root, chemin=self.chemin, maintenant=MAINTENANT
        )
        self.assertEqual(fiche["grade"], "A+")
        self.assertEqual(fiche["statut"], "pret_revente")
        self.assertEqual(fiche["nb_points_ok"], 14)
        self.assertEqual(fiche["fuseau"], "Europe/Paris")
        relu = charger_diagnostics(self.root, self.chemin)
        self.assertEqual(len(relu["diagnostics"]), 1)

    def test_texte_vinted_et_fiche_html_anti_xss(self):
        fiche = enregistrer_diagnostic(
            _diag(), root=self.root, chemin=self.chemin, maintenant=MAINTENANT
        )
        texte = texte_annonce_vinted(fiche)
        self.assertIn("iPhone 13", texte)
        self.assertIn("92 %", texte)
        self.assertIn("14 points", texte)
        self.assertIn("Face ID", texte)
        self.assertIn("iCloud", texte)
        self.assertNotIn("<", texte)
        html = fiche_html(
            {
                "id": "xss1",
                "modele": "<script>alert(1)</script>",
                "identifiant": "<img src=x onerror=alert(1)>",
                "batterie_pct": 90,
                "etat_cosmetique": "excellent",
                "points": _points(),
            },
            maintenant=MAINTENANT,
        )
        self.assertIn("<!DOCTYPE html>", html)
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertNotIn("<img src=x", html)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", html)
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)
        self.assertIn("Certificat qualité", html)
        self.assertIn("Europe/Paris", html)
        self.assertIn("hors-ligne", html)

    def test_liste_resume_prets_et_a_reprendre(self):
        enregistrer_diagnostic(
            _diag(id="pret0001"),
            root=self.root,
            chemin=self.chemin,
            maintenant=MAINTENANT,
        )
        enregistrer_diagnostic(
            _diag(id="reprendre1", points=_points(icloud_off=False), imei=None),
            root=self.root,
            chemin=self.chemin,
            maintenant=MAINTENANT,
        )
        resume = lister_diagnostics(self.root, chemin=self.chemin, maintenant=MAINTENANT)
        self.assertEqual(resume["nb"], 2)
        self.assertEqual(resume["nb_prets"], 1)
        self.assertEqual(resume["nb_a_reprendre"], 1)
        payload = payload_diagnostics(self.root, cfg=config(), chemin=self.chemin)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["dry_run"])
        trouve = trouver_diagnostic("pret0001", root=self.root, chemin=self.chemin)
        self.assertEqual(trouve["modele"], "iPhone 13")
        with self.assertRaises(DiagnosticIntrouvable):
            trouver_diagnostic("inconnu", root=self.root, chemin=self.chemin)

    def test_refuse_imei_invalide_et_modele_inconnu(self):
        with self.assertRaises(ValueError):
            enregistrer_diagnostic(
                _diag(imei="490154203237519"),
                chemin=self.chemin,
                maintenant=MAINTENANT,
            )
        with self.assertRaises(ValueError):
            enregistrer_diagnostic(
                _diag(modele="iPhone 8"),
                chemin=self.chemin,
                maintenant=MAINTENANT,
            )

    def test_fuseau_paris_sans_tzdata(self):
        with patch("zoneinfo.ZoneInfo", side_effect=ZoneInfoNotFoundError("Europe/Paris")):
            fuseau = charger_fuseau_paris()
        self.assertIsInstance(fuseau, FuseauParisRepli)
        fiche = enregistrer_diagnostic(
            _diag(id="fuseau0001"),
            chemin=self.chemin,
            maintenant=MAINTENANT,
        )
        self.assertEqual(fiche["fuseau"], "Europe/Paris")


class RoutesHttp(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        quand = (MAINTENANT - timedelta(days=4)).timestamp()
        with crm.database(self.root) as db:
            db.execute(
                """INSERT INTO inventaire(
                    niche,titre,prix_achat_cts,frais_vinted_cts,cout_reparation_cts,
                    prix_revente_estime_cts,statut,notes,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                ("ddr5", "DDR5 16Go", 4200, 0, 0, 7000, "en_vente", "", quand, quand),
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

    def test_routes_capital_et_diagnostics(self):
        payload, code = traiter_get(
            "/api/capital/allocation?budget_libre=300&capital_total=342",
            self.root,
            config(),
        )
        self.assertEqual(code, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["tresorerie"]["budget_libre_eur"], 300.0)
        code, body, ctype = self._req(
            "GET", "/api/capital/allocation?budget_libre=300&capital_total=342"
        )
        self.assertEqual(code, 200)
        self.assertIn("application/json", ctype)
        alloc = json.loads(body)
        self.assertEqual(alloc["tresorerie"]["capital_immobilise_eur"], 42.0)
        self.assertIn("indice_liquidite", alloc)
        self.assertTrue(alloc["dry_run"])
        code, _, _ = self._req("GET", "/api/capital/inconnu")
        self.assertEqual(code, 404)
        _, code404 = traiter_get("/api/capital/inconnu", self.root, config())
        self.assertEqual(code404, 404)

        code, body, ctype = self._req(
            "POST", "/api/reparation/diagnostics/enregistrer", _diag()
        )
        self.assertEqual(code, 200)
        self.assertIn("application/json", ctype)
        fiche = json.loads(body)
        self.assertTrue(fiche["ok"])
        self.assertEqual(fiche["grade"], "A+")
        self.assertEqual(fiche["statut"], "pret_revente")
        diag_id = fiche["id"]
        traite = traiter_post(
            "/api/reparation/diagnostics/enregistrer",
            _diag(id="httpdiag0002", points=_points(icloud_off=False), imei=None),
            self.root,
            config(),
        )
        self.assertEqual(traite[1], 200)
        self.assertEqual(traite[0]["statut"], "a_reprendre")

        code, body, ctype = self._req("GET", "/api/reparation/diagnostics")
        self.assertEqual(code, 200)
        liste = json.loads(body)
        self.assertEqual(liste["nb"], 2)
        self.assertEqual(liste["nb_prets"], 1)
        self.assertEqual(liste["nb_a_reprendre"], 1)
        payload, code = traiter_get("/api/reparation/diagnostics", self.root, config())
        self.assertEqual(code, 200)
        self.assertEqual(payload["nb"], 2)

        code, body, ctype = self._req(
            "GET", f"/api/reparation/diagnostics/fiche.html?id={diag_id}"
        )
        self.assertEqual(code, 200)
        self.assertIn("text/html", ctype)
        html = body.decode("utf-8")
        self.assertIn("Certificat qualité", html)
        self.assertIn("iPhone 13", html)
        self.assertIn("A+", html)
        code, _, _ = self._req("GET", "/api/reparation/diagnostics/fiche.html?id=inconnu")
        self.assertEqual(code, 404)
        code, _, _ = self._req("GET", "/api/reparation/diagnostics/fiche.html")
        self.assertEqual(code, 400)

        # XSS : fichier forgé, la fiche HTTP doit échapper.
        cible = self.root / "simulation" / "diagnostics_iphone.json"
        brut = json.loads(cible.read_text(encoding="utf-8"))
        brut["diagnostics"].append(
            {
                "id": "xsshttp0001",
                "modele": "<script>alert(1)</script>",
                "identifiant": "<img src=x onerror=alert(1)>",
                "batterie_pct": 91,
                "etat_cosmetique": "excellent",
                "points": _points(),
            }
        )
        cible.write_text(json.dumps(brut), encoding="utf-8")
        code, body, ctype = self._req(
            "GET", "/api/reparation/diagnostics/fiche.html?id=xsshttp0001"
        )
        self.assertEqual(code, 200)
        html_xss = body.decode("utf-8")
        self.assertNotIn("<script>", html_xss)
        self.assertIn("&lt;script&gt;", html_xss)
        self.assertNotIn("<img src=x", html_xss)

        code, _, _ = self._req("GET", "/api/systeme/sante")
        self.assertEqual(code, 200)
        code, _, _ = self._req("GET", "/api/reparation/couts")
        self.assertEqual(code, 200)
        code, _, _ = self._req("GET", "/api/objectifs/progression")
        self.assertEqual(code, 200)

    def test_host_refuse(self):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        conn.request("GET", "/api/capital/allocation", headers={"Host": "evil.example"})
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
        enregistrer_diagnostic(_diag(), root=self.root, maintenant=MAINTENANT)

    async def test_embeds_et_enregistrement(self):
        alloc = payload_allocation(self.root, cfg=config(), maintenant=MAINTENANT)
        carte = embed_capital(alloc)
        self.assertIsInstance(carte, discord.Embed)
        self.assertIn("capital", carte.title.lower())
        resume = payload_diagnostics(self.root, cfg=config())
        carte_d = embed_diagnostic(resume)
        self.assertIn("diagnostic", carte_d.title.lower())
        self.assertIn("14", carte_d.title)

        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        tree = enregistrer_commandes(client, PROPRIO, self.root, lambda: config())
        self.assertIsNotNone(tree.get_command("capital"))
        self.assertIsNotNone(tree.get_command("diagnostic"))
        encore = enregistrer_commandes(client, PROPRIO, self.root, lambda: config())
        self.assertIs(encore.get_command("capital"), tree.get_command("capital"))
        await client.close()

    async def test_capital_et_diagnostic_refusent_intrus_fail_closed(self):
        cfg = dict(config(), proprietaire_id=PROPRIO, proprietaire_discord_id=PROPRIO)
        self.assertTrue(est_proprietaire_discord(PROPRIO, cfg))
        self.assertFalse(est_proprietaire_discord(INTRUS, cfg))
        self.assertFalse(est_proprietaire_discord(PROPRIO, {"proprietaire_id": 0}))

        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        enregistrer_commandes(client, PROPRIO, self.root, lambda: cfg)
        capital = client.tree.get_command("capital")
        diagnostic = client.tree.get_command("diagnostic")

        intrus = _interaction(INTRUS)
        await capital.callback(intrus)
        self.assertEqual(_texte(intrus), REFUS_PROPRIETAIRE)
        intrus2 = _interaction(INTRUS)
        await diagnostic.callback(intrus2)
        self.assertEqual(_texte(intrus2), REFUS_PROPRIETAIRE)

        ok = _interaction(PROPRIO)
        await capital.callback(ok)
        self.assertNotEqual(_texte(ok), REFUS_PROPRIETAIRE)
        ok.response.send_message.assert_awaited()
        kwargs = ok.response.send_message.await_args.kwargs
        self.assertIn("embed", kwargs)

        ok2 = _interaction(PROPRIO)
        await diagnostic.callback(ok2)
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
        cmd = client.tree.get_command("capital")
        i = _interaction(PROPRIO)
        await cmd.callback(i)
        self.assertEqual(_texte(i), REFUS_PROPRIETAIRE)
        cmd2 = client.tree.get_command("diagnostic")
        i2 = _interaction(PROPRIO)
        await cmd2.callback(i2)
        self.assertEqual(_texte(i2), REFUS_PROPRIETAIRE)
        await client.close()

    async def test_connecter_enregistre_les_commandes(self):
        from connecter import enregistrer_commandes_capital_diagnostic

        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        enregistrer_commandes_capital_diagnostic(
            client, PROPRIO, self.root, lambda: config()
        )
        self.assertIsNotNone(client.tree.get_command("capital"))
        self.assertIsNotNone(client.tree.get_command("diagnostic"))
        await client.close()


if __name__ == "__main__":
    unittest.main()
