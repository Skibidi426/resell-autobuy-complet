"""Offres écrites dans la messagerie. Aucun accès aux boutons d'achat."""

import asyncio
import logging
import re
import time
from contextlib import asynccontextmanager

import autocop
import nego_ia
import nego_x2 as x2
import vinted

log = logging.getLogger("chasseur")
FIL = re.compile(r"https://www\.vinted\.fr/inbox/\d+/?(?:\?[^#]*)?$")
CONTACT = re.compile(
    r"^(Poser une question|Contacter le vendeur|Envoyer un message|Demander au vendeur)$",
    re.IGNORECASE,
)
ENVOYER = re.compile(
    r"^(Envoyer|Envoyer un message|Envoyer le message)$", re.IGNORECASE
)


def actif(bot):
    return bot.base.interne("nego_x2_actif") == "1" and x2.disponible(bot)


async def verifier(bot, page):
    if not actif(bot) or await autocop.session(page) != "connecte":
        raise RuntimeError("Pause ou session non confirmée")


@asynccontextmanager
async def onglet(chrome):
    # Même session que le Chrome dédié, sans changer l'onglet d'achat.
    info = await chrome.cdp.send("Target.getTargetInfo", {"targetId": chrome.cible})
    contexte = info["targetInfo"]["browserContextId"]
    async with chrome.contexte.expect_page(timeout=8000) as evenement:
        cible = await chrome.cdp.send(
            "Target.createTarget",
            {"url": "about:blank", "browserContextId": contexte, "background": True},
        )
    try:
        page = await evenement.value
        session = await chrome.contexte.new_cdp_session(page)
        ident = (await session.send("Target.getTargetInfo"))["targetInfo"]["targetId"]
        await session.detach()
        if ident != cible["targetId"]:
            raise RuntimeError("Onglet inattendu")
        page.set_default_timeout(7000)
        yield page
    finally:
        await chrome.cdp.send("Target.closeTarget", {"targetId": cible["targetId"]})


async def lire_article(bot, page, identifiant):
    url = vinted.url_annonce(identifiant)
    if not actif(bot):
        raise RuntimeError("Pause")
    await page.goto(url, wait_until="domcontentloaded", timeout=18000)
    await verifier(bot, page)
    if not re.fullmatch(re.escape(url) + r"(?:-[^/?#]+)?/?(?:\?.*)?", page.url):
        return None
    fiche = vinted.lire_fiche(await page.content())
    return await asyncio.to_thread(x2.evaluer, bot.base, identifiant, fiche)


def zone(page):
    return page.locator(
        'textarea:visible,[contenteditable="true"][role="textbox"]:visible'
    )


async def fil(bot, page, n, ancien):
    if ancien:
        if not FIL.fullmatch(ancien):
            raise ValueError("Fil inconnu")
        await page.goto(ancien, wait_until="domcontentloaded", timeout=18000)
    else:
        await verifier(bot, page)
        bouton = page.get_by_role("button", name=CONTACT).or_(
            page.get_by_role("link", name=CONTACT)
        )
        await bouton.click()
    await page.wait_for_url(FIL, timeout=9000)
    await zone(page).wait_for(state="visible")
    await verifier(bot, page)
    if ancien and page.url.split("?")[0] != ancien:
        raise RuntimeError("Conversation inattendue")
    return page.url.split("?")[0]


async def historique(page, identifiant, url):
    if page.url.split("?")[0] != url:
        raise RuntimeError("Fil modifié")
    lien = page.locator(
        f'a[href="/items/{identifiant}"]:visible,a[href^="/items/{identifiant}-"]:visible,a[href^="https://www.vinted.fr/items/{identifiant}-"]:visible'
    )
    if not await lien.count():
        raise RuntimeError("Annonce non identifiable dans le fil")
    lignes = page.locator(
        '[data-testid="message-body"]:visible,[data-testid="message-text"]:visible,[data-testid="conversation-message--text"]:visible,[data-testid="message--text"]:visible,[data-testid="message-content"]:visible'
    )
    textes = [t.strip() for t in await lignes.all_inner_texts() if t.strip()]
    if not textes:
        # Ne jamais ouvrir à nouveau une discussion si la structure n'est pas reconnue.
        vide = page.get_by_text(
            re.compile(
                r"^(Aucun message|Commence la conversation|Envoie le premier message|Pose une question au vendeur)[.!]?$",
                re.IGNORECASE,
            )
        )
        if not await vide.count():
            raise RuntimeError("Historique non identifiable")
    return textes[-10:]


