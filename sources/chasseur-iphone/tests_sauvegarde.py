"""Sauvegarde et restauration, sur un faux projet dans un dossier jetable."""

import json
import logging
import os
import sqlite3
import subprocess
import tempfile
import time
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import sauvegarde


class Socle(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.WARNING)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.racine = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.ici, self.brouillons = self.racine / "chasseur-iphone", self.racine / "Brouillons"
        self.dossier = self.ici / "sauvegardes"
        for nom, contenu in {
            "bot.py": "print('é')\n",
            "service.bat": "echo ok\r\n",
            "config.toml": "token_discord = 'SECRET'",
            "atelier.html": "<p>",
            "autobuy_extension/config.js": "SECRET",
            "autobuy_extension/fond.js": "1",
            "recherche/notes.md": "é",
        }.items():
            p = self.ici / nom
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(contenu, encoding="utf-8")
        with closing(sqlite3.connect(self.ici / "donnees.db")) as db:
            db.execute("CREATE TABLE reglages (cle TEXT, valeur TEXT)")
            db.execute("CREATE TABLE suivi (modele TEXT)")
            db.execute("INSERT INTO reglages VALUES ('autobuy_sujet','SECRET'),('taux','12,3')")
            db.execute("INSERT INTO suivi VALUES ('iPhone 13')")
            db.commit()
        self.photo = self.brouillon("123", b"photo A" * 1000)
        self.brouillon("456", b"photo A" * 1000, b"photo B" * 1000)
        for nom, valeur in {"ICI": self.ici, "DOSSIER": self.dossier, "BROUILLONS": self.brouillons, "MARGE": 0}.items():
            self.enterContext(patch.object(sauvegarde, nom, valeur))

    def brouillon(self, ref, *photos):
        rep = self.brouillons / ref
        (rep / "photos").mkdir(parents=True)
        (rep / "brouillon.json").write_text(json.dumps({"titre": "Écran cassé"}), encoding="utf-8")
        for i, contenu in enumerate(photos, 1):
            (rep / "photos" / f"{i:02}.jpeg").write_bytes(contenu)
        return rep / "photos" / "01.jpeg"

    def arbre(self, racine):
        return {p.relative_to(racine).as_posix(): p.read_bytes() for p in racine.rglob("*") if p.is_file()}

    def rangees(self):
        return list((self.dossier / "photos").glob("*"))


