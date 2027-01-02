"""suivi_relance.py : résumé de la relance à partir de fichiers d'exemple, sans rien écrire."""
import json
import sqlite3
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import scraper_vinted
import suivi_relance as S
from avis_claude import proposer
from fiscalite_resell import FUSEAU

NUIT = scraper_vinted.NUIT  # lu avant que conftest.py ne l'ouvre
TS = datetime(2027, 1, 3, 10, 30, tzinfo=FUSEAU).timestamp()
CRM = dict(bot=dict(actif=True, parent_actif=None, dry_run=True))
ETAT = dict(heure="2027-01-03 10", jour="2027-01-03", pages_heure=12, pages_jour=82, vues={"ram ddr5": TS - 300},
            pages_par_heure={"2027-01-02 22": 60, "2027-01-03 07": 25, "2027-01-03 08": 24, "2027-01-03 09": 21, "2027-01-03 10": 12})


def _journal(dossier, *lignes, nom="discord.log"):
    """Lignes datées « il y a n secondes », à l'heure du PC comme les vrais journaux."""
    texte = "".join(f"{datetime.fromtimestamp(TS - age):%Y-%m-%d %H:%M:%S},123 {m}\n" for age, m in lignes)
    with (dossier / nom).open("a", encoding="utf-8") as f:
        f.write(texte)


def _sante(dossier, **composants):
    with sqlite3.connect(dossier / "crm.sqlite") as db:
        db.execute("CREATE TABLE IF NOT EXISTS sante(composant TEXT PRIMARY KEY, statut TEXT, heartbeat REAL, detail TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS alertes_crm(id INTEGER PRIMARY KEY, type TEXT, ts REAL)")
        db.executemany("INSERT OR REPLACE INTO sante VALUES(?,?,?,?)", [(n, *v) for n, v in composants.items()])
    db.close()


def _etat(dossier, **champs):
    (dossier / scraper_vinted.FICHIER_ETAT).write_text(json.dumps(dict(ETAT, **champs)), encoding="utf-8")


@pytest.fixture
def racine(tmp_path, monkeypatch):
    monkeypatch.setattr(scraper_vinted, "NUIT", NUIT)
    (tmp_path / "config.toml").write_text("dry_run = true\nautocop = false\n", encoding="utf-8")
    d = tmp_path / "simulation"
    d.mkdir()
    _etat(d)
    _sante(d, discord=("ok", TS - 4, "watch"), edge_recherche=("ok", TS - 60, "Recherche en cours"))
    _journal(d, (7200, "logging in using static token"), (60, "Client déconnecté"))
    return tmp_path


def _points(racine, crm=CRM, heures=24, ts=TS):
    return S.suivre(racine, heures, ts=ts, crm=lambda port: crm)


def _ko(*args, **kw):
    return {nom: detail for niveau, nom, detail in _points(*args, **kw) if niveau == "KO"}


def _un(points, nom):
    (trouve,) = [(niveau, detail) for niveau, n, detail in points if n == nom]
    return trouve


def _contenu(racine):
    return {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in racine.rglob("*") if p.is_file()}


def test_relance_saine(racine, capsys):
    avant = _contenu(racine)
    assert S.main(["--root", str(racine)], ts=TS, crm=lambda port: CRM) == 0
    assert _contenu(racine) == avant  # lecture seule : aucun fichier créé ni modifié
    sortie = capsys.readouterr().out
    assert "OK    pages par heure : 12 cette heure, 60 au plus sur la période, limite 60" in sortie
    assert "OK    pages par jour : 82 aujourd'hui, 82 au plus sur la période, limite 600" in sortie
    assert "02/01 22 h : 60, 03/01 07 h : 25" in sortie
    assert "OK    photos : coupées, 0 cette heure sur 40, 0 aujourd'hui sur 200" in sortie
    assert "OK    dernière recherche : 03/01 10:25" in sortie
    assert "OK    alertes : aucune" in sortie
    assert sortie.rstrip().endswith("Bilan : OK")


def test_la_periode_limite_les_heures_affichees(racine):
    assert "60 au plus" not in _un(_points(racine, heures=2), "pages par heure")[1]


@pytest.mark.parametrize("config, nom", [
    ("dry_run = false\nautocop = false\n", "dry_run"), ("dry_run = true\nautocop = true\n", "autocop"),
    ("dry_run = [", "configuration")])
def test_reglages_dangereux(racine, config, nom):
    (racine / "config.toml").write_text(config, encoding="utf-8")
    assert nom in _ko(racine)


@pytest.mark.parametrize("dossier", ["simulation", "local"])
@pytest.mark.parametrize("contenu, attendu", [('{"arme": true}', "armé"), ("{", "illisible"), ("[]", "illisible")])
def test_autopilote(racine, dossier, contenu, attendu):
    (racine / dossier).mkdir(exist_ok=True)
    (racine / dossier / "autopilote.json").write_text(contenu, encoding="utf-8")
    assert _ko(racine) == {"autopilote": f"{attendu} dans {dossier}"}


