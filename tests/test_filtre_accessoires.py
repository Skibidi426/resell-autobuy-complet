import pytest

from analyse_claude import pas_un_telephone
from niches import analyse_iphone

CFG = dict(niches_actives=["iphone"], plafond_euros=500, dry_run=True)


def item(titre, description, prix):
    return analyse_iphone(dict(
        url="https://www.vinted.fr/items/900001",
        titre=titre, description=description, prix=prix, disponible=True,
        vendeur="alice", note_vendeur=4.8, avis_vendeur=20,
    ), CFG)


def test_accessoires_reels_exclus():
    cas = [
        ("Screen protection IPhone 11/XR", "Protection neuve", "1.00"),
        ("3 Verres trempés anti espion iPhone 13", "seulement deballe", "2.00"),
        ("2 écrans de protection iPhone 14", "Deux neufs avec lingettes", "2.00"),
        ("Coques iPhone 12", "Lots Coques iPhone 12", "10.00"),
        ("Chargeur Apple USB", "chargeur apple usb", "4.00"),
        ("Boîte iPhone", "boite iphone vide", "5.00"),
        ("Vitre arrière iPhone 14 blanc – pièce de rechange", "vitre arriere", "7.00"),
    ]
    for titre, desc, prix in cas:
        got = item(titre, desc, prix)
        assert got["motif"] == "Accessoire hors cible", (titre, got["motif"])


def test_prix_trop_bas_refuse():
    got = item("iPhone 11 64 Go", "Téléphone fonctionnel, batterie 88%", "12.00")
    assert got["motif"] == "Prix trop bas pour un téléphone", got["motif"]


def test_telephone_correct_non_exclu_comme_accessoire():
    got = item("iPhone 13 128 Go", "Téléphone en bon état, fonctionne parfaitement, batterie 91%", "180.00")
    assert got["motif"] != "Accessoire hors cible", got["motif"]
    assert got["motif"] != "Prix trop bas pour un téléphone", got["motif"]


def test_accessoires_etrangers_exclus():
    for titre in ("iPhone Adapter für Kopfhörer & Ladekabel gleichzeitig (2-in-1)", "Guess Kartenetui & Handschlaufe"):
        got = item(titre, titre, "6.00")
        assert got["motif"] == "Accessoire hors cible", (titre, got["motif"])



def test_telephone_avec_boite_dans_description_garde():
    got = item("Iphone 11", "iPhone 11 avec boîte d'origine, très bon état", "200.00")
    assert got["motif"] != "Accessoire hors cible", got["motif"]


def test_telephone_45_euros_pas_prix_trop_bas():
    got = item("iPhone 11 Pro", "iPhone 11 Pro fonctionne", "45.00")
    assert got["motif"] != "Prix trop bas pour un téléphone", got["motif"]


def test_ecran_seul_et_vr_exclus():
    for titre in ("Iphone 14 Pro Max Display Reparatur 80€!!", "VR model:Q-VR8"):
        got = item(titre, titre, "80.00")
        assert got["motif"], titre


@pytest.mark.parametrize("texte,accessoire", [
    ("Tout est fonctionnel, vendu avec 3 coque la boîte du téléphone et un chargeur", False),  # « coque » finit par « que »
    ("Très bon état, il ne manque que la boîte", False),
    ("Je vends que la boîte", True),
    ("Attention, uniquement la boîte", True),
    ("Il y a juste le châssis", True),
])
def test_boite_dans_la_description(texte, accessoire):
    assert pas_un_telephone("iPhone 12 mini 64 Go", texte) is accessoire
