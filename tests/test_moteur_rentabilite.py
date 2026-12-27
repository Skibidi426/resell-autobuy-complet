from classification_annonce import classifier
from moteur_rentabilite import evaluer, defauts, sauver, charger, deja_notifiee, marquer_notifiee


def test_variantes_non_confondues():
    assert classifier("iPhone 13 Pro Max 256 Go", "")["modele"] == "iPhone 13 Pro Max"
    assert classifier("iPhone 13 Pro 128Go", "")["modele"] == "iPhone 13 Pro"
    assert classifier("iPhone 13 mini", "")["modele"].lower() == "iphone 13 mini"
    assert classifier("iPhone 14 Plus 128", "")["modele"] == "iPhone 14 Plus"
    assert classifier("iPhone 13 128 Go", "")["modele"] == "iPhone 13"


def test_12_fonctionnel_219_rejete():
    r = evaluer({"titre": "iPhone 12 128 Go", "description": "Fonctionne parfaitement, batterie 90%", "prix": 219}, cfg=defauts(), prix_euros=219)
    assert r["statut"] == "rejet"


def test_13_ecran_casse_80_profit():
    r = evaluer({"titre": "iPhone 13 128 Go ecran casse", "description": "Ecran casse, le reste fonctionne", "prix": 80}, cfg=defauts(), prix_euros=80)
    assert r["profit"] == 80.60
    assert r["pepite"] is True
    assert r["statut"] == "confirmee"


def test_13_ecran_casse_120_rejete():
    r = evaluer({"titre": "iPhone 13 128 Go ecran casse", "description": "Ecran casse", "prix": 130}, cfg=defauts(), prix_euros=130)
    assert r["statut"] == "rejet"


def test_15_pro_max_128_incoherent():
    c = classifier("iPhone 15 Pro Max 128 Go", "Tres bon etat")
    assert any("256" in x for x in c["contradictions"])
    r = evaluer({"titre": "iPhone 15 Pro Max 128 Go", "description": "Tres bon etat", "prix": 300}, cfg=defauts(), prix_euros=300)
    assert r["statut"] == "rejet"


def test_ecran_et_batterie_additionnes():
    r = evaluer({"titre": "iPhone 13", "description": "Ecran casse et batterie a changer", "prix": 60}, cfg=defauts(), prix_euros=60)
    assert r["reparations"] == round(34.40 + 21.38, 2)


def test_cout_inconnu_revue():
    r = evaluer({"titre": "iPhone 12 ecran casse", "description": "Ecran casse", "prix": 40}, cfg=defauts(), prix_euros=40)
    assert r["statut"] == "revue"
    assert "cout de reparation inconnu" in r["motifs"]


def test_modele_non_documente_revue():
    r = evaluer({"titre": "iPhone 11 64 Go", "description": "Tres bon etat", "prix": 50}, cfg=defauts(), prix_euros=50)
    assert r["statut"] == "rejet"


def test_doublon_notification(tmp_path):
    a = {"url": "https://www.vinted.fr/items/12345-iphone", "titre": "iPhone 13", "prix": 80}
    b = {"url": "https://www.vinted.fr/items/12345-iphone-republication?utm=1", "titre": "iPhone 13", "prix": 80}
    assert not deja_notifiee(tmp_path, a)
    marquer_notifiee(tmp_path, a)
    assert deja_notifiee(tmp_path, b)


def test_changement_prix_recalcule(tmp_path):
    annonce = {"titre": "iPhone 13 128 Go ecran casse", "description": "Ecran casse", "prix": 80}
    avant = evaluer(annonce, root=tmp_path, prix_euros=80)
    assert avant["profit"] == 80.60
    sauver(tmp_path, {"revente": {"iPhone 13|128": 150}})
    apres = evaluer(annonce, root=tmp_path, prix_euros=80)
    assert apres["profit"] == 30.60
    assert apres["statut"] == "rejet"


def test_accessoires_et_recherche_rejetes():
    assert evaluer({"titre": "Coque iPhone 13", "description": "neuve", "prix": 5}, cfg=defauts(), prix_euros=5)["statut"] == "rejet"
    assert evaluer({"titre": "Recherche iPhone 13", "description": "achete iPhone", "prix": 100}, cfg=defauts(), prix_euros=100)["statut"] == "rejet"


def test_profit_minimum_defaut_40_et_port_5():
    d = defauts()
    assert d["profit_min"] == 40.0
    assert d["frais_port"] == 5.0
    assert d["frais_actifs"] is True
    assert d["seuil_pepite"] == 70.0
    assert d["seuil_batterie_pct"] == 82
    assert d["fraction_prix_suspect"] == 0.60
    r = evaluer({"titre": "iPhone 13 128 Go ecran casse", "description": "Ecran casse", "prix": 80}, cfg=d, prix_euros=80)
    assert r["prix_max"] == 120
    assert r["pepite"] is True
    r12 = evaluer({"titre": "iPhone 12 128 Go", "description": "Fonctionne parfaitement, batterie 90%", "prix": 219}, cfg=d, prix_euros=219)
    assert r12["statut"] == "rejet"
    assert r12["prix_max"] == 110
