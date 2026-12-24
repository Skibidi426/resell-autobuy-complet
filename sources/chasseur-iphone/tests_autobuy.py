"""Tests de l'AUTOBUY : qui a le droit, quand ça s'ouvre sans clic, et que rien ne casse les alertes."""
import asyncio
import json
import types
import unittest
from unittest.mock import patch

import autobuy


class FausseBase:
    def __init__(self, **k):
        self.r = {"autobuy_prepare":False, "autobuy_auto": True, "autobuy_multiple": 3.0, "autobuy_total_max": 120.0, "autobuy_ram_seule": False, "plafond_achat": 0, "autobuy_max_jour": 2, **k}
        self.i, self.calme = {}, 0
        self.cfg = types.SimpleNamespace(admins=set())

    def get(self, c):
        return self.r[c]

    def set(self, c, v):
        self.r[c] = v

    def interne(self, c, v=None):
        if v is not None:
            self.i[c] = v
        return self.i.get(c)

    def calme_jusqua(self):
        return self.calme


def ram(total=20.0, valeur=90.0, **k):
    return types.SimpleNamespace(**{"annonce_id": 1, "total": total, "port": 4.0, "valeur": valeur, "exclue": "", "douteuse": False,
                                    "source": "appris sur 40 annonces", **k})


def iphone(total=50.0, revente=240.0, reparations=(), **k):
    return types.SimpleNamespace(**{"annonce_id": 2, "total": total, "frais_port": 5.0, "revente": revente, "reparations": list(reparations), "exclue": "",
                                    "categorie": "ok", "trop_beau": False, "source_revente": "appris sur 40 annonces", **k})


class Regle(unittest.TestCase):
    def test_cout_complet(self):
        self.assertEqual(autobuy.cout_et_revente(ram()), (24.0, 90.0))
        self.assertEqual(autobuy.cout_et_revente(iphone(reparations=[("écran", 30.0), ("batterie", 10.0)])), (95.0, 240.0))

    def test_fois_trois(self):
        b = FausseBase()
        self.assertEqual(autobuy.pourquoi_pas(b, ram()), "")
        self.assertEqual(autobuy.pourquoi_pas(b, iphone()), "")
        self.assertIn("×2.3", autobuy.pourquoi_pas(b, iphone(reparations=[("écran", 40.0)])))  # les réparations comptent
        self.assertIn("×2.8", autobuy.pourquoi_pas(b, ram(valeur=75.0)))  # ×3,1 sur le papier : pas « assuré »
        self.assertIn("trop beau", autobuy.pourquoi_pas(b, iphone(trop_beau=True)))
        self.assertIn("pas encore appris", autobuy.pourquoi_pas(b, ram(source="mon estimation, pas encore assez d'annonces")))
        self.assertEqual(autobuy.pourquoi_pas(b, ram(source="ventes vues de DDR4 8 Go")), "")

    def test_refus(self):
        b = FausseBase()
        self.assertEqual(autobuy.pourquoi_pas(b, ram(douteuse=True)), "pas assez sûre")
        self.assertEqual(autobuy.pourquoi_pas(b, ram(specs=types.SimpleNamespace(douteuse=True))), "pas assez sûre")
        self.assertEqual(autobuy.pourquoi_pas(b, iphone(categorie="risque")), "pas assez sûre")
        self.assertIn("vêtement", autobuy.pourquoi_pas(b, ram(piece=object())))  # jamais sans clic
        self.assertEqual(autobuy.pourquoi_pas(b, iphone(exclue="iCloud")), "iCloud")
        self.assertEqual(autobuy.pourquoi_pas(b, iphone(total=130.0, revente=900.0)), "au-dessus du budget")
        b.calme = 1
        self.assertEqual(autobuy.pourquoi_pas(b, ram()), "mode calme")
        self.assertEqual(autobuy.pourquoi_pas(FausseBase(autobuy_auto=False), ram()), "ouverture sans clic coupée")

    def test_ram_seulement_et_a_petit_prix(self):
        """Sa règle du 23/12 : ça n'ouvre et ne réserve que les offres incroyables, « genre 40 € de la DDR5 »."""
        b = FausseBase(autobuy_ram_seule=True, autobuy_total_max=47.0)
        self.assertEqual(autobuy.pourquoi_pas(b, ram(ram=object(), total=42.7, valeur=341.0)), "")   # DDR5 32 Go affichée 40 €
        self.assertIn("seulement", autobuy.pourquoi_pas(b, ram(ram=object(), total=42.7, valeur=94.0)))  # DDR4 32 Go : ×1,8, il clique lui-même
        self.assertEqual(autobuy.pourquoi_pas(b, ram(ram=object(), total=60.0, valeur=580.0)), "au-dessus du budget")
        self.assertEqual(autobuy.pourquoi_pas(b, iphone(total=20.0, revente=240.0)), "sans clic, seulement la RAM")

    def test_verdict(self):
        b = FausseBase(plafond_achat=40.0)
        self.assertIn("FONCE", autobuy.verdict(b, ram(total=30.0, valeur=80.0)))            # 34 € -> 72 € prudent
        self.assertIn("BONNE AFFAIRE", autobuy.verdict(b, ram(total=30.0, valeur=60.0)))
        self.assertIn("PETITE MARGE", autobuy.verdict(b, ram(total=30.0, valeur=45.0)))
        for douteux in (ram(douteuse=True), ram(source="mon estimation"), iphone(trop_beau=True), iphone(categorie="risque")):
            self.assertIn("🟡", autobuy.verdict(b, douteux))
        self.assertIn("plafond de 40", autobuy.verdict(b, iphone()))
        self.assertNotIn("plafond", autobuy.verdict(b, ram()))

    def test_note_previent(self):
        self.assertIn("avant de payer", autobuy.note(ram()))
        self.assertIn("×3.8", autobuy.note(ram()))


