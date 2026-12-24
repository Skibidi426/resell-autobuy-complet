"""Vrai Vinted, Edge invisible, AUCUN compte : ordre -> clic, avec et sans préparation. Sans compte, le clic ne réserve rien."""
import asyncio, json, shutil, subprocess, sys, time, tempfile
from pathlib import Path
from aiohttp import web, ClientSession
SRC=Path(sys.argv[1]); ICI=Path(__file__).parent; EXT=ICI/"ext_vrai2"; PORT=8783; CDP=8784; IDS=[int(x) for x in (ICI/"ids.txt").read_text().split()]
EDGE=r"C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"
shutil.rmtree(EXT,ignore_errors=True); shutil.copytree(SRC,EXT); f=(EXT/"fond.js").read_text("utf-8")
for a,b in (('const NTFY = "ntfy.sh"',f'const NTFY = "127.0.0.1:{PORT}"'),("wss://${NTFY}","ws://${NTFY}"),("https://${NTFY}","http://${NTFY}")):
    assert f.count(a)==1,a; f=f.replace(a,b)
(EXT/"fond.js").write_text(f,"utf-8"); (EXT/"config.js").write_text('self.SUJET = "essai";',"utf-8")
m=json.loads((EXT/"manifest.json").read_text("utf-8")); m["host_permissions"].append("http://127.0.0.1/*"); (EXT/"manifest.json").write_text(json.dumps(m),"utf-8")
clients=[]
async def ws(r):
    w=web.WebSocketResponse(); await w.prepare(r); clients.append(w)
    async for x in w: pass
    clients.remove(w); return w
async def ok(r): return web.Response(text="{}",headers={"Access-Control-Allow-Origin":"*"})
async def main():
    app=web.Application(); app.add_routes([web.get("/essai/ws",ws),web.post("/essai-ok",ok)]); run=web.AppRunner(app); await run.setup(); await web.TCPSite(run,"127.0.0.1",PORT).start()
    prof=tempfile.mkdtemp(prefix="autobuy_edge_")
    subprocess.Popen([EDGE,"--headless=new",f"--user-data-dir={prof}",f"--load-extension={EXT}",f"--disable-extensions-except={EXT}",f"--remote-debugging-port={CDP}","--no-first-run","--window-size=1300,900","about:blank"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        async with ClientSession() as h:
            sw=None
            for _ in range(120):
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
                async def neuf():
                    t=time.time(); await ev("recents.clear();chaud=null;chrome.tabs.query({url:'https://www.vinted.fr/*'}).then(t=>chrome.tabs.remove(t.map(x=>x.id)))"); await ev("void preparer()")
                    while not await ev("Boolean(chaud?.pret)"):
                        if time.time()-t>200: return False
                        await asyncio.sleep(1)
                    return round(time.time()-t)
                env=lambda d: clients[-1].send_str(json.dumps({"event":"message","message":json.dumps(d)}))
                async def pret_sur(i): return await ev("chrome.scripting.executeScript({target:{tabId:chaud.onglet},world:'MAIN',func:(i)=>{const b=document.querySelector('[data-testid=\"item-buy-button\"]');return location.pathname.includes(i)&&!!b&&Object.keys(b).some(k=>k.startsWith('__reactProps$'))},args:['%s']}).then(r=>r[0].result)"%i)
                async def ordre(i,nom):
                    await ev("self.dernier=null"); await env({"id":i,"note":"","code":"aaaaaaaa","prix":9000})
                    for _ in range(60):
                        await asyncio.sleep(.5); d=await ev("JSON.stringify(self.dernier)")
                        if d and d!="null": break
                    d=json.loads(d or "null") or {}; await asyncio.sleep(3)
                    u=await ev("chrome.tabs.query({active:true}).then(t=>t[0].url)"); print(f"{nom:44} clic à {d.get('clic_a')} ms | cliqué {d.get('clic')} | arrivée {u[:58]}",flush=True)
                for k,(i,prep,attente) in enumerate([(IDS[0],True,0),(IDS[1],False,0),(IDS[2],True,0),(IDS[3],False,0),(IDS[1],True,330),(IDS[0],True,0)]):
                    p=await neuf(); print("onglet prêt en",p,"s",flush=True)
                    if p is False: continue
                    if attente: await asyncio.sleep(attente)
                    if prep:
                        t=time.time(); await env({"prep":i})
                        while time.time()-t<40 and not await pret_sur(i): await asyncio.sleep(.2)
                        print("   préparée en",round(time.time()-t,1),"s, sans clic :",not await ev("recents.size"),flush=True)
                    await ordre(i,("PRÉPARÉE" if prep else "sans préparation")+(f", onglet caché depuis {attente} s" if attente else "")); await asyncio.sleep(4)
    finally:
        print(subprocess.run(["powershell","-NoProfile","-ExecutionPolicy","Bypass","-File",str(ICI/"fermer.ps1"),"-Profil",Path(prof).name],capture_output=True,text=True).stdout.strip()); await run.cleanup()
asyncio.run(main())
