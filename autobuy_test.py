r"""AUTOBUY test complet — basé sur achat.py + controles.py + le vieille autocop.

Parcours : fiche -> contrôle -> clic Acheter -> checkout (tolérant aux délais ~75 s
et aux nouveaux onglets) -> total stable -> carte bancaire sélectionnée -> Payer.
Plafond dur 50 € livré. Aucune saisie de numéro de carte. 3DS = arrêt + alerte.
"""
import asyncio, json, re, sys, time
from pathlib import Path
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import edge_projet
import searcher
from achat import CONTROLE, RELAIS_OK, CARTE_VISIBLE, ALERTE_3DS
from controles import FICHE

URL_FICHE = "https://www.vinted.fr/items/11256135734-figura-de-goofy-boxeador"
CHECKOUT = re.compile(r"^https://www\.vinted\.fr/checkout(?:[/?#]|$)")
LOG = str(Path(__file__).resolve().parent / "autobuy-test.log")

def log(msg):
    ligne = time.strftime("%H:%M:%S ") + msg
    print(ligne, flush=True)
    with open(LOG, "a", encoding="utf8") as f:
        f.write(ligne + "\n")

async def trouver_checkout(ctx, page):
    """Toutes pages (même onglet ou nouveaux onglets) sur /checkout."""
    if CHECKOUT.match(page.url):
        return page
    for p in ctx.pages:
        if CHECKOUT.match(p.url):
            return p
    return None

async def main():
    cfg = searcher.config()
    cap = searcher.cents(cfg["plafond_euros"])
    relais_cfg = [x for x in cfg.get("point_relais", []) if x.strip()]
    log(f"Début AUTOBUY · plafond {cap/100:.2f} € · relais {relais_cfg}")

    pw, ctx, page = await edge_projet.ouvrir()
    try:
        # -- 1. session
        if not await edge_projet.session_connectee(page):
            log("Session non connectée : arrêt.")
            return
        log("Session Vinted OK")

        # -- 2. fiche : charger + contrôler via FICHE (moteur du projet)
        t0 = time.perf_counter()
        res = await page.goto(URL_FICHE, wait_until="domcontentloaded", timeout=30000)
        if not res or res.status != 200:
            log("Fiche inaccessible : arrêt."); return
        ident = URL_FICHE.rsplit("/", 1)[1].split("-")[0]
        fiche = None
        for _ in range(20):  # la fiche se stabilise (hydrate React)
            fiche = await page.evaluate(FICHE, ident)
            if fiche and fiche.get("connecte"):
                break
            await asyncio.sleep(0.5)
        if not fiche or not fiche.get("connecte"):
            log("Fiche illisible ou non connectée : arrêt."); return
        prix = searcher.cents(fiche["prix"])
        log(f"Fiche «{fiche['titre']}» {prix/100:.2f} € (+protégé {fiche['protege']} €) en {(time.perf_counter()-t0)*1000:.0f} ms")
        if prix > cap:
            log("Prix au-dessus du plafond : arrêt."); return

        # -- 3. clic Acheter (natif, centré)
        btn = page.locator('button[data-testid="item-buy-button"]')
        await btn.scroll_into_view_if_needed()
        await asyncio.sleep(1.5)
        t_clic = time.perf_counter()
        await btn.click(delay=110)
        log("Acheter cliqué")

        # -- 4. checkout : patience large, nouveaux onglets inclus
        page_co = None
        for i in range(120):
            await asyncio.sleep(1)
            page_co = await trouver_checkout(ctx, page)
            if page_co:
                log(f"Checkout ouvert à t+{i+1}s : {page_co.url[:90]}")
                break
            if i in (29, 59, 89):
                log(f"  t+{i+1}s: toujours en attente (Vinted prépare la commande)…")
        if not page_co:
            log("Checkout jamais ouvert en 120 s : arrêt (fenêtre laissée ouverte).")
            await asyncio.sleep(180); return
        delai_total = (time.perf_counter() - t_clic) * 1000
        log(f"Acheter -> checkout : {delai_total:.0f} ms")

        # -- 5. total stable via CONTROLE (moteur réel), sans payer
        args = dict(id=ident, prix=prix, max=cap, payer=False, attendu=None)
        total, prev = None, None
        for i in range(60):
            v = await page_co.evaluate(CONTROLE, args)
            if v:
                if v == prev:
                    total = v
                    break
                prev = v
            await asyncio.sleep(0.5)
        if not total:
            log("Récapitulatif jamais stable : arrêt sans paiement.")
            await asyncio.sleep(120); return
        log(f"Total stable : {total/100:.2f} € livré")
        if total > cap:
            log("Total > plafond : ARRÊT sans paiement.")
            await asyncio.sleep(120); return

        # -- 6. contrôles relais + carte
        if relais_cfg:
            ok_relais = await page_co.evaluate(RELAIS_OK, relais_cfg)
            log(f"Point relais dans la liste blanche : {ok_relais}")
            if not ok_relais:
                log("Relais non autorisé : ARRÊT sans paiement.")
                await asyncio.sleep(120); return
        carte_visible = await page_co.evaluate(CARTE_VISIBLE)
        log(f"Champ de saisie carte visible (à éviter) : {carte_visible}")

        # -- 7. LECTURE SEULE : moyen de paiement «carte bancaire»
        # Aucun clic : en simulation, le test ne modifie JAMAIS l'état du checkout.
        sel = await page_co.evaluate(r"""()=>{
          const vis=e=>e&&e.getClientRects().length&&e.checkVisibility({opacityProperty:true,visibilityProperty:true});
          const cand=[...document.querySelectorAll('[data-testid*="payment" i],label,[role=radio]')]
            .filter(e=>vis(e)&&/carte\s*bancaire|carte\s*de\s*paiement|credit\s*card/i.test(e.innerText||''));
          const c=cand[0];
          return c?{trouve:true,testid:c.dataset?c.dataset.testid:null,txt:(c.innerText||'').slice(0,40),
                    coche:c.getAttribute('aria-checked')||c.dataset.selected||'inconnu'}:{trouve:false};
        }""")
        if sel.get("trouve"):
            log(f"[LECTURE SEULE] Moyen «carte bancaire» repéré : {sel} — aucune sélection effectuée.")
        else:
            log("[LECTURE SEULE] Aucun sélecteur carte repéré — le moyen présélectionné par Vinted sera celui du checkout réel.")

        # -- 8. CONTRÔLE FINAL STRICT (payer=False partout : AUCUN clic du test)
        # L'identité de l'article est vérifiée par CONTROLE (liens /items/ ou titre).
        args_final = dict(id=ident, prix=prix, max=cap, payer=False, attendu=None, titre=fiche["titre"])
        verif = await page_co.evaluate(CONTROLE, args_final)
        if verif != total:
            log("Contrôle final divergent : ARRÊT sans paiement.")
            await asyncio.sleep(120); return
        log(f"Contrôle final OK ({total/100:.2f} €). SIMULATION : aucun clic Payer (voir Lancer-Autobuy.bat pour le réel).")
        # -- 9. observation 3DS (lecture seule) sans aucune action
        for i in range(30):
            await asyncio.sleep(1)
            try:
                if await page_co.evaluate(ALERTE_3DS):
                    log("🔐 Indice 3DS visible (lecture seule, aucune action).")
                    break
            except Exception:
                pass
        await asyncio.sleep(60)  # fenêtre laissée ouverte pour inspection
    finally:
        await edge_projet.fermer(pw, ctx)
        log("Navigateur fermé. Fin AUTOBUY.")

if __name__ == "__main__":
    asyncio.run(main())
