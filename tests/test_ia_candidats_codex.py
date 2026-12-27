"""Sélection locale des annonces avant verdict. Aucun appel IA ni achat."""
import pytest

from verdict_ia import est_candidat


def candidat(titre, *, prix=140, profit=30, statut="revue", seuil=30):
    rent = {"statut": statut, "prix": prix, "profit": profit}
    cfg = {"ia_actif": True, "seuil_ia": seuil}
    return est_candidat(rent, cfg, {"titre": titre})


@pytest.mark.parametrize("titre", [
    "Coque iPhone 15 Pro", "Écran iPhone 13 OLED", "Ecran iPhone 12 seul",
    "Boîte iPhone 14 vide", "Boite iPhone 13", "Support iPhone 15 voiture",
    "iPhone 14 Pro Max case", "Hülle iPhone 14", "Funda iPhone 13",
])
def test_accessoire_meme_si_marge_elevee(titre):
    assert candidat(titre, prix=55, profit=120) is False


@pytest.mark.parametrize("titre", ["", "Samsung Galaxy S23", "Apple 14 Pro Max 128 Go"])
def test_sans_iphone(titre):
    assert candidat(titre) is False


@pytest.mark.parametrize("prix,profit,statut,attendu", [
    (19.99, 150, "revue", False),
    (20, 30, "revue", True),
    (180, 29.99, "revue", False),
    (180, 30, "revue", True),
    (180, 30.01, "revue", True),
    (180, 80, "confirmee", False),
])
def test_limites(prix, profit, statut, attendu):
    assert candidat("Apple IPHONE 14 Pro 256 Go", prix=prix, profit=profit, statut=statut) is attendu


def test_seuil_personnalise():
    assert not candidat("iPhone 13 mini", profit=39.99, seuil=40)
    assert candidat("iPhone 13 mini", profit=40, seuil=40)
