"""Sûreté de l'extension sur une fausse page : jamais le mauvais article, un seul clic, jamais « Payer »."""
import asyncio, json, shutil, subprocess, sys, time, tempfile
from pathlib import Path
from aiohttp import web, ClientSession
SRC=Path(sys.argv[1]); ICI=Path(__file__).parent; EXT=ICI/"ext_avance"; PORT=8787; CDP=8788
EDGE=r"C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"
shutil.rmtree(EXT,ignore_errors=True); shutil.copytree(SRC,EXT); f=(EXT/"fond.js").read_text("utf-8")
for a,b in (('const NTFY = "ntfy.sh"',f'const NTFY = "127.0.0.1:{PORT}"'),('"https://www.vinted.fr"',f'"http://127.0.0.1:{PORT}"'),("wss://${NTFY}","ws://${NTFY}"),("https://${NTFY}","http://${NTFY}"),("setTimeout(preparer, 20000)","setTimeout(preparer, 1500)")):
    assert f.count(a)==1,a; f=f.replace(a,b)
(EXT/"fond.js").write_text(f,"utf-8"); (EXT/"config.js").write_text('self.SUJET = "essai";',"utf-8")
m=json.loads((EXT/"manifest.json").read_text("utf-8")); m["host_permissions"]=["http://127.0.0.1/*"]; (EXT/"manifest.json").write_text(json.dumps(m),"utf-8")
J=[]; clients=[]
def note(x): J.append(x); print("  ",x,flush=True)
# faux site « React » : le bouton de l'ANCIENNE annonce reste affiché et cliquable 700 ms après le changement d'adresse
PAGE='''<!doctype html><title>x</title><a href="/items/222-vendue">v</a><a href="/items/901-a">a</a><a href="/items/902-b">b</a><a href="/items/903-c">c</a><h1></h1><div data-testid="item-sidebar-price-container">1 110,00 €</div><div id=z></div><script>
const z=document.getElementById("z"),t=(m)=>fetch("/trace/"+m,{keepalive:true});
function dessiner(id){z.innerHTML="";document.querySelector("h1").textContent="Annonce "+id;if(id==="222")z.innerHTML='<div class="web_ui__Cell__cell web_ui__Cell__success">Vendu</div>';if(!id||id==="222")return;if(id==="1212"&&!z.lent){z.lent=1;return setTimeout(()=>dessiner(id),6000)}const b=document.createElement("button");b.dataset.testid="item-buy-button";b.textContent="Acheter";z.append(b);
 setTimeout(()=>{b.__reactFiber$q={memoizedProps:{},return:{memoizedProps:{itemId:Number(id)},return:null}};b.__reactProps$q={onClick(){}};b.addEventListener("click",()=>{t("CLIC-ACHETER-"+id+(id>=2000?"-"+Math.round(performance.timeOrigin+performance.now()):""));location.href=id==="888"?"/member/signup":"/checkout?purchase_id=1&article="+id})},%(prep)s)}
const id=()=>(location.pathname.match(/items\\/(\\d+)/)||[])[1];
window.next={router:{push(u){history.pushState({},"",u);setTimeout(()=>dessiner(id()),700)}}};dessiner(id());</script>'''
async def page(r): return web.Response(text=PAGE%{"prep":300},content_type="text/html")
async def checkout(r):
    note("page de paiement de "+r.query["article"]); return web.Response(text='<!doctype html><title>p</title><button data-testid="item-buy-button">Payer</button><script>const p=document.querySelector("button");p.__reactFiber$q={memoizedProps:{itemId:111}};p.__reactProps$q={onClick(){}};p.onclick=()=>fetch("/trace/PAYER-CLIQUE")</script>',content_type="text/html")
async def trace(r): note(r.match_info["t"]); return web.Response(text="ok")
async def ws(r):
    w=web.WebSocketResponse(); await w.prepare(r); clients.append(w)
    async for x in w: pass
    clients.remove(w); return w
