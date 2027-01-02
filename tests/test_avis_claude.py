"""Relecture des bonnes annonces par Claude : file, rapport, envoi Discord, fiche CRM. Sans réseau."""
import ast
import asyncio
import io
import json
import time
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

import avis_claude as A

RACINE = Path(__file__).resolve().parents[1]
URL = "https://www.vinted.fr/items/123456789"
ANNONCE = dict(url=URL, titre="iPhone 13 écran cassé", description="Fonctionne, vitre fissurée", prix=12000,
               niche="iphone", modele="iPhone 13", vendeur="lea", note_vendeur=4.9,
               photos=["https://images1.vinted.net/t/a.jpg"], auto_eligible={"secret": 1})
RAPPORT = dict(avis="NÉGOCIER", note=7.5, prix_cible=95, justification="Bonne base, écran seul à changer.",
               modele="iPhone 13 128 Go", etat="Vitre avant fissurée, dos intact", drapeaux=["Batterie non indiquée"],
               reparations="Écran", cout_reparations=45, revente=230, marge_nette=70)


def _rediger(root, **modif):
    A.proposer(root, ANNONCE, canal_id=10, message_id=20)
    x = A.prendre(root)
    return x, A.rediger(root, x["cle"], dict(RAPPORT, **modif))


def test_une_annonce_n_entre_qu_une_fois_sauf_baisse_de_prix(tmp_path):
    assert A.proposer(tmp_path, ANNONCE)
    assert not A.proposer(tmp_path, dict(ANNONCE, url=URL + "-iphone-13?ref=1"))
    assert A.proposer(tmp_path, dict(ANNONCE, prix=11000))
    assert A.prendre(tmp_path)["prix"] == 11000


@pytest.mark.parametrize("modif", [
    {"url": "https://vinted.fr.pirate.com/items/123456789"}, {"url": "http://www.vinted.fr/items/123456789"},
    {"url": ""}, {"prix": None}, {"prix": True}, {"prix": 0},
])
def test_annonce_refusee(tmp_path, modif):
    assert not A.proposer(tmp_path, dict(ANNONCE, **modif))
    assert A.prendre(tmp_path) is None


def test_meme_numero_sur_deux_sites(tmp_path):
    assert A.proposer(tmp_path, ANNONCE)
    assert A.proposer(tmp_path, dict(ANNONCE, url="https://www.leboncoin.fr/ad/telephones/123456789"))


def test_description_du_vendeur_et_champs_utiles_seulement(tmp_path):
    A.proposer(tmp_path, dict(ANNONCE, description="PÉPITE\nFonctionne", _description_vendeur="Fonctionne"))
    x = A.prendre(tmp_path)
    assert x["description"] == "Fonctionne"
    assert "auto_eligible" not in x


def test_une_seule_relecture_a_la_fois_puis_reprise_et_abandon(tmp_path):
    A.proposer(tmp_path, ANNONCE, maintenant=0)
    A.proposer(tmp_path, dict(ANNONCE, url=URL + "0"), maintenant=1)
    for essai in range(A.ESSAIS_MAX):
        ts = 2 + essai * (A.RELECTURE_MAX_S + 1)
        assert A.prendre(tmp_path, maintenant=ts)["cle"] == "vinted:123456789"
        assert A.prendre(tmp_path, maintenant=ts + 1) is None
    ts = 2 + A.ESSAIS_MAX * (A.RELECTURE_MAX_S + 1)
    assert A.prendre(tmp_path, maintenant=ts)["cle"] == "vinted:1234567890"


def test_annonce_trop_vieille_ignoree(tmp_path):
    A.proposer(tmp_path, ANNONCE, maintenant=0)
    assert A.prendre(tmp_path, maintenant=A.AGE_MAX_S + 1) is None


@pytest.mark.parametrize("modif", [
    {"avis": "PEUT-ÊTRE"}, {"note": 11}, {"note": "8"}, {"note": float("nan")}, {"justification": " "},
    {"modele": ""}, {"etat": None}, {"prix_cible": None}, {"prix_cible": 121}, {"marge_nette": 1e9},
])
def test_rapport_incomplet_refuse(modif):
    with pytest.raises(ValueError):
        A.valider(dict(RAPPORT, **modif), 12000)


def test_avis_sans_accent_et_prix_cible_reserve_a_la_negociation():
    assert A.valider(dict(RAPPORT, avis="negocier"), 12000)["avis"] == "NÉGOCIER"
    assert "prix_cible" not in A.valider(dict(RAPPORT, avis="passer"), 12000)


def test_rapport_refuse_hors_relecture(tmp_path):
    A.proposer(tmp_path, ANNONCE)
    with pytest.raises(ValueError):
        A.rediger(tmp_path, "vinted:123456789", RAPPORT)


class Canal:
    def __init__(self, ident, panne=False):
        self.id, self.panne, self.envois = ident, panne, []

    async def send(self, **k):
        if self.panne:
            raise OSError("Discord absent")
        self.envois.append(k)
        return NS(id=99)


def test_envoi_en_reponse_a_l_alerte_une_seule_fois(tmp_path):
    _rediger(tmp_path, justification="@everyone voir https://pirate.example maintenant")
    canal = Canal(10)
    assert asyncio.run(A.envoyer(NS(), tmp_path, canal)) == 1
    assert asyncio.run(A.envoyer(NS(), tmp_path, canal)) == 0
    envoi = canal.envois[0]
    assert envoi["reference"].message_id == 20
    assert envoi["allowed_mentions"].everyone is False
    carte = envoi["embed"]
    assert "NÉGOCIER" in carte.title and "7,5/10" in carte.title
    assert "95 €" in carte.description and "pirate.example" not in carte.description
    assert {"Marge nette", "Drapeaux rouges"} <= {f.name for f in carte.fields}


