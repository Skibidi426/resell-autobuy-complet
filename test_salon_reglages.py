"""Salon de réglages : droits, confirmation privée, Autocop, veille en direct, commandes.

Discord est remplacé par de faux objets : aucune connexion, aucun navigateur."""
import asyncio
import contextlib
import functools
import inspect
import json
import re
import time
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import discord
import pytest
from discord import app_commands

import discord_achat
import pilote
import reglages
import salon_reglages as S
import salons_pilote
import searcher
from achat import Achat

PROPRIO, BOT, INTRUS = 1, 2, 3
AUTOBUY, AUTOCOP, REGLAGES, AILLEURS, MP = 11, 12, 13, 14, 22
REGLE = pilote.analyser_reference("ddr5 16go sous 40€")
OUVERT = {discord.Object(id=INTRUS): NS(view_channel=True)}  # quelqu'un d'autre voit le salon
MOTS_MAX = [f"{n:02d}" + "é" * 19 + " " + "ü" * 18 for n in range(40)]  # 40 mots de 40 caractères


def hors_ligne(test):
    """Lance un test asynchrone sans greffon pytest."""

    @functools.wraps(test)
    def lancer(*args, **kwargs):
        asyncio.run(test(*args, **kwargs))

    return lancer


@pytest.fixture(autouse=True)
def config_toml(tmp_path, monkeypatch):
    """Copie de config.toml, sans réglages. config_toml(dry_run=False) y change une ligne."""
    texte = (searcher.ROOT / "config.toml").read_text("utf-8-sig")
    monkeypatch.setattr(searcher, "ROOT", tmp_path)
    monkeypatch.setattr(reglages, "FICHIER", tmp_path / "reglages.json")

    def ecrire(**valeurs):
        copie = texte
        for cle, valeur in {"autocop": True, "autorisation_plateforme": True, **valeurs}.items():
            copie, n = re.subn(rf"(?m)^{cle} = .*$", f"{cle} = {json.dumps(valeur)}", copie)
            assert n == 1, cle
        (tmp_path / "config.toml").write_text(copie, "utf-8")

    ecrire()
    return ecrire


def salon(guild, nom, numero, historique=()):
    async def history(limit):
        for message in historique:
            yield message

    ch = NS(
        id=numero, name=nom, guild=guild, overwrites={}, history=history, send=AsyncMock(),
        permissions_for=lambda qui: NS(
            view_channel=bool(qui), send_messages=True, read_message_history=bool(historique)
        ),
    )
    guild.text_channels.append(ch)
    return ch


def serveur(*noms):
    guild = NS(id=500, owner_id=PROPRIO, default_role=0, me=discord.Object(id=BOT), text_channels=[])
    for nom in noms:
        salon(guild, nom, dict(autobuy=AUTOBUY, autocop=AUTOCOP, reglages=REGLAGES)[nom])
    return guild


async def lancer(racine, guild=None):
    """Installe les salons comme au lancement d'un programme."""
    cfg = searcher.config()
    cfg.update(proprietaire_id=PROPRIO, mp_id=MP)  # trouvés par private_channel()
    client = NS(guilds=[guild or serveur("autobuy", "autocop", "reglages")], user=NS(id=BOT))
    return (await salons_pilote.installer(client, racine, PROPRIO, cfg)).reglages


def interaction(uid=PROPRIO, ch=REGLAGES, mp=False):
    reponse = NS(defer=AsyncMock(), send_message=AsyncMock(), send_modal=AsyncMock(), edit_message=AsyncMock())
    reponse.is_done = lambda: reponse.defer.await_count > 0
    return NS(
        user=NS(id=uid, send=AsyncMock()), channel_id=MP if mp else ch, guild=None if mp else NS(id=500),
        response=reponse, followup=NS(send=AsyncMock()), edit_original_response=AsyncMock(),
    )


def reponse(i):
    """Dernière réponse, en vérifiant que seule la personne qui a cliqué la voit."""
    appel = i.followup.send.await_args or i.response.send_message.await_args
    assert appel.kwargs["ephemeral"] is True
    return appel.kwargs.get("content") or appel.args[0]


