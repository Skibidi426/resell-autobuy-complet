"""Scraper Vinted : pagination, doublons, reprise, rythme et blocages. Sans réseau ni navigateur."""
import json
import re
import threading
import time
from datetime import datetime
from types import SimpleNamespace as NS
from urllib.parse import parse_qs, urlsplit

import pytest

import scraper_vinted as V
import searcher
import vinted_searcher as vs

CFG = dict(searcher.config(), niches_actives=["ddr5", "iphone"])


def annonce(ident, prix="45.00", titre="Barrette RAM DDR5 16 Go"):
    return dict(id=str(ident), url=f"https://www.vinted.fr/items/{ident}", titre=titre, prix=prix,
                description="", photos=[])


class Site:
    """Catalogue et fiches servis en mémoire."""

    def __init__(self, monkeypatch, *pages):
        self.pages, self.urls, self.fiches, self.pannes = list(pages), [], [], {}
        monkeypatch.setattr(vs, "lire_catalogue_page", self.catalogue)
        monkeypatch.setattr(vs, "lire_fiche_page", self.fiche)
        monkeypatch.setattr(vs, "_pause", lambda root, s, arret=None: not vs._doit_arreter(root, arret))

    def catalogue(self, page, cfg, query=None, url=None):
        self.urls.append(url)
        numero = int(parse_qs(urlsplit(url).query).get("page", ["1"])[0])
        if isinstance(panne := self.pannes.get(f"page{numero}"), Exception):
            raise panne
        return self.pages[numero - 1] if numero <= len(self.pages) else []

    def fiche(self, page, url):
        ident = url.rsplit("/", 1)[-1]
        self.fiches.append(ident)
        if ident in self.pannes:
            raise self.pannes[ident]
        return dict(titre="Barrette RAM DDR5 16 Go", description="Testée, fonctionne", prix="45.00", disponible=True)


def passe(root, etat=None, visitee=True):
    etat = V.lire_etat(root) if etat is None else etat
    if visitee:
        etat["vues"] = {t: 1 for t in V.recherches(CFG)}
    return V.une_passe(root, CFG, None, etat), etat


def deposees(root):
    fichiers = sorted((root / "entree").glob("*.json")) if (root / "entree").exists() else []
    return [json.loads(f.read_text(encoding="utf-8")) for f in fichiers]


# ---------------------------------------------------------------- Recherches et prix


def test_couvre_la_ram_et_chaque_iphone_de_11_a_15():
    textes = V.recherches(CFG)
    for modele in V.MODELES_IPHONE:
        assert (f"{modele} écran cassé".lower() in textes) is (modele != "iPhone 12 mini")
    assert not any("12 mini" in t for t in V.recherches(dict(CFG, requetes_pepites=["iPhone 12 mini HS"])))
    assert V.hors_cible("iPhone 12 mini 128 Go") and not V.hors_cible("iPhone 13 mini 128 Go")
    assert len(textes) == len(set(textes))
    assert not any("iphone" in t for t in V.recherches(dict(CFG, niches_actives=["ddr5"])))


def test_une_recherche_par_iphone_qui_marche_au_prix_utile():
    marche = [t for t in V.recherches(CFG) if V.qui_marche(t)]
    assert sorted(marche) == sorted(m.lower() for m in V.MODELES_IPHONE if m != "iPhone 12 mini")
    assert not V.qui_marche("iphone 14 écran cassé") and not V.qui_marche("iphone écran cassé")
    # Revente − 8 € de frais − marge du calibrage : 200 − 8 − 40.
    assert V.bornes(CFG, "iphone 13") == (40, 152)
    q = parse_qs(urlsplit(V.url_recherche(CFG, "iphone 13")).query)
    assert (q["search_text"], q["price_from"], q["price_to"]) == (["iphone 13"], ["40.00"], ["152.00"])
    # Jamais plus de 195 € port compris, et les modèles aux prix forcément suspects passent en dernier.
    assert all(V.bornes(CFG, t)[1] + V.FRAIS_PORT <= V.PLAFOND_LIVRE for t in marche)
    assert marche.index("iphone 14") < marche.index("iphone 12") < marche.index("iphone 15 pro max")


