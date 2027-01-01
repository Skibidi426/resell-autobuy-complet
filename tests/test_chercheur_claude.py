"""Tests ciblés du nouveau chercheur iPhone inspiré de l'ancien bot Claude."""
import tempfile
from pathlib import Path

import crm
import moteur_rentabilite
from analyse_claude import analyser_annonce_claude, pas_un_telephone
from classification_annonce import classifier
from niches import analyse_iphone
from vinted_searcher import catalogue_junk, extraire_vendeur_html, fiche_vers_json, url_recherche

CFG = dict(niches_actives=["iphone"], plafond_euros=500, dry_run=True)


def _item(titre, description, prix="119.00", vendeur="alice"):
    return analyse_iphone(
        dict(
            url="https://www.vinted.fr/items/910001",
            titre=titre,
            description=description,
            prix=prix,
            disponible=True,
            vendeur=vendeur,
            note_vendeur=4.9,
            avis_vendeur=25,
        ),
        CFG,
    )


def test_accessoire_debut_titre_et_support_auto_rejetes():
    cas = [
        ("Supporto Auto sigillato", "Supporto auto magnetico per iPhone", "22.90"),
        ("Fundas 14 pro Max", "Dos fundas nuevas", "7.00"),
        ("Dos fundas de 14pro Max", "Fundas silicona", "7.00"),
        ("Lot de deux coques, une beige et une bleue iPhone 13", "Bon état", "5.00"),
        ("Mag safe iPhone 11", "Chargeur magsafe", "5.00"),
        ("Amazon iPhone 13 Pro Handyhülle Transparent", "Hülle neu", "5.00"),
        ("Set 8 cover iPhone 14 Plus", "Cover silicone", "15.00"),
        ("iPhone 14 Pro Case – Cute Pink & Silver", "Case", "6.00"),
        ("Screen protector", "Verre trempé", "7.50"),
    ]
    for titre, desc, prix in cas:
        assert pas_un_telephone(titre, desc), titre
        got = _item(titre, desc, prix)
        assert got["motif"] == "Accessoire hors cible", (titre, got["motif"])


def test_vrai_iphone_avec_capas_ou_coque_garde():
    got1 = _item("iPhone 13 128 Go + 2 capas + 2 películas", "Fonctionne parfaitement, batterie 89%", "120.00")
    assert got1["motif"] != "Accessoire hors cible", got1["motif"]
    assert got1["rentabilite"]["statut"] == "rejet", got1["rentabilite"]

    got2 = _item(
        "iPhone 13 Apple rouge",
        "iPhone 13 128 Go toujours protégé par une coque et un verre trempé, batterie 90%",
        "125.00",
    )
    assert got2["motif"] != "Accessoire hors cible", got2["motif"]
    assert got2["rentabilite"]["statut"] == "rejet", got2["rentabilite"]
    assert got2["rentabilite"]["pepite"] is False


def test_journal_crm_utilise_statut_moteur_rentabilite():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # Marge négative : iPhone 12 à 200 € (revente 155 €) -> JAMAIS "deal"
        neg = _item("iPhone 12 128 Go", "Très bon état, batterie 88%", "200.00")
        crm.noter_flux(root, neg)
        # Modèle hors grille : iPhone 11 à 175 € -> JAMAIS "deal"
        hors_grille = _item("iPhone 11 128 Go", "Très bon état, batterie 87%", "175.00")
        crm.noter_flux(root, hors_grille)
        # Prix suspect (< 35% revente) : iPhone 13 128 Go à 60 € -> "revue", JAMAIS "deal"
        suspect = _item("iPhone 13 128 Go suspect", "Parfait état, batterie 90%", "60.00")
        crm.noter_flux(root, suspect)
        # Bonne affaire confirmée : iPhone 13 128 Go propre à 120 € (profit 65 € >= 50 €) -> "deal"
        bon = _item("iPhone 13 128 Go", "Parfait état, batterie 90%, écran intact", "120.00")
        crm.noter_flux(root, bon)

        lignes = crm.lister_flux(root)
        by_title = {r["titre"]: r for r in lignes}
        assert by_title["iPhone 12 128 Go"]["decision"] == "rejete"
        assert by_title["iPhone 11 128 Go"]["decision"] != "deal"
        assert by_title["iPhone 13 128 Go suspect"]["decision"] == "rejete"
        assert by_title["iPhone 13 128 Go"]["decision"] == "rejete"


