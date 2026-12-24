"""Isole les tests des réglages enregistrés depuis Discord (reglages.json)."""
import os
import tempfile

# Une variable d'environnement, pour couvrir aussi les processus enfants.
_dossier = tempfile.TemporaryDirectory(prefix="autobuy-tests-")
os.environ["AUTOBUY_REGLAGES"] = os.path.join(_dossier.name, "reglages.json")