@pytest.mark.parametrize("crm, nom", [
    (None, "CRM"), ({}, "bot"), (dict(bot=dict(actif=False, dry_run=True)), "bot"),
    (dict(bot=dict(actif=True, parent_actif=False, dry_run=True)), "bot"), (dict(bot=dict(actif=True, dry_run=False)), "bot")])
def test_programme_arrete_ou_en_mode_reel(racine, crm, nom):
    assert set(_ko(racine, crm=crm)) == {nom}


def test_discord_ou_recherche_sans_signal(racine):
    d = racine / "simulation"
    _sante(d, discord=("ok", TS - 600, "watch"))
    assert _ko(racine) == {"Discord": "aucun signal depuis 03/01 10:20"}
    _sante(d, discord=("ok", TS, "watch"), edge_recherche=("erreur", TS, "TimeoutError"))
    assert _ko(racine) == {"recherche Vinted": "erreur TimeoutError"}
    # Une pause écrite une seule fois, deux heures plus tôt : rien n'est en panne.
    _sante(d, edge_recherche=("pause", TS - 7200, "Volume de pages atteint"))
    assert _ko(racine) == {}


def test_arret_et_base_absente(racine):
    d = racine / "simulation"
    (d / "STOP").touch()
    (d / "crm.sqlite").unlink()
    assert _ko(racine) == {"bot": "fichier STOP présent", "santé": "crm.sqlite absent ou illisible"}
    assert not (d / "crm.sqlite").exists()


@pytest.mark.parametrize("champs, nom", [
    (dict(pages_par_heure={"2027-01-03 09": 61}), "pages par heure"),
    (dict(pages_heure=61), "pages par heure"),
    (dict(pages_jour=601), "pages par jour"),
    (dict(pages_par_heure={f"2027-01-02 {h:02}": 50 for h in range(10, 23)}), "pages par jour"),
    (dict(pages_par_heure={"2027-01-03 03": 1}), "pause de nuit"),
    (dict(reprise_ts=TS + 3600, motif="captcha"), "pause"),
    (dict(erreurs=3), "lecture"), (dict(vides=10), "lecture"), (dict(illisibles=8), "lecture"),
    (dict(vues={"ram ddr5": TS - 6000}), "dernière recherche"), (dict(vues={}), "dernière recherche")])
def test_anomalies_de_la_recherche(racine, champs, nom):
    _etat(racine / "simulation", **champs)
    assert set(_ko(racine)) == {nom}


def test_la_nuit_aucune_recherche_n_est_attendue(racine):
    nuit = datetime(2027, 1, 3, 5, 0, tzinfo=FUSEAU).timestamp()
    d = racine / "simulation"
    _etat(d, heure="2027-01-02 22", jour="2027-01-02", pages_jour=500, pages_par_heure={}, vues={"ram ddr5": nuit - 25000})
    _sante(d, discord=("ok", nuit, "watch"), edge_recherche=("pause", nuit - 21000, "Pause de nuit, reprise à 7 h"))
    assert _ko(racine, ts=nuit) == {}


def test_etat_de_recherche_absent_ou_abime(racine):
    fichier = racine / "simulation" / scraper_vinted.FICHIER_ETAT
    fichier.write_text("{", encoding="utf-8")
    assert _ko(racine) == {"pages": "état de la recherche illisible"}
    fichier.unlink()
    assert _un(_points(racine), "pages")[0] == "VOIR" and _ko(racine) == {}


def test_photos(racine):
    fichier = racine / "simulation" / "photos_vinted.json"
    compteur = dict(heure="2027-01-03 10", photos_heure=8, jour="2027-01-03", photos_jour=20)
    fichier.write_text(json.dumps(compteur), encoding="utf-8")
    assert _un(_points(racine), "photos") == ("VOIR", "coupées, 8 cette heure sur 40, 20 aujourd'hui sur 200")
    (racine / "reglages.json").write_text('{"avis_photos_active": true}', encoding="utf-8")
    assert _un(_points(racine), "photos")[0] == "OK"
    for trop in (dict(photos_heure=41), dict(photos_jour=201)):
        fichier.write_text(json.dumps(dict(compteur, **trop)), encoding="utf-8")
        assert set(_ko(racine)) == {"photos"}


def test_blocage_passe_toujours_signale(racine):
    d = racine / "simulation"
    _journal(d, (3600, "Vinted demande une pause (captcha). Reprise le 04/01 à 10:00. Aucun contournement."),
             (30 * 3600, "Vinted demande une pause (ancienne)."), nom="erreurs.log")
    (d / "sante_systeme.json").write_text(json.dumps(dict(dernieres_alertes=[
        dict(type="captcha", ts=TS - 3600), dict(type="captcha", ts=TS - 30 * 3600)])), encoding="utf-8")
    assert _ko(racine) == {"blocages": "1 dans le journal, le dernier le 03/01 09:30, 1 captcha"}


