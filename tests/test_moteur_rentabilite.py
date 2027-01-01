from classification_annonce import classifier
from moteur_rentabilite import MODELES_SUIVIS, evaluer, defauts, sauver, charger, deja_notifiee, marquer_notifiee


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
    assert r["profit"] == 59.22
    assert r["pepite"] is False
    assert r["statut"] == "rejet"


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
    assert avant["profit"] == 59.22
    sauver(tmp_path, {"revente": {"iPhone 13|128": 150}})
    apres = evaluer(annonce, root=tmp_path, prix_euros=80)
    assert apres["profit"] == 9.22
    assert apres["statut"] == "rejet"


def test_accessoires_et_recherche_rejetes():
    assert evaluer({"titre": "Coque iPhone 13", "description": "neuve", "prix": 5}, cfg=defauts(), prix_euros=5)["statut"] == "rejet"
    assert evaluer({"titre": "Recherche iPhone 13", "description": "achete iPhone", "prix": 100}, cfg=defauts(), prix_euros=100)["statut"] == "rejet"


def test_profit_minimum_defaut_40_et_port_5():
    d = defauts()
    assert d["profit_min"] == 60.0
    assert d["frais_port"] == 5.0
    assert d["frais_actifs"] is True
    assert d["seuil_pepite"] == 90.0
    assert d["seuil_batterie_pct"] == 85
    assert d["fraction_prix_suspect"] == 0.60
    r = evaluer({"titre": "iPhone 13 128 Go ecran casse", "description": "Ecran casse", "prix": 80}, cfg=d, prix_euros=80)
    assert r["prix_max"] == 79
    assert r["pepite"] is False
    r12 = evaluer({"titre": "iPhone 12 128 Go", "description": "Fonctionne parfaitement, batterie 90%", "prix": 219}, cfg=d, prix_euros=219)
    assert r12["statut"] == "rejet"
    assert r12["prix_max"] is None


def _ecran_casse(modele, prix):
    return evaluer({"titre": f"{modele} ecran casse", "description": "Ecran casse, le reste fonctionne, batterie 90 %",
                    "prix": prix}, cfg=defauts(), prix_euros=prix)


def test_iphone_15_ecran_casse_evalue():
    r = _ecran_casse("iPhone 15 128 Go", 150)
    assert r["statut"] == "confirmee" and r["pepite"] is True
    assert r["profit"] == round(350 - 150 - 41.12 - r["frais"], 2)
    assert _ecran_casse("iPhone 15 128 Go", 300)["statut"] == "rejet"


def test_iphone_11_marge_du_calibrage():
    r = _ecran_casse("iPhone 11 64 Go", 20)
    assert (r["statut"], r["profit"], r["prix_max"]) == ("confirmee", 30, 20)
    trop_cher = _ecran_casse("iPhone 11 64 Go", 21)
    assert trop_cher["statut"] == "rejet" and "minimum 30 €" in trop_cher["motifs"][0]
    # Même marge de 30 € : insuffisante pour un autre modèle.
    autre = _ecran_casse("iPhone 15 128 Go", 350 - 41.12 - 5 - 30)
    assert autre["profit"] == 30 and autre["statut"] == "rejet" and "minimum 60 €" in autre["motifs"][0]


def test_marge_du_proprietaire_plus_haute_respectee():
    cfg = dict(defauts(), profit_min=80)
    annonce = {"titre": "iPhone 11 64 Go ecran casse", "description": "Ecran casse, batterie 90 %", "prix": 20}
    assert evaluer(annonce, cfg=cfg, prix_euros=20)["statut"] == "rejet"


def test_iphone_jamais_achete_automatiquement():
    import pilote
    from score_vendeur import autorise_achat_auto

    vendeur = {"vendeur": "lea", "avis_vendeur": 150, "note_vendeur": 4.9}
    ram = dict(vendeur, titre="Barrette DDR5 16 Go", description="Testee, fonctionne", niche="ddr5", prix=3000)
    assert autorise_achat_auto(ram)
    regle = {"coeur": "", "max_centimes": 10**9}
    assert pilote.correspond(ram, regle, 10**9)
    for modele in MODELES_SUIVIS:
        titre = modele + " ecran casse"
        for niche in ("iphone", "ddr5", ""):
            x = dict(vendeur, titre=titre, description="Ecran casse, batterie 90 %", niche=niche, prix=3000)
            assert not autorise_achat_auto(x), (modele, niche)
            assert not pilote.correspond(x, regle, 10**9), (modele, niche)


def test_prix_iphone_11_identiques_au_calibrage():
    import calibrage_autobuy
    import couts_reparation
    from moteur_rentabilite import REFERENCE

    for modele in ("iPhone 11", "iPhone 11 Pro", "iPhone 11 Pro Max"):
        pieces = couts_reparation.COUTS_PIECES[modele]
        assert REFERENCE[modele] == (calibrage_autobuy.revente_iphone(modele), pieces["ecran"], pieces["batterie"])


def test_ancienne_liste_de_modeles_elargie_une_fois(tmp_path):
    import json
    from moteur_rentabilite import ANCIENS_MODELES_SUIVIS, FICHIER

    fichier = tmp_path / FICHIER
    fichier.write_text(json.dumps({"modeles_suivis": ANCIENS_MODELES_SUIVIS}), encoding="utf-8")
    elargie = charger(tmp_path)["modeles_suivis"]
    assert "iPhone 15" in elargie and "iPhone 12 Mini" not in elargie
    # Un choix du propriétaire, avant ou après l'élargissement, reste intact.
    sauver(tmp_path, {"modeles_suivis": ANCIENS_MODELES_SUIVIS})
    assert charger(tmp_path)["modeles_suivis"] == [m for m in ANCIENS_MODELES_SUIVIS if m != "iPhone 12 Mini"]
    fichier.write_text(json.dumps({"modeles_suivis": ["iPhone 13"]}), encoding="utf-8")
    assert charger(tmp_path)["modeles_suivis"] == ["iPhone 13"]
