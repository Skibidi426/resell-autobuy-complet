"""Filtres privés pour les annonces importées. Aucun accès au moteur de commande."""
import re
import unicodedata
from decimal import Decimal
from pathlib import Path
import discord

from fichiers import ecrire_json, lire_json
from plateformes import canonical_leboncoin, est_url_leboncoin
from securite_discord import (
    REFUS_PROPRIETAIRE,
    cfg_pour_garde,
    est_proprietaire_discord,
    journal_refus_securite,
)

EXEMPLE = "iPhone 14 Pro parfait état sous 200 ou batterie à changer sous 180"
PRIX = re.compile(r"(.+?)\s*(?:en dessous de|moins de|sous|inferieur a|<)\s*(\d{1,6}(?:[.,]\d{1,2})?)\s*(?:€|euros?)?$")
ETAT = re.compile(r"\b(parfait etat|etat parfait|comme neuf|tres bon etat|bon etat|neuf|batterie (?:a changer|a remplacer|hs)|ecran (?:casse|fissure)|pour pieces|occasion|reconditionne)\b")
NONE = discord.AllowedMentions.none()


def norm(text):
    text = unicodedata.normalize("NFKD", str(text or "").lower())
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).split())


def mots(text):
    return " ".join(re.findall(r"[a-z0-9]+", norm(text)))


def analyser(text):
    if len(text)>200 or re.search(r"[@/:](?! )|https?|token|secret|cookie|[\w-]{25,}",text,re.I):
        raise ValueError("Saisis uniquement un produit, son état et ses prix.")
    produit = ""
    options = []
    for part in re.split(r"\s+ou\s+|\s*;\s*",norm(text)):
        m = PRIX.fullmatch(part)
        if not m:
            raise ValueError("Indique un prix strict pour chaque choix. Exemple · "+EXEMPLE)
        desc = m.group(1).strip()
        cents = int(Decimal(m.group(2).replace(",","."))*100)
        etat = ETAT.search(desc)
        if etat:
            prefix = mots(desc[:etat.start()])
            condition = mots(desc[etat.start():])
            if prefix:
                produit = prefix
        elif produit:
            condition = mots(desc)
        else:
            produit, condition = mots(desc), ""
        if not produit or not cents or len(options)>=5 or len(produit)>60:
            raise ValueError("Précise un modèle et un prix positif. Cinq variantes maximum.")
        options.append(dict(produit=produit, etat=condition, limite=cents))
    return options


def correspond(x, rules):
    prix = x.get("prix")
    if type(prix) is not int or prix<=0 or x.get("disponible") is False:
        return None
    titre = mots(x.get("titre"))
    contenu = " ".join([titre,mots(x.get("description")),mots(x.get("etat"))])
    if re.search(r"\b(coque|etui|verre trempe|protection ecran|piece detachee|compatible avec)\b",titre):
        return None
    for rule in rules:
        produit = rule["produit"]
        if not re.search(r"\b"+re.escape(produit)+r"\b(?! (?:max|plus|mini|pro|ultra)\b)",titre):
            continue
        etat = rule["etat"]
        if etat in ("parfait etat","etat parfait","comme neuf"):
            if re.search(r"\b(batterie (?:a changer|a remplacer|hs)|casse|fissure|pour pieces|en panne)\b",contenu):
                continue
            motif = r"(?:parfait etat|etat parfait|comme neuf)"
        elif etat in ("batterie a changer","batterie a remplacer","batterie hs"):
            motif = r"batterie (?:a changer|a remplacer|hs)"
        else:
            motif = re.escape(etat)
        if etat and (not re.search(r"\b"+motif+r"\b",contenu) or
                     re.search(r"\b(?:pas|sans|aucune|non|plus) (?:\w+ ){0,3}"+motif+r"\b",contenu)):
            continue
        if prix < rule["limite"]:
            return rule
    return None


def ligne(r):
    return f"{r['produit']} {r['etat']} < {r['limite']/100:.2f} €"


class Saisie(discord.ui.Modal, title="Mes alertes articles"):
    texte=discord.ui.TextInput(label="Modèle, état et prix par variante",placeholder=EXEMPLE,
                               style=discord.TextStyle.paragraph,max_length=200)
    def __init__(self, panel):
        super().__init__(timeout=240)
        self.panel=panel

    async def on_submit(self,i):
        if not self.panel.ok(i):
            journal_refus_securite(getattr(i.user, "id", None), "modal_articles")
            return await i.response.send_message(REFUS_PROPRIETAIRE,ephemeral=True)
        try:
            rules=analyser(self.texte.value)
        except ValueError as exc:
            return await i.response.send_message(str(exc),ephemeral=True)
        view=discord.ui.View(timeout=90)
        b=discord.ui.Button(label="Enregistrer les alertes",style=discord.ButtonStyle.success)
        async def save(j):
            await self.panel.change(j, rules)
            view.stop()
        b.callback=save
        view.add_item(b)
        await i.response.send_message("\n".join(map(ligne,rules))+"\nAlertes uniquement, sans achat.",view=view,ephemeral=True)


