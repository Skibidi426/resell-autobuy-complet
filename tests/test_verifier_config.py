"""OPC-03 : vérification de config.toml en lecture seule, sans fuite de secret."""
from pathlib import Path
import sys

import pytest

import resell_v1 as v1

BASE_CONFIG = """\
dry_run = true
formats = ["DIMM", "SO-DIMM"]
format_ram = "any"
capacites = [16, 32]
plafond_euros = "50.00"
plafond_livre_euros = "50.00"
budget_jour = "50.00"
mots_exclus = []
intervalle_ms = 100
intervalle_recherche_s = 25
backoff_base_s = 30
notifications = false
port = 47832
proprietaire_id = 0
proprietaire_discord_id = 0
autorisation_plateforme = false
autocop = false
alerte_bancaire = true
source_annonces = "dossier"
leboncoin_actif = false
niches_actives = ["ddr5"]
max_autocops_par_jour = 2
taux_urssaf = 0.0
scan_adaptatif = true
cadence_adaptative = false
ia_active = false
"""


def ecrire(tmp_path, contenu, nom="config.toml"):
    chemin = tmp_path / nom
    chemin.write_text(contenu, encoding="utf-8")
    return chemin


def test_config_valide_code_zero(tmp_path, capsys):
    chemin = ecrire(tmp_path, BASE_CONFIG)
    avant = chemin.read_bytes()
    lignes, resume, code = v1.verifier_config(chemin)
    assert code == 0 and resume == "aucun problème"
    assert lignes[-1].startswith("Résumé : ")
    assert any("ERREUR" in x or "AVERTISSEMENT" in x for x in lignes) is False
    assert chemin.read_bytes() == avant


def test_config_absente_ne_cree_rien(tmp_path):
    chemin = tmp_path / "config.toml"
    lignes, resume, code = v1.verifier_config(chemin)
    assert code == 2 and resume == "ERREUR"
    assert len(lignes) == 1
    assert "ERREUR" in lignes[0] and "absent" in lignes[0]
    assert not chemin.exists()
    assert list(tmp_path.iterdir()) == []


def test_config_syntaxe_invalide(tmp_path):
    chemin = ecrire(tmp_path, "dry_run = true\nport = [\n")
    lignes, resume, code = v1.verifier_config(chemin)
    assert code == 2
    assert "ERREUR" in lignes[0] and "invalide" in lignes[0]
    assert len(lignes) == 1


def test_cle_obligatoire_manquante(tmp_path):
    contenu = BASE_CONFIG.replace("port = 47832\n", "")
    lignes, resume, code = v1.verifier_config(ecrire(tmp_path, contenu))
    assert code == 2
    assert any("ERREUR" in x and "port" in x and "manquante" in x for x in lignes)
    assert lignes[-1].startswith("Résumé : ")
    assert "erreur" in resume


@pytest.mark.parametrize("nom, ligne, extrait", [
    ("port", "port = 47832\n", "port = \"47832\""),
    ("dry_run", "dry_run = true\n", "dry_run = \"oui\""),
    ("intervalle_ms", "intervalle_ms = 100\n", "intervalle_ms = \"100\""),
    ("notifications", "notifications = false\n", "notifications = 0"),
    ("formats", 'formats = ["DIMM", "SO-DIMM"]\n', "formats = \"DIMM\""),
    ("taux_urssaf", "taux_urssaf = 0.0\n", 'taux_urssaf = "beaucoup"'),
])
def test_type_faux(tmp_path, nom, ligne, extrait):
    contenu = BASE_CONFIG.replace(ligne, extrait + "\n")
    lignes, resume, code = v1.verifier_config(ecrire(tmp_path, contenu))
    assert code == 2
    assert any("ERREUR" in x and nom in x and "type faux" in x for x in lignes), lignes


@pytest.mark.parametrize("nom, ligne, extrait", [
    ("port", "port = 47832\n", "port = 80"),
    ("intervalle_ms", "intervalle_ms = 100\n", "intervalle_ms = 10"),
    ("intervalle_recherche_s", "intervalle_recherche_s = 25\n", "intervalle_recherche_s = 1000"),
    ("backoff_base_s", "backoff_base_s = 30\n", "backoff_base_s = 2000"),
    ("plafond_euros", 'plafond_euros = "50.00"\n', 'plafond_euros = "900.00"'),
    ("formats", 'formats = ["DIMM", "SO-DIMM"]\n', 'formats = ["DDR5"]'),
    ("capacites", "capacites = [16, 32]\n", "capacites = [8]"),
    ("niches_actives", 'niches_actives = ["ddr5"]\n', 'niches_actives = ["ram"]'),
    ("leboncoin_pages_max", "niches_actives = [\"ddr5\"]\n", "leboncoin_pages_max = 100"),
    ("leboncoin_intervalle_s", "niches_actives = [\"ddr5\"]\n", "leboncoin_intervalle_s = 5"),
])
def test_valeur_hors_bornes(tmp_path, nom, ligne, extrait):
    contenu = BASE_CONFIG.replace(ligne, ligne + extrait + "\n") if nom.startswith("leboncoin_") else BASE_CONFIG.replace(ligne, extrait + "\n")
    lignes, resume, code = v1.verifier_config(ecrire(tmp_path, contenu))
    assert code == 2
    assert any("ERREUR" in x and nom in x and "hors bornes" in x for x in lignes), lignes


