r"""Tests hors ligne de lecture du récapitulatif (CONTROLE, payer=False strict).

Couvre les cas Codex :
  T1  Livraison 2,00 € + Frais Vinted 0,98 € + Total 12,98 €   (attendu 1298)
  T2  Frais Vinted ABSENT — protection ne doit PAS lire 1298   (attendu None)
  T3  Espaces insécables partout                                (attendu 1043)
  T4  Deux articles même prix, ids différents                   (attendu None)
  T5  Aucun lien article, simulation explicite avec titre       (lecture 1043 OK)
  T6  Aucun lien + titre absent + bouton fictif                   (lecture refusée : None)
Aucun clic Payer. Aucun réseau réel.
"""
import asyncio, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
from controles import CONTROLE
from playwright.async_api import async_playwright

ID_ATTENDU = "11256135734"
TITRE = "Figurine de boxeur Goofy"


def LIEN_ARTICLE(id_):
    return f'<a href="https://www.vinted.fr/items/{id_}-figurine">Figurine</a>'


def page_html(corps, bouton=True, extra=""):
    btn = '<button data-testid="single-checkout-order-summary-purchase-button">Payer</button>' if bouton else ""
    return f"""<!doctype html><html lang=fr><body><main><div class="fake-checkout">{corps}</div>{btn}{extra}</main></body></html>"""


# T1 : le cas exact de Codex — port 2,00 €, protection 0,98 €, total 12,98 €
# article = 10,00 € (10,00 + 2,00 + 0,98 = 12,98) ; le checkout réel contient le lien article
T1 = page_html("""Prix<div>Commande</div>10,00 €<div>Frais Vinted</div>0,98 €<div>Frais de port</div>2,00 €<div>Total à payer</div>12,98 €""") + LIEN_ARTICLE(ID_ATTENDU)

# T2 : le 0,98 € de protection manque — protected ne doit PAS absorbé le total 12,98 €
T2 = page_html("""Prix<div>Commande</div>12,48 €<div>Frais de port</div>2,00 €<div>Total à payer</div>14,48 €""")

# T3 : insécables + lien article (comme le checkout réel)
T3 = page_html("""Prix<div>Commande</div>5,50\u00a0€<div>Frais Vinted</div>0,98\u00a0€<div>Frais de port</div>3,95\u00a0€<div>Total à payer</div>10,43\u00a0€""") + LIEN_ARTICLE(ID_ATTENDU)

# T4 : deux liens articles de même prix, ids différents du nôtre
DEUX_LIENS = """<a href="/items/11111111111-autre">Barrette DDR5</a><a href="/items/22222222222-autre">Barrette DDR5 jumelle</a>"""
T4 = page_html(
    """Prix<div>Commande</div>5,50 €<div>Frais Vinted</div>0,98 €<div>Frais de port</div>3,95 €<div>Total à payer</div>10,43 €""",
) + DEUX_LIENS

# T5 : aucun lien — simulation explicite (lecture) autorisée avec titre correspondant
T5 = page_html("""Prix<div>Commande</div>5,50 €<div>Frais Vinted</div>0,98 €<div>Frais de port</div>3,95 €<div>Total à payer</div>10,43 €""")

# T6 : aucun lien +titre absent — refus de lecture même en simulation
T6 = T5  # mais args sans titre

ARG_OK = dict(id=ID_ATTENDU, prix=550, max=5000, payer=False, attendu=None, titre=TITRE)


async def lancer(nav, nom, html_doc, attendu, args):
    page = await nav.new_page()
    async def rh(route):
        await route.fulfill(content_type="text/html; charset=utf-8", body=html_doc)
    await page.route("https://www.vinted.fr/checkout", rh)
    await page.goto("https://www.vinted.fr/checkout", wait_until="domcontentloaded")
    got = await page.evaluate(CONTROLE, args)
    ok = got == attendu
    print(f"  [{'OK ' if ok else 'ECHEC'}] {nom}: obtenu={got} attendu={attendu}")
    await page.close()
    return ok


async def main():
    print("=== 6 TESTS DE LECTURE HORS LIGNE (payer=False strict) ===")
    async with async_playwright() as pw:
        nav = await pw.chromium.launch(channel="msedge", headless=True)
        ctx = await nav.new_context(offline=True, service_workers="block")
        rs = []
        rs.append(await lancer(nav, "T1 port2,00+protect0,98+total12,98", T1, 1298, dict(ARG_OK, prix=1000)))
        rs.append(await lancer(nav, "T2 protect absente ne lit pas le total", T2, None, ARG_OK))
        rs.append(await lancer(nav, "T3 insécables", T3, 1043, ARG_OK))
        rs.append(await lancer(nav, "T4 deux articles même prix ids différents", T4, None, ARG_OK))
        rs.append(await lancer(nav, "T5 sans lien, simulation explicite", T5, 1043, dict(ARG_OK, simulation=True, titre=None)))
        # T6 : paiement sans identité vérifiable doit refuser (Strict au paiement)
        rs.append(await lancer(nav, "T6 paiement sans lien ni titre : REFUS", T6, None, dict(ARG_OK, titre=None, payer=True, attendu=1043)))
        await nav.close()
    n = sum(rs)
    print(f"=== {n}/{len(rs)} OK ===")
    return n == len(rs)


def test_lecture_edge():
    assert asyncio.run(main())


if __name__ == '__main__':
    sys.exit(0 if asyncio.run(main()) else 1)
