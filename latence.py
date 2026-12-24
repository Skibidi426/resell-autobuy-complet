"""Essai indépendant. Aucune importation du moteur de paiement."""
import asyncio
from acces_discord import connexion
import re
import sys
import time
import traceback
from pathlib import Path

import discord
from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parent
URL = "https://www.vinted.fr/items/11256135734-figura-de-goofy-boxeador"
TITLE = "Figurine de boxeur Goofy"
CHECKOUT = re.compile(r"^https://www\.vinted\.fr/checkout(?:[/?#]|$)")
LOG = ROOT / "latence-test.log"
ETAPE = "démarrage"


def report(s):
    print(s, flush=True)
    with LOG.open("a", encoding="utf8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + s + "\n")


def etape(nom):
    """Trace l'étape courante dans le journal, pour localiser un arrêt."""
    global ETAPE
    ETAPE = nom
    with LOG.open("a", encoding="utf8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + "Étape : " + nom + "\n")


async def measure(page, start, marks):
    def mark(name):
        marks.append(f"{name} {(time.perf_counter()-start)*1000:.0f} ms")

    res = await page.goto(URL, wait_until="domcontentloaded", timeout=12000)
    if not res or res.status != 200 or page.url != URL:
        return "Fiche non accessible ou redirigée."
    mark("Fiche chargée")
    buy = page.locator('button[data-testid="item-buy-button"]')
    await buy.wait_for(state="visible",timeout=6000)
    if (await page.locator("h1").inner_text()).strip()!=TITLE:
        return "Article différent."
    if (ROOT / "STOP-TEST").exists():
        return "Arrêt demandé."
    # Seul clic permis, sur la fiche exacte et sur le bouton Acheter uniquement.
    ok = await page.evaluate("""({url,title})=>{
        const all=document.querySelectorAll('button[data-testid="item-buy-button"]');
        const b=all[0];
        if(location.href!==url || document.querySelector('h1')?.innerText.trim()!==title ||
           all.length!==1 || !b.checkVisibility() || b.disabled || b.innerText.trim()!=='Acheter' ||
           b.closest('form') || document.querySelector('iframe[src*="captcha"],[role="alertdialog"]'))return false;
        b.click();return true
    }""",dict(url=URL,title=TITLE))
    if not ok:
        return "Bouton Acheter non vérifié."
    mark("Acheter cliqué")
    await page.wait_for_url(CHECKOUT,wait_until="commit",timeout=12000)
    mark("Récapitulatif ouvert")
    # Lecture seule. Aucune action sur le récapitulatif.
    payer=page.get_by_role("button",name=re.compile(r"^(?:(?:Confirmer et |Valider et )?Payer)\b",re.I))
    await payer.wait_for(state="visible",timeout=10000)
    if not CHECKOUT.match(page.url):
        return "Redirection imprévue."
    mark("Payer visible")
    return "Arrêt avant paiement. Bouton "+("actif" if await payer.is_enabled() else "désactivé")+"."


class TestView(discord.ui.View):
    def __init__(self, owner, channel, page):
        super().__init__(timeout=600)
        self.owner,self.channel,self.page=owner,channel,page
        self.msg=None
        self.used=False

    @discord.ui.button(label="AUTOBUY · TEST SANS PAIEMENT",style=discord.ButtonStyle.primary)
    async def run_test(self,i,button):
        start=time.perf_counter()
        if (self.used or not self.msg or not i.message or i.guild_id is not None
            or i.channel_id!=self.channel.id or i.user.id!=self.owner or i.message.id!=self.msg.id
            or i.message.author.id!=i.client.user.id):
            return await i.response.send_message("Test indisponible.",ephemeral=True)
        self.used=True
        marks=[f"Discord → bot ≈ {(time.time()-i.created_at.timestamp())*1000:.0f} ms (horloges distinctes)"]
        try:
            await i.response.defer()
            marks.append(f"Accusé Discord {(time.perf_counter()-start)*1000:.0f} ms")
            result=await measure(self.page,start,marks)
        except Exception as exc:
            result="Parcours interrompu ("+type(exc).__name__+"). Aucune action de paiement."
        finally:
            await self.page.context.close()
        text=result+"\nDélais cumulés depuis la réception du clic par le bot\n"+"\n".join(marks)
        report(text)
        button.disabled=True
        try:
            await self.msg.edit(content=text,view=self)
        finally:
            self.stop()


async def main():
    etape("création du client Discord")
    async with discord.Client(intents=discord.Intents.none()) as client:
        etape("connexion du bot (jeton)")
        await connexion(client, remplacer="--saisie" in sys.argv)
        etape("lecture de l'application")
        info=await client.application_info()
        owner=info.team.owner_id if info.team else info.owner.id
        etape("lecture du compte propriétaire")
        user=await client.fetch_user(owner)
        if user.bot or user.id!=owner:
            return
        print(f"Bot {client.user} · Compte destinataire @{user}")
        etape("confirmation du compte")
        if input("Confirme ton compte en recopiant ce nom sans @ : ").strip()!=str(user):
            return
        etape("ouverture du salon privé")
        channel=await user.create_dm()
        if channel.type!=discord.ChannelType.private or channel.recipient.id!=owner:
            return
        etape("lancement du navigateur (Edge du projet, profil persistant)")
        import edge_projet
        pw_stop,ctx,page=await edge_projet.ouvrir()
        etape("ouverture de vinted.fr")
        etape("connexion Vinted dans le navigateur")
        connecte=await edge_projet.session_connectee(page)
        if not connecte:
            await asyncio.to_thread(input,"Connecte-toi à Vinted dans la fenêtre Edge ouverte puis Entrée ici. ")
            connecte=await edge_projet.session_connectee(page)
        report("Session Vinted du Edge du projet : "+("connectée." if connecte else "non confirmée."))
        try:
            etape("passerelle Discord")
            gateway=asyncio.create_task(client.connect())
            try:
                await asyncio.wait_for(client.wait_until_ready(),30)
                view=TestView(owner,channel,page)
                card=discord.Embed(title="🥊 Goofy boxeur · Test de latence",url=URL,
                    description="Le bouton ouvre la fiche dans Edge et tente d’atteindre le récapitulatif. Aucun paiement. Ne touche pas à la fenêtre pendant le test. Valable 10 min.")
                start=time.perf_counter()
                etape("envoi du MP de test")
                view.msg=await channel.send(embed=card,view=view)
                report(f"MP accepté par Discord en {(time.perf_counter()-start)*1000:.0f} ms.")
                etape("attente du clic AUTOBUY")
                if await view.wait():
                    await view.msg.edit(content="Test expiré.",view=None)
            finally:
                await client.close()
                await asyncio.gather(gateway,return_exceptions=True)
                await edge_projet.fermer(pw_stop,ctx)
        except BaseException:
            await edge_projet.fermer(pw_stop,ctx)
            raise


if __name__=="__main__":
    try:
        asyncio.run(main())
    except SystemExit as exc:
        report("Arrêt du test : "+str(exc.code if exc.code is not None else "terminé"))
    except Exception as exc:
        report(f"Arrêt du test : {type(exc).__name__} à l'étape « {ETAPE} »\n{traceback.format_exc()}")
