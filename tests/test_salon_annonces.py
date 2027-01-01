"""Salon des annonces : copie Vinted, privé seulement, sans doublon, avis en réponse. Sans réseau."""
import asyncio
from types import SimpleNamespace as NS

import avis_claude as A
import salon_annonces as S
import scraper_leboncoin

OWNER = 42
URL = "https://www.vinted.fr/items/123456789"
ANNONCE = dict(url=URL, titre="**DDR5** @everyone https://pirate.example", prix=4000, niche="ddr5",
               score_affaire="BONNE AFFAIRE", marge_nette=25.0, photos=["https://images1.vinted.net/t/a.jpg"])
RAPPORT = dict(avis="ACHETER", note=8, justification="Bon prix.", modele="DDR5 16 Go", etat="Neuve")


class Salon:
    def __init__(self, ident=10, nom="annonces", public=False, panne=False):
        self.id, self.name, self.panne, self.envois, self.overwrites = ident, nom, panne, [], {}
        self.public = public
        self.guild = NS(owner_id=OWNER, default_role="tous", me=NS(id=1), text_channels=[self])

    def permissions_for(self, cible):
        return NS(view_channel=self.public if cible == "tous" else True, send_messages=True)

    async def send(self, **k):
        if self.panne:
            raise OSError("Discord absent")
        self.envois.append(k)
        return NS(id=500 + len(self.envois))


def _moteur(root, salon, nom="annonces"):
    return NS(root=root, cfg={"canal_discord": nom, "proprietaire_id": OWNER},
              client_discord=NS(guilds=[salon.guild]))


MP = NS(id=7, recipient=NS(id=OWNER))


def _suivre(moteur, annonce=ANNONCE):
    async def tout():
        await S.suivre(moteur, MP, NS(id=70), annonce)
        await asyncio.gather(*S._TACHES)
    asyncio.run(tout())


def _avis(root):
    x = A.prendre(root)
    A.rediger(root, x["cle"], RAPPORT)
    ligne = A.a_envoyer(root)[0]
    return ligne["canal_id"], ligne["message_id"]


def test_copie_au_salon_une_seule_fois_et_avis_en_reponse(tmp_path):
    salon = Salon()
    _suivre(_moteur(tmp_path, salon))
    _suivre(_moteur(tmp_path, salon))  # même base relue : comme après un redémarrage
    assert len(salon.envois) == 1
    envoi = salon.envois[0]
    carte = envoi["embed"]
    assert carte.url == URL and carte.image.url == ANNONCE["photos"][0] and "view" not in envoi
    assert {f.name: f.value for f in carte.fields} == {"Prix": "40 €", "Marge nette": "25 €",
                                                       "Verdict": "BONNE AFFAIRE"}
    assert "pirate.example" not in carte.title and "**DDR5**" not in carte.title
    assert envoi["allowed_mentions"].everyone is False
    assert _avis(tmp_path) == (10, 501)
    assert asyncio.run(A.envoyer(NS(get_channel=lambda _: salon), tmp_path, MP)) == 1
    assert salon.envois[1]["reference"].message_id == 501 and "8/10" in salon.envois[1]["embed"].title


def test_baisse_de_prix_republiee(tmp_path):
    salon = Salon()
    _suivre(_moteur(tmp_path, salon))
    _suivre(_moteur(tmp_path, salon), dict(ANNONCE, prix=3000))
    assert len(salon.envois) == 2


def test_salon_absent_public_ou_en_panne_l_avis_reste_au_mp(tmp_path):
    cas = [(Salon(), ""), (Salon(), "autre"), (Salon(public=True), "annonces"), (Salon(panne=True), "annonces")]
    for i, (salon, nom) in enumerate(cas):
        root = tmp_path / str(i)
        root.mkdir()
        _suivre(_moteur(root, salon, nom))
        assert not salon.envois and _avis(root) == (7, 70)
    # La panne ne bloque pas un envoi suivant.
    salon = Salon()
    _suivre(_moteur(tmp_path / "3", salon))
    assert len(salon.envois) == 1