def test_recherche_qui_marche_ouvre_peu_de_pages(tmp_path, monkeypatch):
    titre = "iPhone 14 128 Go"
    site = Site(monkeypatch, [annonce(i, "150.00", titre) for i in range(1, 9)], [annonce(20, "150.00", titre)])
    monkeypatch.setattr(V, "choisir", lambda textes, etat, ts=None: "iphone 14")
    bilan, _ = passe(tmp_path)
    assert len(site.urls) == V.PAGES_MAX_MARCHE and len(site.fiches) == V.FICHES_MAX_MARCHE
    assert bilan["reportees"] == 4


@pytest.mark.parametrize("fiches", [0, 3, 8])
def test_une_journee_reelle_sans_depasser_les_quotas(monkeypatch, fiches):
    """38 recherches iPhone et la RAM : mêmes quotas, et aucune recherche oubliée."""
    monkeypatch.setattr(V, "NUIT", NUIT)
    textes, etat = V.recherches(CFG), V.lire_etat("/inexistant")
    assert len(textes) >= 38
    t = debut = datetime(2027, 1, 3, 7, tzinfo=V.FUSEAU).timestamp()
    par_heure, passes = {}, {}
    while t < debut + 24 * 3600:
        attente, _ = V.attente_due(etat, t)
        if attente:
            t += min(attente, 60)
            continue
        texte = V.choisir(textes, etat, t)
        etat["vues"][texte] = t
        passes[texte] = passes.get(texte, 0) + 1
        pages = 0
        while pages < 1 + min(fiches, V.FICHES_MAX_MARCHE if V.qui_marche(texte) else V.FICHES_MAX):
            if V.volume_atteint(etat, t):  # même contrôle que la vraie passe, avant chaque page
                break
            etat["pages_heure"] += 1
            etat["pages_jour"] += 1
            par_heure[etat["heure"]] = par_heure.get(etat["heure"], 0) + 1
            pages += 1
            t += 8
        t += V.delai_passe(etat, pages, 25, t)
    assert max(par_heure.values()) <= 60 and sum(par_heure.values()) <= 600
    assert not any(int(h[-2:]) in NUIT for h in par_heure)
    larges = V.frequentes(textes)
    assert all(passes.get(x, 0) > 5 for x in larges)
    if fiches < 8:
        assert set(passes) == set(textes)
    casses = [x for x in textes if x not in larges and not V.qui_marche(x)]
    marche = [x for x in textes if V.qui_marche(x)]
    assert sum(passes.get(x, 0) for x in casses) > sum(passes.get(x, 0) for x in marche)


def test_page_niches_montre_les_recherches_reelles():
    cfg = dict(CFG, niches_actives=["ddr4", "ddr5", "iphone"])
    groupes = V.recherches_par_niche(cfg)
    assert sorted(groupes) == ["ddr4", "ddr5", "iphone"]
    assert sorted(t for g in groupes.values() for t in g) == sorted(V.recherches(cfg))
    assert "iphone 15 écran cassé" in groupes["iphone"]


def test_page_niches_ne_range_pas_tout_en_ddr5():
    cfg = dict(CFG, niches_actives=["ddr5"], requetes_pepites=[],
               requetes_vinted=["DDR 5 32go", "ddr4 sodimm 16go", "iphone 13", "barrette memoire"])
    assert V.recherches_par_niche(cfg) == {"ddr5": ["DDR 5 32go"]}


def test_ram_ddr5_jamais_au_dessus_de_50_euros():
    for texte in V.recherches(CFG):
        mini, maxi = V.bornes(CFG, texte)
        assert 0 <= mini <= maxi
        if "iphone" not in texte:
            assert maxi == 50


def test_iphone_11_cherche_des_le_prix_plancher():
    assert V.bornes(CFG, "iphone 11 écran cassé") == (15, 62)
    assert V.bornes(CFG, "iphone 15 écran cassé")[0] == 40


def test_url_de_recherche():
    q = parse_qs(urlsplit(V.url_recherche(CFG, "ddr5 16go", 2)).query)
    assert q == dict(search_text=["ddr5 16go"], order=["newest_first"], price_to=["50.00"], page=["2"])
    assert "page=" not in V.url_recherche(CFG, "ddr5 16go")


