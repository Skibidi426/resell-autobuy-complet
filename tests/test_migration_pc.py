"""Déménagement de PC : dossiers temporaires et données inventées uniquement."""
import hashlib
import json
import socket
import sqlite3
import zipfile
from contextlib import closing

import pytest

import migration_pc as M
from veille_watchdog import instance


def port_libre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def ecrire(racine, nom, texte="{}"):
    chemin = racine / nom
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(texte, encoding="utf-8")


def projet(racine, port):
    ecrire(racine, "config.toml", f"dry_run = true\nport = {port}\n")
    return racine


@pytest.fixture
def pc(tmp_path):
    port = port_libre()
    ancien = projet(tmp_path / "ancien", port)
    ecrire(ancien, "reglages.json", '{"dry_run": false}')
    ecrire(ancien, "local/autopilote.json", '{"arme": true, "budget_euros": 12}')
    ecrire(ancien, "local/avis_photos/1.jpg", "image inventee")
    with closing(sqlite3.connect(ancien / "local" / "crm.sqlite")) as db, db:
        db.execute("CREATE TABLE t (v TEXT)")
        db.execute("INSERT INTO t VALUES ('invente')")
    ecrire(ancien, "simulation/stock.json", '{"n": 1}')
    ecrire(ancien, "local/scraper_vinted_etat.json", '{"reprise_ts": 9}')
    nouveau = projet(tmp_path / "nouveau", port)
    return ancien, nouveau, tmp_path / "cle"


def lire(chemin):
    return json.loads(chemin.read_text(encoding="utf-8"))


def test_aller_retour_et_alertes_seules(pc):
    ancien, nouveau, cle = pc
    archive, _ = M.exporter(cle, ancien)
    _, mis_de_cote = M.importer(archive, nouveau)
    assert mis_de_cote is None
    with closing(sqlite3.connect(nouveau / "local" / "crm.sqlite")) as db:
        assert db.execute("SELECT v FROM t").fetchone() == ("invente",)
    assert (nouveau / "local" / "avis_photos" / "1.jpg").is_file()
    assert lire(nouveau / "simulation" / "stock.json") == {"n": 1}
    assert lire(nouveau / "local" / "scraper_vinted_etat.json") == {"reprise_ts": 9}  # pause Vinted gardée
    assert lire(nouveau / "reglages.json")["dry_run"] is True
    assert lire(nouveau / "local" / "autopilote.json") == {"arme": False, "budget_euros": 12}
    assert (nouveau / "local" / "STOP").is_file()
    assert M._alertes_seules(nouveau)


def test_fichiers_exclus(pc):
    ancien, _, cle = pc
    exclus = [".env", "crm_acces_jeton", "bot.log", "local/token.json", "local/erreurs.log", "local/STOP",
              "local/PAUSE", "local/veille.stop", "local/discord.lock", "local/sante_systeme.json",
              "local/veille_watchdog.json", "local/cookies.json", "local/Edge/Default/x.json",
              "local/profils_edge/a/y.json", "local/autre/Local State", "local/autre/z.json",
              ".venv/lib.json"]
    for nom in exclus:
        ecrire(ancien, nom)
    archive, _ = M.exporter(cle, ancien)
    with zipfile.ZipFile(archive) as z:
        assert set(z.namelist()) == {"manifest.json", "config.toml", "reglages.json", "local/autopilote.json",
                                     "local/avis_photos/1.jpg", "local/crm.sqlite", "local/scraper_vinted_etat.json",
                                     "simulation/stock.json"}


def refaire(archive, cible, changer=None, ajouter=None):
    with zipfile.ZipFile(archive) as source, zipfile.ZipFile(cible, "w") as z:
        manifeste = json.loads(source.read("manifest.json"))
        for nom in source.namelist():
            if nom != "manifest.json":
                z.writestr(nom, b"autre" if nom == changer else source.read(nom))
        if ajouter:
            z.writestr(ajouter, b"{}")
            manifeste["fichiers"].append(dict(nom=ajouter, sha256=hashlib.sha256(b"{}").hexdigest()))
        z.writestr("manifest.json", json.dumps(manifeste))
    return cible