class Ouverture(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, autobuy, "SIMULATION", autobuy.SIMULATION)
        autobuy.SIMULATION = False  # ancien transport simulé par _pc
        self.vrai, self.envois = (autobuy._ntfy, autobuy._publier), []
        autobuy._deja.clear()

    def tearDown(self):
        autobuy._ntfy, autobuy._publier = self.vrai

    def _pc(self, repond=True, suite="paiement 1450"):
        def faux(chemin, corps=None, **e):
            lignes = [json.dumps({"message": c["code"] + s if repond else "autre"}) for _, c, _ in self.envois for s in ([""] + ([f" {suite}"] if suite else []))]
            return "\n".join(lignes)
        autobuy._ntfy, autobuy._publier = faux, lambda chemin, corps: self.envois.append((chemin, json.loads(corps), {}))

    def test_le_pc_repond(self):
        self._pc()
        b = FausseBase()
        self.assertEqual(autobuy.ouvrir(b, 42, "x" * 500), "paiement")
        chemin, corps, _ = self.envois[0]
        self.assertEqual(corps["id"], 42)
        self.assertEqual(len(corps["note"]), 200)
        self.assertGreater(float(b.interne("autobuy_pc_vu")), 0)   # un PC répond : on peut préparer les annonces
        self.assertTrue(chemin.startswith("autobuy-") and len(chemin) == 40)
        self.assertEqual(autobuy.sujet(b), chemin)         # toujours le même sujet

    def test_preparer_n_est_pas_un_ordre(self):
        self._pc()
        b = FausseBase(autobuy_prepare=True)
        autobuy.placer(b, 42)
        self.assertEqual(self.envois, [])                       # aucun PC n'a jamais répondu : rien à préparer
        b.interne("autobuy_pc_vu", __import__("time").time())
        autobuy.placer(b, 42)
        self.assertEqual(self.envois[0][1], {"prep": 42})        # surtout pas de champ « id » : une vieille extension cliquerait

    def test_connexion_gardee_puis_refaite(self):
        faites = []

        class Ligne:
            def __init__(self, hote, timeout):
                self.hote, self.demandes = hote, []
                faites.append(self)

            def request(self, *a):
                if len(self.demandes) == 2:
                    raise ConnectionResetError("fermée par le serveur")
                self.demandes.append(a)

            def getresponse(self):
                return types.SimpleNamespace(read=lambda: b"", status=200, reason="OK")

            def close(self):
                pass
        vrai, autobuy.http.client.HTTPSConnection, autobuy._ligne = autobuy.http.client.HTTPSConnection, Ligne, None
        try:
            for i in range(3):
                self.vrai[1]("sujet", b"x")
        finally:
            autobuy.http.client.HTTPSConnection, autobuy._ligne = vrai, None
        self.assertEqual([len(l.demandes) for l in faites], [2, 1])      # gardée ouverte, puis refaite sans perdre le message
        self.assertEqual((faites[0].hote, faites[0].demandes[0][3]["Cache"]), ("ntfy.sh", "no"))   # PC éteint : rien ne s'ouvre trois heures après

    def test_pc_eteint(self):
        self._pc(repond=False)
        vrai, autobuy.ATTENTE = autobuy.ATTENTE, 0.6
        try:
            self.assertEqual(autobuy.ouvrir(FausseBase(), 42), "")
        finally:
            autobuy.ATTENTE = vrai

    def test_ntfy_sature(self):
        import urllib.error

        def faux(chemin, corps=None, **e):
            if corps is None:
                raise urllib.error.HTTPError(chemin, 429, "Too Many Requests", None, None)
            return "{}"
        autobuy._ntfy, autobuy._publier = faux, lambda chemin, corps: None
        self.assertEqual(autobuy.ouvrir(FausseBase(), 42), "ntfy")  # pas « ton PC ne répond pas »

    def test_le_vrai_resultat(self):
        """« C'est ouvert » ne part plus avant le clic : il dit ce qui s'est vraiment passé."""
        for suite, mot in (("vendue", "Trop tard"), ("connexion", "connecter"), ("echec", "réessayer"), ("deja", "déjà"), ("bloque", "toi-même"), ("clic", "cliqué"), ("paiement 980", "page de paiement")):
            self.envois.clear()
            self._pc(suite=suite)
            cle = autobuy.ouvrir(FausseBase(), 42)
            self.assertEqual(cle, suite.split()[0])
            self.assertIn(mot, autobuy.REPONSES[cle])
        self._pc(suite="")
        vrai, autobuy.ATTENTE_FIN = autobuy.ATTENTE_FIN, 0.6
        try:
            self.assertEqual(autobuy.ouvrir(FausseBase(), 42), "ouvert")  # reçu, mais pas encore fini
            self.assertEqual(autobuy.ouvrir(FausseBase(), 0), "ouvert")   # simple test de liaison
        finally:
            autobuy.ATTENTE_FIN = vrai

    def test_sans_clic_une_fois_et_maximum_du_jour(self):
        self._pc()
        self.enterContext(patch.object(autobuy.toutes_discord,'juger'))
        bot = types.SimpleNamespace(base=FausseBase())

        async def scenario():
            taches = [autobuy.lancer_auto(bot, ram(annonce_id=i)) for i in (1, 1, 2, 3)]
            self.assertEqual([t is not None for t in taches], [True, False, True, False])  # doublon, puis maximum de 2
            await asyncio.gather(*(t for t in taches if t))
        asyncio.run(scenario())
        self.assertEqual(sorted(c["id"] for _, c, _ in self.envois), [1, 2])

    def test_ne_casse_jamais_l_alerte(self):
        with self.assertLogs(autobuy.log,level='ERROR'):
            self.assertIsNone(autobuy.lancer_auto(types.SimpleNamespace(base=FausseBase()), object()))

    def test_bouton_reserve_au_proprietaire(self):
        self._pc()
        dits = []

        class Reponse:
            async def send_message(self, t, **k):
                dits.append(t)

            async def defer(self, **k):
                dits.append("attente")

        class Suite:
            async def send(self, t, **k):
                dits.append(t)

        def clic(qui):
            client = types.SimpleNamespace(proprietaire_id=7, base=FausseBase())
            return types.SimpleNamespace(client=client, user=types.SimpleNamespace(id=qui), response=Reponse(), followup=Suite())

        async def scenario():
            bouton = autobuy.BoutonAutobuy(42)
            await bouton.callback(clic(8))
            self.assertEqual(self.envois, [])
            self.assertIn("🔒", dits[0])
            await bouton.callback(clic(7))
        asyncio.run(scenario())
        self.assertEqual(len(self.envois), 1)
        self.assertIn("✅", dits[-1])


