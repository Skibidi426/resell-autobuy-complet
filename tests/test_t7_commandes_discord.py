"""T7 : commandes slash de gestion et service des panneaux.

Discord est remplacé par de faux objets qui gardent ses règles : une seule réponse par
interaction, puis le followup, et ses limites de taille. Aucun réseau, aucun jeton."""
import asyncio
import importlib
import json
import re
import sqlite3
import threading
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import aiohttp
import discord
import pytest

import commandes_capital_diagnostic
import commandes_litiges_backup
import commandes_objectifs_etiquettes
import commandes_pieces_tendances
import commandes_planning_horaire
import crm
import diagnostic_iphone
import dossier_litige
import objectifs_resell
import service_panneaux
import stock_pieces
from salon_reglages import DEJA_REPONDU
from securite_discord import REFUS_PROPRIETAIRE

PROPRIO, INTRUS = 891710592568676402, 111222333444555666
CFG = dict(dry_run=True, source_annonces="dossier", autocop=False, proprietaire_id=PROPRIO)
MODULES = (
    commandes_capital_diagnostic,
    commandes_litiges_backup,
    commandes_objectifs_etiquettes,
    commandes_pieces_tendances,
    commandes_planning_horaire,
)
# Commande : (calcul lancé, arguments, réponse si le calcul échoue).
COMMANDES = {
    "capital": ("allocation_capital.payload_allocation", (), "Allocation de capital indisponible pour le moment."),
    "diagnostic": ("diagnostic_iphone.payload_diagnostics", (), "Diagnostics iPhone indisponibles pour le moment."),
    "litige": ("dossier_litige.payload_dossiers", (), "Dossiers litige indisponibles pour le moment."),
    "backup": ("backup_crm.payload_creer_backup", (), "Sauvegarde CRM indisponible pour le moment."),
    "objectifs": ("objectifs_resell.payload_progression", (), "Objectifs indisponibles pour le moment."),
    "etiquette": ("etiquettes_stock.payload_fiche_lot", (1,), "Fiche atelier indisponible pour le moment."),
    "pieces": ("stock_pieces.payload_stock", ("",), "Stock pièces indisponible pour le moment."),
    "tendances": ("radar_tendances.payload_tendances", (), "Radar tendances indisponible pour le moment."),
    "taux-horaire": ("rentabilite_horaire.payload_horaire", (), "Rentabilité horaire indisponible pour le moment."),
    "planning": ("calendrier_publication.payload_calendrier", (), "Planning de publication indisponible pour le moment."),
}
toutes = pytest.mark.parametrize("nom", COMMANDES)
LIEN = "[Colis perdu](https://faux.example)"  # titre choisi par un vendeur
IMEI = "490154203237518"


def erreur_http(code=0, statut=400):
    return discord.HTTPException(NS(status=statut, reason="x"), dict(code=code, message="x"))


