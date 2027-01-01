"""Le CRM répond même quand Windows n'a pas la base de fuseaux horaires (tzdata)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Processus à part : les fuseaux sont lus à l'import, et ZoneInfo garde un cache.
SCRIPT = """
import json, sys, threading, urllib.request
from pathlib import Path
from types import SimpleNamespace
import zoneinfo

class SansTzdata(zoneinfo.ZoneInfo):
    def __new__(cls, cle):
        raise zoneinfo.ZoneInfoNotFoundError(cle)

zoneinfo.ZoneInfo = SansTzdata
from assistant_ram import Handler, Serveur
from searcher import config
import profils_crm

racine = Path(sys.argv[1])
s = Serveur(("127.0.0.1", 0), Handler)
s.origin = f"http://127.0.0.1:{s.server_port}"
s.instance, s.root = "test", racine
s.cfg = dict(config(), port=s.server_port)
s.worker = SimpleNamespace(is_alive=lambda: True)
threading.Thread(target=s.serve_forever, daemon=True).start()
codes = {}
for route in ("/api/flux/annonces?niche=iphone&limit=40", "/api/crm/reglages"):
    with urllib.request.urlopen(s.origin + route, timeout=20) as r:
        codes[route.split("?")[0]] = r.status
profils_crm.etat(racine, "essai", 2)
s.shutdown()
print(json.dumps(codes))
"""


class FuseauSansTzdata(unittest.TestCase):
    def test_flux_reglages_et_profils_repondent(self):
        with tempfile.TemporaryDirectory() as racine:
            r = subprocess.run([sys.executable, "-c", SCRIPT, racine], cwd=ROOT, capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=120,
                               env=dict(os.environ, PYTHONPATH=str(ROOT), PYTHONIOENCODING="utf-8"))
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            self.assertEqual(json.loads(r.stdout.strip().splitlines()[-1]),
                             {"/api/flux/annonces": 200, "/api/crm/reglages": 200})

    def test_tzdata_installe_sous_windows(self):
        req = (ROOT / "requirements.txt").read_text(encoding="utf-8")
        self.assertIn('tzdata>=2024.1; sys_platform == "win32"', req)


if __name__ == "__main__":
    unittest.main()