def test_calibrage_illisible_n_arrete_pas_la_recherche(tmp_path):
    (tmp_path / "calibrage_autobuy.json").write_text("{", encoding="utf-8")
    assert V.bornes(dict(CFG, _root=str(tmp_path)), "iphone 15 écran cassé")[1] > 40


@pytest.mark.parametrize("titre,ecarte", [
    ("iPhone 8 écran cassé", True), ("iPhone XR", True), ("iPhone 16 Pro", True), ("Coque iPhone 13", True),
    ("iPhone 13 mini écran cassé", False), ("iPhone 12 HS", False), ("iPhone 8 et iPhone 12", False),
    ("iPhone écran cassé", False), ("Barrette DDR5 16 Go", False), ("Barrette DDR4 16 Go", True),
])
def test_tri_au_titre(titre, ecarte):
    assert V.hors_cible(titre) is ecarte


@pytest.mark.parametrize("titre", [
    "Barrette RAM DDR5 16Go non ECC", "DDR5 16go non-ecc SODIMM", "RAM DDR5 16go upgrade de DDR4",
    "Apple 13 128go écran HS", "i phone 13 hs", "Telephone Apple écran HS",
])
def test_tri_au_titre_garde_les_bonnes_annonces(titre):
    assert V.hors_cible(titre) is False
    assert V.hors_cible(titre, CFG) is False


def test_tri_au_titre_ddr4_selon_la_niche_active():
    titre = "16Go DDR4 SODIMM"
    assert V.hors_cible(titre, dict(CFG, niches_actives=["ddr4"])) is False
    assert V.hors_cible(titre, CFG) is True


@pytest.mark.parametrize("titre", [
    "Coque iPhone 13", "Coque téléphone Apple", "Vitre de protection iPhone 13", "Chargeur iPhone",
    "iPhone X", "iPhone 16", "iPhone SE écran HS", "iPhone 12 mini", "Apple 12 mini",
    "Barrette DDR5 16Go ECC", "DDR5 16Go RDIMM", "DDR4 16Go ECC", "DDR3 8Go", "DDR5 16Go HS",
    "DDR4 16Go RDIMM serveur",
])
def test_tri_au_titre_ecarte_toujours(titre):
    assert V.hors_cible(titre, CFG) is True
    assert V.hors_cible(titre, dict(CFG, niches_actives=["ddr4", "ddr5", "iphone"])) is True


def test_recherches_larges_plus_souvent_puis_la_plus_ancienne():
    textes = V.recherches(CFG)
    etat = dict(vues={t: 1000 + i for i, t in enumerate(textes)})
    larges = V.frequentes(textes)
    assert larges == ["iphone écran cassé", "ddr5 16go"]
    assert V.choisir(textes, etat, ts=5000) in larges
    for t in larges:
        etat["vues"][t] = 5000
    assert V.choisir(textes, etat, ts=5010) == textes[0]


def test_une_passe_sur_deux_pour_les_autres_recherches():
    textes, etat, vues = V.recherches(CFG), dict(vues={}), []
    larges = V.frequentes(textes)
    for i in range(12):  # les deux larges sont toujours dues : une passe toutes les 10 minutes
        vues.append(V.choisir(textes, etat, ts=1_800_000_000 + 600 * i))
        etat["vues"][vues[-1]] = 1_800_000_000 + 600 * i
    assert [v in larges for v in vues] == [True, False] * 6
    assert len(set(vues[1::2])) == 6 and not any(V.qui_marche(v) for v in vues)


# ---------------------------------------------------------------- Pagination, doublons, reprise


def test_page_suivante_seulement_s_il_manque_des_annonces(tmp_path, monkeypatch):
    site = Site(monkeypatch, [annonce(1), annonce(2)], [annonce(2), annonce(3)], [annonce(4)], [annonce(5)])
    bilan, _ = passe(tmp_path)
    assert len(site.urls) == V.PAGES_MAX
    assert site.fiches == ["1", "2", "3", "4"]  # l'annonce 2, vue deux fois, n'est ouverte qu'une fois
    assert bilan["depots"] == 4 == len(deposees(tmp_path))
    site.urls.clear()
    bilan, _ = passe(tmp_path)
    assert len(site.urls) == 1  # annonces déjà connues : rien ne manque
    assert bilan["connus"] == 2 and bilan["depots"] == 0