class FausseInteraction:
    """Une seule réponse, puis le followup. Refuse ce que Discord refuse."""

    def __init__(self, uid=PROPRIO, deja_repondu=False, pannes=0):
        self.user = NS(id=uid)
        self.journal = []
        self.accusee = False
        self.deja_repondu = deja_repondu  # le bot iPhone, même application, a été plus rapide
        self.pannes = pannes
        self.response = NS(
            is_done=lambda: self.accusee, defer=self._defer, send_message=self._send_message
        )
        self.followup = NS(send=self._followup)

    def _repondre(self, genre, prive, texte=None, embed=None):
        if self.deja_repondu:
            raise erreur_http(DEJA_REPONDU)
        if self.accusee:
            raise discord.InteractionResponded(self)
        self._noter(genre, prive, texte, embed)
        self.accusee = True

    def _noter(self, genre, prive, texte, embed):
        if genre != "accusé":
            assert bool(texte) != (embed is not None), "réponse vide ou en double"
            assert len(texte or "") <= 2000
        if embed is not None:
            assert len(embed) <= 6000 and len(embed.fields) <= 25
            assert len(embed.title) <= 256 and len(embed.description or "") <= 4096
            for champ in embed.fields:
                assert champ.name.strip() and len(champ.name) <= 256
                assert champ.value.strip() and len(champ.value) <= 1024
        self.journal.append(NS(genre=genre, prive=prive, texte=texte, embed=embed))

    async def _defer(self, *, ephemeral=False, thinking=False):
        self._repondre("accusé", ephemeral)

    async def _send_message(self, content=None, *, embed=None, ephemeral=False):
        self._repondre("réponse", ephemeral, content, embed)

    async def _followup(self, content=None, *, embed=None, ephemeral=False):
        assert self.accusee or self.deja_repondu, "followup sans réponse : webhook inconnu"
        if self.pannes:
            self.pannes -= 1
            raise erreur_http(statut=500)
        self._noter("suite", ephemeral, content, embed)

    def reponse(self):
        """La seule réponse affichée, visible du propriétaire uniquement."""
        assert self.journal and all(e.prive for e in self.journal)
        affichees = [e for e in self.journal if e.genre != "accusé"]
        assert len(affichees) == 1, self.journal
        return affichees[0]


def enregistrer(racine, owner=PROPRIO, cfg=CFG):
    client = discord.Client(intents=discord.Intents.none())
    for module in MODULES:
        arbre = module.enregistrer_commandes(client, owner, lambda: racine, lambda: cfg)
    return arbre


async def appeler(racine, nom, i, *args):
    commande = enregistrer(racine).get_command(nom)
    await commande.callback(i, *(args or COMMANDES[nom][1]))


def lancer(racine, nom, *args, **interaction):
    i = FausseInteraction(**interaction)
    asyncio.run(appeler(racine, nom, i, *args))
    return i


def en_texte(embed):
    return "\n".join([embed.description or "", *(c.value for c in embed.fields)])


@pytest.fixture(scope="module")
def racine_pleine(tmp_path_factory):
    """Un vrai CRM bien rempli, avec les titres les plus longs que les modules acceptent."""
    racine = tmp_path_factory.mktemp("t7")
    long = LIEN + " x" * 200
    for n in range(8):
        lot = dict(niche="iphone", titre=long, prix_achat_cts=10000, prix_revente_estime_cts=20000, statut="recu")
        if n < 2:
            lot.update(statut="vendu", prix_revente_reel_cts=19000)
        crm.ajouter_inventaire(racine, lot)
        crm.noter_flux(racine, dict(niche="ddr5", titre=long, prix=1000 if n < 3 else 9000, go=16))
        dossier_litige.enregistrer_dossier(
            dict(titre=long, categorie="iphone", identifiant_materiel=IMEI, statut="litige_ouvert"), root=racine
        )
        diagnostic_iphone.enregistrer_diagnostic(
            dict(modele="iPhone 13", imei=IMEI, batterie_pct=90, etat_cosmetique="excellent", points={}),
            root=racine,
        )
    objectifs_resell.definir_objectifs(dict(profit_net=1000, ca=5000, flips=20, roi=30), root=racine)
    articles = {
        f"{modele}|{piece}": dict(modele=modele, piece=piece, quantite=1, pmp_eur=12.5)
        for modele in stock_pieces.MODELES[:10]
        for piece in stock_pieces.pieces_requises(modele)
    }
    stock_pieces.sauver_stock(dict(version=1, articles=articles, mouvements=[]), racine)
    return racine


# -- réponse dans les 3 secondes ---------------------------------------------------------


