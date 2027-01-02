"""Petits défauts relevés écran par écran : icônes, bilan, messages d'attente."""
import re
from pathlib import Path

import rapport_nuit

RACINE = Path(__file__).resolve().parents[1]
HTML = (RACINE / "tableau.html").read_text(encoding="utf-8")
JS = (RACINE / "static" / "app.js").read_text(encoding="utf-8")


def test_chaque_onglet_a_sa_propre_icone():
    """Sur téléphone, le menu ne montre que l'icône."""
    icones = re.findall(r'class="nav[^"]*" data-view="(\w+)".*?href="#(i-\w+)"', HTML)
    assert len(icones) >= 18
    assert len({i for _, i in icones}) == len(icones), icones
    for _, icone in icones:
        assert f'<symbol id="{icone}"' in HTML


def test_le_bilan_dit_si_l_autocop_est_coupe(tmp_path):
    for actif in (True, False):
        assert rapport_nuit.generer_bilan(root=tmp_path, cfg={"autocop": actif})["regles_autocop"]["autocop"] is actif
    assert "prêtes · autocop coupé" in JS


def test_les_blocs_vides_disent_qu_ils_chargent():
    reparation = JS.split("async function loadReparation")[1].split("\n}")[0]
    assert reparation.count("attenteReparation(") == 2
    init = JS.split("function initPepites")[1].split("\n}")[0]
    assert init.index("rendrePepites();") < init.rindex("chargerPepites();")
