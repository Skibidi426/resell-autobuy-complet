"""Base verrouillée : la veille continue. Chaque arrêt laisse sa cause dans erreurs.log."""
import asyncio
import sqlite3
import time
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

import assistant_ram
import discord_achat
import journal_arret
import reglages


@pytest.fixture
def moteur(tmp_path, monkeypatch):
    monkeypatch.setattr(reglages, "relire", lambda cfg: True)
    monkeypatch.setattr(discord_achat, "DELAI_BASE_VERROUILLEE", 0)
    return NS(root=tmp_path, cfg=dict(proprietaire_id=1, mp_id=10, dry_run=True, plafond_livre_euros=50),
              pending=False, panneaux=None, trace=None, client_discord=None, edge_ctx=None,
              alerter_urgence=AsyncMock(), autocop_actif=lambda: False)


def veiller(moteur, lectures, monkeypatch):
    """Joue une lecture de base par tour, puis demande l'arrêt."""
    suite = iter(lectures)

    def fresh(root, apres):
        try:
            lu = next(suite)
        except StopIteration:
            (root / "STOP").touch()
            return []
        if isinstance(lu, Exception):
            raise lu
        return [dict(x) for x in lu]

    monkeypatch.setattr(discord_achat, "fresh", fresh)
    canal = NS(type=discord.ChannelType.private, recipient=NS(id=1), id=10, send=AsyncMock())
    client = NS(wait_until_ready=AsyncMock())
    asyncio.run(asyncio.wait_for(discord_achat.watch(client, moteur, time.time(), canal), 20))


VERROU = sqlite3.OperationalError("database is locked")
ANNONCE = dict(id=1, ts=0, titre="iPhone 13", prix=9000)


def test_base_verrouillee_la_veille_continue(moteur, monkeypatch):
    notify = AsyncMock()
    monkeypatch.setattr(discord_achat, "notify", notify)
    veiller(moteur, [VERROU, VERROU, [ANNONCE]], monkeypatch)
    assert notify.await_count == 1


def test_annonce_deja_alertee_pas_renvoyee_apres_un_verrou(moteur, monkeypatch):
    notify = AsyncMock()
    monkeypatch.setattr(discord_achat, "notify", notify)
    veiller(moteur, [[ANNONCE], VERROU, [ANNONCE]], monkeypatch)
    assert notify.await_count == 1


def test_alerte_bloquee_par_un_verrou_refaite_au_tour_suivant(moteur, monkeypatch):
    notify = AsyncMock(side_effect=[VERROU, None])
    monkeypatch.setattr(discord_achat, "notify", notify)
    veiller(moteur, [[ANNONCE], [ANNONCE], [ANNONCE]], monkeypatch)
    assert notify.await_count == 2


def test_verrou_pendant_un_autocop_jamais_de_second_essai(moteur, monkeypatch):
    import pilote

    essais = AsyncMock(side_effect=VERROU)
    moteur.autocop_actif, moteur.executer_autocop, moteur.panneaux = lambda: True, essais, NS(signaler=AsyncMock())
    monkeypatch.setattr(discord_achat, "notify", AsyncMock())
    monkeypatch.setattr("achat.eligible_autocop_seuil", lambda x, cfg: True)
    monkeypatch.setattr(pilote, "charger", lambda root: dict(arme=True, confirme=True, regles=[dict(nom="r")]))
    monkeypatch.setattr(pilote, "correspond", lambda *a: True)
    monkeypatch.setattr(pilote, "budget_centimes", lambda etat: 5000)
    veiller(moteur, [[ANNONCE], [ANNONCE], [ANNONCE]], monkeypatch)
    assert essais.await_count == 1


def test_autre_erreur_toujours_visible(moteur, monkeypatch):
    with pytest.raises(ValueError):
        veiller(moteur, [ValueError("vrai bug")], monkeypatch)


def erreur(texte, code=None):
    exc = sqlite3.OperationalError(texte)
    if code is not None:
        exc.sqlite_errorcode = code
    return exc


@pytest.mark.parametrize("exc,verrou", [
    (erreur("database is locked"), True),
    (erreur("database table is locked"), True),
    (erreur("x", sqlite3.SQLITE_BUSY_SNAPSHOT), True),
    (erreur("database is locked", sqlite3.SQLITE_READONLY), False),
    (erreur("no such table: events"), False),
    (erreur("unable to open database file"), False),
    (erreur("attempt to write a readonly database"), False),
    (ValueError("locked"), False),
])
def test_seul_un_verrou_est_retente(exc, verrou):
    assert discord_achat.base_verrouillee(exc) is verrou


def test_base_abimee_arrete_le_bot_sans_nouvel_essai(moteur, monkeypatch):
    notify = AsyncMock()
    monkeypatch.setattr(discord_achat, "notify", notify)
    with pytest.raises(sqlite3.OperationalError, match="no such table"):
        veiller(moteur, [erreur("no such table: events"), [ANNONCE]], monkeypatch)
    assert notify.await_count == 0


@pytest.mark.parametrize("texte,remonte", [("database is locked", False), ("no such table: notifications", True)])
def test_memorisation_apres_l_envoi(tmp_path, monkeypatch, texte, remonte):
    from test_chaine_vinted import CFG, MP

    import achat

    x = dict(id=1, ts=time.time(), url="https://www.vinted.fr/items/1", titre="DDR5 16 Go", description="DDR5",
             prix=4000, go=16, format="DIMM", niche="ddr5", disponible=True, motif="")
    monkeypatch.setattr(achat.Achat, "valid", lambda self, x: True)
    monkeypatch.setattr(discord_achat, "_memoriser_prix_signale", MagicMock(side_effect=erreur(texte)))
    canal = MP()
    envoi = discord_achat.notify(canal, achat.Achat(tmp_path, dict(CFG)), x)
    if remonte:
        with pytest.raises(sqlite3.OperationalError):
            asyncio.run(envoi)
    else:
        asyncio.run(envoi)
    assert len(canal.alertes()) == 1


def test_route_stop_note_l_heure_et_l_origine(tmp_path):
    h = assistant_ram.Handler.__new__(assistant_ram.Handler)
    h.server, h.client_address = NS(root=tmp_path, cfg={}, origin="http://127.0.0.1:1"), ("127.0.0.1", 5)
    h.headers = {"Origin": "http://127.0.0.1:1", "Content-Type": "application/json", "Content-Length": "2",
                 "User-Agent": "Essai\nligne forgée", "Host": "127.0.0.1:1"}
    h.command, h.path, h.rfile, h.reply = "POST", "/stop", MagicMock(read=lambda n: b"{}"), MagicMock()
    h.do_POST()
    lignes = (tmp_path / "erreurs.log").read_text(encoding="utf-8").splitlines()
    assert (tmp_path / "STOP").exists() and len(lignes) == 1
    assert time.strftime("%Y-%m-%d") in lignes[0]
    assert "route /stop" in lignes[0] and "127.0.0.1" in lignes[0] and "Essai ligne forgée" in lignes[0]


def test_noter_arret_n_empeche_jamais_l_arret(tmp_path):
    journal_arret.noter_arret(tmp_path / "absent", "peu importe")
