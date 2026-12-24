"""Sûreté de l'extension sur une fausse page : jamais le mauvais article, un seul clic, jamais « Payer »."""
import asyncio, json, shutil, subprocess, sys, time, tempfile
from pathlib import Path
from aiohttp import web, ClientSession
SRC=Path(sys.argv[1]); ICI=Path(__file__).parent; EXT=ICI/"ext_course"; PORT=8777; CDP=8778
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
                async def neuf():
                    await ev("recents.clear();chaud=null;preparer()"); return await pret()
                async def prep(i,attente=4): await clients[-1].send_str(json.dumps({"event":"message","message":json.dumps({"prep":i})})); await asyncio.sleep(attente)
                async def achat(i,attente=6,**k):
                    J.clear(); DITS.clear(); t0=time.time()*1000; await clients[-1].send_str(json.dumps({"event":"message","message":json.dumps({"id":i,"note":"","code":"aaaaaaaa",**k})})); await asyncio.sleep(attente)
                    c=[x for x in J if x.startswith("CLIC")]; return [x.split("-")[2] for x in c],[round(int(x.split("-")[3])-t0) for x in c if x.count("-")==3]
                for n_ in range(10):
                    print("== course",n_+1); await neuf(); await prep(3000+n_*10,0.05+n_*0.09); cl,ms=await achat(3001+n_*10,9); print("   ",cl,ms,DITS,J[:6]); print("   dernier",await ev("JSON.stringify(self.dernier)")); res[f"course {n_+1}"]=cl==[str(3001+n_*10)]
        res["jamais « Payer »"]="PAYER-CLIQUE" not in J
    finally:
        print(subprocess.run(["powershell","-NoProfile","-ExecutionPolicy","Bypass","-File",str(ICI/"fermer.ps1"),"-Profil",Path(prof).name],capture_output=True,text=True).stdout.strip()); await run.cleanup()
    for k,v in res.items(): print("OK " if v is True else "?? ",k,v if v is not True else "")
asyncio.run(main())