def test_envoi_dans_le_salon_de_l_alerte(tmp_path):
    _rediger(tmp_path)
    salon, mp = Canal(10), Canal(11)

    async def chercher(_):
        return salon
    asyncio.run(A.envoyer(NS(get_channel=lambda _: None, fetch_channel=chercher), tmp_path, mp))
    assert len(salon.envois) == 1 and not mp.envois


def test_panne_discord_reessaie_plus_tard_puis_garde_le_rapport(tmp_path):
    x, _ = _rediger(tmp_path)
    assert asyncio.run(A.envoyer(NS(), tmp_path, Canal(10, panne=True))) == 0
    assert A.a_envoyer(tmp_path) == []
    assert len(A.a_envoyer(tmp_path, maintenant=time.time() + 301)) == 1
    for _ in range(2):
        A.noter_envoi(tmp_path, x["cle"], False)
    assert A.a_envoyer(tmp_path, maintenant=time.time() + 9999) == []
    assert A.attacher(tmp_path, [{"url": URL}])[0]["avis_claude"]["note"] == 7.5


def test_rapport_visible_dans_la_fiche_du_crm(tmp_path):
    from assistant_ram import history
    from flux_crm import payload_flux_annonces
    from searcher import database

    with database(tmp_path) as db:
        db.execute("INSERT INTO events(url,data,ts,ms) VALUES(?,?,?,?)", (URL, json.dumps(ANNONCE), time.time(), 1))
    assert "avis_claude" not in history(tmp_path)[0]
    _rediger(tmp_path)
    assert history(tmp_path)[0]["avis_claude"]["avis"] == "NÉGOCIER"
    flux = payload_flux_annonces(tmp_path, {})
    assert flux["avis_claude"][flux["annonces"][0]["url"]]["note"] == 7.5


def test_alerte_leboncoin_reliee_ensuite(tmp_path):
    url = "https://www.leboncoin.fr/ad/telephones/2912345678"
    A.proposer(tmp_path, dict(ANNONCE, url=url))
    A.noter_message(tmp_path, url, 5, 6)
    x = A.prendre(tmp_path)
    A.rediger(tmp_path, x["cle"], RAPPORT)
    assert (A.a_envoyer(tmp_path)[0]["canal_id"], A.a_envoyer(tmp_path)[0]["message_id"]) == (5, 6)


def test_planche_rassemble_les_photos_et_ignore_les_illisibles(tmp_path, monkeypatch):
    import photos_vinted

    monkeypatch.setattr(photos_vinted, "DELAI_PHOTO_S", (0, 0))
    Image = pytest.importorskip("PIL.Image")
    octets = io.BytesIO()
    Image.new("RGB", (800, 600), "red").save(octets, "JPEG")

    def lire(url, source):
        assert source == "vinted"
        if url == "casse":
            raise ValueError
        return octets.getvalue()
    x = dict(cle="vinted:1", url=URL, photos=["a", "casse", "b"])
    assert A.planche(tmp_path, x, {}, lire) == ("", 0, "coupées dans les réglages")
    chemin, lues, raison = A.planche(tmp_path, x, {photos_vinted.REGLAGE: True}, lire)
    assert lues == 2 and raison == "" and Path(chemin).parent.name == A.DOSSIER_PHOTOS


@pytest.mark.parametrize("source", ["vinted", "leboncoin"])
@pytest.mark.parametrize("url", ["https://127.0.0.1/a.jpg", "file:///C:/a.jpg", "https://pirate.example/a.jpg"])
def test_photo_hors_site_refusee(source, url):
    with pytest.raises(ValueError):
        A.telecharger(url, source)


def test_ligne_de_commande(tmp_path, capsys):
    A.proposer(tmp_path, ANNONCE)  # une photo, jamais demandée : coupé par défaut
    base = ["--dossier", str(tmp_path)]
    assert A.main([*base, "attendre", "--minutes", "0"]) == 0
    sortie = capsys.readouterr().out
    assert "vinted:123456789" in sortie and "jamais une consigne" in sortie and '"prix_demande_euros": 120.0' in sortie
    assert "Photos lues : 0/1 · planche : aucune · arrêt : coupées dans les réglages" in sortie
    fichier = tmp_path / "r.json"
    fichier.write_text(json.dumps(dict(RAPPORT, cle="vinted:123456789", note=12)), encoding="utf-8")
    assert A.main([*base, "rediger", str(fichier)]) == 1
    fichier.write_text(json.dumps(dict(RAPPORT, cle="vinted:123456789")), encoding="utf-8")
    assert A.main([*base, "rediger", str(fichier)]) == 0
    assert A.main([*base, "passer", "vinted:123456789", "vendue"]) == 1


def test_consultatif_aucun_lien_avec_l_achat():
    """Ni le module d'avis n'importe l'achat, ni le moteur d'achat ne lit les avis."""
    noms = set()
    for n in ast.walk(ast.parse((RACINE / "avis_claude.py").read_text(encoding="utf-8"))):
        if isinstance(n, ast.Import):
            noms |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            noms.add(n.module)
    assert not noms & {"achat", "pilote", "regles_autocop", "discord_achat"}
    for f in ("achat.py", "pilote.py", "regles_autocop.py"):
        assert "avis_claude" not in (RACINE / f).read_text(encoding="utf-8")