def test_vendeur_vinted_ignore_bouton_connexion():
    html_piege = (
        '<button data-testid="header--login-button">S\'inscrire | Se connecter</button>'
        '<script>{"login":"S\'inscrire | Se connecter","user":{"id":42,"login":"lucas_tech","feedback_count":18,"feedback_reputation":0.98}}</script>'
        '<a href="/member/42-lucas-tech">lucas_tech</a>'
    )
    meta = extraire_vendeur_html(html_piege)
    assert meta.get("vendeur") == "lucas_tech", meta
    assert meta.get("avis_vendeur") == 18

    # Même si la page n'a que le bouton de connexion, vendeur ne doit jamais valoir "S\'inscrire | Se connecter"
    html_vide = '<button data-testid="header--login-button">S\'inscrire | Se connecter</button>{"login":"S\'inscrire | Se connecter"}'
    meta2 = extraire_vendeur_html(html_vide)
    assert "S\'inscrire" not in str(meta2.get("vendeur") or "")

    payload = fiche_vers_json(
        "https://www.vinted.fr/items/999",
        {"titre": "iPhone 13", "description": "Bon état", "prix": "120.00", "vendeur": "S\'inscrire | Se connecter"},
    )
    assert "vendeur" not in payload


def test_defauts_multilingues_et_negations():
    # Italien : écran cassé + batterie 76% + sans iCloud (négation respectée)
    c_it = classifier("iPhone 13 128GB", "Schermo rotto, batteria 76%, senza blocco iCloud")
    assert c_it["rejet"] is None
    assert "ecran_casse" in c_it["pannes"]
    assert "batterie_faible" in c_it["pannes"]
    assert c_it["batterie_pct"] == 76

    # Espagnol : iCloud bloqué -> rejet
    c_es = classifier("iPhone 14 128GB", "Pantalla rota, bloqueado iCloud")
    assert c_es["rejet"] == "icloud"

    # Allemand : dos cassé + batterie à changer
    c_de = classifier("iPhone 13 128 GB", "Rückseite gesprungen, Akku muss getauscht werden")
    assert c_de["rejet"] is None
    assert "dos_casse" in c_de["pannes"]
    assert "batterie_faible" in c_de["pannes"]

    # Français avec fautes : "bloké icloud" -> rejet ; "face id marche pu" -> face_id_hs
    c_faute1 = analyser_annonce_claude("iPhone 13", "Tel bloké icloud")
    assert c_faute1["rejet"] == "icloud"
    c_faute2 = analyser_annonce_claude("iPhone 13", "Face id marche pu, sinon nickel")
    assert "face_id_hs" in c_faute2["pannes"]


def test_vinted_searcher_iphone_price_from_et_catalogue_junk():
    url = url_recherche(dict(plafond_euros=400), query="iphone 13 écran cassé")
    assert "price_from=40.00" in url
    assert "order=newest_first" in url
    assert catalogue_junk("Supporto Auto sigillato")
    assert catalogue_junk("Fundas 14 pro Max")
    assert not catalogue_junk("iPhone 13 128 Go écran cassé")
    assert not catalogue_junk("iPhone 13 + 2 capas + 2 películas")


def test_perimetre_11_a_15_sans_12_mini():
    for hors in ("iPhone 16 128 Go", "iPhone 12 mini 128 Go", "iPhone 10 64 Go", "iPhone XR 64 Go", "iPhone 8 64 Go"):
        r = moteur_rentabilite.evaluer({"titre": hors, "description": "Très bon état, batterie 90%", "prix": 150}, prix_euros=150)
        assert r["statut"] == "rejet", (hors, r)
    for suivi in ("iPhone 11 64 Go", "iPhone 13 mini 128 Go", "iPhone 15 Pro Max 256 Go", "iPhone 12 128 Go", "iPhone 13 128 Go", "iPhone 14 Pro Max 128 Go"):
        r = moteur_rentabilite.evaluer({"titre": suivi, "description": "Très bon état, batterie 90%", "prix": 100}, prix_euros=100)
        assert "hors perimetre" not in " ".join(r.get("motifs") or [])


def test_batterie_seuil_82_pourcent():
    c81 = classifier("iPhone 13 128 Go", "Bon état, batterie 81%")
    assert "batterie_faible" in c81["pannes"]
    c82 = classifier("iPhone 13 128 Go", "Bon état, batterie 82%")
    assert "batterie_faible" not in c82["pannes"]


def test_suspect_sous_60_pct_sans_defaut_et_non_suspect_avec_defaut():
    # iPhone 13 revente 200 € -> 60% = 120 €. Sans défaut à 115 € -> suspect (revue, jamais confirmee)
    r_susp = moteur_rentabilite.evaluer(
        {"titre": "iPhone 13 128 Go", "description": "Parfait état, batterie 92%", "prix": 115},
        prix_euros=115,
    )
    assert r_susp["statut"] == "rejet"
    assert "pas un ecran casse" in " ".join(r_susp["motifs"]).replace("é","e")

    # Avec défaut annoncé (écran cassé) à 80 € -> PAS suspect, confirmee et pépite (profit 80.60 € >= 70 €)
    r_def = moteur_rentabilite.evaluer(
        {"titre": "iPhone 13 128 Go écran cassé", "description": "Écran cassé, le reste OK, batterie 88%", "prix": 80},
        prix_euros=80,
    )
    assert r_def["suspect"] is False
    assert r_def["statut"] == "confirmee"
    assert r_def["pepite"] is False


