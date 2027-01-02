"""Gestionnaire des annonces en vente : relevés, conseils, rapport et bouton Appliquer. Aucun accès à Vinted."""
import asyncio
import time
from types import SimpleNamespace as NS

import pytest

import crm
import mes_annonces as M
import offre_vinted
import reglages
import reponses_vinted as V
import searcher
from negociation_auto import lister_negociations

OWNER = 891
TITRE = "iPhone 13 128 Go noir"
REEL = dict(dry_run=False, autorisation_plateforme=True)
T = time.time()


@pytest.fixture(autouse=True)
def propre(monkeypatch):
    for module in (M, V):
        monkeypatch.setattr(module, "_BOT", {})
        monkeypatch.setattr(module, "_EXPEDITEUR", {})
    monkeypatch.delenv("RESELL_SIMULATION_V1", raising=False)


def moteur(root, **cfg):
    m = NS(root=root, cfg=dict(dict(searcher.config(), dry_run=True, mes_annonces_active=True, proprietaire_id=OWNER), **cfg))
    M.brancher(NS(), m)
    return m


def stock(root, titre=TITRE):
    """Minimum attendu : 100 + 5 + 30 + 10 de marge = 145 €."""
    return crm.ajouter_inventaire(root, dict(niche="iphone", titre=titre, prix_achat_cts=10000, frais_vinted_cts=500, cout_reparation_cts=3000,
                                             statut="en_vente"))


def annonce(article="7001", prix=18000, jours=10, vues=100, favoris=8, titre=TITRE, **k):
    return dict(dict(article=article, titre=titre, prix_cts=prix, vues=vues, favoris=favoris, depuis=T - jours * M.JOUR, url=""), **k)


def rapport(root, *annonces):
    M.ranger(root, annonces or [annonce()], T)
    assert M.preparer(root, T)
    return M.rapports(root, 1)[0]


def similaires(root, *prix, titre=TITRE, debut=100):
    for n, p in enumerate(prix):
        crm.noter_flux(root, dict(titre=titre, prix=p * 100, url=f"https://www.vinted.fr/items/{70000 + debut + n}-x", niche="iphone"), decision="rejete", raison="x")


class Canal:
    def __init__(self, panne=False):
        self.envois, self.panne = [], panne

    async def send(self, **k):
        if self.panne:
            raise RuntimeError("hors ligne")
        self.envois.append(k)
        return NS(id=555)


def envoyer(root, canal=None):
    canal = canal or Canal()
    asyncio.run(M.envoyer_mp(NS(), root, canal))
    return canal


def cliquer(m, ident=1, simulation=False):
    return asyncio.run(M.appliquer(m, ident, simulation))


# ---------------------------------------------------------------- Réglage


def test_coupe_par_defaut(tmp_path):
    assert M.REGLAGE not in searcher.config() and M.REGLAGE in reglages.CLES
    m = moteur(tmp_path)
    stock(tmp_path)
    rapport(tmp_path)
    m.cfg[M.REGLAGE] = False
    assert envoyer(tmp_path).envois == []
    assert "désactivé" in cliquer(m)
    assert not M.active(None) and not M.active({M.REGLAGE: "oui"})


# ---------------------------------------------------------------- Relevés


def test_releve_ecarte_les_lignes_douteuses(tmp_path):
    bonnes = M.ranger(tmp_path, [annonce(), annonce(article="abc"), annonce(article="2", prix=0), annonce(article="3", prix=True),
                                 annonce(article="4", titre=" "), annonce(article="5", vues=-1, favoris="8", depuis=T + 99)], T)
    assert bonnes == 2
    a = {x["article"]: x for x in M.en_vente(tmp_path)}["5"]
    assert a["vues"] is None and a["favoris"] is None and a["depuis"] is None


def test_seul_le_dernier_releve_compte(tmp_path):
    assert M.en_vente(tmp_path) == [] and M.preparer(tmp_path) is None and M.rapports(tmp_path) == []
    M.ranger(tmp_path, [annonce(), annonce(article="7002")], T - 2 * M.JOUR)
    M.ranger(tmp_path, [annonce(prix=17000)], T - M.JOUR)
    M.ranger(tmp_path, [annonce(prix=17000)], T)
    (a,) = M.en_vente(tmp_path)
    assert a["premier_ts"] == T - 2 * M.JOUR and a["prix_change_ts"] == T - M.JOUR


# ---------------------------------------------------------------- Conseils


def test_baisse_conseillee_avec_les_similaires(tmp_path):
    stock(tmp_path)
    similaires(tmp_path, 150, 155, 160, 165, 170)
    r = rapport(tmp_path)
    x, a = r["annonces"][0], r["actions"][0]
    assert x["minimum_cts"] == 14500 and (x["similaires_cts"], x["similaires_n"]) == (16000, 5)
    assert a["genre"] == "prix" and a["avant"] == "18000" and 14500 <= int(a["apres"]) < 18000 and int(a["apres"]) % 100 == 0
    assert "10 jours" in a["raison"] and "160" in a["raison"]


