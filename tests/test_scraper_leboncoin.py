"""Tests unitaires du scraper Leboncoin iPhone 13 / 14 (aucun appel réseau)."""
from __future__ import annotations

import json
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

import avis_claude
import routes_leboncoin
import scraper_leboncoin as S
import searcher
import veille_watchdog
from fiscalite_resell import FUSEAU

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "leboncoin"


def _cfg_actif(**extra) -> dict:
    base = dict(searcher.config())
    base.update({
        "lbc_scraper_actif": True,
        "lbc_pause_nuit": False,
        "lbc_max_pages_par_modele": 1,
        "lbc_max_requetes_jour": 120,
        "niches_actives": ["iphone"],
        "proprietaire_discord_id": 891710592568676402,
    })
    base.update(extra)
    return base


class _FausseReponse:
    def __init__(self, status: int):
        self.status = status


class _FaussePage:
    def __init__(self, reponses: list[tuple[int, str, str | None]]):
        self._reponses = list(reponses)
        self.appels: list[str] = []
        self.url = S.SITE
        self._contenu = ""
        self._fermee = False

    def goto(self, url: str, **_kwargs):
        self.appels.append(url)
        if not self._reponses:
            raise RuntimeError("Plus de réponses configurées")
        status, html, url_finale = self._reponses.pop(0)
        if isinstance(html, Exception):
            raise html
        self.url = url_finale or url
        self._contenu = html
        return _FausseReponse(status)

    def content(self) -> str:
        return self._contenu

    def is_closed(self) -> bool:
        return self._fermee

    @contextmanager
    def ouvrir(self, visible: bool = False):
        yield self


# ---------------------------------------------------------------- 1. Filtrage strict 6 modèles


@pytest.mark.parametrize("titre,attendu", [
    ("iPhone 13 128 Go écran cassé", "iPhone 13"),
    ("IPHONE 13 PRO 256Go batterie 88%", "iPhone 13 Pro"),
    ("iPhone 13 Pro Max 128 Go fissuré", "iPhone 13 Pro Max"),
    ("iPhone 14 128 Go écran hs", "iPhone 14"),
    ("iPhone 14 Pro 256 Go", "iPhone 14 Pro"),
    ("iPhone 14 Pro Max 512 Go avec coque offerte", "iPhone 14 Pro Max"),
])
def test_six_modeles_acceptes(titre, attendu):
    modele, motif = S.identifier_modele_cible(titre)
    assert modele == attendu
    assert motif == ""


@pytest.mark.parametrize("titre", [
    "iPhone 13 mini 128 Go parfait état",
    "iPhone 14 Plus 256 Go écran cassé",
    "iPhone 12 128 Go",
    "iPhone 12 Pro Max 256 Go",
    "iPhone 15 Pro 128 Go",
    "iPhone 15 128 Go écran cassé",
    "iPhone 11 Pro 64 Go",
    "iPhone 16 Pro Max 256 Go",
    "iPhone SE 2022 64 Go",
    "Coque MagSafe transparente pour iPhone 14 Pro",
    "Housse étui cuir iPhone 13 Pro Max",
    "Verre trempé protection écran iPhone 14",
    "Boîte vide iPhone 13 Pro d'origine",
    "Écran seul pour iPhone 13 Pro Max OLED",
    "Câble chargeur rapide iPhone 14",
])
def test_modeles_exclus_et_accessoires_rejetes(titre):
    modele, motif = S.identifier_modele_cible(titre)
    assert modele is None
    assert motif != ""


def test_exactement_six_modeles_cibles():
    assert S.MODELES_CIBLES == (
        "iPhone 13",
        "iPhone 13 Pro",
        "iPhone 13 Pro Max",
        "iPhone 14",
        "iPhone 14 Pro",
        "iPhone 14 Pro Max",
    )
    assert len(S.MODELES_CIBLES) == 6


# ---------------------------------------------------------------- 2. Fixtures HTML / JSON & CRM / Discord / Achat manuel


