"""« 13 Pro Max écran HS iPhone » est reconnu, « OnePlus 13 Pro » est écarté dès le titre."""
import pytest

import scraper_vinted
import searcher
from niches import analyse_iphone, modele_iphone


@pytest.mark.parametrize("texte,modele", [
    ("13 pro max écran hs iPhone", "iPhone 13 Pro Max"),
    ("13 Pro 128 Go iPhone", "iPhone 13 Pro"),
    ("Vends 14 pro bleu 256go écran cassé i phone", "iPhone 14 Pro"),
    ("12 mini iPhone", "iPhone 12 mini"),
    ("iPhone 11 comme neuf, mieux qu'un 13 pro", "iPhone 11"),
    ("13 pro écran iPhone 11", "iPhone 11"),
    ("14 jours iPhone", None),
    ("15 coques iPhone", None),
    ("coque 13 pro pour iPhone", None),
    ("13 pro ou 14 pro iPhone", None),
    ("13 pro contre iPhone", None),
    ("13 pro max iPhone XR", None),
    ("Xiaomi 13 Pro, pas un iPhone", None),
    ("OnePlus 13 Pro iPhone", None),
    ("MacBook 13 pro et iPhone", None),
    ("13 pro. Chargeur iPhone", None),
])
def test_modele_ecrit_avant_le_mot_iphone(texte, modele):
    assert modele_iphone(texte) == modele


@pytest.mark.parametrize("titre,ecarte", [
    ("OnePlus 13 Pro", True), ("One Plus 13 Pro écran cassé", True), ("Xiaomi 13 Pro écran cassé", True),
    ("12 mini iPhone", True),
    ("13 pro max écran hs iPhone", False), ("13 pro max écran hs", False),
    ("iPhone 13 Pro échange Samsung", False), ("Barrette Samsung 16 Go DDR5", False),
])
def test_tri_au_titre(titre, ecarte):
    assert scraper_vinted.hors_cible(titre) is ecarte


def test_annonce_analysee_comme_un_iphone_13_pro_max():
    d = dict(id="1", titre="13 pro max écran hs iPhone", description="Écran cassé, le reste fonctionne.", prix="150",
             url="https://www.vinted.fr/items/1", disponible=True)
    x = analyse_iphone(d, dict(searcher.config(), niches_actives=["iphone"]))
    assert x["modele"] == "iPhone 13 Pro Max"
    assert x["motif"] not in ("Modèle iPhone hors liste 11–15", "Accessoire hors cible")
