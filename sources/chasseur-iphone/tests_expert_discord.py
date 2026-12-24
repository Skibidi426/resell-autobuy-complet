"""Expert Discord avec de faux objets : aucune connexion, aucune IA."""

import asyncio
import logging
import time
from types import SimpleNamespace as N
from unittest.mock import AsyncMock, patch

import discord

import crm_stock as stock
import expert_discord as expert
import expert_mobile
from tests_crm import MOI, Socle

ANNONCE = """iPhone 13 128 Go écran cassé
80,00 €
Écran cassé suite à une chute, tout le reste fonctionne, batterie 88 %.
iCloud déconnecté, aucun blocage opérateur.
https://www.vinted.fr/items/123456789-iphone-13"""


class Discord(Socle):
    def setUp(self):
        super().setUp()
        logging.disable(logging.WARNING)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.base.interne(expert.CLE, "2")
        self.client = N(base=self.base, proprietaire_id=MOI, verrou_expert=asyncio.Lock())

    def interaction(self, user=MOI, contenu="Analyse", prive=True):
        salon = N(id=2, guild=N(default_role=0), permissions_for=lambda r: N(view_channel=not prive))
        return N(
            client=self.client,
            user=N(id=user),
            channel=salon,
            message=N(content=contenu),
            response=N(**{k: AsyncMock() for k in ("defer", "send_message", "edit_message", "send_modal")}),
            followup=N(send=AsyncMock()),
            edit_original_response=AsyncMock(),
        )

    async def envoyer(self, texte="", photos=(), **k):
        """Remplit le formulaire et rend (interaction, message reçu, vue)."""
        i, m = self.interaction(**k), expert.Analyse()
        m.notes._value = texte
        m.photos._values = list(photos)
        await m.on_submit(i)
        appel = i.followup.send.call_args or i.response.send_message.call_args
        self.assertTrue(appel.kwargs["ephemeral"])
        self.assertLessEqual(len(appel.args[0]), 2000)
        return i, appel.args[0].replace("\xa0", " "), appel.kwargs.get("view")

    def capture(self, taille=100, contenu=b"image"):
        return N(size=taille, read=AsyncMock(return_value=contenu))

    def fiches(self):
        return stock.liste(self.base, MOI)


class Formulaire(Discord):
    async def test_texte_seul_sans_ia(self):
        with patch.object(expert_mobile, "extraire", side_effect=AssertionError("aucune IA attendue")):
            _, texte, vue = await self.envoyer(ANNONCE)
        self.assertIn("iPhone 13 128 Go · Chiffré", texte)
        self.assertIn("Prix lu 80 €", texte)
        self.assertIn("plafond", texte)
        self.assertEqual([b.label for b in vue.children], ["Garder comme piste", "Préparer la négociation", "Ignorer"])
        self.assertEqual(self.fiches(), [])

    async def test_rien_ou_annonce_illisible(self):
        self.assertIn("Colle le texte", (await self.envoyer("  \n "))[1])
        _, texte, vue = await self.envoyer("bonjour")
        self.assertIn("Aucun téléphone reconnu", texte)
        self.assertIsNone(vue)

    async def test_annonce_bloquee(self):
        _, texte, vue = await self.envoyer("iPhone 13 128 Go\n60 €\nBloqué iCloud, vendu pour pièces")
        self.assertIn("À écarter", texte)
        i = self.interaction()
        await vue.negocier.callback(i)
        reponse = i.response.send_message.call_args.args[0]
        self.assertIn("À écarter", reponse)
        self.assertNotIn("```", reponse)

    async def test_annonce_incertaine(self):
        _, texte, vue = await self.envoyer("iPhone 13 128 Go\n60 €\nNe s'allume plus")
        self.assertIn("À vérifier", texte)
        i = self.interaction()
        await vue.negocier.callback(i)
        reponse = i.response.send_message.call_args.args[0]
        self.assertIn("Pas encore d’offre", reponse)
        self.assertNotIn("Offre ", reponse)

    async def test_autre_personne_ou_salon_ouvert(self):
        for k in ({"user": MOI + 1}, {"prive": False}):
            with self.subTest(k):
                i, texte, vue = await self.envoyer(ANNONCE, **k)
                self.assertIn("propriétaire uniquement", texte)
                self.assertIsNone(vue)
                i.response.defer.assert_not_called()
                self.assertFalse(await expert.Decision({}, "x").interaction_check(i))

    async def test_capture_lue_par_l_ia(self):
        lu = dict.fromkeys(expert_mobile.CHAINE, "") | {"modele": "iPhone 13", "stockage": "128", "prix": "80", "defauts": "écran cassé"}
        with patch.object(expert_mobile, "extraire", return_value=lu) as ia:
            _, texte, vue = await self.envoyer("précision", [self.capture()])
        ia.assert_called_once_with([b"image"], "précision")
        self.assertIn("iPhone 13", texte)
        i = self.interaction()
        await vue.negocier.callback(i)
        self.assertIn("Message à copier", i.response.send_message.call_args.args[0])

    async def test_ia_en_panne(self):
        with patch.object(expert_mobile, "extraire", side_effect=RuntimeError("quota")):
            _, texte, vue = await self.envoyer(ANNONCE, [self.capture()])
            self.assertIn("Captures non lues", texte)
            self.assertIn("iPhone 13 128 Go", texte)
            self.assertIsNotNone(vue)
            _, texte, vue = await self.envoyer("", [self.capture()])
        self.assertIn("indisponible", texte)
        self.assertIsNone(vue)
        _, texte, _ = await self.envoyer("", [self.capture(taille=13 * 1024**2)])
        self.assertIn("12 Mo", texte)

    async def test_annonce_tres_longue(self):
        _, texte, vue = await self.envoyer(("iPhone 13 " + "*_`~|" * 700)[:4000])
        self.assertIsNotNone(vue)

    async def test_formulaire_accepte_par_discord(self):
        d = expert.Analyse().to_dict()
        self.assertLessEqual(len(d["title"]), 45)
        for c in d["components"]:
            self.assertLessEqual(len(c["label"]), 45)
            self.assertLessEqual(len(c["description"]), 100)
            self.assertFalse(c["component"]["required"])
        self.assertLessEqual(len(d["components"][0]["component"]["placeholder"]), 100)