@pytest.mark.parametrize("cas", [
    dict(changer="reglages.json"),
    dict(ajouter="local/../../dehors.json"),
    dict(ajouter="../dehors.json"),
    dict(ajouter="/dehors.json"),
    dict(ajouter="C:/dehors.json"),
    dict(ajouter="local\\..\\dehors.json"),
    dict(ajouter="migration_pc.py"),
])
def test_zip_modifie_ou_chemin_piege_refuse(pc, tmp_path, cas):
    ancien, nouveau, cle = pc
    archive, _ = M.exporter(cle, ancien)
    with pytest.raises(M.Refus):
        M.importer(refaire(archive, tmp_path / "piege.zip", **cas), nouveau, remplacer=True)
    assert not (nouveau / "local").exists() and not (tmp_path / "dehors.json").exists()


def test_ecrasement_seulement_avec_remplacer(pc):
    ancien, nouveau, cle = pc
    archive, _ = M.exporter(cle, ancien)
    ecrire(nouveau, "local/stock.json", '{"deja": 1}')
    ecrire(nouveau, "local/crm.sqlite-wal", "reste")
    ecrire(nouveau, "local/crm.sqlite", "")
    assert M.main(["importer", str(archive), "--racine", str(nouveau)]) == M.DONNEES_EN_PLACE
    assert lire(nouveau / "local" / "stock.json") == {"deja": 1}
    _, mis_de_cote = M.importer(archive, nouveau, remplacer=True)
    assert lire(mis_de_cote / "local" / "stock.json") == {"deja": 1}
    assert (mis_de_cote / "local" / "crm.sqlite-wal").is_file()
    assert not (nouveau / "local" / "crm.sqlite-wal").exists()
    assert not (nouveau / "local" / "stock.json").exists()


def test_destination_dans_le_projet_refusee(pc):
    ancien, _, _ = pc
    for destination in (ancien / "sortie", M.PROJET / "sortie"):
        with pytest.raises(M.Refus):
            M.exporter(destination, ancien)
        assert not destination.exists()


def test_refus_si_le_crm_tourne(pc):
    ancien, _, cle = pc
    with instance(ancien / "simulation" / "discord.lock"):
        with pytest.raises(M.Refus, match="tourne encore"):
            M.exporter(cle, ancien)
    port = M.tomllib.loads((ancien / "config.toml").read_text("utf-8"))["port"]
    with socket.socket() as service:
        service.bind(("127.0.0.1", port))
        service.listen()
        with pytest.raises(M.Refus, match="tourne encore"):
            M.exporter(cle, ancien)
    assert not cle.exists()


def test_verifier_lit_sans_rien_ecrire(pc):
    ancien, _, _ = pc
    avant = sorted(p for p in ancien.rglob("*"))
    points = dict((texte, bon) for bon, texte in M.verifier(ancien))
    assert points["Dossier .venv"] is False
    assert points["Bases de données (1 trouvée(s))"] is True
    assert points["Mode alertes seules (simulation, pilote désarmé)"] is False
    assert sorted(p for p in ancien.rglob("*")) == avant


@pytest.mark.parametrize("ligne", ["dry_run = false  # mode reel", "autre = 1"])
def test_config_en_mode_reel_importee_en_alertes_seules(pc, ligne):
    ancien, nouveau, cle = pc
    port = M.tomllib.loads((ancien / "config.toml").read_text("utf-8"))["port"]
    ecrire(ancien, "config.toml", f"port = {port}\n{ligne}\nplafond_euros = \"12.00\"\n[bloc]\ndry_run = false\n")
    archive, _ = M.exporter(cle, ancien)
    M.importer(archive, nouveau, remplacer=True)
    texte = (nouveau / "config.toml").read_text("utf-8")
    cfg = M.tomllib.loads(texte)
    assert ligne.replace("false", "true") in texte
    assert cfg["dry_run"] is True and cfg["plafond_euros"] == "12.00"
    assert dict((t, bon) for bon, t in M.verifier(nouveau))["Mode alertes seules (simulation, pilote désarmé)"] is True


@pytest.mark.parametrize("nom", ["reglages.json", "local/autopilote.json"])
def test_reglage_abime_rien_n_est_importe(pc, nom):
    ancien, nouveau, cle = pc
    ecrire(ancien, nom, "{")
    archive, _ = M.exporter(cle, ancien)
    with pytest.raises(M.Refus):
        M.importer(archive, nouveau)
    assert not (nouveau / "local").exists() and not (nouveau / "reglages.json").exists()
