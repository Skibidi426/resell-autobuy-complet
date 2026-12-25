"""Démarrage réel sous Windows : lanceurs .bat, verrou, santé, état GitHub, notice.

Les .bat ne tournent que dans une copie temporaire, avec de faux programmes qui
notent leurs arguments : aucun bot, aucun Discord, aucun achat.
"""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import venv
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import etat_ci
import fichiers
import watchdog_resell as W

RACINE = Path(__file__).resolve().parents[1]
WINDOWS = sys.platform == "win32"
# Lanceur -> programme lancé et options attendues.
LANCEURS = {
    "Lancer-Panneaux.bat": ("service_panneaux.py", []),
    "Connecter-Discord.bat": ("connecter.py", []),
    "Configurer-Discord.bat": ("latence.py", ["--saisie"]),
    "Tester.bat": ("pytest.py", []),
}
PLANTAGE = -1073741819  # 0xC0000005 : Windows a coupé Python, le code est négatif
FAUX_PROGRAMME = """
import json, os, sys
from pathlib import Path
Path(sys.argv[0]).with_suffix(".json").write_text(json.dumps(
    dict(args=sys.argv[1:], dossier=os.getcwd(), prefixe=sys.prefix, utf8=sys.flags.utf8_mode)))
os._exit(int(Path("code.txt").read_text()))
"""


class TexteDesLanceurs(unittest.TestCase):
    """Contrôles sans Windows : ils tournent aussi sur la CI Linux."""

    def lire(self, nom):
        return (RACINE / nom).read_bytes()

    def test_lisibles_par_cmd(self):
        for nom in (*LANCEURS, "Arreter-Panneaux.bat"):
            with self.subTest(bat=nom):
                brut = self.lire(nom)
                self.assertEqual(brut.count(b"\n"), brut.count(b"\r\n"))
                self.assertTrue(brut.endswith(b"\r\n"))
                # cmd.exe lit le fichier dans la page de code du PC : un accent y serait déformé.
                self.assertTrue(brut.isascii())
                self.assertEqual(brut.count(b"%~dp0"), brut.count(b'"%~dp0"'))
                self.assertIn(b'cd /d "%~dp0"', brut)

    def test_python_du_projet_et_code_de_sortie(self):
        for nom, (programme, options) in LANCEURS.items():
            with self.subTest(bat=nom):
                texte = self.lire(nom).decode()
                self.assertIn('if exist ".venv\\Scripts\\python.exe" set "PY=.venv\\Scripts\\python.exe"', texte)
                self.assertEqual(texte.count("%PY%"), texte.count('"%PY%"'))
                self.assertIn(" ".join(["-m pytest %*" if programme == "pytest.py" else programme, *options]), texte)
                self.assertTrue(texte.rstrip().endswith("exit /b %CODE%"))
                # Vrai seulement pour un code positif : un plantage de Python passait pour un succès.
                self.assertNotIn("if errorlevel", texte)

    def test_rien_d_arrete_par_nom_ni_installe(self):
        for nom in (*LANCEURS, "Arreter-Panneaux.bat"):
            with self.subTest(bat=nom):
                self.assertNotRegex(self.lire(nom).decode().lower(), r"taskkill|schtasks|\breg\b|startup")

    def test_fins_de_ligne_garanties_par_git(self):
        self.assertIn("/*.bat text eol=crlf", (RACINE / ".gitattributes").read_text(encoding="utf-8"))