async def negocier(bot, page, n, etat, url):
    base = bot.base
    messages = await historique(page, n.id, url)
    dernier = etat["message"]
    if not dernier and messages:
        x2.modifier(base, n.id, "déjà contacté")
        return False
    if dernier and (messages.count(dernier) != 1 or messages[-1] == dernier):
        x2.modifier(base, n.id, "attente")
        return False
    maximum = min(n.maximum, etat["plafond"])
    minimum = (round(n.prix * 100) * 65 + 9999) // 10000
    port_initial = base.get("ram_port")
    donnees = {
        "article": n.titre[:180],
        "description": n.fiche.description[:800],
        "prix_affiche": n.prix,
        "maximum": maximum,
        "minimum": minimum,
        "suggestion": min(n.offre, maximum),
        "derniere_offre": etat["derniere"],
        "notre_message": dernier,
        "conversation": [t[:500] for t in messages],
    }
    if not actif(bot):
        return False
    choix = await asyncio.to_thread(nego_ia.decider, donnees)
    action, prix, texte = nego_ia.valider(
        choix, minimum, maximum, etat["derniere"], messages[-1] if messages else ""
    )
    if not actif(bot) or await historique(page, n.id, url) != messages:
        return False
    if action != "offre":
        statut = "à vérifier" if action == "attendre" else action
        x2.modifier(base, n.id, statut, derniere=prix or etat["derniere"])
        log.info("Négo x2 %s · %s · %s €", n.id, statut, prix)
        return False
    if " ".join(texte.split()).casefold() in {" ".join(m.split()).casefold() for m in messages}:
        x2.modifier(base, n.id, "à vérifier")  # déjà dans le fil, sans doute écrite à la main : jamais deux fois
        return False
    if etat["tour"] >= 3:
        x2.modifier(base, n.id, "fin")
        return False
    champ = zone(page)
    if await champ.evaluate("el => (el.value || el.innerText || '').trim()"):
        raise RuntimeError("Brouillon déjà présent")
    await verifier(bot, page)
    if await historique(page, n.id, url) != messages:
        return False
    await champ.fill(texte)
    bouton = page.get_by_role("button", name=ENVOYER)
    await bouton.click(trial=True)
    await verifier(bot, page)
    if (
        await historique(page, n.id, url) != messages
        or await champ.evaluate("el => el.value || el.innerText") != texte
    ):
        return False
    if not actif(bot) or x2.cout(prix, base.get("ram_port")) > min(
        x2.budget(base), (n.valeur + port_initial) / 2
    ):
        return False
    # Réservation atomique avant clic. Aucune répétition en cas de panne ou de livraison incertaine.
    with base.cnx() as db:
        if (
            db.execute(
                """UPDATE nego_x2 SET statut='envoi',fil=?,tour=tour+1,message=?,derniere=?,plafond=?
            WHERE id=? AND tour=? AND plafond=? AND statut IN ('ouverte','attente')""",
                (url, texte, prix, maximum, n.id, etat["tour"], etat["plafond"]),
            ).rowcount
            != 1
        ):
            return False
    if not actif(bot):
        x2.modifier(base, n.id, "pause avant envoi")
        return False
    await bouton.click(timeout=2500)
    await page.get_by_text(texte, exact=True).first.wait_for(state="visible")
    if (await historique(page, n.id, url))[-1:] == [texte]:
        x2.modifier(base, n.id, "attente")
    return True


async def passage(bot):
    if not bot.achat.ouvert:
        raise RuntimeError("Chrome du bot non connecte")
    if not actif(bot) or bot.achat.en_attente:
        return
    base = bot.base
    async with onglet(bot.achat.chrome) as page:
        attente = x2.suivant(base)
        for reprise in (True, False):
            identifiant = (
                attente if reprise else await asyncio.to_thread(x2.choisir, base)
            )
            if not identifiant or not actif(bot):
                continue
            if reprise:
                x2.modifier(base, identifiant, "attente")
            n = await lire_article(bot, page, identifiant)
            if not n:
                x2.modifier(base, identifiant, "hors cible")
                if not reprise:
                    with base.cnx() as db:
                        db.execute(
                            "INSERT OR IGNORE INTO nego_x2(id,statut,debut) VALUES (?,'hors cible',?)",
                            (identifiant, time.time()),
                        )
                continue
            if not reprise and not x2.reserver(base, n):
                with base.cnx() as db:
                    db.execute(
                        "INSERT OR IGNORE INTO nego_x2(id,statut,debut) VALUES (?,'vendeur connu',?)",
                        (identifiant, time.time()),
                    )
                return
            etat = x2.etat(base, identifiant)
            if etat["vendeur"] != n.fiche.vendeur.casefold():
                x2.modifier(base, identifiant, "vendeur différent")
                return
            url = await fil(bot, page, n, etat["fil"])
            if await negocier(bot, page, n, etat, url):
                return