class Boutons(Discord):
    async def test_garder_deux_fois_ne_cree_qu_une_piste(self):
        _, texte, vue = await self.envoyer(ANNONCE)
        i, j = self.interaction(contenu="x" * 2000), self.interaction()
        await asyncio.gather(vue.garder.callback(i), vue.garder.callback(j))
        self.assertEqual([(f["modele"], f["statut"], f["achat"]) for f in self.fiches()], [("iPhone 13", "Piste", 80)])
        appel = i.edit_original_response.call_args.kwargs
        self.assertIn("Piste enregistrée", appel["content"])
        self.assertLessEqual(len(appel["content"]), 2000)
        self.assertIsNone(appel["view"])

    async def test_annonce_deja_connue(self):
        _, _, vue = await self.envoyer(ANNONCE)
        await vue.garder.callback(self.interaction())
        _, texte, vue2 = await self.envoyer(ANNONCE + "\nprix baissé")
        self.assertIn("Déjà dans le CRM : iPhone 13 128 Go, étape Piste", texte)
        self.assertIsNone(vue2)
        # l'ancien formulaire resté ouvert ne crée pas de doublon non plus
        autre = expert.Decision(vue.fiche, "expertautre")
        i = self.interaction()
        await autre.garder.callback(i)
        self.assertIn("Déjà relié", i.followup.send.call_args.args[0])
        self.assertEqual(len(self.fiches()), 1)

    async def test_achat_discord_deja_connu(self):
        with self.base.cnx() as db:
            db.execute(
                "INSERT INTO suivi (user_id,annonce_id,modele,prix_achat,pieces,achete_le,quantite) VALUES (?,?,?,?,0,?,1)",
                (MOI, 123456789, "iPhone 13", 70, time.time()),
            )
        self.assertIn("Déjà dans le CRM", (await self.envoyer(ANNONCE))[1])

    async def test_ignorer(self):
        _, _, vue = await self.envoyer(ANNONCE)
        await vue.ignorer.callback(self.interaction())
        self.assertEqual(self.fiches(), [])


