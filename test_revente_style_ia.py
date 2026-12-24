"""Style Discord, studio revente, connecteur IA et routes CRM associées."""
from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import tempfile
import threading
import time
import unittest
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import discord

import connecteur_ia
import crm
import studio_revente
import style_discord
from assistant_ram import Handler, Serveur
from searcher import config, ingest


def _jpeg_memoire(couleur=(40, 90, 140), taille=(640, 480)):
    from PIL import Image

    im = Image.new("RGB", taille, couleur)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


class StyleDiscord(unittest.TestCase):
    def test_palette_complete(self):
        attendu = {
            "AUTOCOP_PEPITE": 0x10B981,
            "AUTOBUY_ALERTE": 0x2563EB,
            "URGENT_3DS_CAPTCHA": 0xF97316,
            "REJET_INFO": 0x64748B,
            "SUCCES_REVENTE": 0xD4A017,
            "SYSTEME": 0x7C3AED,
        }
        self.assertEqual(style_discord.COULEURS, attendu)
        for nom, val in attendu.items():
            self.assertEqual(style_discord.couleur(nom), val)

    def test_badges(self):
        self.assertEqual(style_discord.badge_autocop(), "⚡ AUTOCOP")
        self.assertEqual(style_discord.badge_autobuy(), "🎯 AUTOBUY")
        self.assertEqual(style_discord.badge_confiance(92), "🛡️ CONFIANCE 92/100")
        self.assertEqual(style_discord.badge_marge(65), "💰 MARGE +65 €")
        self.assertEqual(style_discord.badge_vendeur(4.9, 42), "⭐ Vendeur 4.9 (42 avis)")

    def test_embed_autocop_pepite(self):
        e = style_discord.embed_autocop_pepite(
            dict(titre="DDR5 16Go", description="Kit testé", score_confiance=92, marge_nette=65, note_vendeur=4.9, avis_vendeur=42, niche="ddr5")
        )
        self.assertEqual(e.color.value, style_discord.COULEURS["AUTOCOP_PEPITE"])
        self.assertIn("AUTOCOP", e.title)
        self.assertIn("CONFIANCE 92/100", e.description)
        self.assertIn("MARGE +65 €", e.description)
        self.assertIn("ddr5", e.footer.text)

    def test_embed_autobuy_conserve_fragments(self):
        x = dict(titre="RAM DDR5 16 Go", description="OK", go=16, format="", prix=4000, niche="ddr5")
        e = style_discord.embed_autobuy_alerte(
            x, dict(dry_run=False), "Ton clic autorise le paiement jusqu’à 48.00 € livré. Frais exacts vérifiés après le clic."
        )
        self.assertEqual(e.color.value, style_discord.COULEURS["AUTOBUY_ALERTE"])
        self.assertIn("16 Go", e.title)
        self.assertIn("format non précisé", e.title)
        self.assertIn("48.00 € livré", e.description)
        self.assertIn("AUTOBUY", e.description)
        self.assertIn("Clic unique", e.footer.text)

    def test_embed_urgent_rejet_succes_systeme(self):
        u = style_discord.embed_urgent("URGENT · 3DS")
        r = style_discord.embed_rejet("iPhone 13", "description trop courte")
        s = style_discord.embed_succes_revente(dict(titre="DDR5 16 Go", description="Testée", prix_conseille=55, marge=12))
        y = style_discord.embed_systeme("Guide", "Salons prêts")
        self.assertEqual(u.color.value, style_discord.COULEURS["URGENT_3DS_CAPTCHA"])
        self.assertEqual(r.color.value, style_discord.COULEURS["REJET_INFO"])
        self.assertEqual(s.color.value, style_discord.COULEURS["SUCCES_REVENTE"])
        self.assertEqual(y.color.value, style_discord.COULEURS["SYSTEME"])
        self.assertIn("3DS", u.title + u.description)
        self.assertTrue(u.footer.text)

    def test_embed_simulateur_prefixe(self):
        dec = NS(
            decision="rejet",
            score_confiance=40,
            marge_nette=-5,
            modele="iPhone 13",
            defauts=["ecran"],
            red_flags=[],
            cout_reparation=60,
            roi_pct=-10,
            raison_downgrade="",
            explications=["filtre"],
            regle={"nom": "iphone"},
        )
        e = style_discord.embed_decision_simu(dec, "iPhone 13", "80")
        self.assertTrue(e.title.startswith("Simulateur"))
        self.assertEqual(e.color.value, style_discord.COULEURS["REJET_INFO"])

    def test_styliser_sans_renommer_ni_supprimer(self):
        noms = []

        class Salon:
            def __init__(self, name):
                self.name = name
                self.topic = None
                self.category_id = None
                self.sent = []

            async def edit(self, **kwargs):
                if "name" in kwargs:
                    noms.append(("rename", self.name, kwargs["name"]))
                if "topic" in kwargs:
                    self.topic = kwargs["topic"]
                if "category" in kwargs:
                    self.category_id = kwargs["category"].id

            async def send(self, contenu):
                self.sent.append(contenu)
                msg = NS(pin=AsyncMock())
                return msg

            async def history(self, limit=30):
                if False:
                    yield None

            async def delete(self):
                noms.append(("delete", self.name))

        class Guild:
            owner_id = 1
            me = NS(guild_permissions=NS(manage_channels=True))
            categories = []
            text_channels = [Salon("reglages"), Salon("autocop"), Salon("reglages-autocop")]

            async def create_category(self, nom, reason=None):
                cat = NS(id=99, name=nom)
                self.categories.append(cat)
                return cat

        guild = Guild()
        resultat = asyncio.run(style_discord.styliser_serveur_discord(guild, owner_id=1))
        self.assertTrue(resultat["ok"])
        self.assertEqual(resultat["renommages"], 0)
        self.assertEqual(resultat["suppressions"], 0)
        self.assertEqual(noms, [])
        self.assertEqual([s.name for s in guild.text_channels], ["reglages", "autocop", "reglages-autocop"])
        self.assertTrue(guild.text_channels[0].topic)
        self.assertTrue(any(style_discord.PREFIXE_GUIDE in m for m in guild.text_channels[0].sent))

    def test_commande_serveur_owner_only(self):
        client = discord.Client(intents=discord.Intents(guilds=True))
        tree = style_discord.enregistrer_commandes(client, 1)
        cmd = tree.get_command("serveur")
        self.assertIsNotNone(cmd)


