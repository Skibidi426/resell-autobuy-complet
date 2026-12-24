"""Connexion interactive isolée, sans scanner et sans autre client Discord."""
import asyncio
from discord_essais import Essai

async def main():
    essai=Essai("msedge")
    try:
        print(await essai.montrer(),flush=True)
        page=essai.chrome.page
        if page and not page.is_closed():
            await page.wait_for_event("close",timeout=0)
    finally:
        await essai.chrome.fermer()

if __name__=="__main__":
    asyncio.run(main())