DITS=[]
async def ok(r): DITS.append((await r.text()).split(" ",1)[1:]); return web.Response(text="{}",headers={"Access-Control-Allow-Origin":"*"})
async def main():
    app=web.Application(); app.add_routes([web.get("/",page),web.get("/items/{i}",page),web.get("/checkout",checkout),web.get("/member/signup",page),web.get("/trace/{t}",trace),web.get("/essai/ws",ws),web.post("/essai-ok",ok)])
    run=web.AppRunner(app); await run.setup(); await web.TCPSite(run,"127.0.0.1",PORT).start(); prof=tempfile.mkdtemp(prefix="autobuy_edge_")
    subprocess.Popen([EDGE,"--headless=new",f"--user-data-dir={prof}",f"--load-extension={EXT}",f"--disable-extensions-except={EXT}",f"--remote-debugging-port={CDP}","--no-first-run","about:blank"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    res={}
    try:
        async with ClientSession() as h:
            sw=None
            for _ in range(90):
                try:
                    async with h.get(f"http://127.0.0.1:{CDP}/json") as r: sw=next((x for x in await r.json() if x["url"].endswith("fond.js")),None)
                    if sw and clients: break
                except Exception: pass
                await asyncio.sleep(1)
            async with h.ws_connect(sw["webSocketDebuggerUrl"],max_msg_size=0) as c:
                n=0
                async def ev(e):
                    nonlocal n; n+=1; moi=n; await c.send_json({"id":moi,"method":"Runtime.evaluate","params":{"expression":e,"awaitPromise":True,"returnByValue":True}})
                    while True:
                        d=json.loads((await c.receive()).data)
                        if d.get("id")==moi: return d["result"].get("result",{}).get("value")
                async def pret():
                    for _ in range(240):
                        if await ev("Boolean(chaud?.pret)"): return True
                        await asyncio.sleep(.5)
                    return False
                async def ordre(i,attente=9):
                    J.clear(); DITS.clear(); await clients[-1].send_str(json.dumps({"event":"message","message":json.dumps({"id":i,"note":"","code":"aaaaaaaa"})})); await asyncio.sleep(attente); return list(J)
                print("1. onglet chaud, bouton de l'ancienne annonce encore affiché"); print("   prêt :",await pret()); r=await ordre(111)
                res["bon article, un seul clic"]=[x for x in r if x.startswith("CLIC")]==["CLIC-ACHETER-111"] and "page de paiement de 111" in r
                res["il dit : paiement"]=any(x and x[0].startswith("paiement") for x in DITS)
                print("2. retour arrière depuis le paiement"); J.clear(); await ev("chrome.tabs.query({active:true}).then(t=>chrome.tabs.goBack(t[0].id))"); await asyncio.sleep(5)
                res["retour : pas de nouveau clic"]=not [x for x in J if x.startswith("CLIC")]
                print("3. annonce vendue (pas de bouton)"); print("   prêt :",await pret()); r=await ordre(222,13); res["vendue : aucun clic"]=not [x for x in r if x.startswith("CLIC")]; res["il dit : vendue"]=["vendue"] in DITS; print("   dits :",DITS)
                print("4. sans onglet chaud"); await ev("chaud=null"); r=await ordre(333,14); res["page complète : bon article, un clic"]=[x for x in r if x.startswith("CLIC")]==["CLIC-ACHETER-333"]
                print("5. deux ordres identiques d'affilée"); await ev("chaud=null"); J.clear()
                for _ in range(2): await clients[-1].send_str(json.dumps({"event":"message","message":json.dumps({"id":444,"note":"","code":"aaaaaaaa"})}))
                await asyncio.sleep(14); print("   clics :",[x for x in J if x.startswith("CLIC")]); res["double ordre, page complète : un clic"]=len([x for x in J if x.startswith("CLIC")])==1
                print("5b. deux ordres identiques avec l'onglet chaud"); await ev("recents.clear();chaud=null;preparer()"); print("   prêt :",await pret()); J.clear()
                for _ in range(2): await clients[-1].send_str(json.dumps({"event":"message","message":json.dumps({"id":555,"note":"","code":"aaaaaaaa"})}))
                await asyncio.sleep(12); res["double ordre, onglet chaud : un clic"]=[x for x in J if x.startswith("CLIC")]==["CLIC-ACHETER-555"]
                print("5c. un autre ordre après une réussite, page complète"); await ev("chaud=null"); r=await ordre(666,14); res["ordre suivant"]=[x for x in r if x.startswith("CLIC")]==["CLIC-ACHETER-666"]
                print("5d. la page se recharge pendant l'ordre"); await ev("recents.clear();chaud=null;preparer()"); print("   prêt :",await pret()); await ev("chrome.scripting.executeScript({target:{tabId:chaud.onglet},world:'MAIN',func:()=>{window.next.router.push=(u)=>{location.href=u}}})")
                r=await ordre(777,16); res["rechargement : un clic quand même"]=[x for x in r if x.startswith("CLIC")]==["CLIC-ACHETER-777"]
                print("5e. onglet épinglé repris au redémarrage"); await ev("chaud=null;preparer()"); await pret(); n1=await ev("chrome.tabs.query({pinned:true}).then(t=>t.length)"); await ev("chrome.storage.session.clear().then(()=>{chaud=null;return preparer()})"); n2=await ev("chrome.tabs.query({pinned:true}).then(t=>t.length)"); print("   épinglés :",n1,"puis",n2); res["pas d'onglet en trop"]=n1==n2
                print("5f. pas connecté à Vinted"); r=await ordre(888,14); print("   dits :",DITS); res["il dit : connexion"]=["connexion"] in DITS
                print("5g. onglet fermé, nouvel ordre dans la minute"); await ev("chaud=null"); await ordre(999,10); await ev("chrome.tabs.remove(recents.get(999).onglet)"); await asyncio.sleep(1); r=await ordre(999,12); print("   ",r,DITS); res["rouvre après fermeture"]="CLIC-ACHETER-999" in r
                r=await ordre(999,4); print("   dits :",DITS); res["il dit : déjà ouverte"]=["deja"] in DITS and not [x for x in r if x.startswith("CLIC")]
                print("5h. liaison refaite de force"); await ev("connecter(true)"); await asyncio.sleep(3); print("   liaisons :",len(clients)); res["une seule liaison"]=len(clients)==1; r=await ordre(1010,12); res["marche après nouvelle liaison"]="CLIC-ACHETER-1010" in r
                print("5i. bouton lent (6 s) dans l'onglet chaud"); await ev("recents.clear();chaud=null;preparer()"); print("   prêt :",await pret()); r=await ordre(1212,16); print("   ",r,DITS); res["bouton lent : cliqué quand même"]=[x for x in r if x.startswith("CLIC")]==["CLIC-ACHETER-1212"]
                print("5j. même annonce, deux minutes plus tard, paiement encore ouvert"); await ev("recents.get(1212).t-=120000"); r=await ordre(1212,8); print("   ",r,DITS); res["pas de 2e clic au bout de 2 min"]=not [x for x in r if x.startswith("CLIC")] and ["deja"] in DITS
                async def neuf():
                    await ev("recents.clear();chaud=null;preparer()"); return await pret()
                async def prep(i,attente=4): await clients[-1].send_str(json.dumps({"event":"message","message":json.dumps({"prep":i})})); await asyncio.sleep(attente)
                async def achat(i,attente=6,**k):
                    J.clear(); DITS.clear(); t0=time.time()*1000; await clients[-1].send_str(json.dumps({"event":"message","message":json.dumps({"id":i,"note":"","code":"aaaaaaaa",**k})})); await asyncio.sleep(attente)
                    c=[x for x in J if x.startswith("CLIC")]; return [x.split("-")[2] for x in c],[round(int(x.split("-")[3])-t0) for x in c if x.count("-")==3]
                print("7a. préparation seule"); await neuf(); J.clear(); await prep(2001,8); res["préparer ne clique jamais"]=not [x for x in J if x.startswith("CLIC")]; actif=await ev("chrome.tabs.get(chaud.onglet).then(t=>t.active+' '+t.url)"); print("   ",actif); res["l'onglet reste caché, sur l'annonce"]=actif.startswith("false") and "2001" in actif
                print("7b. puis l'ordre"); cl,ms=await achat(2001); print("   ",cl,ms,"ms"); res["ordre après préparation : un clic, bon article"]=cl==["2001"]; avec=ms
                print("7c. sans préparation"); await neuf(); cl,ms=await achat(2002); print("   ",cl,ms,"ms"); res["sans préparation : un clic"]=cl==["2002"]; print("   gain :",(ms or [0])[0]-(avec or [0])[0],"ms")
                print("7d. prépare A puis B, commande A"); await neuf(); await prep(2003,2); await prep(2004,2); cl,_=await achat(2003); res["A préparée, B préparée, ordre A"]=cl==["2003"]; print("   ",cl)
                print("7e. prépare A, commande B"); await neuf(); await prep(2005,2); cl,_=await achat(2006); res["A préparée, ordre B"]=cl==["2006"]; print("   ",cl)
                print("7f. ordre pendant que la préparation charge encore"); await neuf(); await prep(2007,0.3); cl,_=await achat(2008); res["ordre B pendant le chargement de A"]=cl==["2008"]; print("   ",cl)
                print("7g. numéros proches"); await neuf(); await prep(20091,3); cl,_=await achat(2009); res["2009 et 20091 ne se confondent pas"]=cl==["2009"]; print("   ",cl)
                print("7h. prix monté"); await neuf(); await prep(2010,3); cl,_=await achat(2010,5,prix=900); print("   ",cl,DITS); res["prix monté : aucun clic"]=cl==[] and ["prix"] in DITS
                print("7i. prix identique ou plus bas"); await neuf(); cl,_=await achat(2011,6,prix=1110); res["même prix : clic"]=cl==["2011"]
                print("7j. préparation pendant un paiement"); await prep(2012,3); url=await ev("chrome.tabs.query({url:'http://127.0.0.1/*'}).then(t=>t.map(x=>x.url).join(' '))"); print("   ",url[:200]); res["le paiement en cours n'est pas dérangé"]="article=2011" in url
                print("7k. messages louches de préparation"); await neuf(); J.clear()
                for x in ('{"prep":2013,"id":2013}','{"prep":"2013"}','{"prep":-1}','{"prep":null,"id":2014}'): await clients[-1].send_str(json.dumps({"event":"message","message":x}))
                await asyncio.sleep(6); res["prep + id ensemble : rien"]=not [x for x in J if x.startswith("CLIC")]
                print("7l. offre arrivée pendant que l'onglet se prépare"); await ev("recents.clear();chaud=null;preparer()"); await prep(2015,0.2); await pret(); await asyncio.sleep(3); u=await ev("chrome.tabs.get(chaud.onglet).then(t=>t.url)"); res["placée dès que l'onglet est prêt"]="2015" in u; print("   ",u)
                print("6. messages louches"); a=await ev("chrome.tabs.query({}).then(t=>t.length)")
                for x in ('"111; rm"',"-5","1.5","null",'"https://pirate.example"'): await clients[-1].send_str(json.dumps({"event":"message","message":'{"id":%s}'%x}))
                await asyncio.sleep(3); res["messages louches ignorés"]=a==await ev("chrome.tabs.query({}).then(t=>t.length)")
        res["jamais « Payer »"]="PAYER-CLIQUE" not in J
    finally:
        print(subprocess.run(["powershell","-NoProfile","-ExecutionPolicy","Bypass","-File",str(ICI/"fermer.ps1"),"-Profil",Path(prof).name],capture_output=True,text=True).stdout.strip()); await run.cleanup()
    for k,v in res.items(): print("OK " if v is True else "?? ",k,v if v is not True else "")
asyncio.run(main())