class StudioRevente(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_annonce_ddr5_titre_description_prix(self):
        a = studio_revente.generer_annonce_revente(
            dict(niche="ddr5", titre="DDR5 16Go DIMM", notes="Kit testé", prix_achat_cts=4000, prix_revente_estime_cts=5500)
        )
        self.assertLessEqual(len(a["titre"]), 80)
        self.assertIn("DDR5", a["titre"])
        self.assertIn("16", a["titre"] + a["description"])
        self.assertIn("État", a["description"])
        self.assertIn("Envoi rapide", a["description"])
        self.assertIn("#ddr5", a["description"])
        self.assertEqual(a["prix_conseille"], 55.0)
        self.assertIn("RAM", a["categorie"])
        self.assertFalse(a["publication_auto"])

    def test_annonces_iphone_11_a_15(self):
        for modele in ("iPhone 11", "iPhone 12", "iPhone 13", "iPhone 14", "iPhone 15"):
            with self.subTest(modele=modele):
                a = studio_revente.generer_annonce_revente(
                    dict(niche="iphone", titre=f"{modele} 128Go", notes="Batterie neuve", cout_reparation_cts=2000)
                )
                self.assertLessEqual(len(a["titre"]), 80)
                self.assertIn(modele.split()[-1], a["titre"])
                self.assertIn("128", a["description"])
                self.assertIn("batterie", a["description"].lower())
                self.assertGreater(a["prix_conseille"], 0)
                self.assertIn("iPhone", a["categorie"])

    def test_brouillon_creer_lister_supprimer(self):
        b = studio_revente.creer_brouillon_vinted(
            self.root, dict(niche="ddr5", titre="DDR5 32Go SO-DIMM", prix_revente_estime_cts=9000)
        )
        self.assertFalse(b["publication_auto"])
        self.assertFalse(b["publie"])
        self.assertEqual(b["statut"], "brouillon")
        dossier = self.root / "brouillons_vinted" / b["id"]
        self.assertTrue((dossier / "annonce.json").is_file())
        self.assertTrue((dossier / "apercu.html").is_file())
        liste = studio_revente.lister_brouillons(self.root)
        self.assertEqual(liste[0]["id"], b["id"])
        studio_revente.supprimer_brouillon(self.root, b["id"])
        self.assertEqual(studio_revente.lister_brouillons(self.root), [])

    def test_photo_studio_pillow_4_5_et_badge(self):
        brut = _jpeg_memoire()
        out = studio_revente.preparer_photo_studio(brut, ratio="4:5", badge=True)
        self.assertTrue(out["pillow"])
        self.assertEqual(out["ratio"], "4:5")
        self.assertEqual((out["largeur"], out["hauteur"]), (1080, 1350))
        self.assertTrue(out["badge"])
        from PIL import Image

        im = Image.open(io.BytesIO(out["octets"]))
        self.assertEqual(im.size, (1080, 1350))

    def test_photo_studio_1_1(self):
        out = studio_revente.preparer_photo_studio(_jpeg_memoire(taille=(500, 800)), ratio="1:1")
        self.assertEqual((out["largeur"], out["hauteur"]), (1080, 1080))

    def test_photo_fallback_sans_pillow(self):
        brut = b"fake-jpeg-bytes"
        with patch.object(studio_revente, "_pillow", return_value=None):
            out = studio_revente.preparer_photo_studio(brut, destination=self.root / "copie.jpg")
        self.assertTrue(out["fallback"])
        self.assertFalse(out["pillow"])
        self.assertEqual((self.root / "copie.jpg").read_bytes(), brut)

    def test_jamais_publication_auto(self):
        b = studio_revente.creer_brouillon_vinted(self.root, dict(titre="DDR5 16Go"))
        self.assertFalse(b.get("publication_auto"))
        self.assertFalse(b.get("publie"))
        with self.assertRaises(ValueError):
            studio_revente.creer_brouillon_vinted(self.root, dict(titre="DDR5"), mode_edge=True)
        with self.assertRaises(ValueError):
            studio_revente.preparer_brouillon_edge(b, action_explicite=False)
        edge = studio_revente.preparer_brouillon_edge(b, action_explicite=True)
        self.assertEqual(edge["mode"], "brouillon")
        self.assertFalse(edge["publication"])
        self.assertFalse(edge["publication_auto"])

    def test_brouillon_avec_photo_reelle(self):
        b = studio_revente.creer_brouillon_vinted(
            self.root,
            dict(niche="iphone", titre="iPhone 14 128Go"),
            photos=[_jpeg_memoire()],
            badge=True,
        )
        dossier = self.root / "brouillons_vinted" / b["id"]
        self.assertTrue((dossier / "studio_01.jpg").is_file())
        self.assertFalse(b["publication_auto"])

    def test_id_invalide_refuse(self):
        with self.assertRaises(ValueError):
            studio_revente.supprimer_brouillon(self.root, "../secret")


class ConnecteurIA(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {}, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)
        for cle in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OLLAMA_URL"):
            os.environ.pop(cle, None)

    def test_fallback_sans_cle(self):
        with patch.object(connecteur_ia, "_cfg_active", return_value=True), patch.object(
            connecteur_ia, "_lire_coffre", return_value=None
        ):
            poli = connecteur_ia.polir_annonce_ia(dict(titre="DDR5 16 Go", description="Testée"))
            self.assertEqual(poli["source"], "deterministe")
            self.assertFalse(poli["ia"])
            avis = connecteur_ia.second_avis_ia(dict(titre="x", description="court"), "autobuy")
            self.assertFalse(avis["ia"])
            self.assertFalse(avis["contourne_filtre"])

    def test_ia_inactive_meme_avec_cle(self):
        os.environ["OPENAI_API_KEY"] = "sk-test-secret-key-value-123456"
        with patch.object(connecteur_ia, "_cfg_active", return_value=False):
            st = connecteur_ia.statut_ia(dict(ia_active=False))
            self.assertFalse(st["pret"])
            self.assertEqual(st["mode"], "deterministe")
            poli = connecteur_ia.polir_annonce_ia(dict(titre="A", description="B"), cfg=dict(ia_active=False))
            self.assertEqual(poli["source"], "deterministe")

    def _reponse(self, payload):
        class Rep:
            def read(self_inner):
                return json.dumps(payload).encode()

            def __enter__(self_inner):
                return self_inner

            def __exit__(self_inner, *a):
                return False

        return Rep()

    def test_mock_openai(self):
        os.environ["OPENAI_API_KEY"] = "sk-test-openai-secret-abcdef"
        payload = {"choices": [{"message": {"content": '{"titre":"DDR5 16Go propre","description":"Annonce polie locale"}'}}]}
        with patch.object(connecteur_ia, "_cfg_active", return_value=True), patch(
            "urllib.request.urlopen", return_value=self._reponse(payload)
        ):
            poli = connecteur_ia.polir_annonce_ia(dict(titre="DDR5", description="x" * 20))
        self.assertEqual(poli["titre"], "DDR5 16Go propre")
        self.assertTrue(poli["ia"])

    def test_mock_anthropic(self):
        os.environ["ANTHROPIC_API_KEY"] = "anth-test-secret-abcdef"
        payload = {"content": [{"text": '{"titre":"iPhone 13 128Go","description":"Texte Anthropic"}'}]}
        with patch.object(connecteur_ia, "_cfg_active", return_value=True), patch(
            "urllib.request.urlopen", return_value=self._reponse(payload)
        ):
            poli = connecteur_ia.polir_annonce_ia(dict(titre="iPhone", description="y" * 20))
        self.assertIn("iPhone 13", poli["titre"])
        self.assertTrue(poli["ia"])

    def test_mock_ollama(self):
        os.environ["OLLAMA_URL"] = "http://127.0.0.1:11434"
        payload = {"response": '{"titre":"DDR5 locale","description":"Ollama ok"}'}
        with patch.object(connecteur_ia, "_cfg_active", return_value=True), patch(
            "urllib.request.urlopen", return_value=self._reponse(payload)
        ):
            poli = connecteur_ia.polir_annonce_ia(dict(titre="DDR5", description="z" * 20))
        self.assertEqual(poli["titre"], "DDR5 locale")

    def test_zero_fuite_de_cle(self):
        secret = "sk-live-NEVER-LEAK-THIS-KEY-999"
        os.environ["OPENAI_API_KEY"] = secret
        st = connecteur_ia.statut_ia(dict(ia_active=True))
        blob = json.dumps(st)
        self.assertNotIn(secret, blob)
        self.assertNotIn("sk-live", blob)
        self.assertTrue(st["openai"])
        avis = connecteur_ia.second_avis_ia(dict(description="court"), {"decision": "rejet"})
        self.assertNotIn(secret, json.dumps(avis))
        self.assertEqual(avis["verdict_local"], "rejet")

    def test_second_avis_ne_contourne_pas_le_rejet(self):
        os.environ["OPENAI_API_KEY"] = "sk-test"
        with patch.object(connecteur_ia, "_cfg_active", return_value=True), patch(
            "urllib.request.urlopen"
        ) as urlopen:
            avis = connecteur_ia.second_avis_ia(dict(titre="iPhone", description="?"), "rejet")
            urlopen.assert_not_called()
        self.assertEqual(avis["verdict_local"], "rejet")
        self.assertFalse(avis["applique"])
        self.assertFalse(avis["contourne_filtre"])

    def test_panne_reseau_fallback(self):
        os.environ["OPENAI_API_KEY"] = "sk-test"
        with patch.object(connecteur_ia, "_cfg_active", return_value=True), patch(
            "urllib.request.urlopen", side_effect=TimeoutError("slow")
        ):
            poli = connecteur_ia.polir_annonce_ia(dict(titre="DDR5 16", description="ok"))
        self.assertEqual(poli["source"], "deterministe")


class RoutesReventeIA(unittest.TestCase):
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

    def _req(self, method, path, body=None, origin=True):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=5)
        headers = {"Host": f"127.0.0.1:{self.httpd.server_port}"}
        payload = None
        if body is not None:
            payload = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if origin and method != "GET":
            headers["Origin"] = self.httpd.origin
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data

    def test_generer_lister_supprimer_http(self):
        code, body = self._req(
            "POST",
            "/api/revente/generer",
            dict(titre="DDR5 16Go DIMM", niche="ddr5", sauver=True),
        )
        self.assertEqual(code, 201)
        brouillon = json.loads(body)
        self.assertFalse(brouillon["publication_auto"])
        self.assertLessEqual(len(brouillon["titre"]), 80)
        code, body = self._req("GET", "/api/revente/brouillons")
        self.assertEqual(code, 200)
        liste = json.loads(body)
        self.assertEqual(liste[0]["id"], brouillon["id"])
        code, body = self._req("DELETE", f"/api/revente/brouillons/{brouillon['id']}")
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(body)["deleted"])

    def test_generer_depuis_crm(self):
        deal = crm.ajouter_inventaire(
            self.root,
            dict(niche="iphone", titre="iPhone 15 128Go", prix_achat_cts=20000, prix_revente_estime_cts=32000),
        )
        code, body = self._req("POST", "/api/revente/generer", dict(inventaire_id=deal["id"]))
        self.assertEqual(code, 200)
        annonce = json.loads(body)
        self.assertIn("iPhone 15", annonce["titre"] + annonce["description"])
        self.assertEqual(annonce["prix_conseille"], 320.0)

    def test_photo_http(self):
        brut = _jpeg_memoire()
        code, body = self._req(
            "POST",
            "/api/revente/photo",
            dict(photo=base64.b64encode(brut).decode(), ratio="4:5", badge=True),
        )
        self.assertEqual(code, 200)
        data = json.loads(body)
        self.assertTrue(data["ok"])
        self.assertTrue(data["apercu"].startswith("data:image/jpeg;base64,"))
        self.assertFalse(data["publication_auto"])

    def test_ia_statut_sans_secret(self):
        secret = "sk-route-secret-DO-NOT-SHOW"
        with patch.dict(os.environ, {"OPENAI_API_KEY": secret}):
            code, body = self._req("GET", "/api/ia/statut")
        self.assertEqual(code, 200)
        texte = body.decode()
        self.assertNotIn(secret, texte)
        data = json.loads(body)
        self.assertIn("mode", data)
        self.assertFalse(data["ia_active"])
        self.assertNotIn("cle", data)
        self.assertNotIn("key", data)

    def test_routes_historiques_toujours_la(self):
        code, body = self._req("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn(b"Studio Revente", body)
        self.assertIn(b"<button class=\"btn\" id=\"csv\"", body)
        self.assertNotIn(b"<a class=\"btn\" id=\"csv\"", body)
        code, body = self._req("GET", "/api/crm/overview")
        self.assertEqual(code, 200)
        code, body = self._req("GET", "/api/autocop/regles")
        self.assertEqual(code, 200)
        code, body = self._req("POST", "/stop", {})
        self.assertTrue(json.loads(body)["stop"])

    def test_config_defauts_surs(self):
        cfg = config()
        self.assertTrue(cfg["dry_run"])
        self.assertEqual(cfg["source_annonces"], "dossier")
        self.assertFalse(cfg.get("autocop", False))
        self.assertEqual(cfg.get("niches_actives"), ["ddr5"])
        self.assertFalse(cfg.get("ia_active", False))

    def test_generer_apercu_sans_sauver(self):
        code, body = self._req("POST", "/api/revente/generer", dict(titre="iPhone 12 64Go", niche="iphone"))
        self.assertEqual(code, 200)
        self.assertIn("iPhone 12", json.loads(body)["titre"])
        self.assertEqual(studio_revente.lister_brouillons(self.root), [])


class CommandesDiscord(unittest.TestCase):
    def test_revente_commande_enregistree(self):
        client = discord.Client(intents=discord.Intents(guilds=True))
        tree = studio_revente.enregistrer_commandes(client, 1, Path("."))
        self.assertIsNotNone(tree.get_command("revente"))

    def test_notify_utilise_palette(self):
        from discord_achat import fresh, notify
        from achat import Achat

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        cfg = dict(config(), dry_run=True, proprietaire_id=11)
        item = dict(
            url="https://www.vinted.fr/items/123456789-test",
            titre="DDR5 16Go DIMM",
            description="Kit testé et fonctionnel",
            disponible=True,
            prix="44",
        )
        ingest(root, item, cfg)
        x = fresh(root, 0)[0]
        x["ts"] = time.time()
        canal = NS(send=AsyncMock(return_value=NS(id=5)))
        asyncio.run(notify(canal, Achat(root, cfg), x))
        embed = canal.send.call_args.kwargs["embed"]
        self.assertEqual(embed.color.value, style_discord.COULEURS["AUTOBUY_ALERTE"])
        self.assertIn("16 Go", embed.title)
        self.assertEqual(canal.send.call_args.kwargs["content"], "<@11>")

    def test_pied_horodatage_et_niche(self):
        texte = style_discord.pied(niche="iphone", extra="Clic unique")
        self.assertIn("iphone", texte)
        self.assertIn("Clic unique", texte)
        self.assertRegex(texte, r"\d{2}/\d{2}/\d{4}")

    def test_alerte_urgente_ajoute_embed_sans_perdre_le_texte(self):
        from salon_reglages import alerter_discord

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        mp = NS(send=AsyncMock())
        texte = "URGENT · CAPTCHA détecté avant achat."
        ok = asyncio.run(alerter_discord(texte, 11, mp=mp, cop=None, root=Path(tmp.name)))
        self.assertTrue(ok)
        self.assertIn("URGENCE", mp.send.call_args.args[0])
        embed = mp.send.call_args.kwargs.get("embed")
        self.assertIsNotNone(embed)
        self.assertEqual(embed.color.value, style_discord.COULEURS["URGENT_3DS_CAPTCHA"])


if __name__ == "__main__":
    unittest.main()
