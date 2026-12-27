import json
from pathlib import Path

import grille_iphone as g
from antispam_discord import AntiSpam
import reglages_extra


def test_conditions_titres():
    assert g.detecter_modele("iPhone 13 128 Go") == "iPhone 13"
    assert g.detecter_condition("iPhone 13", "batterie à changer") == "batterie"
    assert g.detecter_condition("iPhone 12 Pro", "Face ID HS") == "face_id"
    assert g.detecter_condition("iPhone 14", "écran cassé") == "ecran"
    assert g.detecter_condition("iPhone 11", "vitre arrière cassée") == "vitre_arriere"
    assert g.detecter_condition("iPhone 15 Pro", "aucun défaut, tout fonctionne") == "parfait"
    assert g.detecter_condition("iPhone 13", "bloqué icloud") == "bloque_icloud"
    assert g.detecter_condition("iPhone 13", "écran cassé et batterie à changer") is None
    assert g.detecter_modele("iPhone") is None


def test_decision_case_et_prix():
    grille = g.grille_defaut()
    annonce = {"titre": "iPhone 13", "description": "écran cassé", "prix": 80}
    ok, motif = g.decision(annonce, grille, prix_euros=80)
    assert ok is False and motif == "case decochee"
    grille["cellules"]["iPhone 13"]["ecran"] = {"acheter": True, "prix_max": 90}
    assert g.decision(annonce, grille, prix_euros=80)[0] is True
    assert g.decision(annonce, grille, prix_euros=120)[0] is False
    grille["cellules"]["iPhone 13"]["bloque_icloud"]["acheter"] = False
    bloque = {"titre": "iPhone 13", "description": "bloqué icloud", "prix": 40}
    assert g.decision(bloque, grille, prix_euros=40)[0] is False


def test_persistance_grille(tmp_path):
    grille = g.grille_defaut()
    grille["cellules"]["iPhone 14 Pro"]["parfait"] = {"acheter": True, "prix_max": 250}
    g.sauver(tmp_path, grille)
    relu = g.charger(tmp_path)
    assert relu["cellules"]["iPhone 14 Pro"]["parfait"] == {"acheter": True, "prix_max": 250.0}
    assert relu["cellules"]["iPhone 11"]["bloque_icloud"]["acheter"] is False


def test_antispam_groupe_et_critique():
    lim = AntiSpam(2)
    assert lim.proposer("annonce A", maintenant=100)[0] is True
    assert lim.proposer("annonce B", maintenant=101)[0] is True
    assert lim.proposer("annonce C", maintenant=102)[0] is False
    assert lim.proposer("annonce D", maintenant=103)[0] is False
    resume = lim.vider_resume()
    assert resume and "2 alerte" in resume
    assert lim.proposer("URGENT paiement 3DS", critique=True, maintenant=104)[0] is True
    assert lim.proposer("Action requise captcha", maintenant=105)[0] is True


def test_reglages_toml_conserve_commentaires(tmp_path):
    chemin = tmp_path / "config.toml"
    chemin.write_text("# secret\ndry_run = false\n# garde\nleboncoin_actif = false\n", encoding="utf-8")
    reglages_extra.ecrire_toml({"leboncoin_actif": True, "antispam_max_par_minute": 4}, chemin)
    texte = chemin.read_text(encoding="utf-8")
    assert "# secret" in texte and "# garde" in texte
    assert "leboncoin_actif = true" in texte
    assert "antispam_max_par_minute = 4" in texte
    assert "dry_run = false" in texte