@toutes
def test_accuse_envoye_et_boucle_libre_pendant_le_calcul(racine_pleine, monkeypatch, nom):
    """Le calcul attend un signal que seule la boucle peut donner : lancé dans la boucle, il la gèle."""
    chemin = COMMANDES[nom][0]
    module, fonction = chemin.split(".")
    calcul = getattr(importlib.import_module(module), fonction)
    commence, suite = threading.Event(), threading.Event()
    i, vu = FausseInteraction(), {}

    def lent(*args, **kwargs):
        vu["accusé"] = [(e.genre, e.prive) for e in i.journal] == [("accusé", True)]
        commence.set()
        vu["boucle libre"] = suite.wait(10)
        return calcul(*args, **kwargs)

    monkeypatch.setattr(chemin, lent)

    async def scenario():
        tache = asyncio.create_task(appeler(racine_pleine, nom, i))
        while not commence.is_set() and not tache.done():
            await asyncio.sleep(0.01)
        suite.set()
        await tache

    asyncio.run(scenario())
    assert vu == {"accusé": True, "boucle libre": True}
    assert i.reponse().embed is not None


# -- propriétaire seulement, réponse privée ------------------------------------------------


@pytest.mark.parametrize("uid, owner", [(INTRUS, PROPRIO), (PROPRIO, 0)], ids=["intrus", "propriétaire inconnu"])
@toutes
def test_reservee_au_proprietaire(tmp_path, monkeypatch, nom, uid, owner):
    monkeypatch.delenv("DISCORD_OWNER_ID", raising=False)
    lances = []
    monkeypatch.setattr(COMMANDES[nom][0], lambda *a, **k: lances.append(nom))
    arbre = enregistrer(tmp_path, owner, dict(CFG, proprietaire_id=owner))
    i, j = FausseInteraction(uid), FausseInteraction(uid)

    asyncio.run(arbre.get_command(nom).callback(i, *COMMANDES[nom][1]))
    assert i.reponse().texte == REFUS_PROPRIETAIRE
    # Premier verrou : l'arbre refuse avant même d'appeler la commande.
    assert asyncio.run(arbre.interaction_check(j)) is False
    assert j.reponse().texte == REFUS_PROPRIETAIRE
    assert lances == [] and list(tmp_path.iterdir()) == []


@toutes
def test_declaration_acceptee_par_discord(tmp_path, nom):
    arbre = enregistrer(tmp_path)
    commande = arbre.get_command(nom)
    assert enregistrer(tmp_path).get_command(nom) is not commande
    for module in MODULES:  # redéclarer ne remplace rien
        module.enregistrer_commandes(NS(tree=arbre), PROPRIO, tmp_path, lambda: CFG)
    assert arbre.get_command(nom) is commande
    assert re.fullmatch(r"[a-z-]{1,32}", commande.name) and len(commande.description) <= 100
    assert commande.default_permissions.administrator
    assert all(1 <= len(p.description) <= 100 for p in commande.parameters)


# -- toujours une réponse, sans détail technique -------------------------------------------


@toutes
def test_erreur_technique_masquee(tmp_path, monkeypatch, nom):
    def casse(*args, **kwargs):
        raise sqlite3.OperationalError(r"C:\Users\moi\crm.sqlite jeton=secret")

    monkeypatch.setattr(COMMANDES[nom][0], casse)
    assert lancer(tmp_path, nom).reponse().texte == COMMANDES[nom][2]


@pytest.mark.parametrize("etat", ["absente", "vide", "abîmée"])
@toutes
def test_base_inutilisable(tmp_path, nom, etat):
    racine = tmp_path / "données"
    if etat != "absente":
        (racine / "simulation").mkdir(parents=True)
        contenu = "" if etat == "vide" else "ceci n'est pas une base" * 100
        for fichier in ("crm.sqlite", "ram.sqlite", "simulation/stock_pieces.json", "simulation/dossiers_litige.json",
                        "simulation/diagnostics_iphone.json", "simulation/objectifs_resell.json"):
            (racine / fichier).write_text(contenu, "utf-8")
    r = lancer(racine, nom).reponse()
    assert r.embed is not None or r.texte in (COMMANDES[nom][2], "Lot CRM introuvable.")