def test_premiere_visite_une_seule_page(tmp_path, monkeypatch):
    site = Site(monkeypatch, [annonce(1)], [annonce(2)])
    passe(tmp_path, visitee=False)
    assert len(site.urls) == 1


def test_page_2_en_panne_garde_la_premiere(tmp_path, monkeypatch):
    site = Site(monkeypatch, [annonce(1)])
    site.pannes["page2"] = TimeoutError()
    assert passe(tmp_path)[0]["depots"] == 1


def test_baisse_de_prix_rouvre_la_fiche(tmp_path, monkeypatch):
    site = Site(monkeypatch, [annonce(1, "50.00")])
    passe(tmp_path)
    site.pages = [[annonce(1, "40.00")]]
    assert passe(tmp_path)[0]["depots"] == 1
    assert deposees(tmp_path)[-1]["baisse_pct"] == 20


def test_fiche_plus_chere_que_le_catalogue_n_est_pas_une_baisse(tmp_path, monkeypatch):
    catalogue = [annonce(1, prix="38.00")]  # la fiche, elle, affiche 45 €
    site = Site(monkeypatch, catalogue)
    for _ in range(3):
        passe(tmp_path)
    assert site.fiches == ["1"]
    catalogue[0]["prix"] = "35.00"
    passe(tmp_path)
    assert site.fiches == ["1", "1"]


def test_trop_de_nouveautes_le_reste_au_passage_suivant(tmp_path, monkeypatch):
    site = Site(monkeypatch, [annonce(i) for i in range(1, V.FICHES_MAX + 4)])
    bilan, _ = passe(tmp_path)
    assert (bilan["depots"], bilan["reportees"]) == (V.FICHES_MAX, 3)
    bilan, _ = passe(tmp_path)
    assert bilan["depots"] == 3
    assert len(site.fiches) == len(set(site.fiches))


def test_fiche_trop_lente_reessayee_puis_abandonnee(tmp_path, monkeypatch):
    site = Site(monkeypatch, [annonce(1), annonce(2)])
    site.pannes["1"] = TimeoutError()
    for _ in range(V.ESSAIS_FICHE_MAX + 2):
        passe(tmp_path)
    assert site.fiches.count("1") == V.ESSAIS_FICHE_MAX
    assert site.fiches.count("2") == 1
    assert V.lire_etat(tmp_path)["fiches_ratees"] == {}


def test_fiche_trop_lente_la_suivante_est_deposee(tmp_path, monkeypatch):
    """Même passe : la première fiche expire, la deuxième part quand même."""
    site = Site(monkeypatch, [annonce(1), annonce(2)])
    site.pannes["1"] = TimeoutError("Timeout 30000ms")
    assert passe(tmp_path)[0]["depots"] == 1
    assert site.fiches == ["1", "2"]


def test_erreur_au_milieu_rien_n_est_perdu(tmp_path, monkeypatch):
    site = Site(monkeypatch, [annonce(1), annonce(2), annonce(3)])
    site.pannes["2"] = RuntimeError("Edge fermé")
    with pytest.raises(RuntimeError):
        passe(tmp_path)
    site.pannes.clear()
    passe(tmp_path)
    assert site.fiches == ["1", "2", "2", "3"]


def test_fiche_toujours_en_erreur_ne_bloque_pas_les_suivantes(tmp_path, monkeypatch):
    site = Site(monkeypatch, [annonce(1), annonce(2)])
    site.pannes["1"] = RuntimeError("ERR_FAILED")
    for _ in range(V.ESSAIS_FICHE_MAX - 1):
        with pytest.raises(RuntimeError):
            passe(tmp_path, etat := V.lire_etat(tmp_path))
        V.ecrire_etat(tmp_path, etat)
    assert passe(tmp_path)[0]["depots"] == 1
    assert site.fiches == ["1"] * V.ESSAIS_FICHE_MAX + ["2"]