def test_jamais_sous_le_minimum(tmp_path):
    stock(tmp_path)
    assert rapport(tmp_path, annonce(prix=15000, jours=60))["actions"][0]["apres"] == "14500"
    r = rapport(tmp_path, annonce(prix=14550, jours=60))
    assert r["actions"] == [] and any("prix minimum" in c for c in r["annonces"][0]["conseils"])


def test_minimum_inconnu_aucun_prix(tmp_path):
    r = rapport(tmp_path)
    assert r["actions"] == [] and any("minimum est inconnu" in c for c in r["annonces"][0]["conseils"])


def test_pas_de_baisse_trop_tot_ni_a_repetition(tmp_path):
    stock(tmp_path)
    assert rapport(tmp_path, annonce(jours=2))["actions"] == []
    M.ranger(tmp_path, [annonce(prix=19000, jours=30)], T - 3 * M.JOUR)
    M.ranger(tmp_path, [annonce(jours=30)], T - 2 * M.JOUR)
    assert rapport(tmp_path, annonce(jours=30))["actions"] == []  # prix changé il y a deux jours


def test_trop_peu_de_similaires(tmp_path):
    similaires(tmp_path, 150, 155, 160, 165)
    similaires(tmp_path, 50, 50, titre="iPhone 13 128 Go écran cassé", debut=200)
    similaires(tmp_path, 300, titre="iPhone 13 256 Go", debut=300)
    assert M.similaires(M.marche(tmp_path), TITRE) == (None, 4)


def test_defaut_etiquete_sort_de_la_comparaison(tmp_path):
    import etiquettes_annonce
    from avis_claude import cle_annonce

    similaires(tmp_path, 150, 155, 160, 165, 40)
    assert M.similaires(M.marche(tmp_path), TITRE)[1] == 5
    etiquettes_annonce.enregistrer(tmp_path, cle_annonce("https://www.vinted.fr/items/70104-x"),
                                   [dict(etiquette="ecran", valeur="casse", confiance=0.9, extrait="écran cassé")])
    assert M.similaires(M.marche(tmp_path), TITRE)[1] == 4


def test_sans_stockage_aucune_comparaison(tmp_path):
    similaires(tmp_path, 150, 155, 160, 165, 170, titre="iPhone 13 noir")
    assert M.similaires(M.marche(tmp_path), "iPhone 13 noir") == (None, 0)


def test_offre_recue_au_dessus_du_minimum(tmp_path):
    stock(tmp_path)
    V.recevoir(tmp_path, dict(cle="vieille", conversation="c0", article="7001", titre=TITRE, texte="", genre="offre", offre_cts=17000,
                              affiche_cts=18000), maintenant=T - 40 * M.JOUR)  # avant la mise en vente : ne compte pas
    V.recevoir(tmp_path, dict(cle="o1", conversation="c1", article="7001", titre=TITRE, texte="", genre="offre", offre_cts=15000, affiche_cts=18000))
    x = rapport(tmp_path)["annonces"][0]
    assert x["offres"] == 1 and x["meilleure_offre_cts"] == 15000 and any("couvre déjà" in c for c in x["conseils"])


def test_titre_photo_et_remontee(tmp_path, monkeypatch):
    monkeypatch.setattr(M, "titre_conseille", lambda *a: "iPhone 13 128 Go débloqué")
    r = rapport(tmp_path, annonce(jours=30, vues=20))
    assert [a["genre"] for a in r["actions"]] == ["titre"] and r["actions"][0]["apres"] == "iPhone 13 128 Go débloqué"
    textes = " ".join(r["annonces"][0]["conseils"])
    assert "couverture" in textes and "remonter" in textes


def test_titre_de_l_atelier(tmp_path):
    assert M.titre_conseille(tmp_path, "7001", TITRE) == ""
    stock(tmp_path)
    assert M.titre_conseille(tmp_path, "7001", TITRE) == ""  # l'atelier propose « iPhone 13 128 Go » : on perdrait la couleur
    V.lier(tmp_path, "7001", 1)
    assert M.titre_conseille(tmp_path, "7001", "iPhone 13") == "iPhone 13 128 Go"


def test_priorite_au_plus_ancien(tmp_path):
    r = rapport(tmp_path, annonce(article="1", jours=3), annonce(article="2", jours=40))
    assert [x["article"] for x in r["annonces"]] == ["2", "1"]


# ---------------------------------------------------------------- Rapport Discord


