"""Photos pour l'avis de Claude : budget, rythme, arrêt au premier refus. Aucune requête ne sort du PC."""
import io
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime

import pytest

import acces_vinted
import photos_vinted as P
import reglages
import scraper_vinted
import searcher
import vinted_searcher
from securite_vinted import FUSEAU

NUIT = scraper_vinted.NUIT  # lu avant que conftest.py ne l'ouvre
CFG = {P.REGLAGE: True}
URLS = [f"https://images1.vinted.net/t/{i}.jpg" for i in range(8)]


@pytest.fixture(autouse=True)
def pauses(monkeypatch):
    faites = []
    monkeypatch.setattr(P.time, "sleep", faites.append)
    return faites


def refus(code):
    return urllib.error.HTTPError(URLS[0], code, "non", {}, None)


def test_coupe_par_defaut(tmp_path):
    assert P.REGLAGE not in searcher.config() and not P.active({P.REGLAGE: 1}) and not P.active(None)
    assert P.charger(tmp_path, {}, URLS, lambda u: pytest.fail("photo demandée")) == ([], "coupées dans les réglages")
    assert reglages.valider({P.REGLAGE: True}) == {P.REGLAGE: True}
    with pytest.raises(ValueError):
        reglages.valider({P.REGLAGE: "oui"})


def test_quatre_photos_au_plus_avec_des_delais(tmp_path, pauses):
    lues = []
    assert P.charger(tmp_path, CFG, URLS, lambda u: lues.append(u) or b"x") == ([b"x"] * 4, "")
    assert lues == URLS[:4] and len(pauses) == 3 and all(2 <= s <= 6 for s in pauses) and len(set(pauses)) > 1
    assert P.compteurs(tmp_path)["photos_heure"] == P.compteurs(tmp_path)["photos_jour"] == 4


def test_budget_par_heure_et_par_jour(tmp_path):
    for _ in range(12):
        photos, raison = P.charger(tmp_path, CFG, URLS, lambda u: b"x")
    assert photos == [] and raison == "budget de photos atteint" and P.compteurs(tmp_path)["photos_heure"] == 40
    e = P.compteurs(tmp_path)
    P.ecrire_json(tmp_path / P.FICHIER, dict(e, heure="2000-01-01 00", photos_jour=199))
    photos, raison = P.charger(tmp_path, CFG, URLS, lambda u: b"x")
    assert len(photos) == 1 and raison == "budget de photos atteint"  # la 200e, puis plus rien
    demain = time.time() + 86400
    assert P.compteurs(tmp_path, demain)["photos_jour"] == 0


@pytest.mark.parametrize("contenu", ["{abîmé", "[]", '{"photos_heure": "0", "photos_jour": 0}', '{"photos_heure": -5, "photos_jour": 0}'])
def test_compteur_abime_ne_rouvre_pas_le_budget(tmp_path, contenu):
    (tmp_path / P.FICHIER).write_text(contenu, encoding="utf-8")
    assert P.charger(tmp_path, CFG, URLS, lambda u: pytest.fail("photo demandée"))[1] == "budget de photos atteint"


def test_rien_la_nuit_ni_en_pause(tmp_path, monkeypatch):
    for nom in ("STOP", "PAUSE"):
        (tmp_path / nom).touch()
        assert P.charger(tmp_path, CFG, URLS, None)[1] == "bot arrêté ou en pause"
        (tmp_path / nom).unlink()
    monkeypatch.setattr(scraper_vinted, "NUIT", NUIT)
    for heure, ouvert in ((22, True), (23, False), (3, False), (6, False), (7, True)):
        ts = datetime(2027, 1, 5, heure, 30, tzinfo=FUSEAU).timestamp()
        if ouvert:
            P.controler(tmp_path, CFG, ts)
        else:
            with pytest.raises(P.Coupees, match="nuit"):
                P.controler(tmp_path, CFG, ts)


def test_photo_ratee_comptee_sans_bloquer(tmp_path):
    def lire(url):
        if url == URLS[1]:
            raise TimeoutError
        return b"x"

    assert P.charger(tmp_path, CFG, URLS, lire) == ([b"x"] * 3, "") and P.compteurs(tmp_path)["photos_jour"] == 4


