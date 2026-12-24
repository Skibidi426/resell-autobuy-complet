"""Tests de la suite d'une négociation : jamais au-dessus du maximum, une seule relance, messages propres."""
import asyncio
import re
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import envoi
import moteur
import nego
import nego_discord
import nego_suite as s


class Prix(unittest.TestCase):
    def test_reponses(self):
        self.assertEqual(s.suite(30, 40, 38, "envoyee"), ("accord", 38))
        self.assertEqual(s.suite(30, 45, 50, "envoyee"), ("contre", 40))
        self.assertEqual(s.suite(40, 45, 48, "contre"), ("dernier", 45))
        self.assertEqual(s.suite(45, 45, 48, "dernier"), ("merci", None))
        self.assertEqual(s.suite(30, 45, None, "envoyee"), ("dernier", 45))   # il refuse sans prix
        self.assertEqual(s.suite(45, 45, None, "envoyee"), ("merci", None))

    def test_jamais_au_dessus_du_maximum_et_ca_finit(self):
        for offre in range(5, 60, 5):
            for maximum in range(offre, 80, 7):
                for vendeur in range(5, 150, 9):
                    derniere, etape = offre, "envoyee"
                    for tour in range(4):
                        etape, prix = s.suite(derniere, maximum, vendeur, etape)
                        if prix is not None:
                            self.assertLessEqual(prix, maximum)
                            derniere = prix
                        if etape in ("accord", "merci"):
                            break
                    self.assertIn(etape, ("accord", "merci"))

    def test_messages(self):
        for situation, langues in s.SCRIPTS.items():
            self.assertEqual(len(langues), 7)
            for l in langues:
                t = s.texte(situation, l, 37)
                self.assertNotRegex(t, r"[{}]|https?:|whatsapp|paypal|virement")
                self.assertEqual("37" in t, situation != "merci")
        self.assertIn("37,5", s.texte("contre", "fr", 37.5))
        self.assertEqual(s.texte("merci", "xx"), s.texte("merci", "fr"))


class Relance(unittest.TestCase):
    def test_salon_injoignable(self):
        """La relance n'a lieu qu'une fois : si Discord ne répond pas, elle doit revenir plus tard."""
        base = moteur.Base(moteur.charger_config(), Path(tempfile.mkdtemp()) / "t.db")
        nego.preparer(base)
        with base.cnx() as db:
            db.execute("INSERT INTO nego (id, vu_le, type, titre, url, prix, offre, statut, maximum, langue, etape, derniere, relance_le)"
                       " VALUES (1,?,'ram','Kit','https://www.vinted.fr/items/1',60,40,'ouverte',50,'it','envoyee',40,?)", (time.time(), time.time() - 1))
        base.set("nego_salon", 5)
        envoyes, coupe = [], True

        class Salon:
            async def send(self, **k):
                if coupe:
                    raise OSError(11001, "getaddrinfo failed")
                envoyes.append(k["embed"].description)
                return types.SimpleNamespace(id=1)
        bot = types.SimpleNamespace(base=base, get_channel=lambda i: Salon())
        with patch.object(envoi, "ATTENTES", (0,)):
            asyncio.run(nego_discord.relancer(bot))
            self.assertGreater(s.lire(base, 1)["relance_le"], time.time() + 3000)
            coupe = False
            s.ecrire(base, 1, relance_le=time.time() - 1)
            asyncio.run(nego_discord.relancer(bot))
            asyncio.run(nego_discord.relancer(bot))
        self.assertEqual(len(envoyes), 1)
        self.assertIn("40", envoyes[0])


class Suivi(unittest.TestCase):
    def setUp(self):
        self.base = moteur.Base(moteur.charger_config(), Path(tempfile.mkdtemp()) / "t.db")
        nego.preparer(self.base)
        nego.preparer(self.base)                       # deux démarrages de suite : les colonnes ne sont pas ajoutées deux fois
        with self.base.cnx() as db:
            db.execute("INSERT INTO nego (id, vu_le, type, titre, url, prix, offre, statut, maximum, langue) VALUES (1,?,'ram','Kit','u',60,40,'ouverte',50,'it')", (time.time(),))
            db.execute("INSERT INTO nego (id, vu_le, type, titre, url, prix, offre, statut) VALUES (2,?,'ram','Vieux','u',60,40,'ouverte')", (time.time(),))

    def test_du_debut_a_la_fin(self):
        self.assertIsNone(s.lire(self.base, 2))        # ancienne ligne sans maximum : pas de bouton qui invente un prix
        s.envoyee(self.base, 1)
        self.assertEqual(s.a_relancer(self.base), [])
        s.ecrire(self.base, 1, relance_le=time.time() - 1)
        self.assertEqual([r["id"] for r in s.a_relancer(self.base)], [1])
        self.assertEqual(s.a_relancer(self.base), [])  # une seule relance
        self.assertEqual(s.repondre(self.base, 1, 56)[:2], ("contre", 48))
        situation, prix, message = s.repondre(self.base, 1, 54)
        self.assertEqual((situation, prix), ("dernier", 50))
        self.assertTrue(re.search("Al massimo", message))
        self.assertEqual(s.repondre(self.base, 1, 52)[0], "merci")

    def test_offre_envoyee_apres_une_contre_offre(self):
        """« Je l'ai envoyée » sert aussi après une contre-offre : la négociation ne repart pas du début."""
        self.assertTrue(s.envoyee(self.base, 1))
        s.repondre(self.base, 1, 56)
        self.assertFalse(s.envoyee(self.base, 1))
        n = s.lire(self.base, 1)
        self.assertEqual((n["etape"], n["derniere"], n["relance_le"]), ("contre", 48, None))

    def test_prix_du_vendeur_mal_tape(self):
        """« 45€50 » lu 4550 € aurait arrêté la négociation."""
        import nego_discord
        from types import SimpleNamespace as N
        s.envoyee(self.base, 1)
        for texte, etape in (("quarante", "envoyee"), ("0", "envoyee"), ("55€50", "contre")):
            dits, modal = [], nego_discord.ModalPrix(1)
            modal.prix._value = texte
            asyncio.run(modal.on_submit(N(client=N(base=self.base), response=N(send_message=lambda t, **k: dits.append(t) or asyncio.sleep(0)))))
            self.assertEqual((len(dits), s.lire(self.base, 1)["etape"]), (1, etape), texte)

    def test_port_dans_le_tout_compris(self):
        import nego_discord
        import vinted
        fiche = vinted.Fiche("Tour", "", "", 200, True, False, "alice", 12, 4.9)
        n = nego.Nego(1, "pc", "Tour", "Tour", "https://www.vinted.fr/items/1", "", 200, 160, 180, 260, fiche, [], 25)
        self.assertIn("194", nego_discord.embed_nego(n, 150).description)


if __name__ == "__main__":
    unittest.main(verbosity=1)
