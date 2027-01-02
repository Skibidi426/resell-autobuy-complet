"""Phrases vues dans les annonces Vinted étrangères : ni fausse panne, ni vraie panne oubliée."""
import pytest

from lecture_description import lire

TITRE = "iPhone 13 128 Go"


@pytest.mark.parametrize("texte", [
    "Fotocamere perfettamente funzionanti, Face ID operativo. Vetro integro.",
    "Telefono perfettamente funzionante. Schermo integro, senza crepe. Retro integro.",
    "Everything works perfectly, including Face ID, cameras, and buttons.",
    "Pantalla y trasera muy cuidadas, sin golpes. Funciona perfectamente.",
    "Doet het prima! Heeft wat gebruikssporen.", "Doet het nog goed, geen beschadigingen.",
    "Das Handy funktioniert technisch einwandfrei und weist keine Macken oder sonstigen Beschädigungen auf.",
    "Funktioniert einwandfrei. Sonst keinerlei Mängel oder Beschädigungen. Display ist unbeschädigt.",
    "Funktioniert. Das Display selbst ist frei von Kratzern oder Beschädigungen.",
    "Werkt perfect, er zijn absoluut geen barsten of diepe beschadigingen.",
    "Tout fonctionne. Quelques traces d'utilisation sur la coque (voir photos).",
])
def test_telephone_sain_reconnu(texte):
    r = lire(TITRE, texte)
    assert (r["verdict"], r["defauts"]) == ("ok", []) and r["preuves"]


@pytest.mark.parametrize("texte", [
    "Everything works, Face ID not working.", "Face ID non operativo, per il resto funziona.",
    "Funziona, schermo non integro.", "Funciona, pantalla poco cuidada con golpes.",
    "Doet het niet meer.", "Doet het prima, scherm gebarsten.", "Doet het prima! Heeft wat beschadigingen zoals u op de foto's kunt zien.",
    "Doet het prima, kleine breuk aan de achterzijde.", "Doet het goed maar soms valt hij uit.",
    "Funktioniert, eine sichtbare Beschädigung an der unteren Kante.", "Keine Kratzer, aber Display beschädigt. Funktioniert.",
    "Tout fonctionne, écran fissuré (voir photos).", "Tout fonctionne, quelques soucis, voir photos.",
    "Bon état, voir photos.",
])
def test_vrai_defaut_ou_silence_garde(texte):
    assert lire(TITRE, texte)["verdict"] != "ok"


@pytest.mark.parametrize("texte, defaut", [
    # Mots collés de l'allemand et du néerlandais : ces annonces passaient pour des téléphones sans défaut.
    ("Displayschaden, Rest funktioniert.", "ecran_casse"), ("Handy funktioniert. Displaybruch.", "ecran_casse"),
    ("Glasbruch vorne, sonst funktioniert alles.", "autre_panne"), ("Handy funktioniert, Bildschirmschaden.", "ecran_casse"),
    ("Spider App, Handy funktioniert.", "ecran_casse"), ("Handy funktioniert. Sturzschaden.", "autre_panne"),
    ("Schermschade, werkt goed.", "ecran_casse"), ("Phone works. Bent frame.", "autre_panne"),
])
def test_degat_en_mots_colles(texte, defaut):
    r = lire(TITRE, texte)
    assert r["verdict"] == "refus" and defaut in r["defauts"]


@pytest.mark.parametrize("texte", [
    "Funktioniert einwandfrei, kein Displayschaden.", "Funktioniert einwandfrei, ohne Displayschaden und ohne Wasserschaden.",
    "Werkt perfect, geen schermschade.", "Werkt perfect. Bent u geïnteresseerd, stuur een bericht.",
    "Funktioniert einwandfrei, mit bruchsicherer Hülle.",
])
def test_mots_colles_nies_ou_sans_rapport(texte):
    assert lire(TITRE, texte)["verdict"] != "refus"


def test_voir_photos_reste_signale():
    assert "voir photos" in lire(TITRE, "Tout fonctionne parfaitement, voir photos.")["a_lire"]