class AllerRetour(Socle):
    def test_tout_revient(self):
        archive = sauvegarde.sauvegarder("avant essai")
        self.assertRegex(archive.name, r"^\d{4}-\d\d-\d\d_\d\dh\d{4}_avant_essai\.zip$")
        vers = sauvegarde.restaurer(archive, self.racine / "copie")
        self.assertEqual(self.arbre(vers / "Brouillons"), self.arbre(self.brouillons))
        self.assertEqual((vers / "chasseur-iphone/bot.py").read_bytes(), (self.ici / "bot.py").read_bytes())
        self.assertTrue((vers / "chasseur-iphone/service.bat").is_file())
        with closing(sqlite3.connect(vers / "chasseur-iphone/donnees.db")) as db:
            self.assertEqual(db.execute("SELECT modele FROM suivi").fetchall(), [("iPhone 13",)])
            self.assertEqual(db.execute("SELECT cle FROM reglages").fetchall(), [("taux",)])

    def test_aucun_secret(self):
        with zipfile.ZipFile(sauvegarde.sauvegarder()) as z:
            self.assertNotIn("autobuy_extension/config.js", z.namelist())
            self.assertNotIn("config.toml", z.namelist())
            self.assertIn("autobuy_extension/fond.js", z.namelist())
            self.assertFalse([n for n in z.namelist() if b"SECRET" in z.read(n)])

    def test_une_photo_identique_n_est_rangee_qu_une_fois(self):
        sauvegarde.sauvegarder("un")
        self.assertEqual(len(self.rangees()), 2)
        avant = {p: p.stat().st_ino for p in self.rangees()}
        sauvegarde.sauvegarder("deux")
        self.assertEqual({p: p.stat().st_ino for p in self.rangees()}, avant)

    def test_un_brouillon_supprime_revient_depuis_une_vieille_copie(self):
        archive = sauvegarde.sauvegarder("un")
        self.photo.unlink()
        (self.brouillons / "123/brouillon.json").unlink()
        sauvegarde.sauvegarder("deux")
        vers = sauvegarde.restaurer(archive, self.racine / "copie")
        self.assertTrue((vers / "Brouillons/123/photos/01.jpeg").is_file())

    def test_sans_aucun_brouillon(self):
        with patch.object(sauvegarde, "BROUILLONS", self.racine / "absent"):
            vers = sauvegarde.restaurer(sauvegarde.sauvegarder(), self.racine / "copie")
        self.assertFalse((vers / "Brouillons").exists())

    def test_ancienne_copie_sans_manifeste(self):
        self.dossier.mkdir()
        vieille = self.dossier / "2026-12-01_10h0000.zip"
        with zipfile.ZipFile(vieille, "w") as z:
            z.write(self.ici / "donnees.db", "donnees.db")
        self.assertTrue((sauvegarde.restaurer(vieille, self.racine / "copie") / "chasseur-iphone/donnees.db").is_file())

    def test_brouillon_en_cours_ignore_et_jonction_non_suivie(self):
        prive = self.racine / "prive"
        prive.mkdir()
        (prive / "secret.txt").write_text("SECRET")
        (self.brouillons / "tmpabc").mkdir()
        (self.brouillons / "tmpabc/x.json").write_text("{}")
        lien = self.brouillons / "789"
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "mklink", "/J", str(lien), str(prive)], check=True, capture_output=True)
        else:
            lien.symlink_to(prive, target_is_directory=True)
        noms = sauvegarde.verifier(sauvegarde.sauvegarder())["fichiers"]
        self.assertFalse([n for n in noms if n.startswith(("789", "tmpabc"))])
        self.assertIn("123/brouillon.json", noms)


