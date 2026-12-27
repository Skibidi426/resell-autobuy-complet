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