def test_rapport_envoye_une_fois(tmp_path):
    moteur(tmp_path)
    stock(tmp_path)
    rapport(tmp_path)
    (envoi,) = envoyer(tmp_path).envois
    assert envoi["allowed_mentions"].everyone is False
    (bouton,) = envoi["view"].children
    assert bouton.item.custom_id == "ann:s:1" and "simulation" in bouton.item.label
    assert envoyer(tmp_path).envois == []


def test_panne_discord_le_rapport_part_plus_tard(tmp_path):
    moteur(tmp_path)
    rapport(tmp_path)
    for _ in range(5):
        envoyer(tmp_path, Canal(panne=True))
        assert envoyer(tmp_path).envois == [] and M.rapports(tmp_path)[0]["etat"] == "pret"  # pas de rafale
        with M.closing(M._base(tmp_path)) as db, db:
            db.execute("UPDATE rapports SET maj_at=maj_at-3601")
    assert len(envoyer(tmp_path).envois) == 1


def test_douze_annonces_bien_remplies_tiennent_dans_discord(tmp_path, monkeypatch):
    """Au-delà de 6000 caractères, Discord refuse toute la carte."""
    moteur(tmp_path)
    vrai = M.analyser
    monkeypatch.setattr(M, "analyser", lambda *a: dict(vrai(*a), conseils=["Un conseil assez long pour remplir la carte du rapport."] * 9))
    rapport(tmp_path, *[annonce(article=str(n), titre=f"iPhone 13 128 Go numéro {n}") for n in range(1, 13)])
    (envoi,) = envoyer(tmp_path).envois
    carte = envoi["embed"]
    assert len(carte) <= 6000 and f"{12 - (len(carte.fields) - 1)} autre" in carte.fields[-1].value


def test_beaucoup_d_annonces_tient_dans_discord(tmp_path):
    moteur(tmp_path)
    rapport(tmp_path, *[annonce(article=str(n), titre="iPhone 13 " + "x" * 180) for n in range(1, 41)])
    (envoi,) = envoyer(tmp_path).envois
    carte = envoi["embed"]
    assert len(carte.fields) <= 25 and len(carte) <= 6000 and "28 autres" in carte.fields[-1].value


# ---------------------------------------------------------------- Bouton Appliquer


def test_simulation_ne_change_rien(tmp_path):
    async def interdit(*a):
        raise AssertionError("aucun envoi en simulation")

    m = moteur(tmp_path)
    M._EXPEDITEUR["appliquer"] = interdit
    stock(tmp_path)
    rapport(tmp_path)
    assert "Simulation" in cliquer(m, simulation=True) and "Déjà simulé" in cliquer(m, simulation=True)
    (ligne,) = lister_negociations(tmp_path)
    assert ligne["decision"] == "modifier_prix" and not ligne["envoye"]


@pytest.mark.parametrize("retour, etat, mot", [
    (True, "fait", "C'est fait"), (False, "incertain", "Vérifie"), (RuntimeError("secret"), "incertain", "Vérifie"),
    (M.Refus("Page inconnue."), "refuse", "Page inconnue")])
def test_modification_reelle_une_seule_fois(tmp_path, retour, etat, mot):
    appels = []

    async def expediteur(m, a):
        appels.append(a["apres"])
        await asyncio.sleep(0.05)
        if isinstance(retour, Exception):
            raise retour
        return retour

    m = moteur(tmp_path, **REEL)
    M._EXPEDITEUR["appliquer"] = expediteur
    stock(tmp_path)
    rapport(tmp_path)

    async def double():
        return await asyncio.gather(M.appliquer(m, 1), M.appliquer(m, 1))

    textes = asyncio.run(double())
    assert any(mot in t for t in textes) and "secret" not in " ".join(textes)
    cliquer(m)
    assert len(appels) == 1 and M.rapports(tmp_path)[0]["actions"][0]["etat"] == etat
    assert len(lister_negociations(tmp_path)) == 1


def test_edge_occupe_le_bouton_resservira(tmp_path):
    """Cliquer vite sur deux boutons ne doit pas perdre le second jusqu'au prochain rapport."""
    async def occupe(m, a):
        raise M.PlusTard("Edge est déjà occupé. Reclique dans une minute.")

    async def libre(m, a):
        return True

    m = moteur(tmp_path, **REEL)
    stock(tmp_path)
    rapport(tmp_path)
    M._EXPEDITEUR["appliquer"] = occupe
    assert "Reclique" in cliquer(m) and M.rapports(tmp_path)[0]["actions"][0]["etat"] == "attend"
    M._EXPEDITEUR["appliquer"] = libre
    assert "C'est fait" in cliquer(m)
    M._passer(tmp_path, 1, "fait", "envoi")
    M.preparer(tmp_path, T + 10)  # un nouveau rapport pendant l'attente : l'ancien bouton ne revient pas
    M._rendre(tmp_path, 1)
    assert "périmé" in cliquer(m)