def test_parsing_fixture_html_filtre_score_crm_et_embed(tmp_path):
    html = (FIXTURES / "recherche_iphone_13_14.html").read_text(encoding="utf-8")
    brutes = S.parser_html_ou_json(html, status=200, url=S.SITE)
    assert len(brutes) == 8

    envoyes = []
    bilan = S.traiter_annonces(
        tmp_path,
        _cfg_actif(),
        brutes,
        envoyer_discord=lambda embeds, _cfg: envoyes.extend(embeds),
    )

    # 5 rejetées hors cible (13 mini, 14 Plus, 12 Pro, 15 Pro, coque)
    assert bilan["filtrees_hors_cible"] == 5
    # 3 retenues pour évaluation : iPhone 13 (75€), iPhone 13 Pro Max (120€), iPhone 14 Pro bloqué iCloud (110€)
    assert bilan["nouvelles"] == 3
    # iPhone 14 Pro bloqué iCloud est rejeté par le filtre anti-piège
    assert bilan["rejets_antipiege"] >= 1
    # Au moins les 2 bonnes annonces (iPhone 13 et 13 Pro Max) sont rentables et génèrent un embed
    assert bilan["rentables"] >= 2
    assert len(envoyes) == bilan["rentables"]

    # Chaque alerte entre dans la file de relecture de Claude, une seule fois
    avis = avis_claude.prendre(tmp_path)
    assert avis["url"] in {e["url"] for e in envoyes}
    with avis_claude.closing(avis_claude._base(tmp_path)) as db:
        assert db.execute("SELECT count(*) FROM avis").fetchone()[0] == len(envoyes)

    for emb in envoyes:
        assert emb["url"].startswith("https://www.leboncoin.fr/")
        assert emb["image"].startswith("https://img.leboncoin.fr/")
        noms = [f["name"] for f in emb["fields"]]
        assert any("Marge" in n for n in noms)
        assert "Leboncoin" in emb["footer"] and "Achat manuel" in emb["footer"]

    # Vérification CRM SQLite : source Leboncoin + verrou achat manuel uniquement (aucun autobuy)
    with searcher.database(tmp_path) as db:
        lignes = [json.loads(r[0]) for r in db.execute("SELECT data FROM events").fetchall()]
    assert len(lignes) == 3
    for item in lignes:
        assert item["plateforme"] == "leboncoin"
        assert item["source_collecte"] == S.SOURCE_COLLECTE
        assert item.get("achat_manuel") is True or item.get("blocage_autocop") is True
        assert item.get("blocage_autocop") is True
        assert item.get("auto_eligible") is None


def test_parsing_fixture_json_et_deduplication_et_baisse_prix(tmp_path):
    contenu = (FIXTURES / "recherche_json.json").read_text(encoding="utf-8")
    annonces = S.parser_html_ou_json(contenu, status=200, url=S.SITE)
    assert len(annonces) == 3

    b1 = S.traiter_annonces(tmp_path, _cfg_actif(), annonces)
    assert b1["filtrees_hors_cible"] == 1  # boîte vide rejetée
    assert b1["nouvelles"] == 2

    # Deuxième passe identique -> 100 % dédupliquée
    b2 = S.traiter_annonces(tmp_path, _cfg_actif(), annonces)
    assert b2["doublons"] == 2
    assert b2["nouvelles"] == 0
    assert b2["embeds"] == []

    # Baisse de prix sur la 1ère annonce -> réévaluée
    modifiees = [dict(annonces[0], prix_centimes=15000)]
    b3 = S.traiter_annonces(tmp_path, _cfg_actif(), modifiees)
    assert b3["baisses"] == 1


def test_file_de_relecture_meme_si_la_fiche_n_est_pas_relue_en_base(tmp_path, monkeypatch):
    html = (FIXTURES / "recherche_iphone_13_14.html").read_text(encoding="utf-8")
    monkeypatch.setattr(S, "_dernier_evenement", lambda *_: None)
    monkeypatch.setattr(S, "_rang_verdict", lambda _: 2)
    S.traiter_annonces(tmp_path, _cfg_actif(), S.parser_html_ou_json(html, status=200, url=S.SITE))
    avis = avis_claude.prendre(tmp_path)
    assert type(avis["prix"]) is int and avis["prix"] > 1000


# ---------------------------------------------------------------- 3. Configuration, cadence, nuit, plafond, backoff


