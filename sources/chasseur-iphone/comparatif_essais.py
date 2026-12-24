"""Comparaison hors ligne, aucune connexion à une annonce réelle."""
import asyncio
import statistics
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from playwright.async_api import async_playwright

import autocop as ac
from tests_autocop import ARTICLE, Base, paiement

async def simuler(route):
    pages={"https://www.vinted.fr/items/42":ARTICLE,"https://www.vinted.fr/checkout?purchase_id=999":paiement()}
    if route.request.url in pages:
        await route.fulfill(content_type="text/html; charset=utf-8",body=pages[route.request.url])
    else:
        await route.abort()

async def essai(page,dossier,indice,auto):
    bot=NS(base=Base(Path(dossier)/f"{indice}.db"),bloque_jusqua=0)
    await page.goto("https://www.vinted.fr/items/42")
    await page.evaluate("()=>sessionStorage.clear()")
    achat=ac.Achat()
    achat.chrome=NS(page=page,reduire=AsyncMock())
    achat.auto=True
    titre="RAM DDR5 16 Go SO-DIMM"
    ev=NS(titre=titre,annonce_id=42,prix=40,total=42.5,port=4,etat="Bon état",exclue=False,douteuse=False,
        fiche=NS(titre=titre,prix=40,description="Fonctionne parfaitement",disponible=True,reserve=False))
    with patch("autobuy.prix_connu",return_value=40):
        debut=time.perf_counter()
        reponse=await achat.lancer(bot,42,auto,ev if auto else None)
        ms=(time.perf_counter()-debut)*1000
    assert ("Paiement demandé" if auto else "Aucun paiement") in reponse,reponse
    await page.wait_for_url("**/checkout?purchase_id=999")
    assert await page.evaluate("sessionStorage.acheter")=="oui"
    assert await page.evaluate("sessionStorage.payer")==("oui" if auto else None)
    return ms

async def main():
    with tempfile.TemporaryDirectory() as dossier:
        async with async_playwright() as pw:
            pages={}
            resultats={}
            for canal in ("chrome","msedge"):
                nav=await pw.chromium.launch(channel=canal,headless=True)
                c=await nav.new_context(offline=True,service_workers="block")
                await c.route("**/*",simuler)
                pages[canal]=await c.new_page()
            for i in range(11):
                for canal in list(pages)[::(-1 if i%2 else 1)]:
                    for auto in (False,True):
                        ms=await essai(pages[canal],dossier,f"{canal}-{i}-{auto}",auto)
                        if i:
                            resultats.setdefault((canal,"AUTOCOP" if auto else "AUTOBUY"),[]).append(ms)
            for cle,serie in resultats.items():
                print(*cle,len(serie),round(statistics.median(serie),1),round(min(serie),1),round(max(serie),1))
            for page in pages.values():
                await page.context.browser.close()

if __name__=="__main__":
    asyncio.run(main())