async def cliquer(s, label):
    i = interaction()
    await next(b for b in s.vue().children if b.label == label).callback(i)
    return i


async def demander(s, changement):
    """Demande un réglage sensible. Renvoie la confirmation en attente et le texte du MP."""
    i = interaction()
    await s.proposer(i, changement)
    assert "Confirme en message privé sous 60 secondes." in reponse(i)
    return s.pending, i.user.send.await_args.args[0]


def armer(racine, **etat):
    pilote.sauvegarder(racine, {**dict(budget_euros=50.0, regles=[REGLE], arme=True, confirme=True), **etat})


def arme(racine):
    etat = pilote.charger(racine)
    return bool(etat.get("arme") and etat.get("confirme"))


def intact(s):
    """Aucun réglage enregistré, rien en attente, Autocop toujours actif."""
    return not reglages.FICHIER.exists() and s.pending is None and not reglages.pause_active(s.root) and arme(s.root)


# -- seul le propriétaire --------------------------------------------------------------


@pytest.mark.parametrize("cas", ["intrus", "autre salon", "salon visible par un autre"])
@hors_ligne
async def test_boutons_reserves_au_proprietaire(tmp_path, cas):
    s = await lancer(tmp_path)
    armer(tmp_path)
    if cas == "salon visible par un autre":
        s.ch.overwrites = OUVERT
    for bouton in s.vue().children:
        i = interaction(uid=INTRUS if cas == "intrus" else PROPRIO, ch=AILLEURS if cas == "autre salon" else REGLAGES)
        await bouton.callback(i)
        assert reponse(i) == "Accès refusé : seul le propriétaire du bot peut interagir.", bouton.label
        i.user.send.assert_not_called()
        i.response.send_modal.assert_not_called()
    assert intact(s)


def commandes(s):
    arbre = S.enregistrer_commandes(discord.Client(intents=discord.Intents(guilds=True)), lambda: s)
    return {c.qualified_name: c for c in arbre.walk_commands() if isinstance(c, app_commands.Command)}


@hors_ligne
async def test_commandes_reservees_au_proprietaire(tmp_path):
    s = await lancer(tmp_path)
    armer(tmp_path)
    valeurs = dict(montant="30", valeur=NS(value="dimm"), actif=False, action=NS(value="ajouter"), mot="hs")
    toutes = commandes(s)
    assert len(toutes) == 12
    for nom, commande in toutes.items():
        parametres = inspect.signature(commande.callback).parameters
        i = interaction(uid=INTRUS)
        await commande.callback(i, **{p: valeurs[p] for p in parametres if p in valeurs})
        assert reponse(i) == "Accès refusé : seul le propriétaire du bot peut interagir.", nom
        i.user.send.assert_not_called()
    assert intact(s)


@pytest.mark.parametrize("cas", ["intrus", "salon visible par un autre"])
@hors_ligne
async def test_modales_reverifiees_a_l_envoi(tmp_path, cas):
    """Une modale peut rester ouverte pendant que les droits changent."""
    s = await lancer(tmp_path)
    armer(tmp_path)
    modales = [S.SaisieMontant(s, "budget_jour", "Budget"), S.SaisieFiltre(s)]
    if cas != "intrus":
        s.ch.overwrites = OUVERT
    for modale in modales:
        i = interaction(uid=INTRUS if cas == "intrus" else PROPRIO)
        await modale.on_submit(i)
        assert reponse(i) == "Accès refusé : seul le propriétaire du bot peut interagir."
    assert intact(s)


# -- confirmation privée ---------------------------------------------------------------


