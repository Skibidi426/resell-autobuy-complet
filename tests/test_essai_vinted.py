"""Essai réel du scraper : rien ne sort du dossier temporaire, arrêt au premier blocage. Sans réseau."""
import pytest

import essai_vinted as E
import scraper_vinted as V
import searcher
import vinted_searcher as vs

FICHES = {
    "iphone": dict(titre="iPhone 13 128 Go écran cassé", prix="60.00", vendeur="vendeur_test", avis_vendeur=40,
                   note_vendeur=4.9, photos=["https://images1.vinted.net/t/a/1.jpeg"],
                   description="Écran fissuré, Face ID fonctionne, batterie 90 %, débloqué tout opérateur."),
    "ram": dict(titre="Barrette RAM DDR5 16 Go SODIMM", prix="45.00", description="Testée, fonctionne."),
}


@pytest.fixture
def site(monkeypatch):
    """Une annonce par recherche. ``panne`` : erreur levée à l'ouverture des fiches."""
    class Site:
        panne, pauses = None, []

    def sorte(texte):
        return "iphone" if "iphone" in texte.lower() else "ram"

    def catalogue(page, cfg, query=None, url=None):
        s = sorte(query)
        ident = "111111" if s == "iphone" else "222222"
        return [dict(id=ident, url=f"https://www.vinted.fr/items/{ident}", titre=FICHES[s]["titre"],
                     prix=FICHES[s]["prix"], description="", photos=[])]

    def fiche(page, url):
        if Site.panne:
            raise Site.panne
        return dict(FICHES["iphone" if url.endswith("111111") else "ram"], disponible=True)

    monkeypatch.setattr(vs, "lire_catalogue_page", catalogue)
    monkeypatch.setattr(vs, "lire_fiche_page", fiche)
    monkeypatch.setattr(vs, "session_recherche_connectee", lambda page: False)
    monkeypatch.setattr(vs, "_pause", lambda root, s, arret=None: Site.pauses.append(s) or True)
    monkeypatch.setitem(vs._ALERTE, "cb", None)
    monkeypatch.setitem(vs._ALERTE, "root", None)
    return Site


def test_bilan_des_deux_niches(tmp_path, site):
    code, bilan = E.essayer(tmp_path, page=object())
    assert code == 0
    assert bilan.count("RETENUE") == 2
    assert "iPhone 13 128 Go" in bilan and "RAM DDR5 16 Go" in bilan and "Fiches analysées : 2" in bilan
    assert "photos 1/2" in bilan and "vendeur 1/2" in bilan
    assert "vendeur_test" not in bilan and "http" not in bilan  # le bilan peut être publié


def test_blocage_arrete_tout(tmp_path, site, monkeypatch):
    passes = []
    vraie = V.une_passe
    monkeypatch.setattr(V, "une_passe", lambda *a, **k: passes.append(1) or vraie(*a, **k))
    site.panne = vs.BlocageVinted("verification")
    code, bilan = E.essayer(tmp_path, passes=5, page=object())
    assert code == 1 and "ARRÊT" in bilan and len(passes) == 1


def test_aucun_achat_possible_meme_si_les_reglages_le_permettent(tmp_path, monkeypatch):
    monkeypatch.setattr(E, "config", lambda: dict(searcher.config(), dry_run=False, autocop=True,
                                                  autorisation_plateforme=True, ia_active=True))
    cfg = E.reglages(tmp_path)
    assert cfg["dry_run"] is True
    assert not any(cfg[k] for k in ("autocop", "autorisation_plateforme", "ia_active", "leboncoin_actif"))


@pytest.mark.parametrize("demande, faites", [(0, 1), (3, 3), (50, E.PASSES_MAX)])
def test_nombre_de_recherches_limite(tmp_path, site, monkeypatch, demande, faites):
    passes = []
    vraie = V.une_passe
    monkeypatch.setattr(V, "une_passe", lambda *a, **k: passes.append(1) or vraie(*a, **k))
    E.essayer(tmp_path, passes=demande, page=object())
    assert len(passes) == faites


def test_profil_deja_ouvert_explique(tmp_path, site, monkeypatch):
    def refuse(self):
        raise RuntimeError("profile in use")
    monkeypatch.setattr(V.Navigateur, "ouvrir", refuse)
    code, bilan = E.essayer(tmp_path)
    assert code == 1 and "déjà ouvert" in bilan


def test_structure_relevee_sans_ouvrir_de_page(tmp_path, site):
    from types import SimpleNamespace as NS

    vraie = vs.lire_fiche_page
    page = NS(evaluate=lambda js: {"photos_page": 8, "etat": "Bon état"} if js == E.STRUCTURE else None)
    code, bilan = E.essayer(tmp_path, page=page)
    assert code == 0 and bilan.count("Structure : ") == 2 and '"photos_page": 8' in bilan
    assert vs.lire_fiche_page is vraie
