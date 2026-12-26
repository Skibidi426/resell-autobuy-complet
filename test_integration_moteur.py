r"""INTÉGRATION MOTEUR — hors ligne, dossiers temporaires, aucune base réelle.

Vérifie :
  I1  ingest → sélection manuelle (notify) sans armement
  I2  ingest → déclenchement auto (autocop armé + confirmation)
  I3  deux plafonds indépendants (par commande auto ≠ plafond config)
  I4  désarmement à chaud : plus aucun achat auto
  I5  refus des doublons (une seule réservation par annonce)
  I6  anciennes commandes auto sans total (IS NULL) → blocage prudent
"""
import asyncio
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pilote as P
from searcher import config, ingest, database

ANNONCE_OK = dict(
    url="https://www.vinted.fr/items/1001-test",
    titre="RAM DDR5 16 Go SO-DIMM",
    description="Fonctionne parfaitement, testée",
    disponible=True,
    prix="45.00",
    vendeur="alice_fiable",
    note_vendeur=4.9,
    avis_vendeur=80,
    nb_avis=80,
    nb_ventes=120,
    anciennete_jours=800,
)


def importer(root, cfg, prix="45.00", url=None, titre=None, go=None):
    d = dict(ANNONCE_OK, prix=prix)
    if url:
        d["url"] = url
    if titre:
        d["titre"] = titre
    ingest(root, d, cfg)
    canonique = searcher_canonical(d["url"])
    with database(root) as db:
        row = db.execute(
            "SELECT id,data,ts FROM events WHERE url=? ORDER BY id DESC LIMIT 1",
            (canonique,),
        ).fetchone()
    assert row, "annonce non ingérée"
    data = json.loads(row[1])
    return dict(data, id=row[0], ts=row[2])


def searcher_canonical(url):
    import re

    m = re.fullmatch(
        r"https://(?:www\.)?vinted\.fr/items/([1-9][0-9]{0,17})(?:-[\w%-]+)?/?(?:[?#].*)?",
        str(url),
    )
    return "https://www.vinted.fr/items/" + m.group(1)


class Integration(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def _armer(self, plafond=None, budget=70.0):
        etat = {
            "arme": True,
            "confirme": True,
            "budget_euros": budget,
            "regles": [P.analyser_reference("ddr5 ram 16go en dessous de 70€")],
        }
        if plafond:
            etat["plafond_euros"] = plafond
        P.sauvegarder(self.root, etat)
        return etat

    def _moteur(self, **cfg_over):
        import achat as A

        return A.Achat(self.root, dict(config(), **cfg_over), None)

    async def test_I1_selection_manuelle_sans_armement(self):
        """Sans armement : notify/exécution manuelle fonctionnent, l'auto ne part pas."""
        import achat as A

        cfg = config()
        x = importer(self.root, cfg)
        eng = self._moteur()
        self.assertTrue(eng.valid(x))
        etat = P.charger(self.root)
        self.assertFalse(etat.get("arme"))
        # executer_autocop sans armement ne doit rien faire
        self.assertIsNone(await eng.executer_autocop(x, etat=etat, panneaux=object()))

    async def test_I2_declenchement_auto(self):
        """Armé + confirmé + panneaux : executer_autocop traverse jusqu'au mode dry_run."""
        import achat as A

        cfg = config()
        x = importer(self.root, cfg)
        eng = self._moteur(dry_run=True)
        etat = self._armer()

        class Panneaux:
            def valide(self):
                return True

        # dry_run courts-circuite avant Vinted mais après les gates du pilote
        res = await eng.executer_autocop(x, etat=etat, panneaux=Panneaux())
        self.assertEqual(res, "Simulation uniquement. Stock enregistré pour 45.00 € livré. Aucun paiement.")
        # le mode auto a bien traversé les gates : ordre NON enregistré en dry_run
        with database(self.root) as db:
            n = db.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        self.assertEqual(n, 0)

    async def test_I3_plafonds_independants(self):
        """plafond par commande auto (etat) ≠ plafond config ; deux bornes cumulatives."""
        import achat as A

        # config.toml plafond = 50 € ; pilote plafond par commande = 200 €
        self._armer(plafond="200.00", budget=70.0)
        eng = self._moteur()
        eng.mode_auto = True  # simule un parcours auto en cours
        self.assertEqual(eng.plafond_actuel(), 20000)  # auto : 200 €
        self.assertEqual(
            cents := __import__("searcher").cents(eng.cfg["plafond_euros"]),
            5000,
        )  # config inchangée : 50 €
        # budget quotidien indépendant : min(200 €, 70 €) = 70 €
        self.assertEqual(eng.budget_autocop_disponible(), 7000)
        # désarmé → 0
        P.sauvegarder(self.root, {"arme": False, "confirme": False, "budget_euros": 70.0, "regles": []})
        self.assertEqual(eng.budget_autocop_disponible(), 0)

    async def test_I4_desarmement_a_chaud(self):
        """Désarmer pendant la session stoppe le prochain déclenchement auto."""
        import achat as A

        cfg = config()
        x = importer(self.root, cfg)
        eng = self._moteur()
        etat = self._armer()
        self.assertIsNotNone(await eng.executer_autocop(x, etat=etat, panneaux=object()))
        # désarmement
        etat["arme"] = False
        etat["confirme"] = False
        P.sauvegarder(self.root, etat)
        self.assertIsNone(await eng.executer_autocop(x, etat=etat, panneaux=object()))

    async def test_I5_refus_doublons(self):
        """Une annonce déjà commandée ne peut être réservée deux fois."""
        import achat as A

        self._armer()
        cfg = config()
        x = importer(self.root, cfg)
        item = dict(x, url=x["url"])
        self.assertTrue(A.latest(self.root, item, reserve=True, total_centimes=4500, auto=True))
        self.assertFalse(A.latest(self.root, item, reserve=True, total_centimes=4500, auto=True))

    async def test_I6_anciennes_commandes_inconnues(self):
        """Une commande auto du jour sans total connu → budget indisponible (None)."""
        import achat as A

        t = time.time()
        with database(self.root) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS orders(url TEXT PRIMARY KEY, version INTEGER, ts REAL, total_centimes INTEGER, auto INTEGER)"
            )
            db.execute(
                "INSERT INTO orders(url,version,ts,total_centimes,auto) VALUES('u',1,?,NULL,1)",
                (t,),
            )
        eng = self._moteur()
        self.assertIsNone(eng.budget_autocop_disponible())


if __name__ == "__main__":
    unittest.main(verbosity=2)