@pytest.mark.parametrize("geste", ["source", "STOP", "PAUSE"])
def test_arret_au_milieu(tmp_path, monkeypatch, geste):
    site = Site(monkeypatch, [annonce(1), annonce(2)])
    arret, lire = threading.Event(), site.fiche
    arreter = arret.set if geste == "source" else (tmp_path / geste).touch
    monkeypatch.setattr(vs, "lire_fiche_page", lambda p, u: (arreter(), lire(p, u))[1])
    etat = V.lire_etat(tmp_path)
    assert V.une_passe(tmp_path, CFG, None, etat, arret) is None
    assert site.fiches == ["1"]


# ---------------------------------------------------------------- État et rythme


@pytest.mark.parametrize("contenu", ["{", "[]", '{"vues": 3, "reprise_ts": "x", "pages_heure": NaN, "blocages": -4}'])
def test_etat_abime_repart_de_zero(tmp_path, contenu):
    (tmp_path / V.FICHIER_ETAT).write_text(contenu, encoding="utf-8")
    etat = V.lire_etat(tmp_path)
    assert (etat["vues"], etat["reprise_ts"], etat["pages_heure"], etat["blocages"]) == ({}, 0, 0, 0)


def test_volume_limite_par_heure_et_par_jour(tmp_path):
    etat, midi = V.lire_etat(tmp_path), 1_800_000_000
    assert not V.volume_atteint(etat, midi)
    etat["pages_heure"] = V.PAGES_HEURE_MAX
    assert V.attente_due(etat, midi)[1] == "volume"
    assert not V.volume_atteint(etat, midi + 3600)
    etat["pages_jour"] = V.PAGES_JOUR_MAX
    assert V.volume_atteint(etat, midi + 3600)
    assert not V.volume_atteint(etat, midi + 86400)


def test_volume_atteint_en_pleine_passe(tmp_path, monkeypatch):
    site = Site(monkeypatch, [annonce(1), annonce(2)])
    monkeypatch.setattr(V, "PAGES_HEURE_MAX", 3)  # 2 pages de catalogue, 1 fiche
    bilan, _ = passe(tmp_path)
    assert site.fiches == ["1"] and bilan["reportees"] == 1


def test_delais_aleatoires(tmp_path, monkeypatch):
    attentes = []
    monkeypatch.setattr(vs, "_pause", lambda root, s, arret=None: attentes.append(s) or True)
    for _ in range(30):
        V._souffler(tmp_path, None)
    assert len(set(attentes)) > 20
    assert all(V.DELAI_PAGE_S[0] <= s <= V.DELAI_PAGE_S[1] for s in attentes)


# ---------------------------------------------------------------- Blocages et boucle


@pytest.fixture
def boucle(tmp_path, monkeypatch):
    """Boucle réelle avec un faux navigateur ; s'arrête à la n-ième longue attente."""
    ouverts, alertes, attentes = [], [], []
    monkeypatch.setattr(vs, "verifier_isolation_profils", lambda: True)
    def ouvrir():
        ouverts.append(1)
        return NS(stop=lambda: None), NS(close=lambda: None), NS(is_closed=lambda: False)
    monkeypatch.setattr(vs, "_ouvrir_contexte", ouvrir)
    monkeypatch.setattr(vs, "alerter_blocage", lambda message, root=None: alertes.append(message))
    monkeypatch.setattr(V, "config", lambda: dict(CFG, source_annonces="vinted"))

    def lancer(tours):
        arret = threading.Event()

        def pause(root, secondes, _=None):
            if secondes > V.DELAI_PAGE_S[1] or secondes <= 0:
                attentes.append(secondes)
                if len(attentes) >= tours:
                    arret.set()
            return not arret.is_set()
        monkeypatch.setattr(vs, "_pause", pause)
        V.boucle_sync(tmp_path, CFG, arret)
    return NS(lancer=lancer, ouverts=ouverts, alertes=alertes, attentes=attentes)


def test_blocage_pause_longue_et_une_seule_alerte(tmp_path, monkeypatch, boucle):
    site = Site(monkeypatch)
    site.pannes["page1"] = vs.BlocageVinted("captcha")
    boucle.lancer(4)
    assert len(site.urls) == 1 and len(boucle.alertes) == 1
    assert "Aucun contournement" in boucle.alertes[0]
    etat = V.lire_etat(tmp_path)
    assert 24 * 3600 - 60 < etat["reprise_ts"] - time.time() <= 30 * 3600
    # Redémarrage du bot : la pause tient toujours, sans ouvrir Edge ni alerter encore.
    boucle.ouverts.clear()
    boucle.attentes.clear()
    boucle.lancer(2)
    assert len(site.urls) == 1 and len(boucle.alertes) == 1 and not boucle.ouverts


