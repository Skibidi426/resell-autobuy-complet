"""Annonces multilingues et cas limites du diagnostic de rentabilité."""
import pytest

from classification_annonce import classifier


@pytest.mark.parametrize("titre,modele,capacite", [
    ("Apple iPhone 13 mini 128 Go bleu", "iPhone 13 mini", 128),
    ("iPhone 14 Plus 256GB unlocked", "iPhone 14 Plus", 256),
    ("Apple iPhone 13 Pro 512 GB Graphit", "iPhone 13 Pro", 512),
    ("iPhone 15 ProMax 1TB come nuovo", "iPhone 15 Pro Max", 1024),
    ("iPhone 12 64GB libre", "iPhone 12", 64),
])
def test_variantes(titre, modele, capacite):
    a = classifier(titre, "")
    assert (a["modele"], a["stockage_go"]) == (modele, capacite)
    assert a["rejet"] is None


@pytest.mark.parametrize("desc,panne", [
    ("Écran fissuré", "ecran_casse"), ("screen cracked", "ecran_casse"),
    ("Kamera defekt", "camera_hs"), ("non si accende", "ne_demarre_plus"),
    ("cámara rota", "camera_hs"), ("Face ID no funciona", "face_id_hs"),
])
def test_langues(desc, panne):
    assert panne in classifier("iPhone 14 Pro 256 GB", desc)["pannes"]


@pytest.mark.parametrize("titre", [
    "iPhone 14 bloqué iCloud", "iPhone 12 volé", "iPhone 11 carte mère morte",
    "iPhone 13 oxydation", "réplique iPhone 12", "Recherche iPhone 14",
    "Screen protection IPhone 11/XR", "Coques iPhone 12", "Boîte iPhone",
    "3 Verres trempés anti espion iPhone 13", "2 écrans de protection iPhone 14",
    "iPhone 13 activation lock", "iPhone 14 Pro 128GB stolen",
])
def test_refus(titre):
    assert classifier(titre, "")["rejet"]


def test_pannes_et_silence():
    titre = "iPhone 14 Pro 256 Go"
    a = classifier(titre, "")
    b = classifier(titre, "Écran fissuré, batterie 76%, Face ID HS, tactile OK, châssis plié")
    assert a["face_id"] is None and "ecran" in a["infos_manquantes"]
    assert a["confiance"] < b["confiance"] <= 100
    assert b["revue_manuelle"] and b["tactile"] == "ok" and b["face_id"] == "hs"
    assert {"face_id_hs", "chassis_plie", "ecran_casse", "batterie_faible"} <= set(b["pannes"])


@pytest.mark.parametrize("titre,desc", [
    ("iPhone 15 Pro Max 128Go", ""), ("iPhone 14 Pro 256Go", "iPhone 14 256Go"),
    ("iPhone 12 64Go", "128 GB"), ("iPhone 13 mini 128 Go", "Face ID OK, Face ID HS"),
])
def test_conflits(titre, desc):
    a = classifier(titre, desc)
    assert a["contradictions"] and a["revue_manuelle"]


def test_attributs_et_reparation():
    a = classifier("iPhone 13 avec coque", "Écran remplacé, non original. iCloud déconnecté.",
                   {"stockage_go": 128, "batterie_pct": 91})
    assert a["stockage_go"] == 128 and a["batterie_pct"] == 91
    assert a["historique_reparation"] and a["pieces_non_originales"]
    assert a["rejet"] is None


def test_a_revoir():
    a = classifier("iPhone 13 128Go", "Châssis plié")
    assert a["revue_manuelle"] and not a["rejet"]


@pytest.mark.parametrize("desc", ["Panne inconnue", "Face ID HS", "Ne s'allume plus",
                                   "Contact WhatsApp uniquement", "Vendu pour pièces",
                                   "Bloqué opérateur Orange", "PayPal hors Vinted"])
def test_rejets_directs_walid(desc):
    a = classifier("iPhone 13 128Go", desc)
    assert a["rejet"] is not None


def test_eviter_double_cout_et_inconnues():
    a = classifier("iPhone 14 Pro 128 Go", "Tactile HS, châssis plié")
    assert a["tactile"] == "hs" and a["ecran"] is None
    assert not {"dos_casse", "ecran_casse"}.intersection(a["pannes"])
    b = classifier("iPhone 14 Pro 128 Go", "batterie 93%, batterie 78%")
    assert "batterie_pct" in b["contradictions"] and b["revue_manuelle"]


def test_negations_et_accessoires_inclus():
    a = classifier("iPhone 13 128 Go avec coque", "Sans oxydation, écran intact, Face ID OK, jamais réparé")
    assert not a["pannes"] and not a["rejet"]
    assert a["face_id"] == a["ecran"] == "ok" and a["historique_reparation"] is False


def test_modele_ou_capacite_absents():
    assert classifier("iPhone 13", "")["revue_manuelle"]
    assert classifier("iPhone 12 Plus 256GB", "")["modele"] is None
    assert classifier("iPhone 13-Pro-Max 256GB", "")["modele"] == "iPhone 13 Pro Max"


@pytest.mark.parametrize("desc", [
    "Écran cassé, sinon tout fonctionne. Batterie 88 %", "Écran à changer, sinon tout fonctionne. Batterie 88 %",
    "Tout fonctionne sauf l'écran qui est fissuré. Batterie 88 %", "Écran cassé mais tout fonctionne, Face ID ok. Batterie 76 %",
])
def test_ecran_casse_et_tout_fonctionne_ne_se_contredisent_pas(desc):
    a = classifier("iPhone 13 128 Go", desc)
    assert "ecran_casse" in a["pannes"] and not a["contradictions"] and not a["revue_manuelle"]


@pytest.mark.parametrize("desc", [
    "Écran cassé, aucun défaut", "Caméra HS, tout fonctionne", "Tactile HS, tout fonctionne", "Écran et Face ID HS, tout fonctionne",
])
def test_vraies_contradictions_gardees(desc):
    a = classifier("iPhone 13 128 Go", desc)
    assert "etat general" in a["contradictions"] and a["revue_manuelle"]
