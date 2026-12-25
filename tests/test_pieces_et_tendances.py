"""Chantier M : inventaire pièces iPhone, radar tendances, commandes Discord owner-only."""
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

import discord
from discord import app_commands

import crm
from assistant_ram import Handler, Serveur
from commandes_pieces_tendances import embed_pieces, embed_tendances, enregistrer_commandes
from radar_tendances import (
    analyser_tendances,
    charger_observations_crm,
    classer_niche,
    detecter_arbitrage,
    heures_dor,
    nb_pieces_lot,
    payload_tendances,
)
from searcher import config
from securite_discord import REFUS_PROPRIETAIRE, est_proprietaire_discord, vider_audit
from securite_vinted import FUSEAU, FuseauParisRepli, charger_fuseau_paris
from serveur_crm import traiter_get, traiter_post
from stock_pieces import (
    calculer_pmp,
    capacite_reparation,
    charger_stock,
    enregistrer_mouvement,
    payload_stock,
)

PROPRIO = 891710592568676402
INTRUS = 111222333444555666
MAINTENANT = datetime(2026, 3, 15, 18, 0, tzinfo=FUSEAU)
JOUR = 86400.0
HEURE = 3600.0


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


def _obs(titre, prix_eur, jours=1, heure=18, niche=None, go=0, **extra):
    quand = MAINTENANT - timedelta(days=jours)
    quand = quand.replace(hour=heure, minute=10, second=0, microsecond=0)
    fiche = dict(
        titre=titre,
        prix_eur=prix_eur,
        prix_cts=int(round(prix_eur * 100)),
        ts=quand.timestamp(),
        niche=niche or "",
        go=go,
    )
    fiche.update(extra)
    return fiche


