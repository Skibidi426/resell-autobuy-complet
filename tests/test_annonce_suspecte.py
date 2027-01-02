
from moteur_rentabilite import evaluer, defauts
from verdict_ia import est_candidat

CFG_IA = {"ia_actif": True, "seuil_ia": 30}


def test_iphone_13_pro_20_suspect_pas_candidat():
    r = evaluer({"titre": "iphone 13 pro", "description": "", "prix": 20}, cfg=defauts(), prix_euros=20)
    assert r["statut"] == "rejet"
    assert "pas un écran cassé" in " ".join(r["motifs"])
    assert not est_candidat(r, CFG_IA, {"titre": "iphone 13 pro"})


def test_cas_obligatoires_inchanges():
    r = evaluer({"titre": "iPhone 13 128 Go ecran casse", "description": "Ecran casse", "prix": 80}, cfg=defauts(), prix_euros=80)
    assert r["profit"] == 200 - 80 - 72 - 30 - 5 and r["statut"] == "rejet"
    r = evaluer({"titre": "iPhone 12 128 Go", "description": "Fonctionne parfaitement, batterie 90%", "prix": 219}, cfg=defauts(), prix_euros=219)
    assert r["statut"] == "rejet"
    r = evaluer({"titre": "iPhone 13 128 Go ecran casse", "description": "Ecran casse", "prix": 130}, cfg=defauts(), prix_euros=130)
    assert r["statut"] == "rejet"


def test_capacite_inconnue_pas_candidat():
    r = evaluer({"titre": "iPhone 13", "description": "Tres bon etat", "prix": 103}, cfg=defauts(), prix_euros=103)
    assert r["statut"] == "rejet"
    assert r.get("stockage_go") in (None, 0)
    assert not est_candidat(r, CFG_IA, {"titre": "iPhone 13"})


def test_fraction_configurable():
    cfg = defauts()
    cfg["fraction_prix_suspect"] = 0.05
    r = evaluer({"titre": "iphone 13 pro", "description": "", "prix": 20}, cfg=cfg, prix_euros=20)
    assert "annonce suspecte" not in (r.get("motifs") or [])
