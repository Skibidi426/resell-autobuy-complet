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


@pytest.mark.parametrize("texte", [
    # Annonces réelles du rejeu : l'écran est sain ou protégé, il était pourtant compté comme cassé.
    "Funziona perfettamente. Schermo immacolato.", "Funciona perfectamente, pantalla sin arañazos.",
    "Funciona tudo, ecrã sem riscos.", "Funziona tutto, schermo in ottime condizioni.",
    "Funktioniert einwandfrei. Das Display war durchgehend mit einem Panzerglas geschützt.",
    "Funktioniert einwandfrei. Display ist kratzerfrei.", "Funktioniert. Keinerlei Risse am Bildschirm.",
    "Everything works. 3 screen protectors included.", "Funciona. Incluye protectores de pantalla y algunas fundas.",
    "Werkt perfect, er zit al een screenprotector op het scherm.", "Aucun problème à part des petits rayures sur l'écran en haut.",
    "Il fonctionne bien. Vitre toujours protégée (on peut voir les contours de la vitre protectrice).",
])
def test_ecran_sain_ou_protege_pas_compte_casse(texte):
    r = lire(TITRE, texte)
    assert "ecran_casse" not in r["defauts"] and r["verdict"] != "refus"


@pytest.mark.parametrize("texte", [
    "Funziona, schermo non in ottime condizioni.", "Funktioniert, Display hat einen Riss unter dem Panzerglas.",
    "Fonctionne. À part une fissure sur l'écran.", "Fonctionne, petites rayures et écran fissuré.",
    "Works, screen is cracked under the screen protector.", "Funciona, pantalla rota con cristal templado.",
    "Vitre avant fissurée, le téléphone fonctionne.",
])
def test_ecran_abime_toujours_vu(texte):
    assert "ecran_casse" in lire(TITRE, texte)["defauts"]


def test_ecran_deja_change_reste_un_doute():
    for texte in ("Funciona, pantalla recién cambiada.", "Funktioniert. Display wurde bei Apple getauscht.",
                  "Works. Both the screen and the battery were replaced.", "Funziona, display sostituito."):
        r = lire(TITRE, texte)
        assert r["verdict"] == "doute" and "ecran_casse" not in r["defauts"]


def test_dos_dit_avec_le_mot_ecran_et_vitre_vendue_seule():
    assert lire(TITRE, "Funziona. Schermo posteriore rotto.")["defauts"] == ["dos_casse"]
    assert lire("Vitre avant iPhone 13 neuve", "Neuve, jamais utilisée")["verdict"] == "refus"
