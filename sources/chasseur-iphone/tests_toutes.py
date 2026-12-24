"""Tests du salon « toutes les offres » : rien ne manque, rien en double, rien ne casse Discord."""
import asyncio
import sqlite3
import tempfile
import time
import types
import unittest
from contextlib import contextmanager
from pathlib import Path

import toutes_discord as td


class Base:
    def __init__(self):
        self.f, self.i, self.r = Path(tempfile.mkdtemp()) / "t.db", {}, {"toutes_salon": 5, "toutes_actif": True, "toutes_brut": True, "budget_ttc": 300.0}
        with self.cnx() as db:
            for t in ("ram", "annonces", "ssd"):
                db.execute(f"CREATE TABLE {t}(id INTEGER PRIMARY KEY, vu_le REAL, titre TEXT, prix REAL, total REAL, etat TEXT, statut TEXT, marge REAL, image TEXT, nom TEXT, details TEXT)")
        td.preparer(self)

    @contextmanager
    def cnx(self):
        db = sqlite3.connect(self.f)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        finally:
            db.close()

    def get(self, c):
        return self.r[c]

    def interne(self, c, v=None):
        if v is not None:
            self.i[c] = str(v)
        return self.i.get(c)

    def mettre(self, table, id_, age, statut="vu", titre="Barrette", prix=20.0, marge=None):
        with self.cnx() as db:
            db.execute(f"INSERT INTO {table} VALUES (?,?,?,?,?,?,?,?,?,?,?)", (id_, time.time() - age, titre, prix, prix + 1, "Bon état", statut, marge,
                                                                             "https://images1.vinted.net/x.webp", "RAM DDR4 8 Go", None))


class Toutes(unittest.TestCase):
    def test_tout_passe_une_seule_fois(self):
        b, t = Base(), time.time()
        b.mettre("ram", 1, 100, "alerte", marge=30.0)
        b.mettre("annonces", 1, 99, "alerte", marge=30.0)      # la même alerte, recopiée
        b.mettre("ssd", 2, 90, "ignore")                        # « toutes toutes » : même les hors sujet
        b.mettre("ram", 3, 80, "releve")                        # vieille annonce lue pour apprendre les prix : pas une nouvelle
        b.mettre("ram", 4, 10)                                  # trop fraîche : on attend de savoir si c'est une affaire
        n = td.nouvelles(b, t - 300, t - td.MURIR)
        self.assertEqual([(a["id"], a["table"]) for a in n], [(1, "ram"), (2, "ssd")])
        for a in n:
            td.noter(b, a["id"])
        self.assertEqual(td.nouvelles(b, t - 300, t - td.MURIR), [])

    def test_seulement_les_alertes_des_quatre_salons(self):
        b = Base()
        b.r["toutes_brut"] = False
        b.mettre("ram", 1, 100, "alerte", marge=30.0)
        b.mettre("ram", 2, 100)                                 # vue, mais pas une bonne affaire
        b.mettre("annonces", 3, 100, "alerte", titre="iPhone 13", marge=50.0)
        b.mettre("ram", 5, 100, "alerte", marge=9.0)
        b.mettre("annonces", 6, 100, "alerte", titre="iPhone 14 Pro", marge=90.0)
        for i, avis, cout in ((1, "🟢 **FONCE**", 30.0), (3, "🟢 **BONNE AFFAIRE**", 250.0), (5, "🟡 **VÉRIFIE D'ABORD**", 20.0), (6, "🟢 **FONCE**", 340.0)):
            td.juger(b, i, avis, cout)
        lire = lambda: sorted(a["id"] for a in td.nouvelles(b, 0, time.time()))
        self.assertEqual(lire(), [1, 3])                        # ni 🟡, ni au-dessus de 300 €
        b.r["budget_ttc"] = 40.0
        self.assertEqual(lire(), [1])

    def test_sans_les_produits_trop_copies(self):
        b = Base()
        for i, titre in enumerate(("AirPods Pro 3", "Apple Watch série 4", "Montre watch ultra 2", "Apple Pencil 2ème génération", "air pods max", "iPhone 13 128 Go + AirPods", "iPhone 12", "Coque iPhone 14")):
            b.mettre("annonces", 200 + i, 100, titre=titre)
        self.assertEqual([a["id"] for a in td.nouvelles(b, 0, time.time())], [205, 206, 207])

    def test_un_vrai_message_avec_photo(self):
        b = Base()
        b.mettre("ram", 9, 60, titre="](https://piege.com) @everyone **x** discord.gg/abc `y` RAM", prix=12.5)
        e = td.message(b, td.nouvelles(b, 0, time.time())[0])
        self.assertTrue(e.title.startswith("🧠 RAM DDR4 8 Go · 12,5"), e.title)
        self.assertEqual((e.image.url, e.url), ("https://images1.vinted.net/x.webp", "https://www.vinted.fr/items/9"))
        tout = e.title + (e.description or "") + "".join(f.value for f in e.fields)
        for mauvais in ("@", "piege.com", "discord.gg", "`"):
            self.assertNotIn(mauvais, tout)
        self.assertIn("Bon état", tout)
        self.assertLess(len(e), 6000)

    def test_une_alerte_garde_son_message(self):
        import discord
        b, vrai = Base(), discord.Embed(title="🔥 PÉPITE")
        b.mettre("ram", 77, 60, "alerte", marge=40.0)
        a = td.nouvelles(b, 0, time.time())[0]
        self.assertIn("🔥", td.message(b, a).title)      # après un redémarrage, le message complet n'est plus en mémoire
        td.garder(77, vrai)
        td.juger(b, 77, "🟢 **FONCE**", 50.0)
        self.assertEqual((td.message(b, a).title, td.message(b, a).description), ("🔥 PÉPITE", "🟢 **FONCE**"))
        self.assertIsNone(vrai.description)               # le message du salon d'origine n'est pas modifié

    def test_une_coupure_ne_perd_rien_et_ne_double_rien(self):
        b, envoyes = Base(), []
        for i in range(6):
            b.mettre("ram", 100 + i, 100)
        b.interne("toutes_depuis", time.time() - 200)

        async def send(embed, view, silent, allowed_mentions):
            assert silent and view == "vue"
            if len(envoyes) == 2:
                raise RuntimeError("Discord coupé")
            envoyes.append(embed.url)
        tours = iter([False, True])
        bot = types.SimpleNamespace(base=b, wait_until_ready=lambda: asyncio.sleep(0), is_closed=lambda: next(tours), get_channel=lambda i: types.SimpleNamespace(send=send))
        ancien, td.RYTHME, td.ENTRE_DEUX = (td.RYTHME, td.ENTRE_DEUX), 0, 0
        try:
            with self.assertRaises(RuntimeError):
                asyncio.run(td.boucle_toutes(bot, lambda i, u: "vue"))
        finally:
            td.RYTHME, td.ENTRE_DEUX = ancien
        self.assertEqual([a["id"] for a in td.nouvelles(b, float(b.interne("toutes_depuis")) - td.RETARD, time.time())], [102, 103, 104, 105])


if __name__ == "__main__":
    unittest.main(verbosity=1)
