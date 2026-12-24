import sys, tempfile, asyncio
from pathlib import Path
from unittest.mock import AsyncMock, Mock
from types import SimpleNamespace as NS

import salons_pilote as s
import pilote

def interaction(uid=1, ch=11, dm=False):
    return NS(user=NS(id=uid, send=AsyncMock()), channel_id=ch,
              guild=None if dm else guild,
              response=NS(is_done=lambda:False, defer=AsyncMock(),send_modal=AsyncMock(),
                          edit_message=AsyncMock(),send_message=AsyncMock()),
              followup=NS(send=AsyncMock()))

guild=NS(owner_id=1,default_role=0,me=NS(id=2))
def channel(name, num):
    return NS(id=num,name=name,guild=guild,overwrites={},send=AsyncMock(),
              permissions_for=lambda x: NS(view_channel=bool(x),send_messages=True,read_message_history=False))

async def verify(root):
    a,b=channel("autobuy",11),channel("autocop",12)
    guild.text_channels=[a,b]
    client=NS(guilds=[guild])
    p=await s.installer(client,root,1,{"dry_run":True,"autocop":True})
    def state():return pilote.charger(root)
    assert p and not state()["arme"]
    await p.proposer(interaction(3),"budget",20)
    assert not p.pending
    await p.proposer(interaction(),"budget",101)
    assert not p.pending
    await a.send.call_args.kwargs["view"].children[0].callback(interaction())
    first=p.pending
    assert state()["budget_euros"]==20 and not state()["arme"]
    await first.oui(interaction(3,dm=True))
    await first.oui(interaction())
    assert not state()["arme"]
    await p.proposer(interaction(),"budget",30)
    await first.oui(interaction(dm=True))
    assert not state()["arme"]
    p.pending.limit=0
    await p.pending.oui(interaction(dm=True))
    assert not state()["arme"]
    await p.proposer(interaction(),"budget",50)
    await p.pending.non(interaction(dm=True))
    assert not p.pending and not state()["arme"]
    await p.proposer(interaction(ch=12),"ajout","DDR5 16 Go")
    assert len(state()["regles"])==1 and not state()["arme"]
    ok=p.pending
    await ok.oui(interaction(dm=True))
    assert state()["arme"] and state()["confirme"] and not p.pending
    await p.proposer(interaction(ch=12),"retrait",state()["regles"][0])
    await ok.oui(interaction(dm=True))
    assert not state()["arme"] and not state()["regles"]
    await p.proposer(interaction(),"stop")
    assert not p.pending
    i=interaction(ch=12)
    await p.limites(i)
    assert isinstance(i.response.send_modal.call_args.args[0],s.Limites)
    for pair in [("0","300"),("201","200"),("NaN","250"),("12,345","300"),("8000","9000")]:
        await p.proposer(interaction(ch=12),"limites",pair)
        assert not p.pending
    await p.proposer(interaction(2,12),"limites",("200","300"))
    assert p.pending is None
    await p.proposer(interaction(ch=12),"limites",("200","300"))
    await p.pending.non(interaction(dm=True))
    assert "plafond_euros" not in state()
    p.cfg["autocop"]=False
    await p.proposer(interaction(ch=12),"limites",("199,99 €","300"))
    assert "plafond_euros" not in state()
    await p.pending.oui(interaction(dm=True))
    assert state()["plafond_euros"]==199.99 and state()["budget_euros"]==300 and not state()["arme"]
    await p.proposer(interaction(ch=12),"reprendre")
    assert not p.pending
    print("OK limites et confirmation sans activation")
    await p.trace("@everyone",1000,"token secret")
    assert "secret" not in b.send.call_args.args[0] and "@" not in b.send.call_args.args[0]
    b.overwrites={Mock(id=42):NS(view_channel=True)}
    assert not p.valide() and await s.installer(client,root,1,{}) is None
    b.overwrites={}
    guild.text_channels=[b]
    b.permissions_for=lambda x: NS(view_channel=bool(x),send_messages=True,read_message_history=True)
    client.user=NS(id=2)
    recent=NS(author=client.user,content="**Règles automatiques**",components=[1],edit=AsyncMock(),jump_url="local")
    obsolete=NS(author=client.user,content=recent.content,components=[1],edit=AsyncMock())
    async def history(limit):
        yield recent
        yield obsolete
    b.history=history
    installed=await s.installer(client,root,1,{})
    assert installed.messages[b.id] is recent
    obsolete.edit.assert_awaited_once()
    assert obsolete.edit.call_args.kwargs["view"] is None
    c=channel("autop",13)
    guild.text_channels=[c]
    standalone=await s.installer(client,root,1,{})
    assert not standalone.valide()
    panel=standalone.articles
    from articles_autop import analyser,EXEMPLE
    rules=analyser(EXEMPLE)
    await panel.change(interaction(3,13),rules)
    assert not panel.lire()
    await panel.change(interaction(1,13),rules)
    assert panel.lire()==rules
    await standalone.signaler(dict(titre="iPhone 14 Pro",etat="parfait état",prix=19999))
    assert c.send.await_count==2
    await panel.change(interaction(1,13),retrait=rules[0])
    assert panel.lire()==rules[1:] and not state()["arme"]
    print("OK installation, permissions, budgets, MP, expiration, usage unique, ajout, retrait, arrêt, trace")


def test_salons():
    with tempfile.TemporaryDirectory() as d:
        asyncio.run(verify(Path(d)))


if __name__ == "__main__":
    test_salons()
