"""Photos cachées, état Vinted et vendeur sans avis, sans ouvrir de page en plus."""
import json

import pytest

import avis_claude
import salon_annonces
import searcher
import style_discord
import vinted_searcher as vs


def photo(n, taille="f800"):
    return f"https://images1.vinted.net/t/0{n}_abc/{taille}/17{n}.webp?s=sig{n}"


GALERIE = [photo(n) for n in range(1, 6)]
LISTE = json.dumps([{"id": n, "url": photo(n)} for n in range(1, 8)])
AUTRE = json.dumps([{"id": n, "url": photo(n)} for n in (91, 92)])


@pytest.mark.parametrize("echappe", [False, True], ids=["json", "json_dans_un_script"])
def test_photos_cachees_ajoutees_sans_celles_des_annonces_similaires(echappe):
    page = f'{{"photos":{AUTRE}}},{{"photos": {LISTE},"id":1}}'
    if echappe:
        page = json.dumps(page)
    assert vs.completer_photos(f"<script>{page}</script>", GALERIE) == [photo(n) for n in range(1, 8)]


@pytest.mark.parametrize("page", ["", '{"photos":[', f'{{"photos":{AUTRE}}}', '{"photos":[1,null,{"url":3}]}'])
def test_galerie_gardee_si_rien_de_sur(page):
    assert vs.completer_photos(page, GALERIE) == GALERIE


def test_apercu_court_puis_liste_complete():
    court = json.dumps([{"url": photo(n)} for n in range(1, 6)])
    assert vs.completer_photos(f'{{"photos":{court}}},{{"photos":{LISTE}}}', GALERIE) == [photo(n) for n in range(1, 8)]


def test_huit_photos_au_plus():
    page = json.dumps({"photos": [{"url": photo(n)} for n in range(1, 21)]})
    assert len(vs.completer_photos(page, GALERIE)) == vs.MAX_PHOTOS_FICHE


@pytest.mark.parametrize("page,etat", [
    ('<div data-testid="item-attributes-status"><span>État</span><span>Bon état</span></div><p>Très bon état</p>', "Bon état"),
    ('<div data-testid="item-attributes-status">Bon état</div>', "Bon état"),
    ('<div data-testid="item-attributes-status">vendu en Bon état</div>', ""),
    # La balise marquée est vide : l'état d'une annonce recommandée, ou un libellé ailleurs, ne la remplace pas.
    ('<div data-testid="item-attributes-status"></div><h2>Annonces similaires</h2><p>Bon état</p>', ""),
    ('<div data-testid="item-attributes-status"></div><div><span>État</span></div><div>Bon état</div>', ""),
    ('<div data-testid="item-attributes-status"><div>État</div><div>Satisfaisant</div></div><p>Bon état</p>', "Satisfaisant"),
    ('<div data-testid="item-attributes-status">Bon état<h2>Annonces similaires</h2><p>Satisfaisant</p>', ""),
    ("<div><span>État</span></div><div><span> Pas entièrement fonctionnel </span></div>", "Pas entièrement fonctionnel"),
    ("<dt>État</dt><dd>Bon état</dd><dt>État</dt><dd>Satisfaisant</dd>", ""),
    # Seule une annonce recommandée affiche un état : il n'est jamais attribué à la fiche.
    ('<h1>iPhone 13</h1><h2>Annonces similaires</h2><p>Bon état</p>', ""),
    ('<h1>iPhone 13</h1><div data-testid="product-item-id-2--status"><p>Bon état</p></div>', ""),
    ("<p>vendu en Bon état général</p>", ""),
    ("", ""),
])
def test_etat_vinted_lu_ou_laisse_vide(page, etat):
    assert vs.extraire_etat_html(page) == etat


def test_etat_de_la_page_jusqu_a_l_alerte_et_l_avis(tmp_path):
    fiche = dict(titre="Barrette DDR5 16 Go", description="DDR5 16 Go DIMM", prix="40", etat_vinted="Bon état",
                 disponible=True)
    d = vs.fiche_vers_json("https://www.vinted.fr/items/1", fiche)
    cfg = dict(searcher.config(), niches_actives=["ddr5"], dry_run=True)
    searcher.ingest(tmp_path, d, cfg)
    with searcher.database(tmp_path) as db:
        x = json.loads(db.execute("SELECT data FROM events").fetchone()[0])
    assert x["etat_vinted"] == "Bon état"
    assert "etat_vinted" in avis_claude.CHAMPS
    assert ("État Vinted", "Bon état") in [(c.name, c.value) for c in salon_annonces.carte(x).fields]


def test_vendeur_sans_avis_n_est_pas_mal_note():
    assert style_discord.badge_vendeur(0, 0) == "⭐ Vendeur sans avis"
    assert style_discord.badge_vendeur(1.5, 4) == "⭐ Vendeur 1.5 (4 avis)"


def test_un_vendeur_sans_avis_reste_refuse_par_la_note_minimale():
    assert searcher.filtre_vendeur(dict(avis_vendeur=0, note_vendeur=0), dict(note_vendeur_min=4)) == "Vendeur insuffisant"


def test_note_vide_dans_le_crm_quand_le_vendeur_n_a_pas_d_avis():
    import flux_crm

    base = dict(id="1", titre="iPhone 13", prix="100")
    assert flux_crm.normaliser_annonce(1, dict(base, avis_vendeur=0, note_vendeur=0))["vendeur_note"] is None