class Droits(unittest.TestCase):
    def test_admin_seulement_sur_son_serveur(self):
        import discord_bot
        salon = types.SimpleNamespace(guild=types.SimpleNamespace(id=100))
        base = types.SimpleNamespace(cfg=types.SimpleNamespace(admins={9}), get=lambda c: 55)
        bot = types.SimpleNamespace(base=base, proprietaire_id=7, get_channel=lambda i: salon if i == 55 else None)

        def qui(id_, serveur, gerer):
            return types.SimpleNamespace(client=bot, guild_id=serveur, user=types.SimpleNamespace(id=id_, guild_permissions=types.SimpleNamespace(manage_guild=gerer)))
        self.assertTrue(discord_bot.est_admin(qui(7, 200, False)))    # toi, partout
        self.assertTrue(discord_bot.est_admin(qui(9, 200, False)))    # un admin déclaré dans config.toml
        self.assertTrue(discord_bot.est_admin(qui(1, 100, True)))     # un admin de ton serveur
        self.assertFalse(discord_bot.est_admin(qui(1, 100, False)))
        self.assertFalse(discord_bot.est_admin(qui(1, 200, True)))    # le patron d'un autre serveur
        bot.get_channel = lambda i: None
        self.assertFalse(discord_bot.est_admin(qui(1, 100, True)))    # dans le doute, non


if __name__ == "__main__":
    unittest.main()
