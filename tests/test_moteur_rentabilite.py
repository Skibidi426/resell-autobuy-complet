import json

import pytest

import calibrage_autobuy
import couts_reparation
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
    assert r["profit"] == 13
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
    assert r["reparations"] == 72 + 30


def test_cout_inconnu_revue():
    cfg = defauts()
    cfg["pieces"]["iPhone 12"]["ecran"] = None
    r = evaluer({"titre": "iPhone 12 ecran casse", "description": "Ecran casse", "prix": 40}, cfg=cfg, prix_euros=40)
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
    assert avant["profit"] == 13
    cfg = charger(tmp_path)
    cfg["revente"]["iPhone 13|128"] = 150
    apres = evaluer(annonce, cfg=cfg, prix_euros=80)
    assert apres["profit"] == -37
    assert apres["statut"] == "rejet"


def test_accessoires_et_recherche_rejetes():
    assert evaluer({"titre": "Coque iPhone 13", "description": "neuve", "prix": 5}, cfg=defauts(), prix_euros=5)["statut"] == "rejet"
    assert evaluer({"titre": "Recherche iPhone 13", "description": "achete iPhone", "prix": 100}, cfg=defauts(), prix_euros=100)["statut"] == "rejet"


def test_profit_minimum_defaut_40_et_port_5():
    d = defauts()
    assert d["profit_min"] == 40.0
    assert d["frais_port"] == 5.0
    assert d["frais_actifs"] is True
    assert d["seuil_pepite"] == 90.0
    assert d["seuil_batterie_pct"] == 85
    assert d["fraction_prix_suspect"] == 0.60
    r = evaluer({"titre": "iPhone 13 128 Go ecran casse", "description": "Ecran casse", "prix": 80}, cfg=d, prix_euros=80)
    assert r["prix_max"] == calibrage_autobuy.prix_max_iphone("iPhone 13", ("ecran_casse", "batterie_faible"), 128) == 40
    assert r["pepite"] is False
    r12 = evaluer({"titre": "iPhone 12 128 Go", "description": "Fonctionne parfaitement, batterie 90%", "prix": 219}, cfg=d, prix_euros=219)
    assert r12["statut"] == "rejet"
    assert r12["prix_max"] is None


def _ecran_casse(modele, prix):
    return evaluer({"titre": f"{modele} ecran casse", "description": "Ecran casse, le reste fonctionne, batterie 90 %",
                    "prix": prix}, cfg=defauts(), prix_euros=prix)


def test_iphone_15_ecran_casse_evalue():
    r = _ecran_casse("iPhone 15 128 Go", 140)
    assert r["statut"] == "confirmee" and r["pepite"] is True
    assert r["profit"] == 345 - 140 - 105 - r["frais"]
    assert _ecran_casse("iPhone 15 128 Go", 300)["statut"] == "rejet"


def test_iphone_11_marge_du_calibrage():
    r = _ecran_casse("iPhone 11 64 Go", 17)
    assert (r["statut"], r["profit"], r["prix_max"]) == ("confirmee", 33, 17)
    trop_cher = _ecran_casse("iPhone 11 64 Go", 18)
    assert trop_cher["statut"] == "rejet" and "maximum calibré 17 €" in trop_cher["motifs"][0]
    # Même marge de 30 € : insuffisante pour un autre modèle.
    autre = _ecran_casse("iPhone 15 128 Go", 345 - 105 - 5 - 30)
    assert autre["profit"] == 30 and autre["statut"] == "rejet" and "minimum 40 €" in autre["motifs"][0]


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


@pytest.mark.parametrize("modele", MODELES_SUIVIS)
def test_une_seule_source_de_prix(modele):
    """Échoue si le moteur retrouve un jour sa propre table, différente du calibrage et des coûts de pièces."""
    grille, pieces = defauts(), couts_reparation.COUTS_PIECES[couts_reparation.normaliser_modele(modele)]
    reventes = {cle: v for cle, v in grille["revente"].items() if cle.split("|")[0] == modele}
    assert reventes and all(v == calibrage_autobuy.revente_iphone(modele, cle.split("|")[1]) for cle, v in reventes.items())
    assert (grille["pieces"][modele]["ecran"], grille["pieces"][modele]["batterie"]) == (pieces["ecran"], pieces["batterie"])
    for go in (256,) if modele == "iPhone 15 Pro Max" else (64, 128, 256):
        for texte, pannes in (("batterie 90 %", ("ecran_casse",)), ("batterie 70 %", ("ecran_casse", "batterie_faible"))):
            maxi = calibrage_autobuy.prix_max_iphone(modele, pannes, go)
            annonce = {"titre": f"{modele} {go} Go ecran casse", "description": f"Ecran casse, le reste fonctionne, {texte}"}
            r = evaluer(annonce, cfg=defauts(), prix_euros=max(maxi, 1))
            assert r["prix_max"] == maxi, (go, texte)
            assert maxi == 0 or r["statut"] == "confirmee", (go, texte, r["motifs"])
            assert evaluer(annonce, cfg=defauts(), prix_euros=maxi + 1)["statut"] == "rejet"