@pytest.mark.parametrize(
    "changement, annonce, enregistre",
    [
        ({"plafond_euros": "30"}, "Plafond article : 50.00 € → **30.00 €**", {"plafond_euros": "30.00"}),
        (
            {"plafond_livre_euros": "30"},
            "Plafond livré : 50.00 € → **30.00 €**\nPlafond article : 50.00 € → **30.00 €**",
            {"plafond_livre_euros": "30.00", "plafond_euros": "30.00"},
        ),
        ({"budget_jour": "5000"}, "Budget Autocop par jour : 50.00 € → **5000.00 €**", {"budget_jour": "5000.00"}),
        ({"dry_run": False}, "payer jusqu'à 50.00 € livré", {"dry_run": False}),
        ({"source_annonces": "vinted"}, "Source : dossier → **vinted**", {"source_annonces": "vinted"}),
    ],
)
@hors_ligne
async def test_reglage_sensible_confirme_en_prive(tmp_path, changement, annonce, enregistre):
    s = await lancer(tmp_path)
    confirmation, mp = await demander(s, changement)
    assert annonce in mp and not reglages.FICHIER.exists()
    i = interaction(mp=True)
    await confirmation._decider(i, True)
    assert i.edit_original_response.await_args.kwargs["content"].startswith("Réglage enregistré.")
    assert reglages.lire_overlay() == enregistre
    reglages.FICHIER.unlink()
    i = interaction(mp=True)
    await confirmation._decider(i, True)  # une seule fois
    assert reponse(i) == "Demande périmée." and not reglages.FICHIER.exists()


@pytest.mark.parametrize(
    "cas", ["intrus", "hors MP", "annulée", "expirée", "remplacée", "salon visible par un autre"]
)
@hors_ligne
async def test_confirmation_refusee(tmp_path, cas):
    s = await lancer(tmp_path)
    confirmation, _ = await demander(s, {"dry_run": False})
    i = interaction(uid=INTRUS if cas == "intrus" else PROPRIO, mp=cas != "hors MP")
    if cas == "expirée":
        confirmation.limit = time.monotonic()
    elif cas == "remplacée":
        await demander(s, {"plafond_euros": "20"})
    elif cas == "salon visible par un autre":
        s.ch.overwrites = OUVERT
    await confirmation._decider(i, cas != "annulée")
    assert reglages.lire_overlay().get("dry_run") is None and s.cfg_live()["dry_run"] is True


@hors_ligne
async def test_message_prive_impossible(tmp_path):
    s = await lancer(tmp_path)
    i = interaction()
    i.user.send.side_effect = discord.Forbidden(NS(status=403, reason="x"), "x")
    await s.proposer(i, {"budget_jour": "70"})
    assert "impossible" in reponse(i)
    assert s.pending is None and not reglages.FICHIER.exists()


@pytest.mark.parametrize(
    "label, attendu",
    [("Format DIMM", {"format_ram": "dimm"}), ("Source dossier", None), ("Simulation", None), ("Reprendre", None)],
)
@hors_ligne
async def test_changement_sans_risque_immediat(tmp_path, label, attendu):
    s = await lancer(tmp_path)
    armer(tmp_path)
    i = await cliquer(s, label)
    i.user.send.assert_not_called()
    if attendu is None:  # déjà réglé ainsi : rien ne bouge, Autocop continue
        assert "déjà réglé" in reponse(i) and intact(s)
    else:
        assert reglages.lire_overlay() == attendu


@pytest.mark.parametrize(
    "changement, raison",
    [({"budget_jour": "0"}, "Montant refusé"), ({"plafond_livre_euros": "80"}, "50 €"), ({"mots_exclus": "a"}, "Mot refusé")],
)
@hors_ligne
async def test_valeur_refusee_expliquee(tmp_path, changement, raison):
    s = await lancer(tmp_path)
    armer(tmp_path)
    i = interaction()
    await s.proposer(i, changement)
    assert raison in reponse(i) and intact(s)


# -- Autocop -----------------------------------------------------------------------------


@hors_ligne
async def test_un_changement_arrete_autocop_pas_la_pause(tmp_path):
    s = await lancer(tmp_path)
    armer(tmp_path)
    assert "**Pause**" in reponse(await cliquer(s, "Pause")) and arme(tmp_path)
    await cliquer(s, "Reprendre")
    assert not reglages.pause_active(tmp_path) and arme(tmp_path)
    assert "Autocop est arrêté" in reponse(await cliquer(s, "Format DIMM"))
    assert not arme(tmp_path) and pilote.charger(tmp_path)["regles"] == [REGLE]  # les règles restent
    armer(tmp_path)
    await s.proposer(interaction(), {"budget_jour": "5000"})
    assert not arme(tmp_path)  # sans attendre l'accord, comme dans #autocop