def test_desactive_par_defaut_dans_config_toml(tmp_path):
    cfg = searcher.config()
    assert cfg["lbc_scraper_actif"] is False
    assert cfg["lbc_intervalle_modele_min_s"] == 600
    assert cfg["lbc_intervalle_modele_max_s"] == 1200
    assert cfg["lbc_max_pages_par_modele"] == 1
    assert cfg["lbc_max_requetes_jour"] == 120
    assert cfg["lbc_pause_nuit"] is True

    code, info = S.executer_passe(tmp_path, cfg)
    assert code == S.CODE_DESACTIVE
    assert info["etat"] == "desactive"


def test_reglages_rejettent_types_invalides():
    with pytest.raises(ValueError):
        S.reglages_scraper({"lbc_scraper_actif": "true"})
    with pytest.raises(ValueError):
        S.reglages_scraper({"lbc_intervalle_modele_min_s": 10})
    with pytest.raises(ValueError):
        S.reglages_scraper({"lbc_max_requetes_jour": 9999})


def test_cadence_modele_pause_nuit_plafond_et_backoff():
    reglages = S.reglages_scraper({"lbc_scraper_actif": True})
    # Délai entre 2 recherches sur 6 modèles : 600/6..1200/6 = 100..200 s
    for _ in range(20):
        d = S.delai_entre_recherches(reglages)
        assert 100.0 <= d <= 200.0

    # Pause nocturne Europe/Paris : 02h30 -> pause, 14h00 -> actif
    tz = FUSEAU
    ts_nuit = datetime(2027, 1, 1, 2, 30, tzinfo=tz).timestamp()
    ts_jour = datetime(2027, 1, 1, 14, 0, tzinfo=tz).timestamp()
    assert S.est_pause_nuit(reglages, ts_nuit) is True
    assert S.est_pause_nuit(reglages, ts_jour) is False

    # Plafond quotidien atteint -> refus propre
    etat = S._etat_vide()
    etat["jour_compteur"] = S.jour_paris(ts_jour)
    etat["requetes_jour"] = 120
    ok, raison, _ = S.peut_requeter(etat, reglages, ts_jour)
    assert ok is False and raison == "plafond_jour"

    # Backoff exponentiel croissant borné
    b1 = S.delai_backoff_erreur(1, reglages)
    b3 = S.delai_backoff_erreur(3, reglages)
    b10 = S.delai_backoff_erreur(10, reglages)
    assert b1 < b3 <= b10 <= reglages["lbc_backoff_max_s"]


# ---------------------------------------------------------------- 4. CAPTCHA / DataDome / Login wall -> stop + pause longue + 1 seul MP


@pytest.mark.parametrize("fixture_name,status,url", [
    ("blocage_datadome.html", 403, "https://www.leboncoin.fr/recherche?text=iphone+13"),
    ("blocage_datadome.html", 200, "https://www.leboncoin.fr/recherche?text=iphone+13"),
    ("mur_connexion.html", 200, "https://auth.leboncoin.fr/login"),
    ("mur_connexion.html", 429, "https://www.leboncoin.fr/recherche?text=iphone+13"),
])
def test_blocage_stoppe_pause_longue_et_envoie_un_seul_mp(tmp_path, fixture_name, status, url):
    html = (FIXTURES / fixture_name).read_text(encoding="utf-8")
    page = _FaussePage([(status, html, url)])
    mps = []
    now = 1_800_000_000.0

    code, info = S.executer_passe(
        tmp_path,
        _cfg_actif(lbc_pause_blocage_s=7200),
        ouvrir=page.ouvrir,
        envoyer_discord=lambda *_: None,
        envoyer_mp=lambda owner_id, msg: mps.append((owner_id, msg)),
        maintenant=now,
    )
    assert code == S.CODE_BLOQUE
    assert info["etat"] == "bloque"
    assert len(page.appels) == 1  # aucun retry ni contournement
    assert len(mps) == 1
    assert mps[0][0] == 891710592568676402

    # L'état persiste sur disque : une 2e passe pendant la pause n'ouvre pas Edge et ne renvoie pas de MP
    page2 = _FaussePage([(200, "<html></html>", S.SITE)])
    code2, info2 = S.executer_passe(
        tmp_path,
        _cfg_actif(lbc_pause_blocage_s=7200),
        ouvrir=page2.ouvrir,
        envoyer_discord=lambda *_: None,
        envoyer_mp=lambda owner_id, msg: mps.append((owner_id, msg)),
        maintenant=now + 60,
    )
    assert code2 == S.CODE_BLOQUE
    assert page2.appels == []
    assert len(mps) == 1  # toujours un seul MP