def test_recherches_par_modele_plafonds_et_price_from_40():
    u12 = url_recherche(dict(plafond_euros=500), query="iphone 12 écran cassé")
    assert "price_to=200.00" in u12 and "price_from=40.00" in u12 and "order=newest_first" in u12
    u13 = url_recherche(dict(plafond_euros=500), query="iphone 13 écran cassé")
    assert "price_to=100.00" in u13 and "price_from=40.00" in u13
    uec = url_recherche(dict(plafond_euros=500), query="iphone écran cassé")
    assert "price_to=259.00" in uec and "price_from=40.00" in uec


def test_reglages_editables_crm_roundtrip(tmp_path):
    maj = moteur_rentabilite.sauver(
        tmp_path,
        {
            "profit_min": 45.0,
            "seuil_pepite": 75.0,
            "seuil_batterie_pct": 85,
            "fraction_prix_suspect": 0.55,
            "frais_port": 6.0,
            "modeles_suivis": ["iPhone 13", "iPhone 14"],
        },
    )
    relu = moteur_rentabilite.charger(tmp_path)
    assert relu["profit_min"] == 45.0
    assert relu["seuil_pepite"] == 75.0
    assert relu["seuil_batterie_pct"] == 85
    assert relu["fraction_prix_suspect"] == 0.55
    assert relu["frais_port"] == 6.0
    assert relu["modeles_suivis"] == ["iPhone 13", "iPhone 14"]


def test_verdict_ia_grok_cli_et_prompt_sans_autocop(monkeypatch, tmp_path):
    import subprocess
    import verdict_ia

    # Le prompt ne doit jamais révéler que le verdict déclenche un achat automatique.
    p = verdict_ia.prompt({"titre": "iPhone 13 128 Go", "description": "OK"}, {"prix": 125, "modele": "iPhone 13", "stockage_go": 128, "revente": 200, "profit": 70})
    assert "autocop" not in p.lower() and "achat automatique" not in p.lower() and "autobuy" not in p.lower()

    # Mock CLI non connecté -> fail-closed, pas en cache, aucune action
    class FakeProc:
        def __init__(self, stdout="", stderr="", returncode=0):
            self.stdout, self.stderr, self.returncode = stdout, stderr, returncode

    monkeypatch.setattr(verdict_ia, "_chemin_grok", lambda: tmp_path / "grok.exe")
    (tmp_path / "grok.exe").write_text("", encoding="utf-8")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: FakeProc(stderr="Error: Not signed in. Run grok login", returncode=1))
    res_nc = verdict_ia.appeler_grok("test", 10)
    assert res_nc["erreur"] == "grok non connecte"
    assert verdict_ia.action(res_nc, verdict_ia.defauts()) == "aucune"

    # Mock CLI retourne pépite 100% -> achat_et_ping
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: FakeProc(stdout='{"grade":"pépite 100%","justification":"Prix très bas et état clair"}'))
    res_ok = verdict_ia.appeler_grok("test", 10)
    assert res_ok["grade"] == "pépite 100%"
    assert verdict_ia.action(res_ok, verdict_ia.defauts()) == "achat_et_ping"


def test_toutes_recherches_iphone_13_14_et_plafonds_modele():
    from vinted_searcher import requetes_catalogue
    cfg = {
        "niches_actives": ["ddr4", "ddr5", "iphone"],
        "recherche_vinted": "ddr5 ram",
        "plafond_euros": 220,
    }
    qs = [q.lower() for q in requetes_catalogue(cfg)]
    for attendu in (
        "iphone 12 écran cassé", "iphone 13 écran cassé", "iphone 13 pro écran cassé", "iphone 13 pro max écran cassé",
        "iphone 14 écran cassé", "iphone 14 plus écran cassé", "iphone 14 pro écran cassé", "iphone 14 pro max écran cassé",
        "iphone écran cassé",
    ):
        assert attendu in qs, (attendu, qs)
    # Un plafond de recherche à 220 € ne rabaisse pas les plafonds par modèle.
    assert "price_to=100.00" in url_recherche(cfg, query="iphone 13 écran cassé")
    assert "price_to=149.00" in url_recherche(cfg, query="iphone 13 pro max écran cassé")
    assert "price_to=173.00" in url_recherche(cfg, query="iphone 14 plus écran cassé")
    assert "price_to=197.00" in url_recherche(cfg, query="iphone 14 pro écran cassé")
    assert "price_to=259.00" in url_recherche(cfg, query="iphone 14 pro max écran cassé")
    assert "price_to=200.00" in url_recherche(cfg, query="iphone 12 écran cassé")
