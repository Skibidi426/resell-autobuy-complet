"""Garde-fou CI : périmètre réservé autobuy / autocop / multicompte."""
from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / ".github" / "scripts" / "garde_perimetre.py"
_spec = importlib.util.spec_from_file_location("garde_perimetre", SCRIPT)
garde = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(garde)


def _f(nom, statut="modified", ancien=None):
    entree = dict(filename=nom, status=statut)
    if ancien:
        entree["previous_filename"] = ancien
    return entree


class Branches(unittest.TestCase):
    def test_branches_claude(self):
        for b in ("feat/claude-handoff-crm-guard", "fix/claude-dates-ventes", "Feat/Claude-x"):
            self.assertTrue(garde.est_branche_claude(b), b)

    def test_branches_grok_et_autres(self):
        for b in ("feat/grok-autocop-c1", "master", "claude/nuit", "feat/claudeX", "", None):
            self.assertFalse(garde.est_branche_claude(b), b)


class Violations(unittest.TestCase):
    def test_fichiers_reserves_reperes(self):
        fichiers = [
            _f("salon_autocop.py"),
            _f("autobuy_test.py"),
            _f("Lancer-Autobuy.bat"),
            _f("tests/test_multicompte_negociation.py"),
            _f("sources/essais_autobuy/x.js", "added"),
            _f("achat.py"),
            _f("serveur_crm.py"),
            _f("HANDOFF.md", "added"),
        ]
        noms = [c for c, _ in garde.violations(fichiers)]
        self.assertEqual(
            noms,
            [
                "salon_autocop.py",
                "autobuy_test.py",
                "Lancer-Autobuy.bat",
                "tests/test_multicompte_negociation.py",
                "sources/essais_autobuy/x.js",
                "achat.py",
            ],
        )

    def test_renommage_depuis_un_fichier_reserve(self):
        trouves = garde.violations([_f("neutre.py", "renamed", ancien="regles_autocop.py")])
        self.assertEqual([c for c, _ in trouves], ["regles_autocop.py"])

    def test_achat_dans_un_autre_nom_non_reserve(self):
        self.assertEqual(garde.violations([_f("discord_achat.py"), _f("tests/achat.py.md")]), [])

    def test_garde_fou_protege_sauf_creation(self):
        ajout = [_f(".github/scripts/garde_perimetre.py", "added")]
        self.assertEqual(garde.violations(ajout), [])
        for statut in ("modified", "removed"):
            modif = [_f(".github/workflows/garde-perimetre.yml", statut)]
            self.assertEqual(len(garde.violations(modif)), 1, statut)

    def test_pagination_concatenee(self):
        texte = json.dumps([_f("a.py")]) + "\n" + json.dumps([_f("salon_autocop.py")])
        self.assertEqual(len(garde.charger_fichiers(texte)), 2)


class Main(unittest.TestCase):
    def _lancer(self, branche, fichiers):
        with tempfile.TemporaryDirectory() as tmp:
            chemin = Path(tmp) / "f.json"
            chemin.write_text(json.dumps(fichiers), encoding="utf-8")
            sortie = StringIO()
            with redirect_stdout(sortie):
                code = garde.main(["--branche", branche, "--fichiers", str(chemin)])
        return code, sortie.getvalue()

    def test_pr_claude_bloquee(self):
        code, sortie = self._lancer("feat/claude-x", [_f("publication_multicompte.py")])
        self.assertEqual(code, 1)
        self.assertIn("::error file=publication_multicompte.py::", sortie)

    def test_pr_claude_propre(self):
        code, _ = self._lancer("fix/claude-x", [_f("serveur_crm.py"), _f("rapport_nuit.py")])
        self.assertEqual(code, 0)

    def test_pr_grok_jamais_bloquee(self):
        code, sortie = self._lancer("feat/grok-autocop", [_f("salon_autocop.py"), _f("achat.py")])
        self.assertEqual(code, 0)
        self.assertIn("hors Claude", sortie)


if __name__ == "__main__":
    unittest.main()