@hors_ligne
async def test_autocop_reactive_avant_l_accord(tmp_path):
    s = await lancer(tmp_path)
    confirmation, _ = await demander(s, {"plafond_euros": "30"})
    armer(tmp_path)
    i = interaction(mp=True)
    await confirmation._decider(i, True)
    assert not arme(tmp_path)
    assert "Autocop est arrêté" in i.edit_original_response.await_args.kwargs["content"]


@hors_ligne
async def test_une_activation_en_attente_ne_survit_pas_a_un_changement(tmp_path):
    """On active Autocop avec les limites affichées, pas avec celles d'après."""
    s = await lancer(tmp_path)
    await s.panneaux.proposer(interaction(ch=AUTOCOP), "reprendre")
    accord = s.panneaux.pending
    await cliquer(s, "Format DIMM")
    i = interaction(mp=True)
    await accord.oui(i)
    assert "périmée" in i.response.send_message.await_args.args[0] and not arme(tmp_path)


@hors_ligne
async def test_les_limites_confirmees_arrivent_au_moteur(tmp_path):
    """Le moteur lit le budget et le plafond d'Autocop dans autopilote.json."""
    s = await lancer(tmp_path)
    armer(tmp_path, budget_euros=70.0, plafond_euros=45.0)
    for changement in ({"budget_jour": "20"}, {"plafond_livre_euros": "30"}, {"plafond_livre_euros": "50"}):
        confirmation, _ = await demander(s, changement)
        await confirmation._decider(interaction(mp=True), True)
    etat = pilote.charger(tmp_path)
    assert etat["budget_euros"] == 20 and not arme(tmp_path)
    assert etat["plafond_euros"] == 30  # baisse avec le plafond livré, ne remonte jamais seul


@hors_ligne
async def test_budget_choisi_dans_autobuy_partage(tmp_path):
    s = await lancer(tmp_path)
    await s.panneaux.proposer(interaction(ch=AUTOBUY), "budget", 20)
    assert "20.00 € / 20.00 €" in s.texte()
    assert S.SaisieMontant(s, "budget_jour", "Budget").valeur.default == "20.00"
    assert "20.00 € / 20.00 €" in s.msg.edit.await_args.kwargs["content"]  # panneau rafraîchi


# -- simulation et mode réel ----------------------------------------------------------------


@hors_ligne
async def test_reel_choisi_en_simulation_attend_le_prochain_lancement(tmp_path):
    """Edge n'est pas ouvert : annoncer « ACHATS RÉELS » tout de suite serait faux."""
    s = await lancer(tmp_path)
    confirmation, _ = await demander(s, {"dry_run": False})
    i = interaction(mp=True)
    await confirmation._decider(i, True)
    assert "Relance Lancer-Autobuy.bat" in i.edit_original_response.await_args.kwargs["content"]
    assert s.cfg["dry_run"] is True and "Simulation (réel au prochain" in s.texte()
    assert (await lancer(tmp_path)).cfg["dry_run"] is False


@hors_ligne
async def test_retour_en_simulation_immediat(tmp_path, config_toml):
    config_toml(dry_run=False)
    s = await lancer(tmp_path)
    s.moteur = Achat(tmp_path, s.cfg)
    s.moteur.pending = True
    i = await cliquer(s, "Simulation")
    assert s.cfg["dry_run"] is True and "Un achat est déjà lancé" in reponse(i)
    confirmation, _ = await demander(s, {"dry_run": False})  # Edge est ouvert : retour en réel possible
    await confirmation._decider(interaction(mp=True), True)
    assert s.cfg["dry_run"] is False


@hors_ligne
async def test_reprise_en_reel_confirmee_en_prive(tmp_path, config_toml):
    config_toml(dry_run=False)
    s = await lancer(tmp_path)
    await cliquer(s, "Pause")
    i = await cliquer(s, "Reprendre")
    assert "Autocop reprendra" in i.user.send.await_args.args[0] and reglages.pause_active(tmp_path)
    await s.pending._decider(interaction(mp=True), True)
    assert not reglages.pause_active(tmp_path)


# -- veille en direct ---------------------------------------------------------------------------


