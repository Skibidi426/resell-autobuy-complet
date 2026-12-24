r"""Edge du projet : même binaire Edge, profil dédié persistant (fenêtre visible).

Restriction Edge 136+ : le débogage distant est refusé sur le profil par défaut.
Le profil dédié %LOCALAPPDATA%\Resell-Autobuy\Edge conserve la session Vinted
entre les lancements ; l'utilisateur la connecte une seule fois.
"""

import asyncio
import os
from pathlib import Path

from playwright.async_api import async_playwright

PROFIL = os.path.expandvars(r"%LOCALAPPDATA%\Resell-Autobuy" + "\\Edge")


async def ouvrir(headless=False):
    """Ouvre le Edge du projet et renvoie (playwright, contexte, page).

    La page est prête sur vinted.fr. La session Vinted précédente est conservée.
    """
    Path(PROFIL).mkdir(parents=True, exist_ok=True)
    pw = await async_playwright().start()
    ctx = await pw.chromium.launch_persistent_context(
        PROFIL,
        channel="msedge",
        headless=headless,
        locale="fr-FR",
        timezone_id="Europe/Paris",
        viewport=None,
        args=[
            "--no-first-run",
            "--no-default-browser-check",
            "--start-maximized",
            "--disable-blink-features=AutomationControlled",
        ],
    )
    page = ctx.pages[0] if ctx.pages else await ctx.new_page()
    await page.goto("https://www.vinted.fr/", wait_until="domcontentloaded", timeout=30000)
    return pw, ctx, page


CONNECTE = r"""() => {
 const visible=e=>e.getClientRects().length>0&&e.checkVisibility({visibilityProperty:true,opacityProperty:true});
 if([...document.querySelectorAll('input[type="password"]')].some(visible))return false;
 const deconnexion=[...document.querySelectorAll('header a,header button')]
   .some(e=>visible(e)&&/^(s\.?inscrire|se connecter|connexion|log ?in|sign ?up)$/i.test((e.innerText||'').trim()));
 if(deconnexion)return false;
 return [...document.querySelectorAll('header a[href],header [data-testid]')]
   .some(e=>visible(e)&&(
     /^\/(inbox|member\/\d+|settings|wallet|notifications|items\/new)/.test(e.getAttribute('href')||'')||
     /user-menu|profile|avatar|inbox|notifications/i.test(e.dataset.testid||'')));
}"""


async def session_connectee(page):
    try:
        return await page.evaluate(CONNECTE)
    except Exception:
        return False


async def fermer(pw, ctx):
    try:
        await ctx.close()
    finally:
        await pw.stop()


if __name__ == "__main__":
    # Test rapide : ouvre le Edge du projet, affiche l'état de session, referme après Entrée.
    async def main():
        pw, ctx, page = await ouvrir()
        print("Edge du projet ouvert sur vinted.fr.")
        print("Session Vinted connectée :", await session_connectee(page))
        await asyncio.to_thread(input, "Entrée pour fermer… ")
        await fermer(pw, ctx)

    asyncio.run(main())