class Pannes(Socle):
    def copies(self):
        return sorted(p.name for p in self.dossier.glob("*") if p.is_file())

    def test_photo_ouverte_ailleurs(self):
        vrai = Path.read_bytes

        def verrou(p):
            if p == self.photo:
                raise PermissionError(p)
            return vrai(p)

        with patch.object(Path, "read_bytes", verrou):
            archive = sauvegarde.sauvegarder()
        manifeste = sauvegarde.verifier(archive)
        self.assertEqual(manifeste["manquants"], ["123/photos/01.jpeg"])
        self.assertIn("456/photos/02.jpeg", manifeste["fichiers"])

    def test_disque_plein(self):
        bonne = sauvegarde.sauvegarder("bonne")
        with patch.object(sauvegarde, "MARGE", 10**18), self.assertRaisesRegex(OSError, "place"):
            sauvegarde.sauvegarder("ratee")
        with patch.object(zipfile.ZipFile, "writestr", side_effect=OSError(28, "No space left")), self.assertRaises(OSError):
            sauvegarde.sauvegarder("ratee")
        self.assertEqual(self.copies(), [bonne.name])
        sauvegarde.verifier(bonne)

    def test_une_copie_ratee_ne_chasse_pas_les_anciennes(self):
        self.dossier.mkdir()
        for i in range(12):
            (self.dossier / f"2026-12-01_10h{i:04}.zip").write_bytes(b"x")
        with patch.object(sauvegarde, "verifier", side_effect=sauvegarde.Abimee("test")), self.assertRaises(sauvegarde.Abimee):
            sauvegarde.sauvegarder()
        self.assertEqual(len(self.copies()), 12)

    def test_archive_abimee(self):
        archive = sauvegarde.sauvegarder()
        contenu = bytearray(archive.read_bytes())
        for nom, donnees in {"coupee": contenu[: len(contenu) // 2], "vide": b"", "texte": b"bonjour"}.items():
            with self.subTest(nom):
                p = self.dossier / f"{nom}.zip"
                p.write_bytes(donnees)
                with self.assertRaises(sauvegarde.Abimee):
                    sauvegarde.restaurer(p, self.racine / "copie")
        self.assertFalse((self.racine / "copie").exists())

    def test_photo_rangee_abimee_ou_perdue(self):
        archive = sauvegarde.sauvegarder()
        photo = self.rangees()[0]
        bonne = photo.read_bytes()
        photo.write_bytes(b"z" * len(bonne))
        with self.assertRaisesRegex(sauvegarde.Abimee, "abîmée"):
            sauvegarde.restaurer(archive, self.racine / "copie")
        photo.unlink()
        with self.assertRaisesRegex(sauvegarde.Abimee, "absente"):
            sauvegarde.restaurer(archive, self.racine / "copie")
        self.assertFalse((self.racine / "copie").exists())
        self.assertFalse(list(self.racine.glob("restauration-*")))

    def test_dossier_existant_refuse(self):
        archive = sauvegarde.sauvegarder()
        avant = self.arbre(self.brouillons)
        with self.assertRaises(FileExistsError):
            sauvegarde.restaurer(archive, self.racine)
        self.assertEqual(self.arbre(self.brouillons), avant)

    def test_chemins_qui_sortent_du_dossier(self):
        for nom in ("../dehors.txt", "/dehors.txt", "C:/dehors.txt", "a/../../dehors.txt", "..\\dehors.txt", "a:flux"):
            with self.subTest(nom), self.assertRaises(sauvegarde.Abimee):
                sauvegarde._chemin_sur(nom)
        archive = sauvegarde.sauvegarder()
        with zipfile.ZipFile(archive, "a") as z:
            z.writestr("../dehors.txt", "x")
        with self.assertRaises(sauvegarde.Abimee):
            sauvegarde.restaurer(archive, self.racine / "copie")
        self.assertFalse((self.racine / "dehors.txt").exists())


class Rotation(Socle):
    def remplir(self, n, fin=""):
        self.dossier.mkdir(exist_ok=True)
        for i in range(n):
            with zipfile.ZipFile(self.dossier / f"2026-11-{i // 60:02}_10h{i:04}{fin}.zip", "w") as z:
                z.writestr("a", "a")

    def test_automatiques_et_manuelles_a_part(self):
        self.remplir(10, "_avant_tracker")
        self.remplir(30, "_auto")
        nouvelle = sauvegarde.sauvegarder("auto")
        noms = [p.stem for p in self.dossier.glob("*.zip")]
        self.assertEqual(sum(n.endswith("_auto") for n in noms), 10)
        self.assertEqual(sum(n.endswith("_avant_tracker") for n in noms), 10)
        self.assertTrue(nouvelle.is_file())

    def test_photos_plus_citees(self):
        sauvegarde.sauvegarder("un")
        (self.dossier / "photos" / "orpheline.jpeg").write_bytes(b"x")
        vieux = time.time() - 61 * 86400
        for p in self.rangees():
            os.utime(p, (vieux, vieux))
        (self.dossier / "photos" / "recente.jpeg").write_bytes(b"x")
        sauvegarde.sauvegarder("deux")
        noms = {p.name for p in self.rangees()}
        self.assertNotIn("orpheline.jpeg", noms)
        self.assertIn("recente.jpeg", noms)
        self.assertEqual(len(noms), 3)  # les photos citées restent, même anciennes

    def test_une_copie_illisible_bloque_le_menage_des_photos(self):
        sauvegarde.sauvegarder("un")
        orpheline = self.dossier / "photos" / "orpheline.jpeg"
        orpheline.write_bytes(b"x")
        os.utime(orpheline, (0, 0))
        (self.dossier / "2026-12-30_10h0000.zip").write_bytes(b"casse")
        sauvegarde.sauvegarder("deux")
        self.assertTrue(orpheline.exists())


if __name__ == "__main__":
    unittest.main()
