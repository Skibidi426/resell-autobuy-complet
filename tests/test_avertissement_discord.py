from connecter import avertissement_demarrage


def test_simulation_prioritaire():
    assert "aucun paiement réel" in avertissement_demarrage(dict(dry_run=True, autocop=True))


def test_mode_reel_avec_pilote():
    texte = avertissement_demarrage(dict(dry_run=False, autocop=True, plafond_euros=50))
    assert "AUTOBUY" in texte and "AUTOCOP" in texte and "50.00 EUR" in texte
    assert "sans clic possible" in texte and "si le pilote" in texte


def test_mode_reel_manuel():
    texte = avertissement_demarrage(dict(dry_run=False, autocop=False, plafond_euros=40))
    assert "AUTOCOP désactivé" in texte and "sans clic" not in texte
