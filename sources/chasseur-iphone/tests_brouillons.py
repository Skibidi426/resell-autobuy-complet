import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import discord
from PIL import Image

import brouillons as b
import brouillons_discord as d


class Tests(IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.object(b, "DOSSIER", Path(tmp.name)))
        self.execution = self.enterContext(
            patch.object(b.subprocess, "run", side_effect=self.simuler)
        )
        self.photo = Path(__file__).with_name("icone_serveur.png").read_bytes()
        self.texte = {
            "titre": "Article test",
            "description": "Description de test",
            "prix": "30,00",
            "categorie": "Test",
            "details": "",
            "a_confirmer": "État",
        }
        self.canal = NS(
            id=2,
            guild=NS(default_role=1),
            permissions_for=lambda r: NS(view_channel=False),
        )
        self.bot = NS(
            proprietaire_id=1,
            base=NS(interne=lambda cle: "2"),
            user=NS(mention="<@42>", id=42),
            verrou_brouillons=asyncio.Lock(),
        )
        self.msg = NS(
            id=123,
            guild=self.canal.guild,
            author=NS(id=1),
            channel=self.canal,
            content="<@42> notes",
            attachments=[
                NS(size=len(self.photo), read=AsyncMock(return_value=self.photo))
            ],
        )

    def simuler(self, cmd, **opts):
        self.assertIn("disabled", cmd)
        self.assertIn("notes", opts["input"].decode())
        with Image.open(cmd[cmd.index("--image") + 1]) as photo:
            self.assertFalse(photo.getexif())
        Path(cmd[cmd.index("--output-last-message") + 1]).write_text(
            json.dumps(self.texte), encoding="utf-8"
        )

    async def test_double(self):
        a, c = await asyncio.gather(
            *(d.traiter(self.bot, "123", self.msg) for _ in range(2))
        )
        self.assertEqual(a, c)
        self.assertIn("Article test", a)
        self.execution.assert_called_once()
        f = b.lire("123")
        self.assertEqual(f["notes"], "notes")
        self.assertEqual((b.chemin("123") / f["photos"][0]).read_bytes(), self.photo)
        self.assertIn(
            "À définir", (b.chemin("123") / "annonce.txt").read_text(encoding="utf-8")
        )

    async def test_reprise(self):
        self.execution.side_effect = TimeoutError()
        self.assertIn("en attente", await d.traiter(self.bot, "123", self.msg))
        self.execution.side_effect = self.simuler
        self.assertIn("Article test", await d.traiter(self.bot, "123"))
        self.msg.attachments[0].read.assert_awaited_once()

    async def test_reponse_invalide(self):
        self.texte["prix"] = "gratuit"
        await d.traiter(self.bot, "123", self.msg)
        self.assertEqual(b.lire("123")["statut"], "en attente")

    def test_texte_a_la_main(self):
        """Codex indisponible ou lent : l'annonce s'écrit dans le CRM, et ce texte n'est jamais remplacé."""
        import crm_flux

        def ecrire(cmd, **opts):
            brut = (b.chemin("5") / "brouillon.json").read_text(encoding="utf-8")
            crm_flux.modifier_brouillon("5", {"revision": crm_flux.revision(brut), "titre": "Mon titre", "description": "Mon texte", "prix": "25"})
            Path(cmd[cmd.index("--output-last-message") + 1]).write_text(json.dumps(self.texte), encoding="utf-8")

        b.creer("5", [self.photo])
        self.execution.side_effect = ecrire
        for f in (b.rediger("5"), b.lire("5"), b.rediger("5")):
            self.assertEqual((f["titre"], f["description"], f["prix"], f["statut"]), ("Mon titre", "Mon texte", "25,00", "à relire"))
        self.execution.assert_called_once()

    def test_veille_apres_un_nouveau_journal(self):
        import time

        import veille

        journal, position = b.DOSSIER / "alertes.jsonl", b.DOSSIER / "position.txt"
        alerte = json.dumps({"type": "iphone", "marge": 80, "heure": time.time()}) + "\n"
        journal.write_text(alerte, encoding="utf-8")
        with patch.object(veille, "FICHIER_ALERTES", journal), patch.object(veille, "POSITION", position):
            for ancienne in ("99999", "", "0"):
                position.write_text(ancienne)
                self.assertEqual(len(veille.nouvelles(55)), 1, ancienne)
            self.assertEqual(veille.nouvelles(55), [])

    async def test_acces(self):
        self.assertTrue(d.autorise(self.bot, self.msg.author, self.canal))
        self.msg.author.id = 3
        await d.message(self.bot, self.msg)
        self.msg.author.id = 1
        self.canal.permissions_for = lambda r: NS(view_channel=True)
        await d.message(self.bot, self.msg)
        self.canal.id = 4
        await d.message(self.bot, self.msg)
        self.msg.attachments[0].read.assert_not_awaited()

    def test_invalide(self):
        with self.assertRaises(ValueError):
            b.chemin("../999")
        with self.assertRaises(OSError):
            b.creer("123", [self.photo, b"pas une image"])
        self.assertFalse(b.chemin("123").exists())
        self.execution.assert_not_called()

    async def test_salon(self):
        client = discord.Client(intents=discord.Intents.none())
        client.tree = discord.app_commands.CommandTree(client)
        d.commandes(client)
        self.assertIn(
            "Créer un brouillon", [cmd.name for cmd in client.tree.get_commands()]
        )
        client.proprietaire_id = 1
        valeurs = {}
        client.base = NS(
            interne=lambda key, *v: (
                valeurs.setdefault(key, v[0]) if v else valeurs.get(key)
            )
        )
        guilde = NS(
            id=42,
            default_role=3,
            me=4,
            create_text_channel=AsyncMock(return_value=self.canal),
        )
        self.canal.send = AsyncMock()
        self.canal.mention = "#test"
        self.canal.guild = guilde
        client.get_channel = lambda cid: self.canal
        i = NS(
            guild=guilde,
            user=discord.Object(id=1),
            response=AsyncMock(),
            followup=AsyncMock(),
        )
        salon = client.tree.get_command("brouillon").get_command("salon")
        i.channel_id = 2
        await salon.callback(i)
        await salon.callback(i)
        guilde.create_text_channel.assert_awaited_once()
        self.assertFalse(
            guilde.create_text_channel.call_args.kwargs["overwrites"][3].view_channel
        )

    def test_pc(self):
        import brouillons_pc as pc

        photo = str(Path(__file__).with_name("icone_serveur.png"))
        with (
            patch.object(pc, "Tk"),
            patch.object(pc.messagebox, "askyesnocancel", return_value=True),
            patch.object(
                pc.filedialog, "askopenfilenames", return_value=[photo, photo]
            ),
            patch.object(
                pc,
                "Formulaire",
                return_value=NS(result=(b.options("19", "M", False), "notes")),
            ),
            patch.object(b, "generer_couverture", return_value={}),
            patch.object(pc.os, "startfile") as ouvrir,
        ):
            pc.main()
            fichier = Path(ouvrir.call_args.args[0])
            self.assertEqual(fichier.name, "annonce.txt")
            self.assertIn("Article test", fichier.read_text(encoding="utf-8"))
            self.assertEqual(self.execution.call_args.args[0].count("--image"), 2)

    async def test_couverture(self):
        choix = b.options("24.9 €", "M", True, "Titre choisi")
        with patch.dict(os.environ, {"CODEX_HOME": str(b.DOSSIER)}):

            def resultat(cmd, **opts):
                if (
                    "image_generation" in cmd
                    and cmd[cmd.index("image_generation") - 1] == "--enable"
                ):
                    refs = [
                        Path(cmd[j + 1]) for j, v in enumerate(cmd) if v == "--image"
                    ]
                    self.assertEqual(
                        [p.name for p in refs], ["0.jpg", "solo.png", "ensemble.png"]
                    )
                    for photo in refs:
                        with Image.open(photo) as im:
                            im.verify()
                    image = b.DOSSIER / "generated_images" / "test.png"
                    image.parent.mkdir()
                    image.write_bytes(self.photo)
                    Path(cmd[cmd.index("--output-last-message") + 1]).write_text(
                        json.dumps({"chemin": str(image)})
                    )
                else:
                    self.simuler(cmd, **opts)

            self.execution.side_effect = resultat
            await d.traiter(self.bot, "888", self.msg, choix)
            f = b.lire("888")
            self.assertEqual(
                (f["prix"], f["taille"], f["boost"], f["titre"]),
                ("24,90", "M", True, "Titre choisi"),
            )
            self.assertEqual(f["couverture"], "couverture.png")
            self.assertEqual(
                (b.chemin("888") / "photos/01.png").read_bytes(), self.photo
            )
            await d.traiter(self.bot, "888")
            self.assertEqual(self.execution.call_count, 2)

    async def test_formulaire(self):
        formulaire = d.Formulaire()
        self.assertEqual(len(formulaire.to_dict()["components"]), 5)
        self.assertTrue(d.Panneau().is_persistent())
        for prix in ["", "-2", "0", "12.342"]:
            with self.assertRaises(ValueError):
                b.options(prix, "", False)

    async def test_echec_image(self):
        with patch.object(b, "generer_couverture", side_effect=TimeoutError()):
            await d.traiter(self.bot, "999", self.msg, b.options("42", "", False))
        f = b.lire("999")
        self.assertEqual(f["titre"], "Article test")
        self.assertEqual(f["couverture"], "en attente")
        self.assertEqual(f["prix"], "42,00")