def test_arret_pendant_la_modification(tmp_path):
    m = moteur(tmp_path, **REEL)
    stock(tmp_path)
    rapport(tmp_path)
    M._passer(tmp_path, 1, "attend", "envoi")
    M.preparer(tmp_path, time.time() + 1)
    assert "en cours" in cliquer(m)
    M.preparer(tmp_path, time.time() + M.ENVOI_MAX_S + 1)
    assert "peut-être déjà faite" in cliquer(m) and "s'est arrêté" in M.rapports(tmp_path)[-1]["actions"][0]["resultat"]


def test_refus_avant_tout_changement(tmp_path, monkeypatch):
    m = moteur(tmp_path, **REEL)
    ident = stock(tmp_path)
    rapport(tmp_path)
    assert "pas encore branchée" in cliquer(m)
    assert "simulation" in cliquer(m, simulation=True)
    monkeypatch.setattr(offre_vinted, "en_pause", lambda *a: True)
    assert "en pause" in cliquer(m)
    (tmp_path / "PAUSE").write_text("x")
    assert "pause ou arrêté" in cliquer(m)
    (tmp_path / "PAUSE").unlink()
    ident = ident["id"] if isinstance(ident, dict) else ident
    with crm.database(tmp_path) as db:
        db.execute("UPDATE inventaire SET cout_reparation_cts=9000 WHERE id=?", (ident,))
    assert "sous ton minimum" in cliquer(m)
    assert M.rapports(tmp_path)[0]["actions"][0]["etat"] == "attend"


def test_nouveau_rapport_perime_les_anciens_boutons(tmp_path):
    m = moteur(tmp_path)
    stock(tmp_path)
    rapport(tmp_path)
    M.ranger(tmp_path, [annonce()], T + 10)
    M.preparer(tmp_path, T + 10)
    assert "périmé" in cliquer(m, 1, True) and "Simulation" in cliquer(m, 2, True)


def test_bouton_reserve_au_proprietaire(tmp_path):
    moteur(tmp_path)
    refus = []

    async def repondre(*a, **k):
        refus.append(a or k)

    i = NS(user=NS(id=1), response=NS(is_done=lambda: False, send_message=repondre), followup=NS(send=repondre), guild=None, channel=None)
    assert asyncio.run(M.Bouton(1, True).interaction_check(i)) is False


# ---------------------------------------------------------------- CRM


def test_historique_dans_le_crm(tmp_path):
    from serveur_crm import routes_get

    rapport(tmp_path)
    reponses = []
    assert routes_get(NS(server=NS(root=tmp_path, cfg={}), reply=reponses.append), "/api/mes-annonces")
    assert reponses[0]["active"] is False and reponses[0]["rapports"][0]["annonces"][0]["titre"] == TITRE


def test_releve_vide_puis_plus_rien_en_vente(tmp_path):
    m = moteur(tmp_path)
    stock(tmp_path)
    rapport(tmp_path)
    assert M.ranger(tmp_path, [annonce(article="abc")], T + 5) == 0 and len(M.en_vente(tmp_path)) == 1  # lecture ratée : on garde
    assert M.ranger(tmp_path, [], T + 10) == 0 and M.en_vente(tmp_path) == []
    assert M.preparer(tmp_path, T + 10) and M.preparer(tmp_path, T + 11) is None
    dernier, ancien = M.rapports(tmp_path)
    assert dernier["annonces"] == [] and dernier["etat"] == "vide" and len(ancien["annonces"]) == 1
    assert envoyer(tmp_path).envois == [] and "périmé" in cliquer(m, 1, True)


def test_jamais_de_conseil_sans_bouton(tmp_path):
    for n in range(M.ACTIONS_MAX + 3):
        ident = crm.ajouter_inventaire(tmp_path, dict(niche="iphone", titre=TITRE, prix_achat_cts=10000, statut="en_vente"))["id"]
        V.lier(tmp_path, str(7000 + n), ident)
    r = rapport(tmp_path, *[annonce(article=str(7000 + n)) for n in range(M.ACTIONS_MAX + 3)])
    assert sum(len(x["actions"]) for x in r["annonces"]) == len(r["actions"]) == M.ACTIONS_MAX


def test_panne_pendant_le_clic(tmp_path, monkeypatch):
    moteur(tmp_path)
    textes = []

    async def rien(*a, **k):
        textes.extend(a)
        return True

    async def panne(*a):
        raise OSError("base verrouillée, secret")

    monkeypatch.setattr(M, "appliquer", panne)
    monkeypatch.setattr(M, "garde_interaction", rien)
    bouton = M.Bouton(1, True)
    asyncio.run(bouton.callback(NS(response=NS(defer=rien), followup=NS(send=rien), message=None, user=NS(id=OWNER))))
    assert any("Je ne recommence pas" in str(t) for t in textes) and "secret" not in str(textes)
