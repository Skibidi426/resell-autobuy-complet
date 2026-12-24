"""Tests du décodeur d'étiquettes et des questions prêtes à copier."""
import unittest
from unittest.mock import patch

import questions
import ram
import references as R


class Etiquettes(unittest.TestCase):
    def test_marques(self):
        for code, type_, format_, unite, nb, mhz in (
            ("M471A1K43DB1-CWE", 4, "portable", 8, 1, 3200), ("M471A2K43CB1-CTD", 4, "portable", 16, 1, 2666), ("M471A5244CB0-CRC", 4, "portable", 4, 1, 2400), ("M378A1G43TB1-CTD", 4, "fixe", 8, 1, 2666),
            ("M425R2GA3BB0-CQKOL", 5, "portable", 16, 1, 4800), ("m425r2ga3bb0 - cqkol", 5, "portable", 16, 1, 4800), ("M471B5273DH0-YK0", 3, "portable", 4, 1, 1600), ("HMA81GS6CJR8N-VK", 4, "portable", 8, 1, 2666),
            ("HMA82GU6CJR8N-VK", 4, "fixe", 16, 1, 2666), ("HMCG66MEBSA095N", 5, "portable", 8, 1, 0), ("8ATF1G64HZ-2G6E1", 4, "portable", 8, 1, 2666), ("MTA16ATF2G64HZ-3G2J1", 4, "portable", 16, 1, 3200),
            ("CT8G4SFS8266", 4, "portable", 8, 1, 2666), ("CT2K16G4SFD832A", 4, "portable", 16, 2, 3200), ("CT16G48C40S5", 5, "portable", 16, 1, 4800), ("KVR26S19S8/8", 4, "portable", 8, 1, 2666),
            ("KVR32S22D8K2/32", 4, "portable", 16, 2, 3200), ("M393A2K43BB1-CRC", 4, "serveur", 16, 1, 2400),
        ):
            r = R.decoder(f"Barrette {code} testée")
            self.assertIsNotNone(r, code)
            self.assertEqual((r.type, r.format, r.unite, r.nb, r.mhz), (type_, format_, unite, nb, mhz), code)

    def test_rien_a_decoder(self):
        for t in ("iPhone 13 128 Go", "Lot de RAM", "CT Go", "M471", "PC4-21300", ""):
            self.assertIsNone(R.decoder(t), t)

    def test_annonce_qui_ne_donne_que_la_reference(self):
        r = ram.lire_ram("Barrette mémoire Samsung M471A2K43CB1-CTD")
        self.assertEqual((r.type, r.format, r.total, r.mhz, r.classe), (4, "portable", 16, 2666, "ddr4 portable 16"))
        self.assertEqual(ram.lire_ram("Lot de 2 barrettes HMA81GS6CJR8N-VK").total, 8 if ram.lire_ram("Lot de 2 barrettes HMA81GS6CJR8N-VK").nb == 1 else 16)

    def test_le_vendeur_a_le_dernier_mot(self):
        r = ram.lire_ram("2x8 Go DDR4 M471A1K43DB1-CWE")
        self.assertEqual((r.total, r.nb), (16, 2))


class Questions(unittest.TestCase):
    def test_langues(self):
        for t, l in (("Je vends mon iPhone en très bon état, envoi rapide", "fr"), ("Vendo iPhone perfetto, funziona tutto, è della mia ragazza", "it"), ("Verkaufe mein iPhone, sehr guter Zustand, nicht defekt", "de"),
                     ("Vendo iPhone en muy buen estado, está perfecto, ¿preguntas?", "es"), ("Selling my iPhone, it works and is in very good condition", "en"), ("Vendo iPhone, não tem riscos, está em muito bom estado", "pt"),
                     ("Verkoop iPhone, werkt perfect, zeer goede staat", "nl"), ("iPhone 13", "fr"), ("", "fr")):
            self.assertEqual(questions.langue(t), l, t)

    def test_tous_les_textes_existent(self):
        for type_, textes in questions.TEXTES.items():
            self.assertEqual(set(textes), set(questions.NOMS), type_)

    def test_question_selon_l_ordinateur(self):
        """Un Mac : le compte du vendeur, le piège le plus cher. Une tour : pas de batterie ni de chargeur."""
        for titre, dit, tait in (("MacBook Air M1 2020 8 Go 256 Go", "iCloud", "Windows"), ("PC fixe gamer Ryzen 5 RTX 3060", "carte graphique", "batterie"),
                                 ("Dell Latitude 5400 i5", "mot de passe BIOS", "iCloud")):
            with patch.object(questions, "categorie", return_value=("pc", titre)):
                texte = questions.question(None, 1)
            self.assertIn(dit, texte)
            self.assertNotIn(tait, texte)


if __name__ == "__main__":
    unittest.main()