def test_pauses_de_plus_en_plus_longues_jusqu_a_3_jours(tmp_path, monkeypatch, boucle):
    etat, durees = V.lire_etat(tmp_path), []
    for _ in range(6):
        V.enregistrer_blocage(tmp_path, CFG, etat, vs.BlocageVinted("429"), ts=1000)
        durees.append(etat["reprise_ts"] - 1000)
    assert 24 * 3600 <= durees[0] <= 30 * 3600 and 48 * 3600 <= durees[1] <= 60 * 3600 and durees[-1] == V.BLOCAGE_MAX_S
    assert etat["ralenti_ts"] == etat["reprise_ts"] + V.RALENTI_S


def test_pause_signalee_une_seule_fois(tmp_path, monkeypatch, boucle):
    import crm

    notes = []
    monkeypatch.setattr(crm, "noter_sante", lambda root, composant, **k: notes.append((composant, k.get("statut"))))
    monkeypatch.setattr(V, "volume_atteint", lambda etat, ts=None: True)
    boucle.lancer(5)
    assert notes == [("edge_recherche", "pause")]


def test_compte_connecte_arrete_la_recherche(tmp_path, monkeypatch, boucle):
    site = Site(monkeypatch, [annonce(1)])
    monkeypatch.setattr(vs, "session_recherche_connectee", lambda page: True)
    boucle.lancer(2)
    assert not site.fiches and not deposees(tmp_path)
    assert len(boucle.alertes) == 1 and "Edge-Recherche" in boucle.alertes[0]


def test_erreur_reseau_attend_sans_alerter(tmp_path, monkeypatch, boucle):
    site = Site(monkeypatch)
    site.pannes["page1"] = RuntimeError("réseau coupé")
    boucle.lancer(2)
    etat = V.lire_etat(tmp_path)
    assert etat["erreurs"] == 1 and len(site.urls) == 1 and not boucle.alertes
    assert etat["essai_ts"] > time.time() + 20


def test_deux_fois_plus_lent_apres_un_blocage(tmp_path, monkeypatch, boucle):
    Site(monkeypatch, [annonce(1)])
    monkeypatch.setattr(vs, "intervalle_effectif", lambda cfg: 20)
    monkeypatch.setattr(V, "PAGES_HEURE_MAX", 10**9)  # sans étalement horaire
    monkeypatch.setattr(V, "QUOTA_HEURE", (10**9,) * 24)
    boucle.lancer(1)
    etat = V.lire_etat(tmp_path)
    etat["ralenti_ts"] = time.time() + 999
    V.ecrire_etat(tmp_path, etat)
    boucle.lancer(2)
    assert boucle.attentes == [20, 40]


def test_profil_personnel_refuse(tmp_path, monkeypatch):
    import edge_projet

    monkeypatch.setattr(vs, "profil_navigateur", lambda: edge_projet.PROFIL)
    monkeypatch.setattr(vs, "_ouvrir_contexte", lambda: pytest.fail("Edge ouvert"))
    with pytest.raises(RuntimeError):
        V.boucle_sync(tmp_path, CFG)


# ---------------------------------------------------------------- Défauts relevés en revue


def test_visiteur_anonyme_pas_pris_pour_un_compte():
    js = vs.SESSION_CONNECTEE
    motif = re.search(r"&&/(\^.*?\$)/i\.test", js)[1]
    for libelle in ("S'inscrire | Se connecter", "S’inscrire | Se connecter", "S'inscrire", "Se connecter"):
        assert re.match(motif, libelle, re.I), libelle
    assert "header--login-button" in js and "items" not in js
    assert "inbox" in js and "user-menu" in js  # un vrai compte reste reconnu


