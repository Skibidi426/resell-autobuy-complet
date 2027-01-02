"""Le diagnostic de réparation lit « iCloud déconnecté » comme les alertes : vendeur honnête."""
import pytest

from diagnostic_reparation import detecter_exclusions


@pytest.mark.parametrize("texte", [
    "iCloud déconnecté", "compte iCloud supprimé", "iCloud retiré", "déconnecté d'iCloud", "pas de compte iCloud",
    "réinitialisé, aucun compte iCloud", "iCloud déverrouillé", "iCloud ok", "libero da iCloud", "Keine iCloud-Sperre",
])
def test_compte_retire_n_est_pas_un_blocage(texte):
    assert detecter_exclusions("iPhone 12 écran cassé", texte) == []


@pytest.mark.parametrize("texte", [
    "iCloud", "iCloud bloqué", "bloqué iCloud", "iCloud actif", "compte iCloud présent", "iCloud non déconnecté",
    "iCloud pas déconnecté", "iCloud sera déconnecté à la vente", "iCloud déconnecté ? je ne sais pas",
    "iCloud déconnecté mais code oublié", "iCloud déconnecté mais activation lock",
])
def test_blocage_ou_doute_reste_exclu(texte):
    assert detecter_exclusions("iPhone 12 écran cassé", texte) == ["icloud"]
