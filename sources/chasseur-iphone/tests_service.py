"""Relance du service, avec un faux service : aucun vrai programme n'est touché, aucune vraie base n'est lue."""
import contextlib
import io
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import crm_local
import service

FAUX = '''import http.server, json, os, sys, time
from pathlib import Path
ici = Path(__file__).parent
(ici / "bot.pid").write_text(str(os.getpid()))
class R(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(json.dumps({"contrat": CONTRAT}).encode())
    def log_message(self, *a): pass
s = http.server.HTTPServer(("127.0.0.1", PORT), R)
with open(ici / "discord_brouillons_seuls.log", "a", encoding="utf-8") as f: f.write(MESSAGE + "\\n")
s.serve_forever()
'''


class Relance(unittest.TestCase):
    def setUp(self):
        self.dossier = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.addCleanup(self.tout_arreter)
        faux = type("Zip", (), {"name": "copie.zip"})
        self.copie = self.enterContext(patch.object(service.sauvegarde, "sauvegarder", return_value=faux))
        vrai = service.lancer
        self.enterContext(patch.object(service, "lancer", lambda *a: vrai(*a, patience=12)))

    def tout_arreter(self):
        with contextlib.suppress(RuntimeError):
            service.arreter_ancien(self.dossier)

    def ecrire(self, message="INFO PRÊT", contrat=crm_local.CONTRAT, corps=None):
        code = corps or FAUX.replace("CONTRAT", str(contrat)).replace("PORT", str(self.port)).replace("MESSAGE", repr(message))
        (self.dossier / service.NOM).write_text(code, encoding="utf-8")

    def relancer(self):
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            code = service.main(self.dossier, self.url)
        return code, sortie.getvalue()

    def test_demarrage_puis_remplacement(self):
        self.ecrire()
        code, texte = self.relancer()
        self.assertEqual(code, 0, texte)
        self.assertIn("Il ne tournait pas", texte)
        self.assertIn("Tout est prêt", texte)
        ancien = (self.dossier / "bot.pid").read_text()
        code, texte = self.relancer()
        self.assertEqual(code, 0, texte)
        self.assertIn("Arrêté.", texte)
        self.assertNotEqual((self.dossier / "bot.pid").read_text(), ancien)
        self.assertEqual(service.programme(ancien), "")
        self.assertEqual(self.copie.call_count, 2)

    def test_discord_en_panne_mais_crm_ouvert(self):
        self.ecrire("12:00 ERROR Installation interrompue")
        code, texte = self.relancer()
        self.assertEqual(code, 1)
        self.assertIn("Le CRM fonctionne", texte)
        self.assertIn("Installation interrompue", texte)

    def test_plantage_au_demarrage(self):
        self.ecrire(corps="raise SystemExit(1)")
        debut = time.monotonic()
        code, texte = self.relancer()
        self.assertEqual(code, 1)
        self.assertIn("n’a pas démarré", texte)
        self.assertLess(time.monotonic() - debut, 11)  # sans attendre pour rien

    def test_sauvegarde_ratee_ne_touche_a_rien(self):
        for panne in (OSError("disque plein"), sqlite3.OperationalError("database is locked"), service.sauvegarde.Abimee("copie illisible")):
            self.copie.side_effect = panne
            with self.subTest(panne), patch.object(service, "arreter_ancien") as arret, self.assertRaisesRegex(RuntimeError, f"{panne}.*Rien n’a été arrêté"):
                self.relancer()
            arret.assert_not_called()

    def autre(self, nom):
        (self.dossier / nom).write_text("import time; time.sleep(60)")
        p = subprocess.Popen([sys.executable, str(self.dossier / nom)], creationflags=service.SANS_FENETRE)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        (self.dossier / "bot.pid").write_text(str(p.pid))
        return p

    def test_jamais_un_autre_programme(self):
        p = self.autre("devoirs.py")
        self.assertFalse(service.arreter_ancien(self.dossier))
        self.assertIsNone(p.poll())
        p = self.autre("bot.py")
        with self.assertRaisesRegex(RuntimeError, "arreter.bat"):
            service.arreter_ancien(self.dossier)
        self.assertIsNone(p.poll())


if __name__ == "__main__":
    unittest.main()
