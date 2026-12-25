from rotation_crm import rotation, mediane


def test_rotation():
    j = 86400
    article = dict(titre=" Kit DDR4 ", niche="ddr4", created_at=j, prix_achat_cts=900,
                   frais_vinted_cts=50, cout_reparation_cts=50)
    vendu = dict(article, statut="vendu", vendu_at=3*j, prix_revente_reel_cts=1200)
    r = rotation([vendu, dict(vendu, titre="kit ddr4", prix_revente_reel_cts=900),
                  dict(vendu, prix_revente_reel_cts=None), dict(article, statut="annule"),
                  dict(article, statut="recu")], 31*j)
    assert r["bilan"] == [dict(niche="ddr4", stock=1000, ventes=2, prix=1050,
                               marge=50, resultat=100, delai=2, roi=2.5)]
    assert r["argus"] == [dict(niche="ddr4", titre="kit ddr4", prix=1050, nombre=2)]
    assert r["dormants"][0]["jours"] == 30


def test_sans_historique():
    assert rotation([])["bilan"] == []
    assert mediane([110, 30, 50]) == 50
    assert mediane([]) is None
    r = rotation([dict(niche="iphone", titre="13", statut="vendu", prix_revente_reel_cts=0)])
    assert r["bilan"][0]["roi"] is None
    assert r["bilan"][0]["delai"] is None