def test_dry_run_faux_est_une_erreur(tmp_path):
    contenu = BASE_CONFIG.replace("dry_run = true", "dry_run = false")
    lignes, resume, code = v1.verifier_config(ecrire(tmp_path, contenu))
    assert code == 2
    assert any("ERREUR" in x and "dry_run" in x and "simulation" in x for x in lignes)


def test_dry_run_absent_est_une_erreur(tmp_path):
    contenu = BASE_CONFIG.replace("dry_run = true\n", "")
    lignes, resume, code = v1.verifier_config(ecrire(tmp_path, contenu))
    assert code == 2
    assert any("ERREUR" in x and "dry_run" in x for x in lignes)


def test_avertissement_seul_code_un(tmp_path):
    contenu = BASE_CONFIG.replace("notifications = false", "notifications = true")
    lignes, resume, code = v1.verifier_config(ecrire(tmp_path, contenu))
    assert code == 1
    assert any("AVERTISSEMENT" in x and "notifications" in x and "canal" in x for x in lignes)
    assert not any(x.startswith("[ERREUR]") for x in lignes)
    assert "0 erreur" in resume


def test_discord_actif_avec_canal_ok(tmp_path):
    contenu = BASE_CONFIG.replace(
        "notifications = false",
        'notifications = true\ncanal_discord = "123456789012345678"',
    )
    lignes, resume, code = v1.verifier_config(ecrire(tmp_path, contenu))
    assert code == 0
    assert not any("notifications" in x and "AVERTISSEMENT" in x for x in lignes)


@pytest.mark.parametrize("secret", [
    "discord_token = \"MTIzNDU2Nzg5MDEyMzQ1Njc4.ABCDEF.SECRET_NE_PAS_AFFICHER\"",
    "webhook_url = \"https://discord.com/api/webhooks/123456789/TRES_SECRET_WEBHOOK\"",
    "mot_de_passe = \"SuperMotDePasse123!\"",
    "api_key = \"sk-live-NEVER-LEAK-THIS-KEY-999\"",
])
def test_secret_non_affiche_present(tmp_path, capsys, secret):
    nom = secret.split("=")[0].strip()
    valeur = secret.split("=", 1)[1].strip().strip('"')
    contenu = BASE_CONFIG + secret + "\n"
    chemin = ecrire(tmp_path, contenu)
    lignes, resume, code = v1.verifier_config(chemin)
    sortie = "\n".join(lignes)
    assert code == 0
    assert f"{nom} : secret présent" in sortie
    assert valeur not in sortie
    # Sortie CLI complète : le secret ne doit pas fuiter davantage.
    monkey = pytest.MonkeyPatch()
    monkey.setattr(sys, "argv", ["resell_v1.py", "verifier-config", str(chemin)])
    assert v1.main() == 0
    cli = capsys.readouterr().out
    assert valeur not in cli and "secret présent" in cli
    monkey.undo()


def test_secret_absent_signale_absent(tmp_path):
    contenu = BASE_CONFIG + 'discord_token = ""\n'
    lignes, resume, code = v1.verifier_config(ecrire(tmp_path, contenu))
    assert code == 0
    assert any("discord_token" in x and "secret absent" in x for x in lignes)


def test_secret_dans_cle_ordinaire_masque(tmp_path):
    valeur = "https://discord.com/api/webhooks/999999/NE_DOIT_PAS_SORTIR"
    contenu = BASE_CONFIG.replace('source_annonces = "dossier"', f'source_annonces = "{valeur}"')
    lignes, resume, code = v1.verifier_config(ecrire(tmp_path, contenu))
    sortie = "\n".join(lignes)
    assert valeur not in sortie and "NE_DOIT_PAS_SORTIR" not in sortie
    assert code == 2


def test_verifier_config_aucune_ecriture(tmp_path, monkeypatch):
    chemin = ecrire(tmp_path, BASE_CONFIG.replace("notifications = false", "notifications = true"))
    monkeypatch.setattr(v1, "ROOT", tmp_path / "simulation")
    monkeypatch.setattr(v1, "STATE", tmp_path / "simulation" / "services-v1.json")
    avant = sorted(p.name for p in tmp_path.iterdir())
    octets = chemin.read_bytes()
    monkeypatch.setattr(sys, "argv", ["resell_v1.py", "verifier-config", str(chemin)])
    assert v1.main() == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == avant
    assert chemin.read_bytes() == octets
    assert not (tmp_path / "simulation").exists()


def test_bat_appelle_verifier_config():
    bat = Path(v1.__file__).with_name("Diagnostic-Resell.bat").read_text(encoding="utf-8")
    lignes = bat.splitlines()
    assert "python -X utf8 resell_v1.py diagnostic" in lignes
    assert "python -X utf8 resell_v1.py verifier-config" in lignes
    assert lignes.index("python -X utf8 resell_v1.py diagnostic") < lignes.index(
        "python -X utf8 resell_v1.py verifier-config"
    )