@pytest.mark.parametrize("code", [403, 429])
def test_premier_refus_arrete_photos_et_recherche(tmp_path, monkeypatch, code):
    alertes, demandees = [], []
    monkeypatch.setattr(vinted_searcher, "alerter_blocage", lambda m, root=None: alertes.append(m))

    def lire(url):
        demandees.append(url)
        if len(demandees) == 2:
            raise refus(code)
        return b"x"

    avant = time.time()
    assert P.charger(tmp_path, CFG, URLS, lire) == ([b"x"], f"photo refusée, code {code}")
    etat = scraper_vinted.lire_etat(tmp_path)
    assert 24 * 3600 <= etat["reprise_ts"] - avant <= 30 * 3600 + 5 and scraper_vinted.attente_due(etat)[1] == "bloque"
    assert len(alertes) == 1 and len(demandees) == 2
    assert P.charger(tmp_path, CFG, URLS, lire) == ([], "Vinted nous a mis en pause") and len(demandees) == 2
    # Nouveau refus juste après la reprise : 48 h.
    scraper_vinted.ecrire_etat(tmp_path, dict(etat, reprise_ts=0))
    P.charger(tmp_path, CFG, URLS, lambda u: (_ for _ in ()).throw(refus(code)))
    assert 48 * 3600 <= scraper_vinted.lire_etat(tmp_path)["reprise_ts"] - avant <= 60 * 3600 + 5


def test_refus_hors_vinted_ne_coupe_pas_la_recherche(tmp_path):
    def lire(url):
        raise refus(403)

    assert P.charger(tmp_path, CFG, URLS, lire, vinted=False) == ([], "photo refusée, code 403")
    assert scraper_vinted.lire_etat(tmp_path)["reprise_ts"] == 0


def test_jamais_en_meme_temps_qu_un_autre_acces(tmp_path, monkeypatch):
    monkeypatch.setattr(acces_vinted, "ATTENTE_S", 0)
    with acces_vinted.essayer(tmp_path) as libre:
        assert libre and P.charger(tmp_path, CFG, URLS, lambda u: pytest.fail("photo demandée"))[1] == "un autre accès à Vinted est en cours"

    def lire(url):
        with acces_vinted.essayer(tmp_path) as pris:
            assert not pris
        return b"x"

    assert len(P.charger(tmp_path, CFG, URLS, lire)[0]) == 4


def test_la_recherche_deja_lancee_s_arrete_aussi(tmp_path, monkeypatch):
    """Son état est en mémoire : sans relecture du disque, elle continuerait et effacerait la pause."""
    passes, arret = [], threading.Event()
    monkeypatch.setattr(vinted_searcher, "alerter_blocage", lambda m, root=None: None)
    monkeypatch.setattr(vinted_searcher, "verifier_isolation_profils", lambda: True)
    monkeypatch.setattr(scraper_vinted, "source_vinted_active", lambda cfg: True)
    monkeypatch.setattr(scraper_vinted, "volume_atteint", lambda etat, ts=None: False)
    monkeypatch.setattr(scraper_vinted.Navigateur, "ouvrir", lambda self: None)

    def passe(root, cfg, page, etat, arret=None):
        passes.append(1)
        scraper_vinted.ecrire_etat(root, etat)
        return dict(depots=0)

    def pause(root, secondes, _=None):
        if len(passes) == 1 and not scraper_vinted.lire_etat(tmp_path)["reprise_ts"]:
            P.charger(tmp_path, CFG, URLS, lambda u: (_ for _ in ()).throw(refus(403)))
            return True
        arret.set()
        return False

    monkeypatch.setattr(scraper_vinted, "une_passe", passe)
    monkeypatch.setattr(vinted_searcher, "_pause", pause)
    scraper_vinted.boucle_sync(tmp_path, {}, arret)
    assert passes == [1] and scraper_vinted.lire_etat(tmp_path)["reprise_ts"] > time.time() + 23 * 3600


def test_telechargement_anonyme(monkeypatch):
    """Ni cookie ni session, et aucun navigateur."""
    vus = []

    def ouvrir(self, requete, data=None, timeout=None):
        vus.append((self, requete))
        reponse = io.BytesIO(b"x")
        reponse.geturl = lambda: requete.full_url
        return reponse

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", ouvrir)
    import avis_claude

    assert avis_claude.telecharger(URLS[0], "vinted") == b"x"
    ((ouvreur, requete),) = vus
    assert not {"cookie", "authorization", "x-csrf-token"} & {k.lower() for k, _ in requete.header_items()}
    assert not any(isinstance(h, urllib.request.HTTPCookieProcessor) for h in ouvreur.handlers)
