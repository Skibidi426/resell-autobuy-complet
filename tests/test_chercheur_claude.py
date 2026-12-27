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
    assert got1["rentabilite"]["statut"] == "confirmee", got1["rentabilite"]

    got2 = _item(
        "iPhone 13 Apple rouge",
        "iPhone 13 128 Go toujours protégé par une coque et un verre trempé, batterie 90%",
        "119.00",
    )
    assert got2["motif"] != "Accessoire hors cible", got2["motif"]
    assert got2["rentabilite"]["statut"] == "confirmee", got2["rentabilite"]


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
        assert by_title["iPhone 13 128 Go suspect"]["decision"] == "revue"
        assert by_title["iPhone 13 128 Go"]["decision"] == "deal"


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
    url = url_recherche(dict(plafond_euros=400), query="iphone 13")
    assert "price_from=40.00" in url
    assert "order=newest_first" in url
    assert catalogue_junk("Supporto Auto sigillato")
    assert catalogue_junk("Fundas 14 pro Max")
    assert not catalogue_junk("iPhone 13 128 Go écran cassé")
    assert not catalogue_junk("iPhone 13 + 2 capas + 2 películas")