@unittest.skipUnless(WINDOWS, "cmd.exe")
class LanceursReels(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Le texte de `pause` dépend de la langue de Windows.
        cls.pause = subprocess.run(["cmd", "/c", "pause"], stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, timeout=60).stdout.strip()
        cls.systeme = os.path.join(os.environ["SystemRoot"], "System32")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="Dossier été (1) & co ", ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dossier = Path(tmp.name).resolve()
        for nom, (programme, _) in LANCEURS.items():
            shutil.copy(RACINE / nom, self.dossier)
            (self.dossier / programme).write_text(FAUX_PROGRAMME, encoding="utf-8")
        shutil.copy(RACINE / "Arreter-Panneaux.bat", self.dossier)

    def lancer(self, nom, *args, chemin=None):
        """Depuis un autre dossier, sans clavier : `pause` rend la main tout de suite."""
        chemin = chemin if chemin is not None else f"{Path(sys.executable).parent};{self.systeme}"
        return subprocess.run([str(self.dossier / nom), *args], cwd=tempfile.gettempdir(), timeout=300,
                              env=dict(os.environ, PATH=chemin), stdin=subprocess.DEVNULL, capture_output=True)

    def tous(self, **options):
        with ThreadPoolExecutor(4) as fils:
            return dict(zip(LANCEURS, fils.map(lambda nom: self.lancer(nom, **options), LANCEURS)))

    def note(self, nom):
        return json.loads((self.dossier / LANCEURS[nom][0]).with_suffix(".json").read_text())

    def test_succes(self):
        (self.dossier / "code.txt").write_text("0")
        for nom, r in self.tous().items():
            with self.subTest(bat=nom):
                note = self.note(nom)
                self.assertEqual((r.returncode, note["args"], note["utf8"]), (0, LANCEURS[nom][1], 1))
                self.assertEqual(Path(note["dossier"]), self.dossier)
                # Un service qui finit bien ferme sa fenêtre ; une saisie ou des tests se relisent.
                self.assertEqual(self.pause in r.stdout, nom in ("Configurer-Discord.bat", "Tester.bat"))

    def test_plantage_lisible_et_code_transmis(self):
        """Avant : fenêtre refermée aussitôt, code 0, et « Tests OK » sur un plantage de Python."""
        (self.dossier / "code.txt").write_text(str(PLANTAGE))
        for nom, r in self.tous().items():
            with self.subTest(bat=nom):
                self.assertEqual(r.returncode & 0xFFFFFFFF, PLANTAGE & 0xFFFFFFFF)
                self.assertIn(self.pause, r.stdout)
                self.assertIn(str(PLANTAGE).encode(), r.stdout)
                self.assertNotIn(b"Tests OK", r.stdout)
                self.assertNotIn(b"Python 3.11", r.stdout)

    def test_python_absent(self):
        for nom, r in self.tous(chemin=self.systeme).items():
            with self.subTest(bat=nom):
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(b"Python 3.11 ou plus est introuvable", r.stdout)
                self.assertIn(self.pause, r.stdout)

    def test_venv_du_projet_et_module_manquant(self):
        """Python existe seulement dans `.venv`, qui est vide : la commande affichée doit le viser."""
        venv.create(self.dossier / ".venv", with_pip=False)
        (self.dossier / "code.txt").write_text("3")
        for nom, r in self.tous(chemin=self.systeme).items():
            with self.subTest(bat=nom):
                self.assertEqual(r.returncode, 3)
                self.assertEqual(Path(self.note(nom)["prefixe"]), self.dossier / ".venv")
                self.assertNotIn(b"Python 3.11", r.stdout)
                self.assertIn(rb'".venv\Scripts\python.exe" -m pip install -r requirements.txt', r.stdout)

    def test_options_transmises_a_pytest(self):
        """LIRE-MOI conseille `-k "not edge"` : Tester.bat l'ignorait."""
        (self.dossier / "code.txt").write_text("0")
        self.assertEqual(self.lancer("Tester.bat", "-k", "not edge").returncode, 0)
        self.assertEqual(self.note("Tester.bat")["args"], ["-k", "not edge"])

    def test_arret_impossible_signale(self):
        """Avant : l'erreur sur le premier dossier était oubliée dès que le second passait."""
        for mode in ("simulation", "local"):
            (self.dossier / mode).mkdir()
        self.assertEqual(self.lancer("Arreter-Panneaux.bat").returncode, 0)
        marque = self.dossier / "simulation" / "STOP_PANNEAUX"
        marque.unlink()
        marque.mkdir()  # même refus qu'un fichier protégé
        (self.dossier / "local" / "STOP_PANNEAUX").unlink()
        r = self.lancer("Arreter-Panneaux.bat")
        self.assertEqual(r.returncode, 1)
        self.assertIn(self.pause, r.stdout)
        self.assertIn(b"STOP_PANNEAUX", r.stdout)
        self.assertTrue((self.dossier / "local" / "STOP_PANNEAUX").is_file())


class VerrouApresCoupure(unittest.TestCase):
    def test_programme_tue_ne_bloque_pas_la_relance(self):
        """Le verrou est tenu par le système, pas par un numéro de processus écrit dans un fichier."""
        import session_discord

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            code = ("import sys; from pathlib import Path; import session_discord as s; s.ROOT = Path(sys.argv[1]);"
                    "f = s.reserver(s.ROOT); print('tenu', flush=True); sys.stdin.read()")
            p = subprocess.Popen([sys.executable, "-c", code, d], cwd=RACINE, text=True,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            self.addCleanup(p.stdout.close)
            self.addCleanup(p.stdin.close)
            self.addCleanup(p.kill)
            self.assertEqual(p.stdout.readline().strip(), "tenu")
            with patch.object(session_discord, "ROOT", Path(d)):
                with self.assertRaisesRegex(SystemExit, "déjà actif"):
                    session_discord.reserver(Path(d))
                p.kill()  # coupure : aucun nettoyage
                p.wait(30)
                self.assertTrue((Path(d) / "discord.lock").exists())
                fin = time.monotonic() + 10
                while True:
                    try:
                        session_discord.reserver(Path(d)).close()
                        break
                    except SystemExit:  # Windows libère le verrou juste après la fin
                        if time.monotonic() > fin:
                            raise
                        time.sleep(0.05)


class Sante(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.fichier = self.root / W.FICHIER
        p = patch.object(fichiers, "ESSAIS", 2)  # n'attend pas une seconde par lecture refusée
        p.start()
        self.addCleanup(p.stop)

    def tout_appeler(self):
        W.demarrer(self.root)
        W.noter_scan(self.root, latence_ms=12)
        W.noter_detection(self.root, latence_ms=8)
        W.noter_erreur(self.root, detail="x")
        W.noter_alerte(self.root, type_="captcha")
        W.noter_redemarrage(self.root)
        return W.snapshot(self.root)

    def test_fichier_absent_vide_ou_abime(self):
        """Un seul champ à `null` faisait échouer chaque note, donc le fichier ne guérissait jamais."""
        contenus = [None, b"", b"{", b"\x00" * 64, b"\xff\xfe", b"[]", b"null", b"[" * 100_000]
        contenus += [json.dumps(x).encode() for x in (
            dict(watchdog=None), dict(watchdog=[]), dict(watchdog=dict(scans="x", erreurs=None)),
            dict(alertes=3), dict(alertes=dict(captcha="deux")), dict(latences_detection_ms=[None, "x", 5]),
            dict(latences_detection_ms=7), dict(demarre_a="hier"), dict(demarre_a=float("nan")),
            dict(erreurs_consecutives="x"), dict(erreurs_consecutives=10**400), dict(dernieres_alertes=[None, 4]),
        )]
        for contenu in contenus:
            with self.subTest(contenu=(contenu or b"absent")[:60]):
                self.fichier.unlink(missing_ok=True)
                if contenu is not None:
                    self.fichier.write_bytes(contenu)
                W.snapshot(self.root)
                etat = self.tout_appeler()
                self.assertEqual((etat["watchdog"]["scans"], etat["alertes"]["captcha"]), (1, 1))
                self.assertEqual(json.loads(self.fichier.read_text("utf-8"))["erreurs_consecutives"], 2)

    def test_champs_valides_gardes(self):
        self.fichier.write_text(json.dumps(dict(
            watchdog=dict(scans=41, erreurs=None), alertes={"3ds": 2}, dernier_erreur="x")), "utf-8")
        W.noter_scan(self.root)
        etat = W.snapshot(self.root)
        self.assertEqual((etat["watchdog"]["scans"], etat["alertes"]["3ds"], etat["dernier_erreur"]), (42, 2, "x"))

    def test_fichier_verrouille_ni_plantage_ni_remise_a_zero(self):
        """Illisible un instant, puis libre : les compteurs repartaient de zéro."""
        W.noter_alerte(self.root, type_="3ds")
        avant = self.fichier.read_bytes()
        with patch.object(W, "lire_json", side_effect=PermissionError):
            etat = self.tout_appeler()
        self.assertEqual(self.fichier.read_bytes(), avant)
        self.assertNotIn("_verrouille", etat)
        with patch.object(W, "ecrire_json", side_effect=PermissionError):
            self.tout_appeler()
        self.assertEqual(W.snapshot(self.root)["alertes"]["3ds"], 1)

    @unittest.skipUnless(WINDOWS, "verrou de fichier Windows")
    def test_vrai_verrou_windows(self):
        import msvcrt

        W.noter_alerte(self.root, type_="3ds")
        with self.fichier.open("r+b") as f:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            self.tout_appeler()
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        self.assertEqual(self.tout_appeler()["alertes"], {"captcha": 1, "3ds": 1, "expiration_session": 0})

    def test_coupure_pendant_la_premiere_ecriture(self):
        """Seul le `.tmp` a survécu au redémarrage : la santé repart, sans rester bloquée."""
        self.fichier.with_name(self.fichier.name + ".tmp").write_bytes(b"{")
        self.assertEqual(self.tout_appeler()["watchdog"]["scans"], 1)
        self.assertTrue(self.fichier.is_file())

    def test_duree_repart_apres_un_redemarrage(self):
        """La durée affichée comptait depuis le tout premier lancement, PC éteint compris."""
        maintenant = time.time()
        for ancien in (maintenant - 3 * 86400, maintenant + 3 * 86400):
            with self.subTest(ancien=ancien), patch.dict(W._PROCESSUS, demarre_a=maintenant - 60):
                self.fichier.write_text(json.dumps(dict(demarre_a=ancien)), "utf-8")
                self.assertTrue(60 <= W.demarrer(self.root)["uptime_s"] < 600)
        # Tableau puis Searcher : deux programmes d'un même lancement ne se contredisent pas.
        for depart in (maintenant - 60, maintenant - 57, maintenant - 60):
            with patch.dict(W._PROCESSUS, demarre_a=depart):
                etat = W.demarrer(self.root)
        self.assertEqual(etat["demarre_a"], maintenant - 57)

    def test_delai_borne(self):
        self.assertEqual([W.delai_redemarrage(n) for n in (0, 3, 20, 5000)], [2.0, 16.0, 300.0, 300.0])

    def test_ne_lance_rien_et_respecte_stop_et_pause(self):
        for nom in ("STOP", "PAUSE"):
            (self.root / nom).touch()
        with patch("subprocess.Popen", side_effect=AssertionError("programme lancé")):
            self.tout_appeler()
        self.assertTrue((self.root / "STOP").exists() and (self.root / "PAUSE").exists())
        arbre = ast.parse(Path(W.__file__).read_text(encoding="utf-8"))
        importes = {a.name for n in ast.walk(arbre) if isinstance(n, ast.Import) for a in n.names}
        importes |= {n.module for n in ast.walk(arbre) if isinstance(n, ast.ImportFrom)}
        self.assertLessEqual(importes, {"__future__", "os", "time", "pathlib", "fichiers", "searcher", "crm"})


class EtatGitHub(unittest.TestCase):
    ROUGE = dict(etat="rouge", en_cours=False, url="", date="", verifie_a=1.0)

    def actualiser(self):
        with patch.dict(etat_ci._cache, self.ROUGE, clear=True):
            etat_ci._actualiser()
            return dict(etat_ci._cache)

    def test_reponse_inattendue_garde_le_dernier_etat(self):
        """`{}` était pris pour « aucun test » et faisait disparaître l'alerte rouge."""
        for reponse in (b"", b"{}", b'""', b"null", b"[null]", b'[{"conclusion": []}]', b"<html>", b"\xff\xfe\xfa"):
            with self.subTest(reponse=reponse), patch("etat_ci.shutil.which", return_value="gh"), \
                    patch("etat_ci.subprocess.run") as run:
                run.return_value.stdout = reponse
                self.assertEqual(self.actualiser(), self.ROUGE)

    def test_sans_gh_ou_sans_reseau(self):
        with patch.dict(os.environ, PATH=""), patch("etat_ci.shutil.which", return_value=None):
            self.assertEqual(self.actualiser(), self.ROUGE)
        # Un vrai programme qui échoue comme `gh` sans réseau.
        with tempfile.TemporaryDirectory() as d:
            faux = Path(d) / ("gh.bat" if WINDOWS else "gh")
            faux.write_text("@echo error connecting to api.github.com 1>&2\r\n@exit /b 1\r\n" if WINDOWS
                            else "#!/bin/sh\necho 'error connecting to api.github.com' >&2\nexit 1\n", newline="")
            faux.chmod(0o755)
            with patch("etat_ci.shutil.which", return_value=str(faux)):
                self.assertEqual(self.actualiser(), self.ROUGE)


class Notice(unittest.TestCase):
    def setUp(self):
        self.texte = (RACINE / "LIRE-MOI.md").read_text(encoding="utf-8")

    def test_fichiers_cites_presents(self):
        cites = set(re.findall(r"[\w-]+\.(?:bat|py)\b", self.texte)) | set(re.findall(r"static/[\w-]+\.\w+", self.texte))
        self.assertGreater(len(cites), 10)
        self.assertEqual([c for c in sorted(cites) if not (RACINE / c).is_file()], [])

    def test_tous_les_lanceurs_expliques(self):
        for bat in RACINE.glob("*.bat"):
            self.assertIn(bat.name, self.texte)

    def test_passage_apres_redemarrage(self):
        passage = self.texte.split("## Après un redémarrage du PC", 1)[1].split("\n## ", 1)[0]
        for mot in ("Lancer-Panneaux.bat", "Lancer-Autobuy.bat", "discord.lock", "Pause", "/statut"):
            self.assertIn(mot, passage)


if __name__ == "__main__":
    unittest.main()