def test_alertes_par_type(racine):
    d = racine / "simulation"
    annonces = [
        dict(titre="Barrette DDR5", niche="ddr5", prix=3000),
        dict(titre="Mémoire", niche="ddr5", prix=3000, capacite_a_verifier=True),
        dict(titre="iPhone 13 écran cassé", niche="iphone", prix=8000, rentabilite=dict(statut="confirmee", pepite=True)),
        dict(titre="iPhone 14", niche="iphone", prix=12000, rentabilite=dict(alerte="fonctionne")),
    ]
    with sqlite3.connect(d / "ram.sqlite") as db:
        db.execute("CREATE TABLE events(id INTEGER PRIMARY KEY, data TEXT)")
        for i, x in enumerate(annonces, 1):
            x["url"] = f"https://www.vinted.fr/items/{1000000 + i}-x"
            proposer(d, x, maintenant=TS)
            x.pop("rentabilite", None)  # la base des annonces ne garde pas ce calcul
            db.execute("INSERT INTO events VALUES(?,?)", (i, json.dumps(x)))
    db.close()
    _journal(d, *((60, f"Version {i}, import → ping 812.3 ms") for i in (1, 2, 3, 4, 99)), (30 * 3600, "Version 1, import → ping 5.0 ms"))
    from alerte_fonctionne import ALERTE, libelle

    niveau, detail = _un(_points(racine), "alertes")
    assert niveau == "OK" and detail.startswith("5 : ") and detail.endswith("dont 1 pépite(s)")
    for attendu in ("1 RAM,", "1 RAM, capacité à vérifier", "1 iPhone à réparer", "1 type inconnu", "1 " + libelle(dict(alerte=ALERTE))):
        assert attendu in detail


def test_erreurs_regroupees_et_publiables(racine):
    d = racine / "simulation"
    message = r"Échec 12 pour https://www.vinted.fr/items/123 de nom@exemple.fr dans C:\Users\Quelquun\x.py"
    _journal(d, *[(60, message)] * 3, (30, "ARRÊT : bot Discord, KeyboardInterrupt"))
    _journal(d, (30 * 3600, "vieille erreur"), nom="erreurs.log")
    points = _points(racine)
    assert _un(points, "erreurs") == ("VOIR", "3")
    assert _un(points, "3 fois")[1] == "Échec # pour … de … dans …"
    assert _un(points, "arrêts")[0] == "VOIR" and _ko(racine) == {}
    _journal(d, *[(60, "database is locked")] * 240)
    assert _ko(racine) == {"erreurs": "243"}


def test_messages_techniques_du_bot(racine):
    with sqlite3.connect(racine / "simulation" / "crm.sqlite") as db:
        db.executemany("INSERT INTO alertes_crm(type,ts) VALUES(?,?)", [("vinted", TS - 60), ("vinted", TS - 30 * 3600)])
    db.close()
    assert _un(_points(racine), "messages du bot") == ("VOIR", "1 vinted")


def test_code_de_sortie_et_bilan(racine, capsys):
    (racine / "simulation" / "PAUSE").touch()
    assert S.main(["--root", str(racine), "--heures", "2"], ts=TS, crm=lambda port: None) == 1
    sortie = capsys.readouterr().out
    assert "KO    CRM : ne répond pas" in sortie and sortie.rstrip().endswith("Bilan : KO (2 point(s))")
    for mauvais in ("0", "49", "nan"):
        with pytest.raises(SystemExit):
            S.main(["--heures", mauvais])


@pytest.mark.parametrize("code, corps, attendu", [(200, b'{"bot": {}}', {"bot": {}}), (200, b"[]", None), (200, b"{", None), (500, b"{}", None)])
def test_interroge_seulement_le_crm_local(code, corps, attendu):
    demandes = []

    class Faux(BaseHTTPRequestHandler):
        def do_GET(self):
            demandes.append(self.path)
            self.send_response(code)
            self.end_headers()
            self.wfile.write(corps)

        def log_message(self, *_):
            pass

    serveur = HTTPServer(("127.0.0.1", 0), Faux)
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    try:
        assert S.interroger_crm(serveur.server_port) == attendu
    finally:
        serveur.shutdown()
        serveur.server_close()
    assert demandes == ["/api/mobile/statut"]


def test_le_vrai_crm_donne_les_champs_attendus(tmp_path):
    from acces_distant import payload_statut_mobile

    bot = payload_statut_mobile(tmp_path, dict(dry_run=True))["bot"]
    assert {"actif", "parent_actif", "dry_run"} <= set(bot)


def test_la_recherche_garde_48_heures_de_pages(tmp_path, monkeypatch):
    etat = scraper_vinted.lire_etat(tmp_path)
    for h in range(50):
        monkeypatch.setattr(scraper_vinted.time, "time", lambda h=h: TS + h * 3600)
        scraper_vinted.compter_page(tmp_path, etat)
        scraper_vinted.compter_page(tmp_path, etat)
    relu = scraper_vinted.lire_etat(tmp_path)["pages_par_heure"]
    assert len(relu) == 48 and set(relu.values()) == {2} and max(relu) == "2027-01-05 11"