class StockPiecesPmp(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.chemin = self.root / "stock_pieces.json"

    def _mvt(self, **kwargs):
        return enregistrer_mouvement(
            kwargs, root=self.root, chemin=self.chemin, maintenant=MAINTENANT
        )

    def test_pmp_deux_entrees(self):
        self.assertEqual(calculer_pmp(0, 0, 2, 20.0), 20.0)
        self.assertEqual(calculer_pmp(2, 20.0, 2, 30.0), 25.0)
        r1 = self._mvt(
            type="entree",
            modele="iPhone 13",
            piece="batterie",
            quantite=2,
            prix_unitaire=20,
        )
        self.assertEqual(r1["article"]["quantite"], 2)
        self.assertEqual(r1["article"]["pmp_eur"], 20.0)
        r2 = self._mvt(
            type="entree",
            modele="iPhone 13",
            piece="batterie",
            quantite=2,
            prix_unitaire=30,
        )
        self.assertEqual(r2["article"]["quantite"], 4)
        self.assertEqual(r2["article"]["pmp_eur"], 25.0)
        self.assertEqual(r2["article"]["valeur_eur"], 100.0)
        stock = payload_stock(self.root, chemin=self.chemin)
        self.assertEqual(stock["valeur_immobilisee_eur"], 100.0)
        self.assertEqual(r2["mouvement"]["fuseau"], "Europe/Paris")
        self.assertIn("+", r2["mouvement"]["horodatage"] or "+")

    def test_sortie_reparation_conserve_pmp_et_refuse_negatif(self):
        self._mvt(
            type="entree",
            modele="iPhone 12 Pro",
            piece="ecran_oled",
            quantite=3,
            prix_unitaire=88,
            article_crm_id=7,
        )
        sortie = self._mvt(
            type="sortie_reparation",
            modele="iPhone 12 Pro",
            piece="ecran_oled",
            quantite=1,
            article_crm_id=7,
        )
        self.assertEqual(sortie["article"]["quantite"], 2)
        self.assertEqual(sortie["article"]["pmp_eur"], 88.0)
        self.assertEqual(sortie["mouvement"]["article_crm_id"], 7)
        self.assertEqual(sortie["mouvement"]["type"], "sortie_reparation")
        with self.assertRaises(ValueError):
            self._mvt(
                type="sortie_reparation",
                modele="iPhone 12 Pro",
                piece="ecran_oled",
                quantite=5,
            )
        stock = charger_stock(chemin=self.chemin)
        self.assertEqual(stock["articles"]["iPhone 12 Pro|ecran_oled"]["quantite"], 2)

    def test_alertes_stock_bas_et_rupture(self):
        self._mvt(
            type="entree",
            modele="iPhone 11",
            piece="ecran_lcd",
            quantite=2,
            prix_unitaire=45,
            seuil_alerte=2,
        )
        stock = payload_stock(self.root, chemin=self.chemin)
        niveaux = {(a["modele"], a["piece"], a["niveau"]) for a in stock["alertes"]}
        self.assertIn(("iPhone 11", "ecran_lcd", "stock_bas"), niveaux)
        self._mvt(
            type="sortie_reparation",
            modele="iPhone 11",
            piece="ecran_lcd",
            quantite=2,
        )
        stock = payload_stock(self.root, chemin=self.chemin)
        niveaux = {(a["modele"], a["piece"], a["niveau"]) for a in stock["alertes"]}
        self.assertIn(("iPhone 11", "ecran_lcd", "rupture"), niveaux)

    def test_capacite_reparation_immediate(self):
        pieces = (
            "ecran_oled",
            "batterie",
            "vitre_arriere",
            "connecteur_charge",
            "camera",
            "kit_joints",
        )
        for piece in pieces:
            self._mvt(
                type="entree",
                modele="iPhone 14 Pro",
                piece=piece,
                quantite=3 if piece != "camera" else 1,
                prix_unitaire=10,
            )
        stock = payload_stock(self.root, chemin=self.chemin)
        cap = next(
            c for c in stock["capacite_reparation"] if c["modele"] == "iPhone 14 Pro"
        )
        self.assertEqual(cap["capacite"], 1)
        self.assertEqual(cap["ecran"], "ecran_oled")
        # iPhone 11 exige un LCD : l'OLED 14 Pro ne compte pas.
        cap11 = next(c for c in stock["capacite_reparation"] if c["modele"] == "iPhone 11")
        self.assertEqual(cap11["capacite"], 0)
        self.assertEqual(cap11["ecran"], "ecran_lcd")
        index = {
            f"{a['modele']}|{a['piece']}": a
            for a in stock["articles"]
        }
        calcule = next(
            c for c in capacite_reparation(index) if c["modele"] == "iPhone 14 Pro"
        )
        self.assertEqual(calcule["capacite"], 1)

    def test_ajustement_et_modele_inconnu(self):
        self._mvt(
            type="entree",
            modele="iPhone 15 Pro Max",
            piece="kit_joints",
            quantite=4,
            prix_unitaire=6,
        )
        adj = self._mvt(
            type="ajustement",
            modele="iPhone 15 Pro Max",
            piece="kit_joints",
            quantite=1,
        )
        self.assertEqual(adj["article"]["quantite"], 1)
        with self.assertRaises(ValueError):
            self._mvt(
                type="entree",
                modele="iPhone 16",
                piece="batterie",
                quantite=1,
                prix_unitaire=10,
            )

    def test_fuseau_paris_sans_tzdata(self):
        fuseau = charger_fuseau_paris()
        self.assertIsNotNone(fuseau)
        repli = FuseauParisRepli()
        hiver = datetime(2026, 1, 15, 12, 0, tzinfo=repli)
        ete = datetime(2026, 7, 15, 12, 0, tzinfo=repli)
        self.assertEqual(hiver.utcoffset().total_seconds(), 3600)
        self.assertEqual(ete.utcoffset().total_seconds(), 7200)
        from stock_pieces import maintenant_paris

        local = maintenant_paris(MAINTENANT)
        self.assertEqual(local.tzinfo is not None, True)
        with patch(
            "securite_vinted.charger_fuseau_paris",
            return_value=FuseauParisRepli(),
        ):
            self.assertIsNotNone(FUSEAU)


class RadarTendances(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def _historique(self):
        rows = []
        # DDR5 16 Go : médiane ~40 € sur 30 j, 7 j un peu plus bas.
        for i, prix in enumerate((38, 40, 41, 42, 39, 40, 43, 37)):
            rows.append(
                _obs(
                    "DDR5 16Go SO-DIMM",
                    prix,
                    jours=10 + i,
                    heure=11,
                    niche="ddr5",
                    go=16,
                )
            )
        for i, prix in enumerate((34, 35, 36, 33)):
            rows.append(
                _obs(
                    "DDR5 16 Go DIMM",
                    prix,
                    jours=1 + (i % 3),
                    heure=21,
                    niche="ddr5",
                    go=16,
                )
            )
        # Pépite sous-cotée à 21 h
        rows.append(
            _obs("DDR5 16Go pépite", 24, jours=0, heure=21, niche="ddr5", go=16)
        )
        rows.append(
            _obs("DDR5 16Go soir", 25, jours=1, heure=21, niche="ddr5", go=16)
        )
        # DDR5 32 Go
        for prix in (70, 72, 74, 71, 73):
            rows.append(
                _obs("Kit DDR5 32Go", prix, jours=4, heure=14, niche="ddr5", go=32)
            )
        # iPhone 13 autour de 180 €
        for i, prix in enumerate((170, 180, 185, 175, 190, 178)):
            rows.append(
                _obs(
                    "iPhone 13 128Go",
                    prix,
                    jours=2 + i,
                    heure=19,
                    niche="iphone",
                )
            )
        rows.append(
            _obs("iPhone 13 écran cassé", 120, jours=0, heure=19, niche="iphone")
        )
        # Lot 2x16 sous-coté
        rows.append(
            _obs(
                "Lot 2x16Go DDR5 DIMM",
                48,
                jours=0,
                heure=21,
                niche="ddr5",
                go=32,
            )
        )
        return rows

    def test_classement_niches_et_lots(self):
        self.assertEqual(
            classer_niche(dict(titre="RAM DDR5 16 Go", niche="ddr5", go=16)),
            "DDR5 16 Go",
        )
        self.assertEqual(
            classer_niche(dict(titre="iPhone 13 Pro 256Go", niche="iphone")),
            "iPhone 13",
        )
        self.assertEqual(nb_pieces_lot(dict(titre="Lot 2x16Go DDR5")), 2)
        self.assertEqual(nb_pieces_lot(dict(titre="DDR5 16Go")), 1)

    def test_tendances_7j_vs_30j(self):
        radar = analyser_tendances(annonces=self._historique(), maintenant=MAINTENANT)
        ddr16 = next(t for t in radar["tendances"] if t["niche"] == "DDR5 16 Go")
        self.assertGreaterEqual(ddr16["echantillon_30j"], 8)
        self.assertIsNotNone(ddr16["mediane_7j"])
        self.assertIsNotNone(ddr16["mediane_30j"])
        self.assertIsNotNone(ddr16["p25_7j"])
        self.assertIsNotNone(ddr16["p75_7j"])
        self.assertLess(ddr16["mediane_7j"], ddr16["mediane_30j"])
        self.assertLess(ddr16["variation_7j_vs_30j_pct"], 0)
        iphone = next(t for t in radar["tendances"] if t["niche"] == "iPhone 13")
        self.assertGreaterEqual(iphone["echantillon_30j"], 5)
        self.assertIsNotNone(iphone["p25_30j"])
        self.assertIsNotNone(iphone["p75_30j"])

    def test_heures_dor_paris(self):
        radar = analyser_tendances(annonces=self._historique(), maintenant=MAINTENANT)
        heures = radar["heures_dor"]["heures"]
        self.assertTrue(heures)
        self.assertEqual(heures[0]["heure"], 21)
        self.assertGreaterEqual(heures[0]["nb_pepites"], 2)
        self.assertEqual(radar["heures_dor"]["fuseau"], "Europe/Paris")
        brut = heures_dor(
            [
                dict(
                    titre="x",
                    niche="DDR5 16 Go",
                    prix_unitaire_eur=20,
                    heure=21,
                    ts=MAINTENANT.timestamp(),
                )
            ]
            + [
                dict(
                    titre="y",
                    niche="DDR5 16 Go",
                    prix_unitaire_eur=40,
                    heure=10,
                    ts=MAINTENANT.timestamp(),
                )
            ]
            * 4,
            maintenant=MAINTENANT,
        )
        self.assertEqual(brut["heures"][0]["heure"], 21)

    def test_arbitrage_et_lots(self):
        radar = analyser_tendances(annonces=self._historique(), maintenant=MAINTENANT)
        arb = radar["arbitrage"]
        self.assertGreaterEqual(arb["nb_sous_cotes"], 1)
        titres = [s["titre"] for s in arb["sous_cotes"]]
        self.assertTrue(any("pépite" in t or "cassé" in t or "Lot" in t for t in titres))
        self.assertTrue(any(s["decote_pct"] > 25 for s in arb["sous_cotes"]))
        self.assertGreaterEqual(arb["nb_lots"], 1)
        lots = arb["lots"]
        self.assertTrue(any(l["quantite_lot"] >= 2 for l in lots))
        fort = arb["lots_fort_levier"]
        self.assertTrue(fort)
        # Détecteur isolé
        obs = [
            dict(
                titre="DDR5 16Go",
                niche="DDR5 16 Go",
                prix_eur=40,
                prix_unitaire_eur=40,
                quantite_lot=1,
                lot=False,
                ts=MAINTENANT.timestamp(),
                horodatage=MAINTENANT.isoformat(),
                heure=12,
                url="",
            )
        ] * 5
        obs.append(
            dict(
                titre="Lot 2x16",
                niche="DDR5 16 Go",
                prix_eur=50,
                prix_unitaire_eur=25,
                quantite_lot=2,
                lot=True,
                ts=MAINTENANT.timestamp(),
                horodatage=MAINTENANT.isoformat(),
                heure=12,
                url="",
            )
        )
        isole = detecter_arbitrage(obs, maintenant=MAINTENANT)
        self.assertGreaterEqual(isole["nb_lots"], 1)
        self.assertTrue(any(x["decote_pct"] > 25 for x in isole["sous_cotes"]))

    def test_lecture_crm_sqlite_fermee(self):
        crm.noter_flux(
            self.root,
            dict(
                niche="ddr5",
                titre="DDR5 16Go",
                prix=4000,
                go=16,
                vendeur="atelier",
                url="https://www.vinted.fr/items/1",
            ),
        )
        rows = charger_observations_crm(self.root)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["prix_cts"], 4000)
        radar = payload_tendances(self.root, cfg=config())
        self.assertTrue(radar["ok"])
        self.assertGreaterEqual(radar["nb_observations"], 1)
        ddr = next(t for t in radar["tendances"] if t["niche"] == "DDR5 16 Go")
        self.assertEqual(ddr["echantillon_30j"], 1)
        # Fichier toujours accessible après lecture (pas de verrou Windows).
        encore = charger_observations_crm(self.root)
        self.assertEqual(len(encore), 1)


class RoutesHttp(unittest.TestCase):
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

    def test_routes_pieces_et_tendances(self):
        payload, code = traiter_get("/api/pieces/stock", self.root, config())
        self.assertEqual(code, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["valeur_immobilisee_eur"], 0)
        code, body, ctype = self._req(
            "POST",
            "/api/pieces/mouvement",
            dict(
                type="entree",
                modele="iPhone 13 mini",
                piece="batterie",
                quantite=2,
                prix_unitaire="28,50",
            ),
        )
        self.assertEqual(code, 200)
        self.assertIn("application/json", ctype)
        fiche = json.loads(body)
        self.assertTrue(fiche["ok"])
        self.assertEqual(fiche["article"]["pmp_eur"], 28.5)
        code, body, ctype = self._req("GET", "/api/pieces/stock")
        self.assertEqual(code, 200)
        stock = json.loads(body)
        self.assertEqual(stock["nb_articles"], 1)
        self.assertTrue(stock["dry_run"])
        payload, code = traiter_post(
            "/api/pieces/mouvement",
            dict(
                type="sortie_reparation",
                modele="iPhone 13 mini",
                piece="batterie",
                quantite=1,
            ),
            self.root,
            config(),
        )
        self.assertEqual(code, 200)
        self.assertEqual(payload["article"]["quantite"], 1)
        code, body, _ = self._req(
            "POST",
            "/api/pieces/mouvement",
            dict(
                type="sortie_reparation",
                modele="iPhone 13 mini",
                piece="batterie",
                quantite=9,
            ),
        )
        self.assertEqual(code, 400)
        crm.noter_flux(
            self.root,
            dict(niche="ddr5", titre="DDR5 32Go", prix=7200, go=32),
        )
        code, body, ctype = self._req("GET", "/api/marche/tendances")
        self.assertEqual(code, 200)
        self.assertIn("application/json", ctype)
        radar = json.loads(body)
        self.assertTrue(radar["ok"])
        self.assertIn("tendances", radar)
        self.assertIn("heures_dor", radar)
        self.assertIn("arbitrage", radar)
        payload, code = traiter_get("/api/marche/tendances", self.root, config())
        self.assertEqual(code, 200)
        self.assertGreaterEqual(payload["nb_observations"], 1)
        code, _, _ = self._req("GET", "/api/pieces/inconnu")
        self.assertEqual(code, 404)
        code, _, _ = self._req("GET", "/api/marche/inconnu")
        self.assertEqual(code, 404)
        # Routes historiques toujours joignables.
        code, _, _ = self._req("GET", "/api/stock/kanban")
        self.assertEqual(code, 200)

    def test_host_refuse(self):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        conn.request("GET", "/api/pieces/stock", headers={"Host": "evil.example"})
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
        enregistrer_mouvement(
            dict(
                type="entree",
                modele="iPhone 13",
                piece="batterie",
                quantite=1,
                prix_unitaire=30,
            ),
            root=self.root,
        )
        stock = payload_stock(self.root, cfg=config())
        carte = embed_pieces(stock)
        self.assertIsInstance(carte, discord.Embed)
        self.assertIn("Pièces", carte.title)
        radar = payload_tendances(self.root, cfg=config())
        carte_t = embed_tendances(radar)
        self.assertIn("tendances", carte_t.title.lower())

        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        tree = enregistrer_commandes(client, PROPRIO, self.root, lambda: config())
        self.assertIsNotNone(tree.get_command("pieces"))
        self.assertIsNotNone(tree.get_command("tendances"))
        encore = enregistrer_commandes(client, PROPRIO, self.root, lambda: config())
        self.assertIs(encore.get_command("pieces"), tree.get_command("pieces"))
        await client.close()

    async def test_pieces_et_tendances_refusent_intrus_fail_closed(self):
        cfg = dict(config(), proprietaire_id=PROPRIO, proprietaire_discord_id=PROPRIO)
        self.assertTrue(est_proprietaire_discord(PROPRIO, cfg))
        self.assertFalse(est_proprietaire_discord(INTRUS, cfg))
        self.assertFalse(est_proprietaire_discord(PROPRIO, {"proprietaire_id": 0}))

        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        enregistrer_commandes(client, PROPRIO, self.root, lambda: cfg)
        pieces = client.tree.get_command("pieces")
        tendances = client.tree.get_command("tendances")

        intrus = _interaction(INTRUS)
        await pieces.callback(intrus, "")
        self.assertEqual(_texte(intrus), REFUS_PROPRIETAIRE)
        intrus2 = _interaction(INTRUS)
        await tendances.callback(intrus2)
        self.assertEqual(_texte(intrus2), REFUS_PROPRIETAIRE)

        ok = _interaction(PROPRIO)
        await pieces.callback(ok, "")
        self.assertNotEqual(_texte(ok), REFUS_PROPRIETAIRE)
        ok.response.send_message.assert_awaited()
        kwargs = ok.response.send_message.await_args.kwargs
        self.assertIn("embed", kwargs)

        ok2 = _interaction(PROPRIO)
        await tendances.callback(ok2)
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
        cmd = client.tree.get_command("pieces")
        i = _interaction(PROPRIO)
        await cmd.callback(i, "")
        self.assertEqual(_texte(i), REFUS_PROPRIETAIRE)
        cmd2 = client.tree.get_command("tendances")
        i2 = _interaction(PROPRIO)
        await cmd2.callback(i2)
        self.assertEqual(_texte(i2), REFUS_PROPRIETAIRE)
        await client.close()

    async def test_connecter_enregistre_les_commandes(self):
        from connecter import enregistrer_commandes_pieces_tendances

        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        enregistrer_commandes_pieces_tendances(
            client, PROPRIO, self.root, lambda: config()
        )
        self.assertIsNotNone(client.tree.get_command("pieces"))
        self.assertIsNotNone(client.tree.get_command("tendances"))
        await client.close()


if __name__ == "__main__":
    unittest.main()