def fiche(numero, prix="40.00", titre="RAM DDR5 16 Go SO-DIMM", description="Fonctionne parfaitement"):
    return dict(
        url=f"https://www.vinted.fr/items/{numero}", titre=titre, description=description, disponible=True, prix=prix,
        vendeur="alice_fiable", note_vendeur=4.9, avis_vendeur=80, nb_avis=80, nb_ventes=120, anciennete_jours=800,
    )


@contextlib.asynccontextmanager
async def veille(s):
    """Vraie boucle de discord_achat.watch, avec un faux message privé."""
    s.moteur = Achat(s.root, s.cfg)
    s.moteur.panneaux = s.panneaux
    mp = NS(
        id=MP, type=discord.ChannelType.private, recipient=NS(id=PROPRIO), send=AsyncMock(return_value=NS(id=77))
    )
    tache = asyncio.create_task(
        discord_achat.watch(NS(wait_until_ready=AsyncMock()), s.moteur, time.time(), mp)
    )
    await asyncio.sleep(0.1)

    async def alerte(annonce, attendue=True):
        """Importe comme le Searcher, puis vérifie si une alerte part."""
        avant = mp.send.await_count
        assert searcher.ingest(s.root, annonce, searcher.cfg_live(s.cfg))
        fin = time.monotonic() + (10 if attendue else 0.4)
        while mp.send.await_count == avant and time.monotonic() < fin:
            await asyncio.sleep(0.02)
        assert (mp.send.await_count > avant) is attendue, annonce["url"]

    try:
        yield mp, alerte
    finally:
        (s.root / "STOP").touch()
        await tache


@hors_ligne
async def test_la_veille_suit_les_reglages_sans_relance(tmp_path):
    s = await lancer(tmp_path)
    async with veille(s) as (mp, alerte):
        await alerte(fiche(1, "45.00"))
        confirmation, _ = await demander(s, {"plafond_euros": "42"})
        await confirmation._decider(interaction(mp=True), True)
        await alerte(fiche(2, "45.00"), attendue=False)
        await s.proposer(interaction(), {"format_ram": "dimm"})
        await alerte(fiche(3), attendue=False)
        await alerte(fiche(4, titre="RAM DDR5 16 Go DIMM"))
        await s.proposer(interaction(), {"format_ram": "any", "mots_inclus": "corsair", "mots_exclus": "abîmé"})
        await alerte(fiche(5), attendue=False)
        await alerte(fiche(6, titre="Corsair DDR5 16 Go SO-DIMM", description="Emballage ABIME"), attendue=False)
        await alerte(fiche(7, titre="Corsair DDR5 16 Go SO-DIMM"))
        reglages.enregistrer({"mots_inclus": "kingston"})  # par un autre programme
        # Windows : replace + mtime parfois retardés. On n'importe la fiche
        # suivante que lorsque l'overlay live et le cfg moteur ont kingston.
        fin = time.monotonic() + 2
        while time.monotonic() < fin:
            live = searcher.config()
            reglages.relire(s.moteur.cfg)
            if live.get("mots_inclus") == ["kingston"] and s.moteur.cfg.get("mots_inclus") == ["kingston"]:
                break
            await asyncio.sleep(0.02)
        else:
            raise AssertionError("mots_inclus kingston non rechargé")
        await alerte(fiche(8, titre="Corsair DDR5 32 Go SO-DIMM"), attendue=False)
        await alerte(fiche(9, titre="Kingston DDR5 32 Go SO-DIMM"))
        await cliquer(s, "Pause")
        await alerte(fiche(10, titre="Kingston DDR5 16 Go SO-DIMM"), attendue=False)
    assert len(reglages.dernieres_alertes(tmp_path)) == 4
    assert "RAM · Corsair DDR5 16 Go SO-DIMM · 40.00 €" in s.texte()


@pytest.mark.parametrize("mots, achete", [("corsair", False), ("so-dimm", True)])
@hors_ligne
async def test_mots_obligatoires_bloquent_aussi_autocop(tmp_path, mots, achete):
    s = await lancer(tmp_path)
    await s.proposer(interaction(), {"mots_inclus": mots})
    armer(tmp_path)
    async with veille(s) as (mp, alerte):
        s.moteur.executer_autocop = AsyncMock(return_value=None)
        await alerte(fiche(1, "39.00"), attendue=achete)
        await asyncio.sleep(0.1)
        assert s.moteur.executer_autocop.await_count == achete


