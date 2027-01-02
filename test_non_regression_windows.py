"""Un test par bug trouvé pendant la QA Windows / Discord (simulation, hors ligne)."""
import asyncio
import json
import logging
import multiprocessing as mp
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import achat
import assistant_ram
import pilote
import reglages
import salon_reglages as sr
import salons_pilote
import scraper_vinted
import searcher
import vinted_searcher as vs
from discord_achat import attendre_tableau, fermer_tableau, notify
from fichiers import ecrire_json, lire_json

ICI = Path(__file__).resolve().parent
RAM = dict(
    url="https://www.vinted.fr/items/42",
    titre="RAM DDR5 16 Go",
    description="Fonctionne parfaitement",
    disponible=True,
    prix="40.00",
)
LECTEUR = """
import sys, threading
sys.path.insert(0, sys.argv[1])
import reglages
fini = threading.Event()
threading.Thread(target=lambda: (sys.stdin.read(), fini.set()), daemon=True).start()
print("pret", flush=True)
lus = perdus = 0
while not fini.is_set():
    lus += 1
    perdus += not reglages.lire_overlay(sys.argv[2])
print(lus > 0, perdus)
"""


def interaction():
    return NS(
        user=NS(id=1, send=AsyncMock()), channel_id=21, guild=NS(id=1),
        response=NS(is_done=lambda: False, send_message=AsyncMock(), defer=AsyncMock(),
                    send_modal=AsyncMock(), edit_message=AsyncMock()),
        followup=NS(send=AsyncMock()),
    )


def reponse(i):
    return i.response.send_message.call_args.kwargs["content"]


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.fichier = self.root / "reglages.json"
        p = patch.object(reglages, "FICHIER", self.fichier)
        p.start()
        self.addCleanup(p.stop)

    def salon(self, cfg=None):
        return sr.SalonReglages(
            self.root, 1, cfg or searcher.config(), NS(id=21, send=AsyncMock()), lambda *_: True
        )