# ---------------------------------------------------------------- 5. Profil Edge-Leboncoin & connexion manuelle & routes CRM


def test_profil_edge_leboncoin_strictement_isole():
    import edge_projet
    import vinted_searcher

    profil = S.profil_navigateur()
    assert profil.name == "Edge-Leboncoin"
    assert profil != Path(edge_projet.PROFIL).resolve()
    assert profil != vinted_searcher.profil_navigateur().resolve()

    with pytest.raises(RuntimeError):
        S.verifier_isolation(edge_projet.PROFIL)
    with pytest.raises(RuntimeError):
        S.verifier_isolation(vinted_searcher.profil_navigateur())


def test_connexion_manuelle_leve_blocage(tmp_path):
    S.enregistrer_blocage(tmp_path, _cfg_actif(), "CAPTCHA", envoyer_mp=lambda *_: None)
    assert S.lire_etat(tmp_path)["bloque"] is True

    page = _FaussePage([(200, "<html><body>Connecté</body></html>", S.URL_CONNEXION)])
    page._fermee = True
    res = S.ouvrir_connexion_manuelle(tmp_path, ouvrir=page.ouvrir, dormir=lambda _: None)
    assert res["ok"] is True
    assert "Edge-Leboncoin" in res["profil"]
    assert S.lire_etat(tmp_path)["bloque"] is False


def test_routes_api_leboncoin_statut_heartbeat_et_connexion(tmp_path, monkeypatch):
    # Écrire un heartbeat frais
    now = time.time()
    etat = S._etat_vide()
    etat.update(etat="actif", en_cours=True, heartbeat=now, jour_compteur=S.jour_paris(now), modele_courant="iPhone 13 Pro", requetes_jour=7)
    S.ecrire_etat(tmp_path, etat)

    reponses = []
    handler = SimpleNamespace(
        server=SimpleNamespace(cfg=_cfg_actif(), root=tmp_path),
        reply=lambda payload, code=200: reponses.append((code, payload)),
    )
    assert routes_leboncoin.gerer_get(handler, "/api/leboncoin/statut", tmp_path) is True
    code, payload = reponses[-1]
    assert code == 200
    assert "scraper_leboncoin" in payload
    sc = payload["scraper_leboncoin"]
    assert sc["actif"] is True
    assert sc["en_cours"] is True
    assert sc["modele_courant"] == "iPhone 13 Pro"
    assert sc["requetes_jour"] == 7
    assert sc["profil"] == "Edge-Leboncoin"
    assert sc["achat_manuel_uniquement"] is True
    assert len(sc["modeles_cibles"]) == 6

    # POST /api/leboncoin/connexion lance le sous-processus --connexion sans bloquer
    lances = []

    class _FauxProc:
        def poll(self):
            return None

    def _fake_popen(args, **_kwargs):
        lances.append(args)
        return _FauxProc()

    monkeypatch.setattr(routes_leboncoin.subprocess, "Popen", _fake_popen)
    assert routes_leboncoin.gerer_post(handler, "/api/leboncoin/connexion", {}, tmp_path) is True
    code_c, pay_c = reponses[-1]
    assert code_c == 202
    assert pay_c["connexion_en_cours"] is True
    assert pay_c["profil"] == "Edge-Leboncoin"
    assert "--connexion" in lances[0]


def test_watchdog_supervise_scraper_uniquement_si_active(tmp_path):
    # Par défaut (lbc_scraper_actif=False), le statut est inactif et non démarré
    st = S.statut_scraper(tmp_path, {"lbc_scraper_actif": False})
    assert st["actif"] is False
    assert st["en_cours"] is False
    # Vérifie que veille_watchdog expose bien worker_scraper_lbc et superviser_scraper_lbc
    assert callable(veille_watchdog.worker_scraper_lbc)
    assert callable(veille_watchdog.superviser_scraper_lbc)