@hors_ligne
async def test_fichier_abime_en_route_garde_les_limites(tmp_path):
    s = await lancer(tmp_path)
    confirmation, _ = await demander(s, {"plafond_livre_euros": "10"})
    await confirmation._decider(interaction(mp=True), True)
    reglages.FICHIER.write_text("{", encoding="utf-8")
    assert s.cfg_live()["plafond_livre_euros"] == "10.00" and "Réglages illisibles" in s.texte()
    i = await cliquer(s, "Format DIMM")
    assert "reglages.json illisible" in reponse(i)
    assert reglages.FICHIER.read_text(encoding="utf-8") == "{"


@hors_ligne
async def test_alertes_article_et_autocop_dans_le_statut(tmp_path):
    guild = serveur("autobuy", "autocop", "reglages")
    salon(guild, "autop", AILLEURS)
    regle = dict(produit="iphone 14 pro", etat="parfait etat", limite=20000)
    (tmp_path / "articles_autop.json").write_text(json.dumps([regle]), encoding="utf-8")
    s = await lancer(tmp_path, guild)
    annonce = dict(titre="iPhone 14 Pro 128", description="Parfait état", prix=15000, url="")
    await s.panneaux.signaler(annonce)
    await s.panneaux.signaler(dict(annonce, prix=25000))  # trop cher : ni alerte ni trace
    await s.panneaux.trace("RAM DDR5 16 Go", 3900, "Simulation terminée")
    article, autocop = reglages.dernieres_alertes(tmp_path)
    assert article.endswith("ARTICLE · iPhone 14 Pro 128 · 150.00 €")
    assert autocop.endswith("AUTOCOP · RAM DDR5 16 Go · 39.00 € · simulation")
    assert s.texte().index("AUTOCOP ·") < s.texte().index("ARTICLE ·")  # la plus récente d'abord


# -- bouton AUTOBUY ------------------------------------------------------------------------------


@pytest.mark.parametrize("simulation", [True, False])
@hors_ligne
async def test_ancien_bouton_refuse_si_le_mode_a_change(tmp_path, simulation):
    """Un bouton « simulation » ne doit jamais payer."""
    cfg = dict(searcher.config(), dry_run=simulation, proprietaire_id=PROPRIO, mp_id=MP)
    moteur = NS(cfg=cfg, execute=AsyncMock())
    vue = discord_achat.Ping(moteur, dict(id=1))
    vue.message_id = 77
    i = interaction(mp=True)
    i.guild_id, i.client = None, NS(user=NS(id=BOT))
    i.message = NS(id=77, author=NS(id=BOT), edit=AsyncMock())
    cfg["dry_run"] = not simulation
    await vue.buy.callback(i)
    assert "mode a changé" in i.response.send_message.await_args.args[0]
    moteur.execute.assert_not_called()
    cfg["dry_run"] = simulation
    moteur.execute.return_value = "ok"
    await vue.buy.callback(i)
    moteur.execute.assert_awaited_once()


# -- panneau et installation -----------------------------------------------------------------------


@hors_ligne
async def test_affichages_sous_les_limites_de_discord(tmp_path):
    """Un message trop long est refusé par Discord : le panneau resterait figé."""
    s = await lancer(tmp_path)
    reglages.enregistrer({"mots_exclus": MOTS_MAX})
    reglages.enregistrer({"mots_inclus": [m.replace("é", "è") for m in MOTS_MAX]})
    for _ in range(6):
        reglages.noter_alerte(tmp_path, "[piège](https://exemple.fr) " + "_*" * 150)
    armer(tmp_path)
    r = reponse(await cliquer(s, "Format DIMM"))  # la réponse la plus longue
    assert "Autocop est arrêté" in r and "\\[piège]" in r and len(r) < 2000
    modale = S.SaisieFiltre(s)
    for champ in (modale.inclus, modale.exclus):
        assert 1600 < len(champ.default) <= champ.max_length
    i = interaction()
    await commandes(s)["reglages filtre"].callback(i, NS(value="liste"))
    assert len(reponse(i)) < 2000