def test_salon_designe_par_identifiant_et_jamais_en_double():
    salon = Salon(ident=123456789012345678)
    cfg = {"canal_discord": "123456789012345678", "proprietaire_id": OWNER}
    assert S.salon(NS(guilds=[salon.guild]), cfg) is salon
    assert S.salon(NS(guilds=[salon.guild, salon.guild]), cfg) is None


def test_leboncoin_pas_de_copie_mais_message_du_mp_note(tmp_path):
    url = "https://www.leboncoin.fr/ad/telephones/2912345678"
    salon = Salon()
    A.proposer(tmp_path, dict(ANNONCE, url=url))
    _suivre(_moteur(tmp_path, salon), dict(ANNONCE, url=url))
    assert not salon.envois and _avis(tmp_path) == (7, 70)
    A.noter_message(tmp_path, url, 5, 6, remplacer=True)
    assert (A.a_envoyer(tmp_path)[0]["canal_id"], A.a_envoyer(tmp_path)[0]["message_id"]) == (5, 6)


def test_avis_jamais_dans_un_salon_devenu_public(tmp_path):
    salon, mp = Salon(), Salon(ident=7)
    mp.guild, mp.recipient = None, NS(id=OWNER)
    _suivre(_moteur(tmp_path, salon))
    _avis(tmp_path)
    salon.public = True
    assert asyncio.run(A.envoyer(NS(get_channel=lambda _: salon), tmp_path, mp)) == 1
    assert len(salon.envois) == 1 and "reference" not in mp.envois[0]


def _poster(monkeypatch, root, salon, connect=None):
    import discord

    import acces_discord

    class Client:
        guilds = []

        def __init__(self, **k):
            self.pret = asyncio.Event()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def connect(self, **k):
            if connect is not None:
                await connect()
            self.guilds = [salon.guild]
            self.pret.set()
            await asyncio.Event().wait()  # la vraie passerelle reste ouverte

        async def wait_until_ready(self):
            await self.pret.wait()

    async def rien(client):
        pass

    monkeypatch.setattr(discord, "Client", Client)
    monkeypatch.setattr(acces_discord, "connexion", rien)
    d = dict(title="iPhone 13", url="https://www.leboncoin.fr/ad/telephones/2912345678")

    async def envoi():
        n = await asyncio.wait_for(scraper_leboncoin._poster_embeds_salon_async(
            [d], {"proprietaire_id": OWNER, "_root": str(root)}), 5)
        assert len(asyncio.all_tasks()) == 1  # aucune tâche laissée derrière
        return n
    return asyncio.run(envoi())


def test_leboncoin_publie_seulement_dans_un_salon_prive(tmp_path, monkeypatch):
    public = Salon(nom="veille-chatgpt-lbc", public=True)
    assert _poster(monkeypatch, tmp_path, public) == 0 and not public.envois
    prive = Salon(nom="veille-chatgpt-lbc")
    assert _poster(monkeypatch, tmp_path, prive) == 1
    assert prive.envois[0]["allowed_mentions"].everyone is False


def test_leboncoin_passerelle_en_panne_ne_bloque_pas(tmp_path, monkeypatch, caplog):
    async def refusee():
        raise OSError("réseau coupé")

    async def muette():
        await asyncio.Event().wait()

    monkeypatch.setattr(scraper_leboncoin, "DELAI_PASSERELLE_S", 0.05)
    for connect in (refusee, muette):
        caplog.clear()
        salon = Salon(nom="veille-chatgpt-lbc")
        assert _poster(monkeypatch, tmp_path, salon, connect) == 0 and not salon.envois
        assert "Passerelle Discord indisponible" in caplog.text


def test_leboncoin_envoi_en_panne_ferme_la_passerelle(tmp_path, monkeypatch):
    async def envoi():
        try:
            await scraper_leboncoin._poster_embeds_salon_async([dict(title="iPhone 13")], {"proprietaire_id": OWNER})
        except OSError:
            return len(asyncio.all_tasks())

    salon = Salon(nom="veille-chatgpt-lbc")
    _poster(monkeypatch, tmp_path, salon)  # installe le faux client
    salon.panne = True
    assert asyncio.run(envoi()) == 1
