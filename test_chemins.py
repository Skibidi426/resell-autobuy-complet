"""Portabilité des chemins : aucun profil Windows codé en dur à la racine."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
INTERDIT = (
    "C:\\Users\\rocke",
    "C:/Users/rocke",
    "%USERPROFILE%\\Documents\\Resell-Autobuy",
)


class Chemins(unittest.TestCase):
    def test_racine_sans_chemin_utilisateur(self):
        fichiers = [
            p
            for p in list(ROOT.glob("*.py")) + list(ROOT.glob("*.bat")) + [ROOT / "LIRE-MOI.md"]
            if p.name != "test_chemins.py"
        ]
        for chemin in fichiers:
            texte = chemin.read_text(encoding="utf-8", errors="replace")
            for motif in INTERDIT:
                self.assertNotIn(motif, texte, chemin.name)

    def test_lanceurs_relatifs(self):
        for nom in (
            "Lancer-Autobuy.bat",
            "Lancer-Panneaux.bat",
            "Configurer-Discord.bat",
            "Connecter-Discord.bat",
            "Test-Goofy.bat",
            "Tester.bat",
            "Urgence.bat",
        ):
            texte = (ROOT / nom).read_text(encoding="utf-8", errors="replace")
            self.assertIn("%~dp0", texte, nom)

    def test_requirements_et_gitignore(self):
        req = (ROOT / "requirements.txt").read_text(encoding="utf-8")
        for paquet in ("discord.py", "playwright", "keyring", "pytest"):
            self.assertIn(paquet, req)
        gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
        for motif in ("*.lock", ".env", "__pycache__/", ".venv/", ".pytest_cache/"):
            self.assertIn(motif, gitignore)
        from searcher import ROOT as SEARCH_ROOT

        self.assertEqual(SEARCH_ROOT, ROOT)

    def test_searcher_root_relatif(self):
        from searcher import ROOT as SEARCH_ROOT

        self.assertTrue((SEARCH_ROOT / "config.toml").is_file())
        self.assertEqual(SEARCH_ROOT.name, ROOT.name)


if __name__ == "__main__":
    unittest.main()
