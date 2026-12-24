"""Relance de Codex, avec un faux Codex : dépôt jetable, aucun appel réel."""
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from relance_codex import Relance

FAUX = '''
import json, pathlib, sys
a = sys.argv; ici = pathlib.Path(a[a.index("-C") + 1]); consigne = sys.stdin.read(); mode = pathlib.Path(__file__).with_name("mode").read_text()
with pathlib.Path(__file__).with_name("appels").open("a", encoding="utf-8") as f: f.write(json.dumps([a[1:], consigne]) + "\\n")
if mode == "quota":
    print(json.dumps({"type": "error", "message": "You've hit your usage limit. try again at 3:35 AM."})); sys.exit(1)
if mode == "panne":
    print(json.dumps({"type": "error", "message": "stream disconnected"})); sys.exit(1)
if mode == "lent":
    import time; time.sleep(60)
(ici / "code.py").write_text("x = 1\\n" if mode == "bon" or (mode != "tetu" and "échoue" in consigne) else "MAUVAIS\\n")
pathlib.Path(a[a.index("-o") + 1]).write_text("Fait.", encoding="utf-8")
'''
VERIF = 'import pathlib, sys\nsys.exit("MAUVAIS" in pathlib.Path("code.py").read_text())\n'


class Essais(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.t.cleanup)
        self.r = Path(self.t.name) / "projet"
        (self.r / "outils").mkdir(parents=True)
        self.faux = Path(self.t.name) / "faux.py"
        self.faux.write_text(FAUX, encoding="utf-8")
        (self.r / "code.py").write_text("x = 0\n")
        (self.r / "HANDOFF.md").write_text("PASSATION", encoding="utf-8")
        (self.r / ".gitignore").write_text("travaux/\noutils/etat/\n")
        (self.r / "outils" / "verifier.py").write_text(VERIF)
        self.taches("C1", "C2")
        for c in ("init -q -b main", "add -A", "commit -q -m depart", "branch claude/nuit", "worktree add -q -b codex/nuit travaux/codex"):
            self.git(*c.split())

    def git(self, *a, ou=None):
        return subprocess.run(
            ["git", "-c", "user.name=T", "-c", "user.email=t@t", *a], cwd=ou or self.r, check=True,
            capture_output=True, encoding="utf-8",
        ).stdout

    def taches(self, *ids):
        l = [dict(id=i, titre="Titre " + i, consigne="Consigne " + i, fichiers=["code.py"]) for i in ids]
        (self.r / "outils" / "taches_codex.json").write_text(json.dumps(l), encoding="utf-8")
        if (self.r / ".git").exists():
            self.git("add", "-A")
            self.git("commit", "-q", "-m", "taches")
            self.git("branch", "-f", "claude/nuit")

    def relance(self, mode, pourcent=0, **k):
        (self.faux.with_name("mode")).write_text(mode)
        k.setdefault("fin", datetime.now() + timedelta(hours=1))
        return Relance(
            self.r, codex=lambda: [sys.executable, "-X", "utf8", str(self.faux)],
            quota=lambda: {"ok": True, "pourcent": pourcent, "semaine": 5, "retour": 0}, **k,
        )

    def appels(self):
        f = self.faux.with_name("appels")
        return [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []

    def test_enchaine_les_taches_et_enregistre_sur_sa_branche(self):
        r = self.relance("bon")
        self.assertEqual(r.lancer(), "rien")
        self.assertEqual([e["statut"] for e in r.suivi().values()], ["faite", "faite"])
        journal = self.git("log", "--format=%an %s", "codex/nuit")
        self.assertIn("Codex Codex C1 : Titre C1", journal)
        self.assertNotIn("C1", self.git("log", "--format=%s", "main"))  # jamais dans main sans relecture
        args, consigne = self.appels()[0]
        self.assertIn("PASSATION", consigne)
        self.assertIn("Consigne C1", consigne)
        self.assertEqual(args[args.index("-s") + 1], "workspace-write")
        self.assertFalse([a for a in args if "dangerously" in a or "danger-full" in a])

    def test_quota_epuise_puis_retour(self):
        r = self.relance("bon", pourcent=100)
        self.assertEqual(r.lancer(), "quota")
        self.assertEqual(self.appels(), [])
        self.assertEqual(self.relance("quota").lancer(), "quota")  # vu seulement dans la réponse de Codex
        self.assertEqual(r.suivi(), {})  # le quota n'use pas les essais
        self.assertEqual(self.relance("bon").lancer(), "rien")
        self.assertEqual(r.suivi()["C1"]["statut"], "faite")

    def test_corrige_puis_signale_les_tests_en_echec(self):
        r = self.relance("mauvais")
        self.taches("C1")
        r.lancer()
        self.assertEqual(r.suivi()["C1"]["statut"], "faite")
        self.assertEqual(len(self.appels()), 2)

    def test_echec_persistant_reste_signale(self):
        self.taches("C1")
        r = self.relance("tetu")
        self.assertEqual(r.lancer(), "rien")
        self.assertEqual((r.suivi()["C1"]["statut"], r.suivi()["C1"]["essais"]), ("tests en échec", 2))
        self.assertIn("ne pas fusionner", self.git("log", "--format=%s", "codex/nuit"))

    def test_panne_essayee_deux_fois_sans_bloquer_la_suite(self):
        r = self.relance("panne")
        self.assertEqual(r.lancer(), "rien")
        self.assertEqual([e["essais"] for e in r.suivi().values()], [2, 2])

    def test_reprend_le_travail_de_claude(self):
        (self.r / "autre.txt").write_text("nouveau")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "suite")
        self.git("branch", "-f", "claude/nuit")
        self.relance("bon").lancer()
        self.assertTrue((self.r / "travaux" / "codex" / "autre.txt").exists())

    def test_delai_stop_et_fin(self):
        self.taches("C1")
        r = self.relance("lent", limite_s=1, fin=datetime.now() + timedelta(seconds=183))
        r.reste = lambda: 1000 if not self.appels() else 0
        depart = datetime.now()
        vrai = subprocess.Popen.communicate
        self.addCleanup(setattr, subprocess.Popen, "communicate", vrai)
        subprocess.Popen.communicate = lambda s, i=None, timeout=None: vrai(s, i, timeout and min(timeout, 4))
        self.assertEqual(r.lancer(), "fin")
        self.assertLess((datetime.now() - depart).total_seconds(), 30)
        self.assertEqual(r.suivi()["C1"]["statut"], "delai")
        self.assertEqual(self.relance("bon", fin=datetime.now()).lancer(), "fin")
        (r.etat / "STOP").touch()
        self.assertEqual(self.relance("bon").lancer(), "fin")

    def test_une_seule_a_la_fois(self):
        r, vu = self.relance("bon"), []
        with r.verrou() as libre:
            self.assertTrue(libre)
            t = threading.Thread(target=lambda: vu.append(self.relance("bon").lancer()))
            t.start()
            t.join()
        self.assertEqual(vu, ["déjà en cours"])


if __name__ == "__main__":
    unittest.main()
