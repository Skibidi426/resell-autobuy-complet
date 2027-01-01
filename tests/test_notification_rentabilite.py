from concurrent.futures import ThreadPoolExecutor

import pytest

from antispam_discord import AntiSpam
from notification_rentabilite import formater, notifier_si_confirmee, resume_revues

R = dict(statut="confirmee", modele="iPhone 14 Pro Max", stockage_go=256,
         prix=180, revente=380.50, detail_pieces=[dict(piece="écran", cout=41),
         dict(piece="batterie", cout=19.75)], frais=10.25, investissement=251,
         profit=129.50, roi=51.6, prix_max=200, score=83, confiance=94,
         risques=["historique inconnu"], classification=dict(pannes=["ecran_casse", "batterie_faible"]))
A = dict(titre="Téléphone - iPhone 14 PRO MAX", url="https://www.vinted.fr/items/12345-iphone")


def test_format():
    texte = formater(R, A)
    for champ in ["iPhone 14 Pro Max", "256 Go", "180.00 €", "380.50 €", "ecran_casse",
                  "batterie_faible", "écran 41.00 €", "batterie 19.75 €", "10.25 €",
                  "251.00 €", "129.50 €", "51.6 %", "200.00 €", "83/100", "94/100",
                  "historique inconnu", A["url"]]:
        assert champ in texte
    assert len(texte) <= 2000


def test_format_inconnu_et_mentions():
    texte = formater(dict(R, detail_pieces=[dict(piece="dos", cout=None)],
                          risques=["@everyone" * 800], roi=None, profit=None), A)
    assert "dos inconnu" in texte and "@everyone" not in texte
    assert "None" not in texte and len(texte) <= 2000 and A["url"] in texte


@pytest.mark.parametrize("statut", ["revue", "rejet", None, "confirmee "])
def test_statut_strict(tmp_path, statut):
    assert notifier_si_confirmee(tmp_path, dict(R, statut=statut), A) is None
    assert not list(tmp_path.iterdir())
    assert notifier_si_confirmee(tmp_path, R, A) == formater(R, A)


def test_doublon_et_republication(tmp_path):
    assert notifier_si_confirmee(tmp_path, R, A)
    assert not notifier_si_confirmee(tmp_path, R, A, antispam=AntiSpam())
    modif = dict(titre="Nouvelle offre", url="https://vinted.fr/items/12345-autre?x=3#photos")
    assert not notifier_si_confirmee(tmp_path, dict(R, prix=99), modif)
    republication = dict(titre=" TELEPHONE   iphone 14 pro-max!", url="https://vinted.fr/items/23456")
    assert not notifier_si_confirmee(tmp_path, dict(R, prix="180,00"), republication)
    assert not notifier_si_confirmee(tmp_path, R, dict(republication, titre="modifié"))
    assert notifier_si_confirmee(tmp_path, dict(R, prix=181),
                                 dict(republication, url="https://vinted.fr/items/34567"))


def test_course_et_isolation(tmp_path):
    with ThreadPoolExecutor(4) as pool:
        resultats = list(pool.map(lambda _: notifier_si_confirmee(tmp_path, R, A), range(8)))
    assert sum(map(bool, resultats)) == 1
    assert notifier_si_confirmee(tmp_path / "autre", R, A)


def test_limite_commune_et_urgence(tmp_path):
    limite = AntiSpam(max_par_minute=1)
    assert notifier_si_confirmee(tmp_path, R, A, antispam=limite)
    b = dict(titre="urgence captcha paiement", url="https://vinted.fr/items/87654")
    assert notifier_si_confirmee(tmp_path, R, b, antispam=limite) is None
    assert limite.proposer("urgence paiement")[0]
    assert "1 alerte" in limite.vider_resume()
    assert notifier_si_confirmee(tmp_path, R, b, antispam=AntiSpam())


def test_resume_filtre():
    assert resume_revues([R, dict(R, statut="rejet")]) is None
    revue = dict(R, statut="revue", motifs=["capacité douteuse"])
    texte = resume_revues([R, (revue, A), dict(R, statut="rejet")])
    assert "Revue manuelle · 1" in texte and A["url"] in texte and "capacité douteuse" in texte
    assert len(resume_revues([revue] * 100)) <= 2000


def test_charges_et_reserve():
    texte = formater(dict(R, charges=8.50, reserve=20), A)
    assert "charges 8.50 €" in texte and "réserve 20.00 €" in texte


def test_identite_titre_seul(tmp_path):
    a = dict(titre="Téléphone 14 Pro")
    assert notifier_si_confirmee(tmp_path, R, a)
    assert not notifier_si_confirmee(tmp_path, R, dict(titre="TELEPHONE-14 pro"))
    assert not notifier_si_confirmee(tmp_path, R, {})


def _a(ident, **k):
    return dict(titre="iPhone 13", url=f"https://www.vinted.fr/items/{ident}-x", **k)


def test_deux_vendeurs_differents_sont_deux_annonces(tmp_path):
    assert notifier_si_confirmee(tmp_path, R, _a(10001, vendeur="lea"))
    assert notifier_si_confirmee(tmp_path, R, _a(10002, vendeur="tom"))


@pytest.mark.parametrize("prix,rappel", [(180, False), (175, False), (160, True), (185, True)])
def test_meme_vendeur_republie(tmp_path, prix, rappel):
    assert notifier_si_confirmee(tmp_path, R, _a(10001, vendeur="Lea"))
    r = dict(R, prix=prix)
    assert bool(notifier_si_confirmee(tmp_path, r, _a(10002, vendeur="lea"))) is rappel
    assert r.get("republication") == (None if rappel else "sure")


@pytest.mark.parametrize("avant,apres", [({}, {}), (dict(vendeur="lea"), {}), ({}, dict(vendeur="lea"))])
def test_vendeur_inconnu_republication_incertaine(tmp_path, avant, apres):
    assert notifier_si_confirmee(tmp_path, R, _a(10001, **avant))
    r = dict(R)
    assert notifier_si_confirmee(tmp_path, r, _a(10002, **apres)) is None
    assert r["republication"] == "incertaine"
