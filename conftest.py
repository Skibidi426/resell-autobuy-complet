"""Isole les tests des réglages enregistrés depuis Discord et de GitHub."""
import os
import sys
import tempfile
import time

# Une variable d'environnement, pour couvrir aussi les processus enfants.
_dossier = tempfile.TemporaryDirectory(prefix="autobuy-tests-")
os.environ["AUTOBUY_REGLAGES"] = os.path.join(_dossier.name, "reglages.json")
os.environ["AUTOBUY_IA_REGLAGES"] = os.path.join(_dossier.name, "ia_reglages.json")
os.environ["AUTOBUY_CHATGPT_ETAT"] = os.path.join(_dossier.name, "chatgpt_gratuit_etat.json")
os.environ["AUTOBUY_CHATGPT_SANS_NAVIGATEUR"] = "1"  # aucun Edge ChatGPT réel pendant les tests
os.environ["AUTOBUY_SANS_CI"] = "1"  # etat_ci n'appelle jamais GitHub pendant les tests


def pytest_runtest_setup():
    """Chaque test part de ChatGPT gratuit désactivé, sans état de session."""
    if "scraper_vinted" in sys.modules:
        sys.modules["scraper_vinted"].NUIT = ()  # un test ne dépend pas de l'heure où il tourne
    for cle in ("AUTOBUY_IA_REGLAGES", "AUTOBUY_CHATGPT_ETAT"):
        chemin = os.environ.get(cle)
        if chemin and os.path.isfile(chemin):
            try:
                os.remove(chemin)
            except OSError:
                pass
    try:
        import chatgpt_gratuit as G

        G._pilote_factory = None
        G._processus = None
    except Exception:
        pass

# Le tableau répond dans des fils à part : à la fin d'un test, la dernière requête
# peut encore lire une base, et Windows refuse alors d'effacer le dossier. On
# réessaie 5 s ; un fichier jamais refermé fait toujours échouer le test.
_effacer = tempfile.TemporaryDirectory.cleanup


def _effacer_patiemment(dossier):
    fin = time.monotonic() + 5
    while True:
        try:
            return _effacer(dossier)
        except OSError:
            # Windows : WinError 145 (dossier non vide) n'est pas un PermissionError.
            if time.monotonic() > fin:
                raise
            time.sleep(0.1)


tempfile.TemporaryDirectory.cleanup = _effacer_patiemment