@toutes
def test_base_occupee(tmp_path, monkeypatch, nom):
    """Un autre programme garde la base. La copie de /backup attendrait sans fin."""
    crm.ajouter_inventaire(tmp_path, dict(titre="RAM", niche="ddr5", prix_achat_cts=4000))
    ouvrir = sqlite3.connect
    verrou = ouvrir(tmp_path / "crm.sqlite", isolation_level=None, check_same_thread=False)
    verrou.execute("BEGIN EXCLUSIVE")
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: ouvrir(*a, **dict(k, timeout=0.05)))
    if nom == "backup":
        monkeypatch.setattr(commandes_capital_diagnostic, "DELAI_CALCUL_S", 1, raising=False)
    # Libère la base à la fin, sinon un calcul lancé dans la boucle figerait aussi le test.
    secours = threading.Timer(40, verrou.close)
    secours.start()
    i = FausseInteraction()

    async def scenario():
        await appeler(tmp_path, nom, i)
        a_temps = secours.is_alive()
        secours.cancel()
        verrou.close()  # rend la main à une copie encore en attente
        return a_temps

    assert asyncio.run(scenario()), "aucune réponse tant que la base est occupée"
    r = i.reponse()
    if nom in ("backup", "etiquette"):
        assert r.texte == COMMANDES[nom][2]
    else:
        assert r.embed is not None


@toutes
def test_carte_refusee_par_discord(racine_pleine, nom):
    """Après l'accusé, une carte perdue laisserait « réfléchit… » affiché sans fin."""
    i = lancer(racine_pleine, nom, pannes=1)
    assert i.reponse().texte == COMMANDES[nom][2]


@toutes
def test_autre_bot_a_repondu_avant(racine_pleine, nom):
    i = lancer(racine_pleine, nom, deja_repondu=True)
    assert i.reponse().genre == "suite" and i.reponse().embed is not None


# -- contenu affiché -----------------------------------------------------------------------


@toutes
def test_limites_de_discord_et_aucun_lien_deguise(racine_pleine, nom):
    """Les tailles sont vérifiées à l'envoi. Les titres viennent de vendeurs inconnus."""
    texte = en_texte(lancer(racine_pleine, nom).reponse().embed)
    avec_titre = nom in ("litige", "objectifs", "etiquette", "tendances", "planning")
    assert ("Colis perdu" in texte) is avec_titre
    assert not re.search(r"(?<!\\)\[Colis perdu\]", texte)


@pytest.mark.parametrize(
    "numero, attendu",
    [
        (0, "Numéro de lot invalide. Indique un nombre supérieur à zéro."),
        (-3, "Numéro de lot invalide. Indique un nombre supérieur à zéro."),
        (9999, "Lot CRM introuvable."),
        (2**53 - 1, "Lot CRM introuvable."),  # plus grand entier que Discord accepte
    ],
)
def test_etiquette_numero_refuse(racine_pleine, numero, attendu):
    assert lancer(racine_pleine, "etiquette", numero).reponse().texte == attendu


def test_etiquette_affiche_le_lot(racine_pleine):
    texte = en_texte(lancer(racine_pleine, "etiquette", 3).reponse().embed)
    assert "RSL-0003" in texte and "100,00 €" in texte and "etiquette.html?id=3" in texte


@pytest.mark.parametrize("modele", ["Samsung S21", "iPhone 99", "-1", "x" * 6000, "@everyone C:\\secret"])
def test_pieces_modele_inconnu_explique(racine_pleine, modele):
    assert lancer(racine_pleine, "pieces", modele).reponse().texte == (
        "Modèle iPhone inconnu. Exemple : iPhone 13 Pro. Laisse vide pour tout voir."
    )


@pytest.mark.parametrize("modele, references", [("", 60), ("   ", 60), ("iPhone 13", 6), (" iphone  13 PRO ", 6)])
def test_pieces_filtre(racine_pleine, modele, references):
    embed = lancer(racine_pleine, "pieces", modele).reponse().embed
    assert embed.description.startswith(f"{references} référence(s)")