def test_plafonds_demandes_par_grok_bot():
    for modele, maxi in (("iPhone 12 128 Go", 33), ("iPhone 12 Pro 128 Go", 49), ("iPhone 13 mini 128 Go", 66), ("iPhone 13 128 Go", 80),
                         ("iPhone 15 Pro 128 Go", 234), ("iPhone 11 128 Go", 32), ("iPhone 11 Pro 128 Go", 29), ("iPhone 11 Pro Max 128 Go", 35)):
        assert _ecran_casse(modele, maxi)["statut"] == "confirmee" and _ecran_casse(modele, maxi + 1)["statut"] == "rejet", modele


ANNONCE_13 = {"titre": "iPhone 13 128 Go ecran casse", "description": "Ecran casse, le reste fonctionne, batterie 90 %"}


def test_grille_passee_a_la_main_jamais_plus_large_que_le_calibrage():
    cfg = defauts()
    cfg["revente"]["iPhone 13|128"], cfg["pieces"]["iPhone 13"]["ecran"] = 400, 10
    r = evaluer(ANNONCE_13, cfg=cfg, prix_euros=100)
    assert (r["statut"], r["prix_max"]) == ("rejet", 80)


def test_ancien_rentabilite_json_ne_ramene_pas_les_anciens_prix(tmp_path):
    """Fichier écrit avant la calibration unique : toute l'ancienne table y est recopiée."""
    ancien = {"revente": {"iPhone 12|128": 155, "iPhone 12 Pro|128": 160, "iPhone 13|256": 999, "iPhone 16|128": 500},
              "pieces": {"iPhone 12": {"ecran": None, "batterie": 20.05}, "iPhone 12 Pro": {"ecran": None}, "iPhone 13 Mini": {"ecran": None},
                         "iPhone 13": {"ecran": 34.40, "batterie": 21.38, "camera": 15}},
              "frais_port": 6.0}
    (tmp_path / "rentabilite.json").write_text(json.dumps(ancien), encoding="utf-8")

    def verifier(cfg):
        reference = defauts()
        for modele in MODELES_SUIVIS:
            assert {k: v for k, v in cfg["revente"].items() if k.split("|")[0] == modele} == {
                k: v for k, v in reference["revente"].items() if k.split("|")[0] == modele}
            assert all(cfg["pieces"][modele][p] == reference["pieces"][modele][p] for p in ("ecran", "batterie"))
        assert cfg["pieces"]["iPhone 13"]["camera"] == 15 and cfg["revente"]["iPhone 16|128"] == 500 and cfg["frais_port"] == 6.0

    verifier(charger(tmp_path))
    for titre in ("iPhone 12 128 Go", "iPhone 12 Pro 128 Go", "iPhone 13 mini 128 Go"):
        r = evaluer({"titre": titre + " ecran casse", "description": "Ecran casse, le reste fonctionne, batterie 90 %"}, root=tmp_path, prix_euros=30)
        assert r["statut"] == "confirmee" and "cout de reparation inconnu" not in r["motifs"], titre

    # Une sauvegarde du CRM ne fige plus ces prix, même si elle les envoie.
    verifier(sauver(tmp_path, {"frais_port": 6.0, "revente": {"iPhone 13|128": 400}, "pieces": {"iPhone 13": {"ecran": 1}}}))
    ecrit = json.loads((tmp_path / "rentabilite.json").read_text(encoding="utf-8"))
    assert ecrit["revente"] == {"iPhone 16|128": 500} and "ecran" not in ecrit["pieces"]["iPhone 13"]
    verifier(charger(tmp_path))


def test_batterie_inconnue_comptee_dans_le_plafond():
    cfg = dict(defauts(), profit_min=0)
    sans_batterie = dict(ANNONCE_13, description="Ecran casse, le reste fonctionne")
    assert evaluer(sans_batterie, cfg=cfg, prix_euros=60)["statut"] == "rejet"
    assert evaluer(sans_batterie, cfg=cfg, prix_euros=40)["statut"] == "confirmee"


def test_calibrage_illisible_aucun_prix_invente(tmp_path):
    (tmp_path / calibrage_autobuy.FICHIER).write_text("{abîmé", encoding="utf-8")
    r = evaluer({"titre": "iPhone 13 128 Go ecran casse", "description": "Ecran casse, batterie 90 %"}, root=tmp_path, prix_euros=50)
    assert r["statut"] == "revue" and r["prix_max"] is None and "calibrage illisible" in r["motifs"][-1]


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