class Reglages(Base):
    def test_identite_du_proprietaire_conservee(self):
        """Le panneau remettait proprietaire_id à 0 : Lancer-Autobuy s'arrêtait au démarrage."""
        cfg = dict(searcher.config(), proprietaire_id=11, mp_id=22)
        self.salon(cfg).texte()
        self.assertEqual((cfg["proprietaire_id"], cfg["mp_id"]), (11, 22))

    def test_plafonds_incoherents_repondus(self):
        reglages.enregistrer({"plafond_euros": "30", "plafond_livre_euros": "40"})
        i = interaction()
        asyncio.run(self.salon().proposer(i, {"plafond_euros": "45"}))
        self.assertIn("plafond livré doit couvrir", reponse(i))
        self.assertEqual(searcher.config()["plafond_euros"], "30.00")

    def test_reponse_avant_les_appels_lents(self):
        ordre = []
        i = interaction()
        i.response.defer.side_effect = lambda **_: ordre.append("accusé")
        salon = self.salon()
        salon.actualiser = AsyncMock(side_effect=lambda: ordre.append("panneau"))
        i.response.send_message.side_effect = lambda **_: ordre.append("réponse")
        asyncio.run(salon.proposer(i, {"format_ram": "dimm"}))
        self.assertEqual(ordre, ["accusé", "réponse", "panneau"])

    def test_statut_et_modale_sous_les_limites_discord(self):
        reglages.enregistrer({"mots_exclus": [f"{n:02d} " + "mot long " * 4 for n in range(40)]})
        for _ in range(5):
            reglages.noter_alerte(self.root, "URGENT · 3DS " + "x" * 300)
        salon = self.salon()
        self.assertLess(len("Confirmation privée requise sous 60 secondes.\n" + salon.texte()), 1700)
        champ = sr.SaisieFiltre(salon).exclus
        self.assertLessEqual(len(champ.default), champ.max_length)
        self.assertLessEqual(champ.max_length, 4000)

    def test_fichier_abime_refuse(self):
        """Avant : config.toml reprenait la main sans rien dire (plafond, simulation)."""
        self.fichier.write_text('{"plafond_euros": "20.00", "pla', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "reglages.json illisible"):
            searcher.config()
        dernier = dict(searcher._PRODUCTEUR, plafond_euros="20.00")
        self.assertEqual(searcher.cfg_live(dernier)["plafond_euros"], "20.00")
        i = interaction()
        asyncio.run(self.salon(dict(plafond_euros="20.00")).proposer(i, {"format_ram": "dimm"}))
        self.assertIn("illisible", reponse(i))

    def test_ecriture_pendant_une_lecture(self):
        """Sous Windows, un enregistrement sur deux échouait pendant que le Searcher lisait."""
        reglages.enregistrer({"plafond_euros": "20", "plafond_livre_euros": "25"})
        lecteur = subprocess.Popen(
            [sys.executable, "-c", LECTEUR, str(ICI), str(self.fichier)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        )
        self.addCleanup(lecteur.kill)
        self.assertEqual(lecteur.stdout.readline().strip(), "pret")
        # Un nombre d'écritures fixe, pas une durée : un PC lent en fait autant.
        for n in range(150):
            reglages.enregistrer({"plafond_euros": str(20 + n % 5)})
            time.sleep(0.005)
        self.assertEqual(lecteur.communicate(timeout=60)[0].split(), ["True", "0"])

    def test_ecriture_abandonnee_proprement(self):
        i = interaction()
        with patch("reglages.ecrire_json", side_effect=PermissionError):
            asyncio.run(self.salon().proposer(i, {"format_ram": "dimm"}))
        self.assertIn("verrouillé", reponse(i))

    def test_budget_affiche_est_celui_applique(self):
        pilote.sauvegarder(self.root, dict(pilote.charger(self.root), budget_euros=300.0))
        texte = reglages.resume(self.root, searcher.config())
        self.assertIn("300.00 € / 300.00 €", texte)

    def test_budget_de_depart_vient_de_la_config(self):
        pilote.amorcer(self.root, dict(budget_jour="20.00"))
        self.assertEqual(pilote.budget_centimes(pilote.charger(self.root)), 2000)
        pilote.amorcer(self.root, dict(budget_jour="35.00"))
        self.assertEqual(pilote.budget_centimes(pilote.charger(self.root)), 2000)

    def test_changer_une_limite_suspend_le_pilote(self):
        for proposition in ({"budget_jour": "4000"}, {"plafond_livre_euros": "49"},):
            with self.subTest(proposition=proposition):
                reglages.enregistrer({"plafond_euros": "40"})
                pilote.sauvegarder(self.root, dict(arme=True, confirme=True, budget_euros=50.0, regles=[]))
                asyncio.run(self.salon().proposer(interaction(), proposition))
                etat = pilote.charger(self.root)
                self.assertFalse(etat["arme"] or etat["confirme"])

    def test_stop_distinct_de_pause(self):
        (self.root / "STOP").touch()
        self.assertIn("STOP", reglages.resume(self.root, searcher.config()))

    def test_plafond_du_pilote_par_defaut(self):
        cfg = dict(searcher.config(), plafond_euros="30.00", plafond_livre_euros="45.00")
        p = salons_pilote.Panneaux(self.root, 1, cfg, None, None)
        self.assertIn("45.00 €", p.resume(pilote.charger(self.root)))


class Lanceurs(unittest.TestCase):
    def test_lanceurs_crlf_et_dossier(self):
        for bat in ICI.glob("*.bat"):
            with self.subTest(bat=bat.name):
                brut = bat.read_bytes()
                self.assertEqual(brut.count(b"\n"), brut.count(b"\r\n"))
                self.assertIn(b'cd /d "%~dp0" || exit /b 1', brut)

    @unittest.skipUnless(os.name == "nt", "cmd.exe")
    def test_arret_quel_que_soit_le_mode(self):
        """Arreter-Panneaux visait le mode actuel, pas celui du service lancé."""
        with tempfile.TemporaryDirectory(prefix="Dossier été & co ") as d:
            for nom, marque in (("Arreter-Panneaux.bat", "STOP_PANNEAUX"), ("Urgence.bat", "STOP")):
                copie = Path(d) / nom
                copie.write_bytes((ICI / nom).read_bytes())
                for mode in ("simulation", "local"):
                    (Path(d) / mode).mkdir(exist_ok=True)
                subprocess.run([str(copie)], check=True, cwd=tempfile.gettempdir(), timeout=20)
                for mode in ("simulation", "local"):
                    self.assertTrue((Path(d) / mode / marque).is_file(), (nom, mode))


def tableau_lent(root, cfg, pret):
    """Un PC chargé : le tableau n'est prêt qu'après plusieurs secondes."""
    time.sleep(cfg["lenteur"])
    assistant_ram.serve(root, cfg, False, pret)


class Tableau(Base):
    def lancer(self, lenteur=0.0, port=0):
        cfg = dict(searcher.config(), port=port, lenteur=lenteur)
        pret = mp.Event()
        p = mp.Process(target=tableau_lent, args=(self.root, cfg, pret))
        p.start()
        self.addCleanup(p.terminate)
        return p, pret

    def importe_encore(self):
        """Un Searcher orphelin traiterait toujours les fichiers déposés."""
        entree = self.root / "entree"
        entree.mkdir(exist_ok=True)
        (self.root / "STOP").unlink(missing_ok=True)
        (entree / "apres.json").write_text(json.dumps(RAM), encoding="utf-8")
        fin = time.monotonic() + 3
        while time.monotonic() < fin:
            if not (entree / "apres.json").exists():
                (self.root / "STOP").touch()
                return True
            time.sleep(0.05)
        return False

    def test_demarrage_lent_accepte(self):
        """Au-delà de 8 s, le bot s'arrêtait en accusant le port."""
        p, pret = self.lancer(lenteur=9)
        self.assertTrue(attendre_tableau(p, pret))
        fermer_tableau(p, pret, self.root / "STOP")
        self.assertFalse(p.is_alive())
        self.assertFalse(self.importe_encore())

    def test_port_occupe_signale_vite(self):
        with assistant_ram.Serveur(("127.0.0.1", 0), assistant_ram.Handler) as occupe:
            p, pret = self.lancer(port=occupe.server_port)
            debut = time.monotonic()
            self.assertFalse(attendre_tableau(p, pret))
            self.assertLess(time.monotonic() - debut, 40)
            self.assertFalse(p.is_alive())

    def test_abandon_sans_searcher_orphelin(self):
        """Prêt seulement pendant la fermeture : le tableau était tué, pas son Searcher."""
        p, pret = self.lancer(lenteur=3)
        self.assertFalse(attendre_tableau(p, pret, delai=0.5))
        fermer_tableau(p, pret, self.root / "STOP", delai=60)
        self.assertFalse(p.is_alive())
        self.assertFalse(self.importe_encore())


class Moteur(Base):
    def test_montant_autorise_annonce(self):
        """Le bouton promettait le plafond article alors que le moteur paie jusqu'au plafond livré."""
        cfg = dict(searcher.config(), dry_run=False, plafond_euros="40.00",
                   plafond_livre_euros="48.00", proprietaire_id=1)
        x = dict(searcher.analyse(RAM, cfg), id=1, ts=time.time())
        canal = NS(send=AsyncMock(return_value=NS(id=5)))
        asyncio.run(notify(canal, achat.Achat(self.root, cfg), x))
        embed = canal.send.call_args.kwargs["embed"]
        self.assertIn("48.00 € livré", embed.description)
        self.assertIn("format non précisé", embed.title)
        x = dict(RAM, id=1, port="5", protection="2", total="47")
        searcher.ingest(self.root, RAM, cfg)
        self.assertTrue(assistant_ram.check(self.root, cfg, x)["ok"])

    def test_journal_accepte_les_fleches(self):
        self.assertEqual(searcher.JOURNAL["encoding"], "utf-8")
        h = logging.FileHandler(self.root / "essai.log", encoding=searcher.JOURNAL["encoding"])
        try:
            h.handleError = lambda _: self.fail("ligne perdue")
            h.emit(logging.makeLogRecord(dict(msg="import → ping")))
        finally:
            h.close()

    def test_un_seul_tableau_par_port(self):
        with assistant_ram.Serveur(("127.0.0.1", 0), assistant_ram.Handler) as a:
            with self.assertRaises(OSError):
                assistant_ram.Serveur(("127.0.0.1", a.server_port), assistant_ram.Handler).server_close()

    def test_cle_manquante_ne_stoppe_pas_la_veille(self):
        texte = (ICI / "config.toml").read_text(encoding="utf-8")
        for avant, apres in (("capacites", "capacite"), ("intervalle_ms = 100", 'intervalle_ms = "x"')):
            with self.subTest(apres=apres):
                (self.root / "config.toml").write_text(texte.replace(avant, apres), encoding="utf-8")
                with patch.object(searcher, "ROOT", self.root):
                    self.assertEqual(searcher.cfg_live(dict(port=1)), dict(port=1))

    def test_fichier_verrouille_ne_bloque_pas_les_suivants(self):
        entree = self.root / "entree"
        (entree / "0.json").mkdir(parents=True)  # PermissionError, comme un fichier verrouillé
        (entree / "1.json").write_text(json.dumps(RAM), encoding="utf-8")
        with self.assertLogs(level="WARNING") as journal:
            searcher.scan(self.root, searcher.config())
            searcher.scan(self.root, searcher.config())
        self.assertTrue((entree / "1.traite").exists())
        self.assertEqual(len(journal.output), 1)

    def test_annonces_saines_gardees(self):
        cfg = searcher.config()
        for description in ("Idéal montage vidéo", "Barrette non ECC", "Non-ECC, testée"):
            with self.subTest(description=description):
                self.assertEqual(searcher.analyse(dict(RAM, description=description), cfg)["motif"], "")
        for description in ("Boîte vide", "Boîtes vides", "Mémoire ECC"):
            with self.subTest(description=description):
                self.assertTrue(searcher.analyse(dict(RAM, description=description), cfg)["motif"])


class ProducteurVinted(Base):
    CATALOGUE = [dict(id=str(n), url=f"https://www.vinted.fr/items/{n}", titre="t", prix="4",
                      description="") for n in range(1, 7)]

    def passe(self, fiche, arret=None):
        with (
            patch.object(vs, "lire_catalogue_page", lambda *_, **__: self.CATALOGUE),
            patch.object(vs, "lire_fiche_page", fiche),
            patch.object(vs.time, "sleep", lambda _: None),
        ):
            return vs.produire_une_fois(self.root, dict(intervalle_recherche_s=0), None, arret=arret)

    def test_arret_immediat(self):
        """Pause, STOP ou retour au mode dossier laissaient finir toute la page de résultats."""
        for geste in ("PAUSE", "STOP", "source"):
            with self.subTest(geste=geste):
                lues, arret = [], threading.Event()
                (self.root / "ram.sqlite").unlink(missing_ok=True)

                def fiche(page, url):
                    lues.append(url)
                    arret.set() if geste == "source" else (self.root / geste).touch()
                    return RAM

                self.passe(fiche, arret)
                self.assertEqual(len(lues), 1)
                (self.root / geste).unlink(missing_ok=True)

    def test_vus_gardes_apres_un_blocage(self):
        def fiche(page, url):
            if url.endswith("/3"):
                raise vs.BlocageVinted("403")
            return RAM

        with self.assertRaises(vs.BlocageVinted):
            self.passe(fiche)
        self.assertEqual(vs._deja_vus(self.root), {"1", "2"})

    def test_attente_apres_refus_conservee(self):
        """Pause puis Reprendre relançait aussitôt une lecture malgré le refus de Vinted."""
        arret = threading.Event()
        (self.root / scraper_vinted.FICHIER_ETAT).write_text(
            json.dumps(dict(reprise_ts=time.time() + 60)), encoding="utf-8")
        vinted = dict(searcher.config(), source_annonces="vinted")
        with (
            patch.object(vs, "_ouvrir_contexte") as ouvrir,
            patch.object(scraper_vinted, "config", lambda: vinted),
        ):
            t = threading.Thread(target=scraper_vinted.boucle_sync, args=(self.root, vinted, arret))
            t.start()
            time.sleep(0.2)
            arret.set()
            t.join(3)
        self.assertFalse(t.is_alive())
        ouvrir.assert_not_called()

    def test_un_seul_producteur(self):
        lances, fermeture = [], threading.Event()

        def boucle(root, cfg, arret):
            lances.append(1)
            arret.wait(5)
            fermeture.wait(5)

        vinted = dict(searcher.config(), source_annonces="vinted")
        dossier = dict(vinted, source_annonces="dossier")
        with patch("scraper_vinted.boucle_sync", boucle):
            departs = [threading.Thread(target=searcher.assurer_producteur, args=(self.root, vinted))
                       for _ in range(8)]
            for t in departs:
                t.start()
            for t in departs:
                t.join()
            premier = searcher._PRODUCTEUR["thread"]
            searcher.assurer_producteur(self.root, dossier)
            # L'ancien ferme encore son navigateur : pas de second producteur.
            self.assertIsNone(searcher.assurer_producteur(self.root, vinted))
            self.assertEqual(len(lances), 1)
            fermeture.set()
            premier.join(5)
            self.assertIsNotNone(searcher.assurer_producteur(self.root, vinted))
            searcher.arreter_producteur(self.root, vinted)
            self.assertEqual(len(lances), 2)
            self.assertIsNone(searcher.assurer_producteur(self.root, dossier))

    def test_profil_distinct_du_moteur(self):
        import edge_projet

        self.assertNotEqual(vs.profil_navigateur(), Path(edge_projet.PROFIL))


class Fichiers(Base):
    def test_aller_retour(self):
        f = self.root / "a.json"
        ecrire_json(f, {"é": 1})
        self.assertEqual(lire_json(f), {"é": 1})
        self.assertEqual([p.name for p in self.root.iterdir()], ["a.json"])


class NettoyageDesTests(unittest.TestCase):
    def test_base_encore_lue_a_la_fin_d_un_test(self):
        d = tempfile.TemporaryDirectory()
        f = open(Path(d.name) / "ram.sqlite", "w")
        minuteur = threading.Timer(0.7, f.close)
        minuteur.start()
        self.addCleanup(minuteur.join)
        d.cleanup()
        self.assertFalse(Path(d.name).exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
