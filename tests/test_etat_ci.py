"""Bandeau « tests de master rouges » : jamais d'attente, jamais de réseau en test."""
import os
import subprocess
import threading
import time
import unittest
from unittest.mock import patch

import etat_ci


def execution(conclusion, status="completed", url="https://github.com/a/b/actions/runs/1"):
    return dict(status=status, conclusion=conclusion, url=url, createdAt="2026-12-25T07:15:48Z")


class EtatCi(unittest.TestCase):
    def setUp(self):
        neuf = dict(etat="inconnu", en_cours=False, url="", date="", verifie_a=None)
        for p in (patch.object(etat_ci, "_essai", None), patch.dict(etat_ci._cache, neuf, clear=True),
                  patch.dict(os.environ)):
            p.start()
            self.addCleanup(p.stop)
        os.environ.pop("AUTOBUY_SANS_CI", None)

    def attendre_fil(self):
        for fil in threading.enumerate():
            if fil.name == "etat-ci":
                fil.join(5)

    def test_resume(self):
        r = etat_ci.resumer([execution("failure"), execution("success")])
        self.assertEqual((r["etat"], r["en_cours"]), ("rouge", False))
        self.assertEqual(etat_ci.resumer([execution("success"), execution("failure")])["etat"], "vert")
        self.assertEqual(etat_ci.resumer([execution("timed_out")])["etat"], "rouge")
        # En cours ou annulée : le dernier vrai résultat reste valable.
        r = etat_ci.resumer([execution("", "in_progress"), execution("cancelled"), execution("failure")])
        self.assertEqual((r["etat"], r["en_cours"]), ("rouge", True))
        self.assertEqual(etat_ci.resumer([])["etat"], "inconnu")
        self.assertEqual(etat_ci.resumer([execution("failure", url="javascript:alert(1)")])["url"], "")

    def test_reponse_sans_attendre_puis_un_seul_appel(self):
        pret, appels = threading.Event(), []

        def lent():
            appels.append(1)
            pret.wait(5)
            return [execution("failure")]

        with patch.object(etat_ci, "_interroger", lent):
            debut = time.monotonic()
            self.assertEqual(etat_ci.payload_ci()["etat"], "inconnu")
            etat_ci.payload_ci()
            self.assertLess(time.monotonic() - debut, 2)
            pret.set()
            self.attendre_fil()
            p = etat_ci.payload_ci()
        self.assertEqual((p["etat"], len(appels)), ("rouge", 1))
        self.assertIsNotNone(p["verifie_a"])

    def test_panne_garde_le_dernier_etat(self):
        etat_ci._cache.update(etat="rouge", verifie_a=1.0)
        for erreur in (OSError("gh absent"), subprocess.TimeoutExpired("gh", 20),
                       subprocess.CalledProcessError(4, "gh"), ValueError("pas du JSON")):
            with self.subTest(erreur=erreur), patch.object(etat_ci, "_interroger", side_effect=erreur):
                etat_ci._essai = None
                etat_ci.payload_ci()
                self.attendre_fil()
                self.assertEqual((etat_ci._cache["etat"], etat_ci._cache["verifie_a"]), ("rouge", 1.0))

    def test_aucun_appel_pendant_les_tests(self):
        os.environ["AUTOBUY_SANS_CI"] = "1"
        with patch.object(etat_ci, "_interroger", side_effect=AssertionError("GitHub appelé")) as appel:
            self.assertEqual(etat_ci.payload_ci()["etat"], "inconnu")
            self.attendre_fil()
        appel.assert_not_called()

    def test_gh_sans_fenetre_ni_question(self):
        with patch("etat_ci.shutil.which", return_value="gh"), patch("etat_ci.subprocess.run") as run:
            run.return_value.stdout = b"[]"
            self.assertEqual(etat_ci._interroger(), [])
        options = run.call_args.kwargs
        self.assertEqual(options["stdin"], subprocess.DEVNULL)
        self.assertEqual(options["env"]["GH_PROMPT_DISABLED"], "1")
        self.assertTrue(options["timeout"])
        with patch("etat_ci.shutil.which", return_value=None), self.assertRaises(OSError):
            etat_ci._interroger()


if __name__ == "__main__":
    unittest.main()