class Articles:
    def __init__(self, parent, channel, prive):
        self.parent,self.ch,self.prive=parent,channel,prive
        self.path=Path(parent.root)/"articles_autop.json"
        self.msg=None

    def ok(self,i):
        proprio = est_proprietaire_discord(
            getattr(getattr(i, "user", None), "id", None),
            cfg_pour_garde(getattr(self.parent, "cfg", None), self.parent.owner),
        )
        return proprio and i.channel_id==self.ch.id and self.prive(self.ch,self.parent.owner)

    def lire(self):
        if not self.path.exists():
            return []
        return lire_json(self.path)

    async def change(self,i,ajouts=(),retrait=None):
        if not self.ok(i):
            journal_refus_securite(getattr(i.user, "id", None), "articles_change")
            return await i.response.send_message(REFUS_PROPRIETAIRE,ephemeral=True)
        async with self.parent.lock:
            rules=self.lire()
            if retrait in rules:
                rules.remove(retrait)
            for r in ajouts:
                if r not in rules:
                    rules.append(r)
            if len(rules)>15 or len("\n".join(map(ligne,rules)))>1550:
                return await i.response.send_message("Retire une ancienne alerte avant d’en ajouter.",ephemeral=True)
            ecrire_json(self.path,rules)
            if retrait is None:
                await i.response.edit_message(content="Alertes enregistrées.",view=None)
            else:
                await i.response.defer()
            await self.afficher()

    async def ouvrir(self,i):
        if self.ok(i):
            return await i.response.send_modal(Saisie(self))
        journal_refus_securite(getattr(i.user, "id", None), "articles_ouvrir")
        await i.response.send_message(REFUS_PROPRIETAIRE,ephemeral=True)

    async def afficher(self):
        if not self.prive(self.ch,self.parent.owner):
            return
        view=discord.ui.View(timeout=None)
        btn=discord.ui.Button(label="Ajouter un article",custom_id="autop:add",style=discord.ButtonStyle.primary)
        btn.callback=self.ouvrir
        view.add_item(btn)
        text=["**Mes articles · alertes uniquement**","Prix de l’annonce hors frais. Aucun achat automatique.", "Exemple · "+EXEMPLE]
        for n,r in enumerate(self.lire(),1):
            text.append(f"{n}. {ligne(r)}")
            b=discord.ui.Button(label=f"Retirer {n}",custom_id=f"autop:del:{n}")
            b.callback=lambda i,rule=r:self.change(i,retrait=rule)
            view.add_item(b)
        body="\n".join(text)
        if self.msg:
            try:
                return await self.msg.edit(content=body,view=view,allowed_mentions=NONE)
            except discord.NotFound:
                self.msg=None
        self.msg=await self.ch.send(body,view=view,allowed_mentions=NONE)

    async def signaler(self,x):
        if not self.prive(self.ch,self.parent.owner):
            return
        r=correspond(x,self.lire())
        if not r:
            return
        url=x.get("url","")
        link=url if re.fullmatch(r"https://www\.vinted\.fr/items/\d+(?:-[\w-]+)?",url) else ""
        if est_url_leboncoin(url):
            try:
                link=canonical_leboncoin(url)
            except ValueError:
                link=""  # alerte envoyée quand même, sans lien
        await self.ch.send(f"**{x['prix']/100:.2f} €** · {ligne(r)}\n{link}",allowed_mentions=NONE)
        return True


async def installer_articles(parent,prive,guild):
    matches=[c for c in guild.text_channels if c.name=="autop"]
    if not matches and getattr(guild.me,"guild_permissions",None) and guild.me.guild_permissions.manage_channels:
        perms={guild.default_role:discord.PermissionOverwrite(view_channel=False),
               guild.me:discord.PermissionOverwrite(view_channel=True,send_messages=True,read_message_history=True)}
        matches=[await guild.create_text_channel("autop",overwrites=perms,reason="Alertes privées par article")]
    if len(matches)!=1 or not prive(matches[0],parent.owner):
        return None
    panel=Articles(parent,matches[0],prive)
    if panel.ch.permissions_for(guild.me).read_message_history:
        async for message in panel.ch.history(limit=100):
            if message.author.id==guild.me.id and message.content.startswith("**Mes articles ·"):
                panel.msg=message
                break
    await panel.afficher()
    return panel
