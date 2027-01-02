"""Étiquettes des annonces : textes inventés, aucune annonce réelle, aucun accès réseau."""
import json
import sqlite3
from contextlib import closing

import pytest

import avis_claude as A
import etiquettes_annonce as E

URL = "https://www.vinted.fr/items/1234567890-iphone"


def lues(texte, **champs):
    x = {"titre": "iPhone 13 Pro 128 Go", "description": texte, **champs}
    return {e["etiquette"]: e["valeur"] for e in E.lire(x) if e["etiquette"] not in E.LIBRES and e["valeur"] != "inconnue"}


@pytest.mark.parametrize("texte,attendu", [
    ("batterie 75%", {"batterie": "a_changer"}),
    ("BH 78", {"batterie": "a_changer"}),
    ("Battery health 85 %", {"batterie": "ok"}),
    ("Santé de la batterie :\n79 %", {"batterie": "a_changer"}),
    ("capacité maximale 80 %", {"batterie": "ok"}),
    ("batterie à changer", {"batterie": "a_changer"}),
    ("batterie neuve", {"batterie": "ok"}),
    ("batterie chargée à 50 %", {}),
    ("écran fissuré", {"ecran": "casse"}),
    ("le tactile ne répond plus", {"ecran": "casse"}),
    ("écran sans rayure, coque abîmée", {"ecran": "parfait", "chassis": "abime"}),
    ("aucune rayure sur l'écran", {"ecran": "parfait"}),
    ("petite rayure coque", {"chassis": "raye"}),
    ("écran cassé mais dos nickel", {"ecran": "casse", "chassis": "parfait"}),
    ("écran cassé dos nickel batterie 90%", {"ecran": "casse", "chassis": "parfait", "batterie": "ok"}),
    ("batterie ok petite rayure écran", {"batterie": "ok", "ecran": "raye"}),
    ("écran parfait sauf petite rayure", {"ecran": "raye"}),
    ("l'écran et le dos sont cassés", {"ecran": "casse", "chassis": "abime"}),
    ("écran arrière fissuré", {"chassis": "abime"}),
    ("face arrière : la vitre est fissurée", {"chassis": "abime"}),
    ("caméra arrière cassée", {"camera": "hs"}),
    ("Face ID ne marche plus, caméra floue", {"face_id": "hs", "camera": "hs"}),
    ("plus de Face ID", {"face_id": "hs"}),
    ("touch id HS", {"touch_id": "hs"}),
    ("iCloud bloqué", {"icloud": "verrouille"}),
    ("bloqué SFR", {"operateur": "bloque"}),
    ("écran non d'origine", {"pieces": "non_origine"}),
    ("vendu avec boîte et câble", {"boite": "oui"}),
    ("vendu pour pièces", {"pour_pieces": "oui"}),
    # Ce qui est nié, réparé ou parle d'un accessoire ne devient jamais un défaut.
    ("jamais eu d'écran cassé", {}),
    ("écran pas cassé", {}),
    ("Débloqué iCloud et tout opérateur", {}),
    ("débloque icloud", {}),
    ("pas de blocage iCloud, non bloqué opérateur", {}),
    ("sans boîte", {}),
    ("chargeur non d'origine", {}),
    ("verre trempé cassé mais écran intact", {"ecran": "parfait"}),
    ("vendu avec coque de protection neuve", {}),
    ("Face ID OK", {}),
    ("parfait état de fonctionnement", {}),
    ("écran changé", {}),
])
def test_textes_varies(texte, attendu):
    assert lues(texte) == attendu


def test_extrait_confiance_modele_et_batterie_inconnue():
    r = {e["etiquette"]: e for e in E.lire({"titre": "iPhone 13 Pro 256 Go", "description": "Très propre. Petite rayure sur la coque."})}
    assert r["modele"]["valeur"] == "iPhone 13 Pro" and r["stockage"]["valeur"] == "256 Go"
    assert r["batterie"]["valeur"] == "inconnue"
    assert r["chassis"]["extrait"] == "Petite rayure sur la coque" and 0 < r["chassis"]["confiance"] <= 1


def test_contradiction_le_plus_grave_avec_moins_de_confiance():
    r = {e["etiquette"]: e for e in E.lire({"titre": "iPhone 13 écran cassé", "description": "écran nickel"})}
    assert r["ecran"]["valeur"] == "casse" and r["ecran"]["confiance"] <= 0.6


def test_sante_relevee_et_article_qui_n_est_pas_un_telephone():
    assert lues("", batterie_pct=79) == {"batterie": "a_changer"}
    assert E.lire({"titre": "Coque iPhone 13 transparente", "description": "petite rayure"}) == []
    assert E.lire({"titre": "Barrette DDR5 16 Go", "niche": "ddr5"}) == []
    assert E.lire({}) == []


def annonce(**k):
    return dict(dict(url=URL, titre="iPhone 13 128 Go", niche="iphone", prix=12000, description="écran fissuré, batterie 75%"), **k)