@hors_ligne
async def test_salon_visible_par_un_autre_ignore(tmp_path):
    guild = serveur("autobuy", "autocop", "reglages")
    guild.text_channels[2].overwrites = OUVERT
    s = await lancer(tmp_path, guild)
    assert s.ch is None
    guild.text_channels[2].send.assert_not_called()
    i = interaction(ch=AILLEURS)  # les commandes marchent quand même, réponse privée
    await commandes(s)["reglages pause"].callback(i)
    assert "**Pause**" in reponse(i) and reglages.pause_active(tmp_path)


@hors_ligne
async def test_ancien_panneau_repris_au_lancement(tmp_path):
    guild = serveur("autobuy", "autocop")
    titre = "**Salon de réglages**\n…"
    faux, ancien = (NS(author=NS(id=n), content=titre, edit=AsyncMock()) for n in (INTRUS, BOT))
    ch = salon(guild, "reglages", REGLAGES, [faux, ancien])
    s = await lancer(tmp_path, guild)
    assert s.msg is ancien
    ancien.edit.assert_awaited_once()
    faux.edit.assert_not_called()
    ch.send.assert_not_called()


# -- commandes et bot iPhone, sur la même application Discord ------------------------------------------


@hors_ligne
async def test_commandes_publiees_sur_le_serveur_seulement(tmp_path):
    """Une publication globale effacerait les commandes du bot iPhone."""

    class Client(discord.Client):
        application_id = 999
        guilds = [serveur("autobuy", "autocop", "reglages")]

    async with Client(intents=discord.Intents(guilds=True)) as client:
        client.http.bulk_upsert_guild_commands = AsyncMock(return_value=[])
        client.http.bulk_upsert_global_commands = AsyncMock(return_value=[])
        await salons_pilote.installer(client, tmp_path, PROPRIO, searcher.config())
        from salon_autocop import planifier_sync_commandes

        tache = planifier_sync_commandes(client.tree, client.guilds[0])
        await tache
        client.http.bulk_upsert_global_commands.assert_not_called()
        publication = client.http.bulk_upsert_guild_commands.await_args
        assert publication.args[:2] == (999, 500)
        # Le bot iPhone a déjà /reglage et /filtre : même nom, les deux bots répondraient.
        assert [c["name"] for c in publication.kwargs["payload"]] == ["statut", "reglages"]
        assert client.tree.get_commands() == []  # aucune commande globale, même en mémoire


@hors_ligne
async def test_commande_du_bot_iphone_ignoree(tmp_path, caplog):
    s = await lancer(tmp_path)
    arbre = S.enregistrer_commandes(discord.Client(intents=discord.Intents(guilds=True)), lambda: s)
    i = interaction()
    caplog.clear()
    await arbre.on_error(i, app_commands.CommandNotFound("stats", []))
    i.response.send_message.assert_not_called()
    assert not caplog.records
    await arbre.on_error(i, app_commands.AppCommandError("panne"))
    assert "Commande en échec" in caplog.text


@hors_ligne
async def test_autre_bot_a_repondu_avant(tmp_path):
    """Discord refuse alors notre première réponse. La suite doit passer quand même."""
    s = await lancer(tmp_path)
    deja = discord.HTTPException(NS(status=400, reason="x"), dict(code=S.DEJA_REPONDU, message="x"))
    for nom in ("statut", "reglages pause"):
        i = interaction()
        i.response.is_done = lambda: False
        i.response.defer.side_effect = i.response.send_message.side_effect = deja
        await commandes(s)[nom].callback(i)
        assert "Surveillance" in reponse(i) or "Salon de réglages" in reponse(i)
    assert reglages.pause_active(tmp_path)
    i.response.defer.side_effect = discord.HTTPException(NS(status=500, reason="x"), "x")
    with pytest.raises(discord.HTTPException):  # une vraie panne n'est pas masquée
        await commandes(s)["reglages reprendre"].callback(i)
    assert reglages.pause_active(tmp_path)