class Textes(Discord):
    def test_negociation(self):
        t = expert.texte_negociation(self.fiche | {"achat": 100})
        self.assertIn("Offre ", t)
        self.assertEqual(t.count("```"), 4)  # le message et les questions
        self.assertNotIn("Offre ", expert.texte_negociation(self.fiche | {"cible": 0}))
        t = expert.texte_negociation(self.fiche | {"modele": "iPhone 13 ```@everyone"})
        self.assertEqual(t.count("```") % 2, 0)
        t = expert.texte_negociation(self.fiche, ["Coût à confirmer pour Batterie " * 20] * 3 + [str(n) for n in range(30)])
        self.assertLessEqual(len(t), 1900)
        self.assertIn("Coût à confirmer", t)

    def test_couper(self):
        lignes = [f"ligne {i}" for i in range(500)]
        t = expert.couper(lignes)
        self.assertLessEqual(len(t), 1900)
        self.assertIn("de plus", t.splitlines()[-1])
        self.assertEqual(expert.couper(lignes[:3]), "ligne 0\nligne 1\nligne 2")

    def test_stock(self):
        maintenant = time.time()
        self.assertIn("Capital en stock 0", expert.resume_stock([]).replace("\xa0", " "))
        vieux = stock.sauver(self.base, MOI, self.fiche | {"statut": "En ligne", "recu_vendeur": 9.70})
        stock.sauver(self.base, MOI, self.fiche | {"modele": "iPhone_15 *", "statut": "Commandé", "relance": "2026-01-02"})
        stock.sauver(self.base, MOI, self.fiche | {"modele": "Coque", "statut": "Vendu", "vente": 200, "protection": 5})
        with self.base.cnx() as db:
            db.execute("UPDATE suivi SET achete_le=? WHERE id=(SELECT suivi_id FROM crm_fiche WHERE id=?)", (maintenant - 45 * 86400, vieux))
        t = expert.resume_stock(self.fiches(), 6.5, maintenant).replace("\xa0", " ")
        self.assertIn("Capital en stock 289,70 €", t)  # 140 + 149,70
        self.assertIn("Bénéfice réalisé 43,50 €", t)
        self.assertIn("🔴 iPhone\\_15 \\* 128 Go : Relance prévue", t)
        self.assertIn("iPhone 13 128 Go · En ligne · 45 j", t)
        self.assertRegex(t, r"iPhone 13 128 Go · En ligne · coût .* · \d+ contrôles à faire")
        self.assertLess(t.index("À faire"), t.index("En stock depuis"))

    def test_stock_enorme(self):
        for n in range(60):
            stock.sauver(self.base, MOI, self.fiche | {"modele": f"iPhone 13 {'long ' * 20}{n}", "statut": "Commandé", "relance": "2026-01-02"})
        self.assertLessEqual(len(expert.resume_stock(self.fiches(), 0, time.time() + 60 * 86400)), 1900)


class Commande(Discord):
    async def test_stock(self):
        c = discord.Client(intents=discord.Intents.none())
        c.tree = discord.app_commands.CommandTree(c)
        c.base, c.proprietaire_id = self.base, MOI
        expert.commandes(c)
        commande = c.tree.get_command("stock")
        i = self.interaction()
        await commande.callback(i)
        i.response.defer.assert_awaited_once()
        self.assertIn("Stock et ventes", i.followup.send.call_args.args[0])
        i = self.interaction(user=MOI + 1)
        await commande.callback(i)
        i.followup.send.assert_not_called()


class Salon(Discord):
    async def installer(self, contenu):
        """Relance du service dans un salon qui contient déjà le message d'accueil."""
        bouton = N(custom_id="atelier:expert:v1")
        msg = N(author=N(id=9), content=contenu, components=[N(children=[bouton])], jump_url="lien", edit=AsyncMock())

        async def histoire(limit):
            yield N(author=N(id=4), content="bonjour", components=[])
            yield msg

        guild = N(id=1, default_role=0)
        canal = N(id=2, guild=guild, permissions_for=lambda r: N(view_channel=False), history=histoire, send=AsyncMock())
        self.client.user = N(id=9)
        self.client.get_channel = lambda ident: canal
        self.assertEqual(await expert.installer(self.client, guild, N(id=MOI)), "lien")
        canal.send.assert_not_called()  # jamais un deuxième accueil
        return msg

    async def test_accueil_mis_a_jour_une_seule_fois(self):
        msg = await self.installer("ancien texte")
        msg.edit.assert_awaited_once_with(content=expert.ACCUEIL)
        self.assertLessEqual(len(expert.ACCUEIL), 2000)
        (await self.installer(expert.ACCUEIL)).edit.assert_not_called()


if __name__ == "__main__":
    import unittest

    unittest.main()