def test_nouvelle_annonce_etiquetee_puis_corrigee_par_claude(tmp_path):
    assert A.proposer(tmp_path, annonce())
    x = A.prendre(tmp_path)
    assert {"etiquette": "ecran", "valeur": "casse", "extrait": "écran fissuré"} in json.loads(
        A.afficher(tmp_path, dict(x, photos=[])).split("\n", 1)[1].split("\nTexte du vendeur")[0])["etiquettes"]
    rapport = dict(avis="PASSER", note=3, justification="Trop cher.", modele="iPhone 13", etat="Écran rayé",
                   etiquettes=[dict(etiquette="ecran", valeur="raye", extrait="photo 2")])
    A.rediger(tmp_path, x["cle"], rapport)
    # Une baisse de prix relit le texte sans effacer la correction.
    assert A.proposer(tmp_path, annonce(prix=11000))
    r = {e["etiquette"]: e for e in E.de(tmp_path, x["cle"])}
    assert (r["ecran"]["valeur"], r["ecran"]["origine"]) == ("raye", "claude")
    assert (r["batterie"]["valeur"], r["batterie"]["origine"]) == ("a_changer", "texte")


def test_etiquette_inconnue_refusee():
    for mauvaise in ("ecran", [dict(etiquette="ecran", valeur="neuf")], [dict(etiquette="couleur", valeur="bleu")], ["ecran"]):
        with pytest.raises(ValueError):
            E.valider(mauvaise)


def test_panne_des_etiquettes_n_empeche_ni_l_avis_ni_l_alerte(tmp_path, monkeypatch):
    monkeypatch.setattr(E, "lire", lambda x: 1 / 0)
    assert A.proposer(tmp_path, annonce()) and A.etiquettes(annonce()) == ""


def test_relancer_sur_tout_ce_qui_est_enregistre(tmp_path):
    with closing(sqlite3.connect(tmp_path / "ram.sqlite")) as db, db:
        db.execute("CREATE TABLE events(id INTEGER PRIMARY KEY,url TEXT,data TEXT,ts REAL,ms REAL)")
        db.execute("INSERT INTO events(url,data) VALUES(?,?)", (URL, json.dumps(annonce())))
        db.execute("INSERT INTO events(url,data) VALUES(?,?)", (URL.replace("1234567890", "1234567891"), "abîmé"))
    with closing(sqlite3.connect(tmp_path / "crm.sqlite")) as db, db:
        db.execute("CREATE TABLE inventaire(id INTEGER PRIMARY KEY, niche TEXT, titre TEXT, url TEXT, notes TEXT)")
        db.execute("INSERT INTO inventaire VALUES(7,'iphone','iPhone 13',?,'Face ID HS')", (URL,))
    for _ in range(2):  # relancer deux fois donne le même résultat
        assert E.relancer(tmp_path) == (2, 3)
    stock = {e["etiquette"]: e["valeur"] for e in E.de(tmp_path, "stock:7")}
    assert stock["face_id"] == "hs" and stock["ecran"] == "casse"
    assert {e["etiquette"] for e in E.de(tmp_path, "vinted:1234567890")} >= {"modele", "ecran", "batterie"}


def test_base_illisible_n_empeche_pas_la_relecture(tmp_path, monkeypatch):
    def verrouillee(*a):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(E, "de", verrouillee)
    assert A.proposer(tmp_path, annonce())
    assert '"etiquettes": []' in A.afficher(tmp_path, dict(A.prendre(tmp_path), photos=[]))


@pytest.mark.parametrize("simulation,dossier", [(True, "simulation"), (False, "local")])
def test_commandes_lancees_dans_le_dossier_du_bot(tmp_path, monkeypatch, capsys, simulation, dossier):
    import searcher

    monkeypatch.setattr(searcher, "ROOT", tmp_path)
    monkeypatch.setattr(searcher, "config", lambda: {"dry_run": simulation})
    (tmp_path / dossier).mkdir()
    assert A.proposer(tmp_path / dossier, annonce())
    assert E.main(["relancer"]) == 0
    assert "1 téléphones étiquetés sur 1 fiches" in capsys.readouterr().out
    assert A.main(["attendre", "--minutes", "0"]) == 0
    assert "ANNONCE À RELIRE vinted:1234567890" in capsys.readouterr().out


def test_ligne_sur_les_cartes_discord():
    from embed_alerte_iphone import construire
    from salon_annonces import carte

    attendu = "Écran cassé · Batterie à changer"
    assert [f["value"] for f in construire(annonce())["fields"] if "Étiquettes" in f["name"]] == [attendu]
    assert [f.value for f in carte(annonce()).fields if f.name == "Étiquettes"] == [attendu]
    ram = annonce(titre="Barrette DDR5 16 Go", niche="ddr5", description="testée")
    assert not [f for f in carte(ram).fields if f.name == "Étiquettes"]
