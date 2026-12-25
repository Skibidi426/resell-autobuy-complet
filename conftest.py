"""Isole les tests des réglages enregistrés depuis Discord (reglages.json)."""
import os
import tempfile
import time

# Une variable d'environnement, pour couvrir aussi les processus enfants.
_dossier = tempfile.TemporaryDirectory(prefix="autobuy-tests-")
os.environ["AUTOBUY_REGLAGES"] = os.path.join(_dossier.name, "reglages.json")

# Le tableau répond dans des fils à part : à la fin d'un test, la dernière requête
# peut encore lire une base, et Windows refuse alors d'effacer le dossier. On
# réessaie 5 s ; un fichier jamais refermé fait toujours échouer le test.
_effacer = tempfile.TemporaryDirectory.cleanup


def _effacer_patiemment(dossier):
    fin = time.monotonic() + 5
    while True:
        try:
            return _effacer(dossier)
        except PermissionError:
            if time.monotonic() > fin:
                raise
            time.sleep(0.1)


tempfile.TemporaryDirectory.cleanup = _effacer_patiemment