def test_fiche_vide_ou_sans_prix_relue_puis_abandonnee(tmp_path, monkeypatch):
    Site(monkeypatch, [annonce(1), annonce(2)])
    ouvertes, vide = [], {"1": None, "2": dict(titre="RAM", prix="", disponible=True)}
    monkeypatch.setattr(vs, "lire_fiche_page", lambda p, u: ouvertes.append(u[-1]) or vide[u[-1]])
    assert passe(tmp_path)[0]["reportees"] == 2
    assert not vs.prix_vu(tmp_path, "1")[0] and not vs.prix_vu(tmp_path, "2")[0]
    for _ in range(V.ESSAIS_FICHE_MAX + 1):
        passe(tmp_path)
    assert ouvertes.count("1") == ouvertes.count("2") == V.ESSAIS_FICHE_MAX
    assert vs.prix_vu(tmp_path, "1")[0] and vs.prix_vu(tmp_path, "2")[0]


def test_annonce_retiree_marquee_vue_tout_de_suite(tmp_path, monkeypatch):
    page = NS(goto=lambda url, **k: NS(status=404), evaluate=lambda js: "ok", content=lambda: "<html></html>")
    assert vs.lire_fiche_page(page, "https://www.vinted.fr/items/1") == {"disparue": True}
    Site(monkeypatch, [annonce(1)])
    monkeypatch.setattr(vs, "lire_fiche_page", lambda p, u: {"disparue": True})
    assert passe(tmp_path)[0]["ecartees"] == 1 and vs.prix_vu(tmp_path, "1")[0]


@pytest.mark.parametrize("statut,etat,html,bloque", [
    (404, "ok", '<script src="https://captcha-delivery.com/c.js"></script>', False),
    (410, "ok", '<script src="https://captcha-delivery.com/c.js"></script>', False),
    (404, "verification", "<html></html>", True),
    (404, "ok", "<title>Just a moment...</title>", True),
    (403, "ok", "<html></html>", True),
])
def test_annonce_retiree_et_vrai_blocage(statut, etat, html, bloque):
    page = NS(goto=lambda url, **k: NS(status=statut), evaluate=lambda js: etat, content=lambda: html)
    if bloque:
        with pytest.raises(vs.BlocageVinted):
            vs.lire_fiche_page(page, "https://www.vinted.fr/items/1")
    else:
        assert vs.lire_fiche_page(page, "https://www.vinted.fr/items/1") == {"disparue": True}


def test_toutes_les_fiches_illisibles_rien_n_est_abandonne(tmp_path, monkeypatch, boucle):
    import crm

    notes = []
    monkeypatch.setattr(V, "QUOTA_HEURE", (60,) * 24)  # assez de pages pour relire toutes les fiches
    monkeypatch.setattr(crm, "noter_sante", lambda root, composant, **k: notes.append((composant, k.get("statut"))))
    Site(monkeypatch, [annonce(i) for i in range(1, V.ILLISIBLES_MAX + 1)])
    monkeypatch.setattr(vs, "lire_fiche_page", lambda p, u: None)
    for _ in range(V.ESSAIS_FICHE_MAX + 1):
        passe(tmp_path, etat := V.lire_etat(tmp_path))
        V.ecrire_etat(tmp_path, etat)
    assert not any(vs.prix_vu(tmp_path, str(i))[0] for i in range(1, V.ILLISIBLES_MAX + 1))
    boucle.lancer(1)
    assert ("searcher", "erreur") in notes and ("edge_recherche", None) not in notes


NUIT = V.NUIT  # lu avant que conftest.py ne l'ouvre pour les autres tests


def test_aucune_page_la_nuit(tmp_path, monkeypatch):
    monkeypatch.setattr(V, "NUIT", NUIT)
    jour = datetime(2027, 1, 15, tzinfo=V.FUSEAU)
    fermees = [h for h in range(24) if V.attente_due(V.lire_etat(tmp_path), jour.replace(hour=h).timestamp())[1]]
    assert fermees == [0, 1, 2, 3, 4, 5, 6, 23]


def test_rythme_maximum_apres_le_blocage():
    assert (V.PAGES_HEURE_MAX, V.PAGES_JOUR_MAX) == (60, 600)


def test_quota_horaire_favorise_le_soir():
    assert len(V.QUOTA_HEURE) == 24 and sum(q for h, q in enumerate(V.QUOTA_HEURE) if h not in NUIT) <= V.PAGES_JOUR_MAX
    assert max(V.QUOTA_HEURE) <= V.PAGES_HEURE_MAX
    assert set(V.QUOTA_HEURE[18:23]) == {max(V.QUOTA_HEURE)} and V.QUOTA_HEURE[3] == min(V.QUOTA_HEURE)