@pytest.mark.parametrize("prix", ["inf", "nan"])
def test_pieces_prix_infini(tmp_path, prix):
    """« inf » et « nan » sont refusés à l'enregistrement : ils ne peuvent plus s'afficher comme un montant."""
    with pytest.raises(ValueError, match="Prix unitaire invalide"):
        stock_pieces.enregistrer_mouvement(
            dict(type="entree", modele="iPhone 13", piece="batterie", quantite=1, prix_unitaire=prix), root=tmp_path
        )
    texte = en_texte(lancer(tmp_path, "pieces").reponse().embed)
    assert "inf €" not in texte and "nan €" not in texte


# -- service des panneaux ------------------------------------------------------------------


def test_coupure_reseau_pendant_une_alerte(tmp_path, monkeypatch):
    """aiohttp ne signale pas toutes les coupures par OSError : le service s'arrêtait."""
    lignes = [(n, json.dumps(dict(titre=f"annonce {n}"))) for n in (1, 2)]
    monkeypatch.setattr(service_panneaux, "nouveaux", lambda *a: lignes)
    panels = NS(signaler=AsyncMock(side_effect=[aiohttp.ServerDisconnectedError(), None]))
    assert asyncio.run(service_panneaux.diffuser(tmp_path, {}, panels, 0)) == 2
    assert panels.signaler.await_count == 2


def test_service_explique_une_base_inutilisable(tmp_path, monkeypatch):
    monkeypatch.setattr(service_panneaux, "ROOT", tmp_path)
    monkeypatch.setattr(service_panneaux, "config", lambda: dict(CFG))
    monkeypatch.setattr("session_discord.reserver", lambda root: NS(close=lambda: None))
    (tmp_path / "simulation").mkdir()
    (tmp_path / "simulation" / "ram.sqlite").write_text("ceci n'est pas une base" * 100, "utf-8")
    with pytest.raises(SystemExit, match="^Base des annonces occupée ou abîmée"):
        asyncio.run(service_panneaux.main())


def test_service_lectures_hors_de_la_boucle(tmp_path, monkeypatch):
    """Santé et alertes sont lues chaque seconde : une base occupée gelait les boutons."""
    fils, transmises = {}, []

    def alertes(root):
        fils["alertes"] = threading.get_ident()
        return [dict(texte="URGENT · test")] if not transmises else []

    def sante(root, *args, **kwargs):
        fils["santé"] = threading.get_ident()
        (root / "STOP_PANNEAUX").touch()

    async def alerter(texte, *args, **kwargs):
        transmises.append(texte)

    class Client:
        guilds = []

        def __init__(self, **kwargs):
            self.ferme = asyncio.Event()
            self.wait_until_ready = AsyncMock()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            pass

        async def application_info(self):
            return NS(team=None, owner=NS(id=PROPRIO))

        async def connect(self):
            await self.ferme.wait()

        async def close(self):
            self.ferme.set()

        def is_ready(self):
            return True

    message = NS(id=5, jump_url="", components=[])
    salon = NS(id=9, name="autocop", fetch_message=AsyncMock(return_value=message))
    panels = NS(cop=salon, messages={9: message}, articles=NS(ch=salon, msg=message), valide=lambda: True)
    for nom, valeur in dict(
        ROOT=tmp_path, config=lambda: dict(CFG), connexion=AsyncMock(), prive=lambda *a: True,
        installer=AsyncMock(return_value=panels), nouveaux=lambda *a: [], alerter_discord=alerter,
        definir_alerte=lambda *a, **k: None, arreter_producteur=lambda *a: None,
    ).items():
        monkeypatch.setattr(service_panneaux, nom, valeur)
    monkeypatch.setattr("session_discord.reserver", lambda root: NS(close=lambda: None))
    monkeypatch.setattr("vinted_searcher.lire_alertes_ipc", alertes)
    monkeypatch.setattr("crm.noter_sante", sante)
    monkeypatch.setattr(discord, "Client", Client)

    asyncio.run(asyncio.wait_for(service_panneaux.main(), 60))
    assert transmises == ["URGENT · test"]
    assert set(fils) == {"alertes", "santé"} and threading.get_ident() not in fils.values()