def test_passes_etalees_sur_l_heure(tmp_path, monkeypatch):
    etat, neuf_heures = V.lire_etat(tmp_path), 1_800_000_000  # 9 h à Paris, 25 pages
    monkeypatch.setattr(V.random, "uniform", lambda a, b: 1.0)
    assert V.delai_passe(etat, 5, 10, neuf_heures) == 720
    assert V.delai_passe(etat, 5, 800, neuf_heures) == 800
    etat["pages_heure"] = 25
    assert V.volume_atteint(etat, neuf_heures)
    assert V.delai_passe(etat, 5, 10, neuf_heures) == 10


def test_profil_verrouille_playwright_arrete(tmp_path, monkeypatch):
    sync_api = pytest.importorskip("playwright.sync_api")
    arrets = []

    def lancer(**k):
        raise RuntimeError("profil verrouillé")

    pw = NS(chromium=NS(launch_persistent_context=lancer), stop=lambda: arrets.append(1))
    monkeypatch.setattr(sync_api, "sync_playwright", lambda: NS(start=lambda: pw))
    monkeypatch.setattr(vs, "verifier_isolation_profils", lambda: True)
    monkeypatch.setattr(vs, "profil_navigateur", lambda: tmp_path / "Edge-Recherche")
    with pytest.raises(RuntimeError):
        vs._ouvrir_contexte()
    assert arrets == [1]


def test_annonces_reportees_des_pages_suivantes_pas_perdues(tmp_path, monkeypatch):
    site = Site(monkeypatch, [annonce(i) for i in range(1, 11)], [annonce(11), annonce(12)])
    passe(tmp_path)
    assert V.lire_etat(tmp_path)["reportees"]
    for _ in range(len(V.recherches(CFG))):
        etat = V.lire_etat(tmp_path)
        if not etat["reportees"]:
            break
        texte = next(iter(etat["reportees"]))
        monkeypatch.setattr(V, "choisir", lambda textes, etat, ts=None: texte)
        passe(tmp_path, etat)
    assert sorted(site.fiches, key=int) == [str(i) for i in range(1, 13)]
    assert V.lire_etat(tmp_path)["reportees"] == {}


SCRIPT = '<script>var m="/cdn-cgi/challenge-platform/h/g"</script><p>Ta session a été bloquée</p>'
PRODUIT = '<script type="application/ld+json">{"@type":"Product"}</script>'
LIEN = '<a class="x" href="https://www.vinted.fr/items/1-ram">RAM</a>'


def verifier(contenu, attendu, statut=200, etat="ok"):
    page = NS(evaluate=lambda js: etat, content=lambda: contenu)
    vs._verifier_page(page, NS(status=statut), attendu=attendu)


def test_page_normale_pas_prise_pour_un_blocage():
    verifier(LIEN + SCRIPT, vs.RE_LIEN_ANNONCE.search)
    verifier(PRODUIT + SCRIPT, vs._produit_present)


@pytest.mark.parametrize("contenu,statut,etat", [
    (LIEN + SCRIPT, 403, "ok"), (LIEN, 429, "ok"), (SCRIPT, 200, "ok"), (LIEN + SCRIPT, 503, "ok"),
    (LIEN, 200, "verification"), ("<title>Just a moment...</title>" + LIEN, 200, "ok"),
])
def test_un_vrai_blocage_est_toujours_detecte(contenu, statut, etat):
    with pytest.raises(vs.BlocageVinted):
        verifier(contenu, vs.RE_LIEN_ANNONCE.search, statut, etat)


@pytest.mark.parametrize("titre, ecarte", (
    ("13 Pro écran HS", False), ("13 pro max hs", False), ("Xiaomi 13 Pro HS", True), ("GoPro 11 HS", True),
    ("Redmi Note 12 Pro HS", True), ("RAM 12 Pro HS", True), ("13 HS", True), ("Coque 13 Pro", True),
))
def test_pro_sans_marque_ouvert_seulement_pour_11_a_15(titre, ecarte):
    assert V.hors_cible(titre, CFG) is ecarte
