"""Deux actions propriétaires. Aucun paiement depuis une alerte non admissible."""

import asyncio
import logging
import re
import time
import unicodedata
from datetime import date
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

import discord
from discord import app_commands

import ram
import vinted
from chrome_local import Chrome
from lecture_vinted import OBSERVER, chemin_valide, lien
from moteur import NOTE_REPUBLIEE

log = logging.getLogger("chasseur")
MAX_MANUEL = 10000
MAX_AUTO = 4999
AVIS_MIN, NOTE_MIN = 3, 4.5  # paiement sans confirmation seulement
ETATS = {
    "bon état",
    "très bon état",
    "neuf avec étiquette",
    "neuf sans étiquette",
    "neuf",
}


def centimes(nombre):
    try:
        n = Decimal(str(nombre)) * 100
        return (
            int(n)
            if n.is_finite() and 0 < n <= 100000000 and n == n.to_integral_value()
            else 0
        )
    except (InvalidOperation, ValueError):
        return 0


# Payer sans confirmation demande une annonce entièrement comprise. Une liste de mots interdits laissait passer 20 pièges
# inventés sur 27 (« chauffe énormément », « autocollants »...) : ici c'est l'inverse, un seul mot inconnu renvoie au bouton.
# Un refus à tort coûte un clic, une erreur coûte 50 €. Textes comparés en minuscules et sans accents.
TOURNURES = re.compile(  # elles contiennent « pas », « plus » ou « boîte » sans rien dire de mauvais
    r"n'hesite[rz]? pas|(?:je |j')?(?:ne |n')(?:m'en |me |l'|les? |la |en )?(?:sert|sers|utilise|ai) plus(?: besoin| l'utilite| l'usage)?"
    r"|(?:sans |aucune? |pas de )(?:rayures?|problemes?|soucis?|erreurs?)|jamais (?:servie?s?|utilisee?s?|deballee?s?|ouverte?s?|montee?s?)"
    r"|prix (?:ferme|fixe)|(?:dans|avec) (?:sa |leur |la )?boite(?: d'origine)?|plus (?:grand|gros|rapide|recent)e?s?|100 ?%|(?:bien|envoi|colis) proteges?"
)
MOTS = frozenset("""
a achat achete achetee achetees achetes ai an ans apres au aussi aux avec barrette barrettes bien blanc blanche blanches blancs bon bonjour bonne
capacite car ce ces cet cette changement cl config configuration cordialement d dans de depuis des dimm dispo disponible disponibles du elle elles en
encore ensemble envoi envoie envoye envoyee envoyees est et etat etre excellent excellente expedition expo facture fixe fixes fonctionne fonctionnel
fonctionnelle fonctionnelles fonctionnels fonctionnement fonctionnent fournie frequence gamer gamers gaming garantie gb go grise grises gris h heures
hz il ils impeccable impeccables j je jour jours jusqu kit l la latence le les ma main marche marchent marque me memoire memoires memtest merci mes message
mhz mise modele module modules mois mon montee montees mt n neuf neuve neuves neufs nickel nickels noir noire noires noirs nouveau nouvelle o octets
operationnel operationnelle operationnelles ordi ordinateur ordinateurs parfait parfaite parfaitement parfaites parfaits passage pc pcs poser
portable portables pour pro propre provenant questions qui ram rams rapide rapidement recent recente reference remplace
remplacee remplacees remplacement rgb s semaine semaines sodimm so soigne soignee soigneux sont sous stick sticks suite super sur
t tb teste testee testees testes total toute toutes tout tres udimm un une upgrade utilise utilisee utilisees vend vendre vendu vendue vendues vends vente
vitesse vos votre vous x xmp y
adata aegis aorus apacer asus beast biwin black blade corsair crucial cudimm dell delta dominator elite flare force fury g gskill hp hynix hyperx impact
kingston klevv lancer lenovo lexar lpx micron msi neo netac patriot platinum pny predator redline renegade ripjaws samsung silver skill sk teamgroup team
titanium trident value vengeance venom viper vulcan white xpg z
""".split())
PIEGES = re.compile(  # des mots connus qui, ensemble, veulent dire autre chose
    r"\bvendue?s?\s*(?:[,.!;)]|$)|\b(?:est|sont|ete) vendue?s?\b|\bvendue?s? (?:a|pour|en)\b|\bpour (?:un |une |1 )barrette|\ben l'etat|\bmain propre\b"
    r"|\b(?:a|ont) (?:\w+ )?(?:fonctionne|marche)\b|\b(?:fonctionne|marche)(?:nt)? (?:\w+ )?\d+ ?(?:h|heures?|jours?|semaines?|mois|ans?)\b"  # « a fonctionné », « fonctionne 2 h »
    r"|\bsur (?:les? |des |une? |un total de )*\d|\b(?:l'une?|une? (?:des|de|sur)|\d (?:des|de ces))\b|\b(?:une|un|1) (?:fonctionne|marche|est|operationnel)|\bpour (?:les? |la |ma |mes |vos |votre )?(?:ram|rams|memoires?|barrettes|sticks|modules)\b", re.M
)
# Les seuls nombres compris. Tout autre chiffre (« 1 sur 2 », « 90 les 2 ») renvoie au bouton.
NOMBRES = re.compile(
    r"\b(?:ddr ?-? ?5(?: ?-? ?[4-9]\d00)?|pc5(?:-?\d{4,5}\w{0,2}(?:-\w{2,4}){0,3})?|z5|[12]rx\d{1,2}|cl? ?-?\d{2}(?:-\d{2,3}){0,3}|\d{2}(?:-\d{2,3}){2,3}"
    r"|\d ?[x×*] ?\d{1,2}(?: ?(?:go|gb|g))?|\d{1,2} ?(?:go|gb|g)(?: ?[x×*] ?\d)?|[x×*] ?[24]|[24] (?:barrettes|modules|sticks)|(?:kit|lot) (?:de )?[24]"
    r"|[4-9]\d00(?: ?(?:mhz|mt))?|20[12]\d|(?:\d{2} ?[/-] ?)?\d{1,3} ?(?:h|heures?|jours?|semaines?|mois|ans?|passages?)|(?=[a-z]*\d)(?=\d*[a-z])[a-z0-9]{9,})\b"
)
# « Un PC neuf », « achetée neuve », « mon PC fonctionne » ne disent rien de l'état de la mémoire.
AUTRE_PREUVE = re.compile(
    r"\b(?:pc|ordi|ordinateur|portable|config|configuration)s? (?:\w+ )?(?:neu(?:f|ve)s?|fonctionne|marche|nickel|impeccable|operationnel)\b"
    r"|\bachete(?:e|s|es)? (?:\w+ ){0,3}neu(?:f|ve)s?\b"
)
PREUVE = re.compile(r"\bfonctionne|\bmarche(?:nt)?\b|\btestee?s?\b|operationnel|\bnickels?\b|parfait etat|\bimpeccable|\bneu(?:f|ve)s?\b")


def doute(titre, description, etat=""):
    """Ce qui empêche un paiement sans confirmation, ou « » si toute l'annonce est comprise."""
    t = ram.normaliser(f"{titre}\n{description}")
    if m := re.search(r"\bach[eè]te\b", unicodedata.normalize("NFC", t)):  # « j'achète », à ne pas confondre avec « acheté »
        return m.group()
    t = "".join(c for c in unicodedata.normalize("NFD", t) if not unicodedata.combining(c))
    preuve = PREUVE.search(AUTRE_PREUVE.sub(" ", t))
    t = TOURNURES.sub(" ", t)
    if m := PIEGES.search(t) or re.search(r"[^\w\s.,;:!()/'\"+*×&|•·°-]", t):
        return m.group().strip()
    for mot in re.findall(r"\w+", NOMBRES.sub(" ", t)):
        if mot not in MOTS:
            return mot
    if not preuve and not str(etat).strip().lower().startswith("neuf"):
        return "rien ne dit qu’elle fonctionne"
    return ""


# « 2x16 Go », « 16 Go x2 », « 2 barrettes de 16 Go », « 16+16 Go » : là, la taille d'une barrette ne fait que décrire le kit
TAILLE_DU_KIT = re.compile(
    r"\d+ ?[x×*] ?\d+ ?(?:g[ob]?)?\b|\d+ ?g[ob]? ?[x×*] ?\d+\b|\b(?:barrettes|modules|sticks) (?:\w+ )?de \d+ ?g[ob]?\b"
    r"|\d+ ?(?:g[ob]?)? ?\+ ?\d+ ?g[ob]?\b|\d+ ?g[ob]? (?:par|la|chaque) (?:barrette|module|stick)\b|\d+ ?g[ob]? chacune?\b"
)


def conforme(titre, description, etat):
    if not titre or not description or str(etat).strip().lower() not in ETATS:
        return False
    texte = ram.normaliser(titre + " " + description)
    if not re.search(r"\bddr\s*-?\s*5\b", texte) or re.search(
        r"\b(?:gddr|lpddr|ddr\s*-?\s*[1-4]|pc[1-4]|hs\b|cass[eé]|d[eé]fect|panne|d[eé]faut|non test|untested|broken|faulty|bo[iî]te vide|emballage seul|pour pi[eè]ces|recherche\b|vendu[e]? s[eé]par[eé]ment|sans ram|sauf|incomplet|r[eé]serv[eé])",
        texte,
    ):
        return False
    if ram.pas_de_la_ram(titre, description) or doute(titre, description, etat):
        return False
    d = ram.diagnostiquer_ram(texte)
    r = ram.lire_ram(titre, description)
    if (
        d.risques
        or d.arnaques
        or d.prix_unitaire
        or r.capacite_douteuse
        or r.type_deduit
        or r.ecc
    ):
        return False
    if (
        r.type != 5
        or r.total not in (16, 32)
        or r.nb not in (1, 2, 4)
        or r.format not in ("fixe", "portable")
    ):
        return False
    if r.format_deduit or ram.PORTABLE.search(texte) and ram.FIXE.search(texte):
        return False
    # « Une barrette fonctionne » dans un kit de deux
    if r.nb > 1 and re.search(r"\b(?:une|un|1) (?:barrette|module|stick)\b", texte):
        return False
    # « Je vends 16 Go du kit » : la taille d'une barrette, écrite seule, peut être tout ce qui est vendu
    if r.nb > 1 and re.search(rf"\b{r.unite} ?g[ob]?\b", TAILLE_DU_KIT.sub(" ", texte)):
        return False
    # « 4 barrettes de 16 Go » dans une annonce de deux
    nombres = re.findall(
        r"\b(\d+) (?:barrettes?|modules?|sticks?)\b|\b(?:kit|lot) (?:de )?(\d)\b(?! ?(?:go|gb|g|x|×|\*))|(?<!r)[x×*] ?([24])\b(?! ?(?:go|gb|g)\b)",
        texte,
    )
    if any(int(n) != r.nb for x in nombres for n in x if n):
        return False
    # Une annonce où deux quantités incompatibles apparaissent reste manuelle.
    tailles = {int(x) for x in re.findall(r"(?<!\d)(\d{1,3})\s*g[ob]\b", texte)}
    kits = re.findall(r"\b(\d+)\s*[x×*]\s*(\d+)", texte)
    return (
        bool(tailles)
        and tailles <= {r.total, r.unite}
        and all(int(n) * int(t) == r.total for n, t in kits)
    )


def admissible(ev):
    f = getattr(ev, "fiche", None)
    if not f or not f.disponible or f.reserve or ev.exclue or ev.douteuse:
        return False
    # À ce prix, la bonne affaire et l'arnaque se ressemblent : il faut un vendeur avec des avis lisibles et bons
    if not f.avis or f.avis < AVIS_MIN or not f.note or f.note < NOTE_MIN or NOTE_REPUBLIEE in ev.notes:
        return False
    prix = centimes(ev.prix)
    if not prix or prix != centimes(f.prix) or prix > MAX_AUTO:
        return False
    if (
        not prix <= centimes(ev.total) <= MAX_AUTO
        or centimes(ev.total) + centimes(ev.port) > MAX_AUTO
    ):
        return False
    # Le vendeur a pu changer le titre depuis l'alerte : les deux doivent décrire la même mémoire.
    vue, lue = (ram.lire_ram(t, f.description) for t in (ev.titre, f.titre))
    if any(getattr(vue, k) != getattr(lue, k) for k in ("type", "total", "nb", "unite", "format")):
        return False
    return conforme(ev.titre, f.description, ev.etat) and conforme(
        f.titre, f.description, ev.etat
    )


def en_pause(bot):
    """Vinted a bloqué la session, ou tu as demandé le calme : relu avant chaque clic qui engage."""
    return (
        vinted.session_bloquee.is_set()
        or bot.bloque_jusqua > time.time()
        or bool(bot.base.calme_jusqua())
    )


def verrou_paiement(base, numero, montant, auto, prendre=False):
    """Réserver durablement AVANT le clic final. Même une issue incertaine interdit un renvoi."""
    with base.cnx() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS autocop_ordres(
            article INTEGER PRIMARY KEY, jour TEXT NOT NULL, montant INTEGER NOT NULL,
            automatique INTEGER NOT NULL, horodatage REAL NOT NULL)""")
        db.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS cop_jour ON autocop_ordres(jour) WHERE automatique=1"
        )
        jour = date.today().isoformat()
        if db.execute(
            "SELECT 1 FROM autocop_ordres WHERE article=?", (numero,)
        ).fetchone():
            return False
        if (
            auto
            and db.execute(
                "SELECT 1 FROM autocop_ordres WHERE automatique=1 AND jour=?", (jour,)
            ).fetchone()
        ):
            return False
        if auto:
            depense = db.execute(
                "SELECT COALESCE(SUM(montant),0) FROM autocop_ordres WHERE automatique=1"
            ).fetchone()[0]
            if depense >= 10000 or (type(montant) is int and depense + montant > 10000):
                return False
        if prendre:
            if type(montant) is not int or not 0 < montant <= (
                MAX_AUTO if auto else MAX_MANUEL
            ):
                return False
            db.execute(
                "INSERT INTO autocop_ordres VALUES(?,?,?,?,?)",
                (numero, jour, montant, int(auto), time.time()),
            )
    return True


# Toutes les lectures sont limitées à la fiche. Pas de saisie de coordonnées bancaires.
SESSION = r"""() => {
 if ((document.body?.innerText || "").trim().slice(0,250).includes("Ta session a été bloquée")) return "bloque";
 if (location.origin !== "https://www.vinted.fr") return "autre";
 const visible=e=>e.getClientRects().length>0 && e.checkVisibility({visibilityProperty:true,opacityProperty:true});
 const existe=q=>[...document.querySelectorAll(q)].some(visible);
 if (existe('iframe[src*="captcha-delivery"],iframe[src*="captcha/"],[data-testid="captcha"]')) return "verification";
 if (existe('[data-testid="header--login-button"],header a[href*="/member/signup"],header a[href*="/member/login"],input[type="password"]')) return "deconnecte";
 const entete=[...document.querySelectorAll('header,[role=banner]')].filter(visible);
 for(const h of entete){
  if([...h.querySelectorAll('a,button')].some(e=>visible(e)&&/^(s.inscrire|se connecter|connexion|log in|sign up)/i.test(e.innerText.trim())))return "deconnecte";
  if([...h.querySelectorAll('a[href]')].some(e=>visible(e)&&e.origin===location.origin&&/^\/(inbox|member\/\d+|settings|wallet|notifications)(?:[/-]|$)/.test(e.pathname)))return "connecte";
  if([...h.querySelectorAll('[data-testid]')].some(e=>visible(e)&&/^(?:header[-_]+)?(?:user-menu|profile|profile-menu|user-avatar|avatar|inbox|messages|notifications|account-menu)(?:[-_]+(?:button|icon|link|dropdown|toggle|id))*$/i.test(e.dataset.testid)))return "connecte";
 }
 return "inconnu";
}"""

ETATS_SESSION = {
    "bloque":"Session temporairement bloquée par Vinted. Requêtes suspendues jusqu’au redémarrage du bot.",
    "ferme": "Fenêtre du bot fermée. Lance /autocop connexion.",
    "deconnecte": "Vinted affiche la connexion. Utilise Alt+Tab et connecte-toi dans la fenêtre Edge dédiée du bot.",
    "verification": "Vinted demande une vérification dans Edge. Termine-la toi-même.",
    "autre": "Ouvre www.vinted.fr dans la fenêtre Edge du bot.",
    "inconnu": "Profil non confirmé. Reviens à l’accueil Vinted dans la fenêtre Edge du bot puis lance /autocop etat.",
    "connecte": "Profil Vinted détecté dans la fenêtre Edge du bot.",
}


async def session(page):
    if vinted.session_bloquee.is_set():
        return "bloque"
    if page is None or page.is_closed():
        return "ferme"
    try:
        async with asyncio.timeout(3):
            for i in range(6):
                etat = await page.evaluate(SESSION)
                if etat=="bloque":
                    vinted.session_bloquee.set()
                if etat != "inconnu":
                    return etat
                if i < 5:
                    await asyncio.sleep(0.2)
    except Exception:
        return "inconnu"
    return "inconnu"


FICHE = r"""id => {
 const titre=document.querySelector('h1')?.innerText.trim();
 const produits = [...document.querySelectorAll('script[type="application/ld+json"]')]
   .map(e=>{try{return JSON.parse(e.textContent)}catch{return null}}).filter(x=>x?.['@type']==='Product' && String(x.name).trim()===titre);
 if(produits.length!==1||!titre) return null;
 const x=produits[0], offre=Array.isArray(x.offers)&&x.offers.length===1?x.offers[0]:x.offers;
 if(offre?.priceCurrency!=='EUR'||!/(^|\/)InStock$/.test(offre.availability)) return null;
 const etat = document.querySelector('[data-testid="item-status"],[data-testid="item-attributes-status"]')?.innerText
    || document.querySelector('[itemprop="itemCondition"]')?.innerText || "";
 const etats = etat.split('\n').map(s=>s.trim())
   .filter(s=>/^(?:Bon état|Très bon état|Neuf avec étiquette|Neuf sans étiquette)$/i.test(s));
 const montants=document.querySelector('[data-testid="item-sidebar-price-container"]')?.innerText?.split('\n').map(l=>l.trim()).filter(Boolean) || [];
 const prix=montants[0]?.match(/^(\d+(?:[,.]\d{1,2})?)\s*€$/);
 const protege=montants[1]?.match(/^(\d+(?:[,.]\d{1,2})?)\s*€$/);
 const connecte=(__SESSION__)()==="connecte";
 return {titre:x.name,description:x.description,prix:offre.price,protege:protege?.[1].replace(",","."),affiche:prix?.[1].replace(',','.'),
         etat:etats.length===1?etats[0]:etat.trim(),connecte};
}""".replace("__SESSION__", SESSION)

# Ni bouton générique, ni texte du vendeur. Les trois contrôles sont refaits juste avant le clic.
ACHETER = (
    """arg => {
  const {id,fiche}=arg;
  const verifier="""
    + OBSERVER
    + """;
  const lire="""
    + FICHE
    + """;
  if(!fiche.connecte || verifier(id)!=="pret" || JSON.stringify(lire(id))!==JSON.stringify(fiche)) return false;
  const boutons=document.querySelectorAll('[data-testid="item-buy-button"]');
  if(boutons.length!==1) return false;
  boutons[0].click();
  return true;
}"""
)

# Uniquement sur checkout. Pas de clic si une donnée manque, est en double ou change.
CONTROLE = r"""({id,prix,max,attendu,payer})=>{
 if(location.origin!=="https://www.vinted.fr" || !/^\/checkout(?:\/|$)/.test(location.pathname))return null;
 const visible=e=>e&&e.getClientRects().length&&e.checkVisibility({opacityProperty:true,visibilityProperty:true});
 const unique=sel=>{const es=[...document.querySelectorAll(sel)].filter(visible);return es.length===1?es[0]:null};
 const zone=unique('[data-testid="checkout-summary"],[data-testid="order-summary"],[data-testid="checkout-order-summary"]');
 if(!zone||document.querySelector('[aria-busy="true"],[role="alertdialog"],iframe[src*="challenge"]'))return null;
 const articles=[...new Set([...document.querySelectorAll('main a[href*="/items/"],[data-testid*="checkout"] a[href*="/items/"]')]
  .filter(visible).map(a=>{const u=new URL(a.href);return u.origin===location.origin?u.pathname.match(/^\/items\/(\d+)(?:-|\/|$)/)?.[1]:null}))];
 if(articles.length!==1||articles[0]!==id)return null;
 const somme=s=>{
  const m=s.trim().match(/^(\d{1,4})(?:[,.](\d{2}))?\s*€$/);
  return m?Number(m[1])*100+Number(m[2]||0):null
 };
 const lignes=zone.innerText.split('\n').map(s=>s.trim()).filter(Boolean);
 function lire(label){
   let valeurs=[];
   for(let i=0;i<lignes.length;i++){
     const m=lignes[i].match(label);
     if(m)valeurs.push(somme(lignes[i].slice(m[0].length).trim()||lignes[i+1]||''));
   }
   return valeurs.length===1?valeurs[0]:null;
 }
 const total=lire(/^Total(?: à payer| de la commande)?\s*:?\s*(?=\d|$)/i);
 const article=lire(/^(?:Article|Prix de l.article|Sous-total|Commande)\s*:?\s*(?=\d|$)/i);
 const port=lire(/^(?:Livraison|Frais de port|Frais d.envoi|Frais de livraison)\s*:?\s*(?=\d|$)/i);
 const protection=lire(/^(?:Frais de protection acheteurs?|Protection acheteurs?|Frais Vinted)\s*:?\s*(?=\d|$)/i);
 if(article!==prix||port===null||protection===null||!total||total>max||total!==article+port+protection)return null;
 const b=unique('button[data-testid="checkout-submit-button"],button[data-testid="checkout-pay-button"],button[data-testid="payment-submit-button"],button[data-testid="pay-button"]');
 if(!b||b.matches(':disabled,[aria-disabled="true"]')||b.closest('[inert]'))return null;
 const m=b.innerText.trim().match(/^(?:Payer(?: maintenant)?|Acheter(?: maintenant)?|Confirmer et payer|Valider et payer)(?:\s+(\d{1,4}(?:[.,]\d{2})?\s*€))?$/i);
 if(!m||(m[1]&&somme(m[1])!==total))return null;
 if(payer){
  if(attendu!==total||window.__resellEnvoye)return null;
  window.__resellEnvoye=true;
  b.click();
 }
 return total;
}"""


# Seul un booléen sort du navigateur. Aucun champ bancaire ni code lu.
ALERTE_3DS = r"""() => {
 const t = (document.body?.innerText || '').normalize('NFD').replace(/[\u0300-\u036f]/g,'').replace(/\s+/g,' ');
 return /(?:validez|confirmez|autorisez|approuvez|authentifiez|valider|confirmer|approve|confirm|authorize).{0,110}(?:application bancaire|votre banque|appli bancaire|banking app|bank app)|(?:ouvrez|ouvrez votre|open).{0,50}(?:application bancaire|appli bancaire|application de votre banque|banking app)|(?:3[- ]?d[- ]?secure|authentification forte|authentification bancaire).{0,50}(?:requise?|necessaire|en cours|required|challenge)|(?:saisissez|entrez|enter).{0,35}(?:code de securite|code de verification|one.time password|code recu par sms)/i.test(t)
 || [...document.querySelectorAll('iframe')].some(f=> f.getClientRects().length && /3[- ]?d[- ]?s(?:ecure)?|acs[-_ ]?challenge/i.test(f.title+' '+f.name));
}"""


async def alerte_banque(bot, page, numero, total, delai=120):
    try:
        async with asyncio.timeout(delai):
            while not page.is_closed():
                pages = [page]
                for autre in page.context.pages:
                    if autre != page and await autre.opener() == page:
                        pages.append(autre)
                for onglet in pages:
                    for cadre in onglet.frames:
                        try:
                            if cadre != onglet.main_frame and not await (await cadre.frame_element()).is_visible():
                                continue
                            if not await cadre.evaluate(ALERTE_3DS):
                                continue
                        except Exception:
                            continue  # Redirection ou cadre détaché
                        break
                    else:
                        continue
                    break
                else:
                    await asyncio.sleep(0.5)
                    continue
                break
            else:
                return
    except TimeoutError:
        return
    except Exception as exc:
        log.warning("Suivi 3DS interrompu id=%d (%s)", numero, type(exc).__name__)
        return
    try:
        async with asyncio.timeout(10):
            if await bot.mp_proprietaire(
                f"🔐 **AUTOCOP · Validation bancaire possible** — annonce {numero}, "
                f"{total / 100:.2f} €. Vérifie Edge (Alt+Tab) et ouvre directement "
                "ton application bancaire. Vérifie le montant et le bénéficiaire avant "
                "de valider. Ne communique aucun code. Aucun nouvel essai automatique."
            ):
                return
    except Exception:
        pass
    log.warning("Alerte 3DS privée non remise id=%d", numero)


class Achat:
    def __init__(self):
        self.suivi_banque = None
        self.chrome = Chrome(canal="msedge")
        self.verrou = asyncio.Lock()
        self.auto = False
        self.tache = None
        self.anticipation = None
        self.dernier_lien = None
        self.derniers = {}
        self.en_attente = None

    @property
    def ouvert(self):
        return bool(self.chrome.page and not self.chrome.page.is_closed())

    async def fermer(self):
        self.auto = False
        if self.suivi_banque and not self.suivi_banque.done():
            self.suivi_banque.cancel()
            await asyncio.gather(self.suivi_banque, return_exceptions=True)
        await self.chrome.fermer()

    async def demarrer(self, bot):
        try:
            await self.connexion(bot)
            if not self.ouvert:
                log.warning("Edge achats indisponible")
                return
            precedent = None
            while self.ouvert and not self.verrou.locked():
                statut = await session(self.chrome.page)
                if statut != precedent:
                    log.info("Edge achats session=%s regle_ddr5=%s", statut, self.auto)
                    precedent = statut
                if statut in ("connecte", "bloque", "ferme"):
                    return
                await asyncio.sleep(5)
        except Exception as e:
            log.warning(
                "Edge AUTOBUY indisponible (%s). Utilise /autocop connexion",
                type(e).__name__,
            )
            await self.fermer()

    async def surveiller_blocage(self, page):
        try:
            if await page.evaluate("""() => (document.body?.innerText||"").trim().slice(0,250).includes("Ta session a été bloquée")"""):
                self.auto=False
                vinted.session_bloquee.set()
                log.warning("Blocage explicite de la session Vinted, requêtes suspendues jusqu’au redémarrage")
        except Exception:
            pass  # page fermée ou remplacée pendant le chargement

    async def connexion(self, bot):
        if vinted.session_bloquee.is_set():
            return ETATS_SESSION["bloque"]
        async with self.verrou:
            if self.ouvert:
                statut = await session(self.chrome.page)
                return ETATS_SESSION[statut] + " Si Google refuse la connexion, utilise Continuer avec e-mail sur Vinted, puis Mot de passe oublié si nécessaire."
            page = await self.chrome.ouvrir(
                "<title>Vinted · Connexion</title>Connexion à Vinted"
            )
            page.on("domcontentloaded", self.surveiller_blocage)
            await bot.lecture.fermer()
            await page.goto(
                "https://www.vinted.fr/", wait_until="commit", timeout=15000
            )
            self.en_attente = None
            self.auto = bot.base.interne("autocop_pause") != "1"
            return (
                "**Alt+Tab → Edge**. Sur Vinted choisis Continuer avec e-mail. Vérifie /autocop etat. AUTOCOP DDR5 "
                "peut payer sans confirmation si actif. /autocop pause coupe les achats sans clic."
            )

    def anticiper(self, bot, numero, url):
        if hasattr(bot, "_controle_plafond"):
            return
        if vinted.session_bloquee.is_set():
            return
        if (
            not self.ouvert
            or self.verrou.locked()
            or self.en_attente
            or not url
            or not bot.base.get("autobuy_prepare")
            or bot.bloque_jusqua > time.time()
            or self.dernier_lien == numero
            or not chemin_valide(urlsplit(url).path, numero)
        ):
            return
        if self.anticipation and not self.anticipation.done():
            return
        self.dernier_lien = numero
        self.anticipation = asyncio.create_task(self._anticiper(urlsplit(url).path))

    async def _anticiper(self, chemin):
        try:
            async with asyncio.timeout(2):
                await self.chrome.page.evaluate(
                    """path=>{
                    if (location.origin!=="https://www.vinted.fr" ||
                        !(location.pathname==="/" || location.pathname.startsWith("/items/"))) return;
                    if (typeof window.next?.router?.prefetch==="function") window.next.router.prefetch(path);
                }""",
                    chemin,
                )
        except Exception:
            pass  # optimisation facultative, la navigation normale reste possible

    def alerte(self, bot, ev):
        if not self.ouvert or not self.auto or self.verrou.locked() or vinted.session_bloquee.is_set():
            return
        if self.tache and not self.tache.done():
            return
        if admissible(ev):
            self.tache = asyncio.create_task(self.traiter_alerte(bot, ev))

    async def traiter_alerte(self, bot, ev):
        try:
            resultat = await self.lancer(bot, ev.annonce_id, True, ev)
            log.info("AUTOCOP DDR5 id=%s %s", ev.annonce_id, resultat)
        except Exception as e:
            log.warning("AUTOCOP DDR5 id=%s arrêt %s", ev.annonce_id, type(e).__name__)

    async def lancer(self, bot, numero, payer, ev=None, *, controle_seul=False):
        from autobuy import prix_connu

        auto = ev is not None
        if vinted.session_bloquee.is_set():
            return ETATS_SESSION["bloque"]
        if type(numero) is not int or not 0 < numero < 2**53:
            return "Numéro d’annonce incorrect."
        if self.suivi_banque and not self.suivi_banque.done():
            return "Suivi bancaire en cours. Vérifie Edge. Aucun nouvel ordre."
        if self.verrou.locked():
            return "Autre opération en cours. Aucun ordre en attente."
        # Vérifier le prix connu avant toute sollicitation du navigateur.
        # Le prix est contrôlé à nouveau sous verrou, puis sur la fiche et au paiement.
        if payer and not auto:
            connu = centimes(await asyncio.to_thread(prix_connu, bot.base, numero))
            if connu and connu > MAX_MANUEL:
                log.info("AUTOCOP refus avant navigateur id=%d prix=%d plafond=%d", numero, connu, MAX_MANUEL)
                return f"Prix de l’article {connu / 100:.2f} € supérieur au plafond de {MAX_MANUEL / 100:.2f} €. Aucun clic."
        if controle_seul:
            return "Fin du contrôle sans commande."
        if not self.ouvert:
            return "Connexion requise. Lance /autocop connexion puis ouvre Edge avec Alt+Tab. Aucun ordre conservé."
        async with self.verrou:
            try:
                async with asyncio.timeout(45):
                    page = self.chrome.page
                    if auto and (
                        not self.auto or not admissible(ev) or ev.annonce_id != numero
                    ):
                        return "Règle DDR5 inactive ou non satisfaite."
                    if en_pause(bot):
                        return "Pause Vinted ou mode calme."
                    if self.en_attente:
                        if urlsplit(page.url).path.startswith(
                            ("/checkout", "/payment")
                        ):
                            return "Commande en cours dans Edge. Vérifie-la avant tout nouvel ordre."
                        self.en_attente = None
                    if time.monotonic() - self.derniers.get(numero, -100) < 60:
                        return "Déjà traité, aucune nouvelle tentative."
                    if not await asyncio.to_thread(
                        verrou_paiement, bot.base, numero, 0, auto
                    ):
                        return (
                            "Paiement déjà tenté ou quota automatique du jour atteint."
                        )
                    prix = centimes(
                        ev.prix
                        if auto
                        else await asyncio.to_thread(prix_connu, bot.base, numero)
                    )
                    cap = MAX_AUTO if auto else MAX_MANUEL
                    if not prix:
                        return "Prix absent. Aucun clic."
                    if payer and prix > cap:
                        log.info(
                            "AUTOCOP refus avant commande id=%d prix=%d plafond=%d",
                            numero,
                            prix,
                            cap,
                        )
                        return f"Prix de l’article {prix / 100:.2f} € supérieur au plafond de {cap / 100:.2f} €. Aucun clic."
                    etat_session = await session(page)
                    if etat_session != "connecte":
                        log.info("AUTOCOP session=%s id=%d", etat_session, numero)
                        return ETATS_SESSION[etat_session]
                    if urlsplit(page.url).path.startswith(("/checkout", "/payment")):
                        return "Paiement ouvert. Aucun remplacement."
                    debut = time.perf_counter()
                    await self.chrome.reduire()
                    url = await asyncio.to_thread(lien, bot.base, numero)
                    ancien = urlsplit(page.url)
                    interne = False
                    if (
                        ancien.path == "/" or ancien.path.startswith("/items/")
                    ) and not chemin_valide(ancien.path, numero):
                        interne = await page.evaluate(
                            """path=>{if(!window.next?.router?.push)return false;
                            window.next.router.push(path);return true}""",
                            urlsplit(url).path,
                        )
                    if not interne:
                        rep = await page.goto(url, wait_until="commit", timeout=12000)
                        if not rep or rep.status != 200:
                            return "Annonce inaccessible."
                    etat = await page.wait_for_function(
                        OBSERVER, arg=str(numero), polling=25, timeout=14000
                    )
                    if await etat.json_value() != "pret":
                        return "Annonce indisponible. Aucun clic."
                    fiche = await page.evaluate(FICHE, str(numero))
                    if not fiche and interne:
                        await asyncio.sleep(0.15)
                        fiche = await page.evaluate(FICHE, str(numero))
                    if not fiche and interne:
                        # Le routeur peut afficher la nouvelle fiche avant de renouveler ses métadonnées.
                        rep = await page.goto(url, wait_until="commit", timeout=12000)
                        if not rep or rep.status != 200:
                            return "Annonce inaccessible."
                        await page.wait_for_function(
                            OBSERVER, arg=str(numero), polling=30, timeout=14000
                        )
                        fiche = await page.evaluate(FICHE, str(numero))
                    if not fiche:
                        return "Informations de la fiche non vérifiables. Aucun clic."
                    if not fiche.get("connecte"):
                        etat_session = await session(page)
                        if etat_session != "connecte":
                            return ETATS_SESSION[etat_session]
                        fiche = await page.evaluate(FICHE, str(numero))
                        if not fiche or not fiche.get("connecte"):
                            return "Fiche non stabilisée. Aucun clic."
                    if (
                        centimes(fiche.get("prix")) != prix
                        or centimes(fiche.get("affiche")) != prix
                    ):
                        return "Le prix a changé ou n’est pas lisible. Aucun clic."
                    if payer and not prix <= centimes(fiche.get("protege")) <= cap:
                        return (
                            "Total protégé absent ou supérieur au plafond. Aucun clic."
                        )
                    if auto and (
                        not self.auto
                        or fiche["titre"] != ev.fiche.titre
                        or fiche["description"] != ev.fiche.description
                        or not conforme(
                            fiche["titre"], fiche["description"], fiche["etat"]
                        )
                    ):
                        return "Caractéristiques ou état de la RAM non confirmés."
                    if en_pause(bot):
                        return "Pause Vinted ou mode calme. Aucun clic."
                    self.derniers = {
                        i: t
                        for i, t in self.derniers.items()
                        if time.monotonic() - t < 60
                    }
                    self.derniers[numero] = time.monotonic()
                    self.en_attente = numero
                    if not await page.evaluate(
                        ACHETER, dict(id=str(numero), fiche=fiche)
                    ):
                        self.en_attente = None
                        return "Le bouton ou l’annonce a changé. Arrêt."
                    log.info(
                        "Clic Acheter id=%d automatique=%s délai_ms=%.1f",
                        numero,
                        auto,
                        (time.perf_counter() - debut) * 1000,
                    )
                    if not payer:
                        return "« Acheter » cliqué dans Edge. Alt+Tab pour la suite. Aucun paiement lancé par le bot."
                    # Pas de choix de paiement ou de livraison à la place du titulaire.
                    await page.wait_for_url(
                        re.compile(r"^https://www\.vinted\.fr/checkout(?:[/?#]|$)"),
                        wait_until="commit",
                        timeout=12000,
                    )
                    args = dict(
                        id=str(numero), prix=prix, max=cap, payer=False, attendu=None
                    )
                    total = None
                    for _ in range(50):
                        total = await page.evaluate(CONTROLE, args)
                        if total:
                            break
                        await asyncio.sleep(0.15)
                    if not total or (auto and not self.auto):
                        return "Commande non vérifiable, incomplète ou hors plafond. Pas de paiement. Vérifie Edge."
                    await asyncio.sleep(0.35)
                    if await page.evaluate(CONTROLE, args) != total or (
                        auto and not self.auto
                    ):
                        return "Récapitulatif modifié, arrêt."
                    if en_pause(bot):
                        return "Pause Vinted ou mode calme. Aucun paiement. Vérifie Edge."
                    if not await asyncio.to_thread(
                        verrou_paiement, bot.base, numero, total, auto, True
                    ):
                        return "Plafond ou quota atteint. Aucun paiement."
                    if (auto and not self.auto) or en_pause(bot) or not await page.evaluate(
                        CONTROLE, {**args, "attendu": total, "payer": True}
                    ):
                        return "Paiement bloqué au dernier contrôle. Ne pas réessayer automatiquement."
                    log.info(
                        "AUTOCOP clic paiement id=%d montant_centimes=%d auto=%s",
                        numero,
                        total,
                        auto,
                    )
                    self.suivi_banque = asyncio.create_task(
                        alerte_banque(bot, page, numero, total)
                    )
                    return f"Paiement demandé pour {total / 100:.2f} €. Vérifie la confirmation Vinted ou bancaire dans Edge. Aucun nouvel essai."
            except Exception as e:
                log.warning("Opération id=%s arrêt %s", numero, type(e).__name__)
                if self.en_attente:
                    return "Opération interrompue après le début de commande. Vérifie Vinted avant toute autre tentative."
                return "Opération interrompue avant le clic. Vérifie Edge."


async def demande(interaction, numero, payer):
    bot = interaction.client
    if interaction.user.id != bot.proprietaire_id:
        await interaction.response.send_message(
            "Réservé au propriétaire du bot.", ephemeral=True
        )
        return
    if not interaction.message or interaction.message.author.id != bot.user.id:
        await interaction.response.send_message("Message non reconnu.", ephemeral=True)
        return
    tache = asyncio.create_task(bot.achat.lancer(bot, numero, payer))
    try:
        await interaction.response.defer(ephemeral=True, thinking=True)
    except discord.HTTPException as e:  # Discord trop lent : l'opération est lancée, son résultat doit quand même arriver
        log.warning("Accusé Discord refusé id=%s (%s)", numero, type(e).__name__)
    texte = await tache
    try:
        await interaction.followup.send(texte, ephemeral=True)
    except discord.HTTPException:
        log.warning("Réponse Discord impossible id=%s : %s", numero, texte)
        try:
            await interaction.user.send(f"Annonce {numero} : {texte}")
        except discord.HTTPException:
            log.warning("Message privé impossible id=%s", numero)


class BoutonAutocop(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"autocop100:(?P<id>[0-9]{1,16})",
):
    def __init__(self, numero):
        super().__init__(
            discord.ui.Button(
                label="AUTOCOP · 100 € max",
                style=discord.ButtonStyle.danger,
                row=0,
                custom_id=f"autocop100:{numero}",
            )
        )
        self.numero = numero

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["id"]))

    async def callback(self, interaction):
        await demande(interaction, self.numero, True)


def commandes(bot):
    g = app_commands.Group(
        name="autocop", description="Edge, paiement réel et règle DDR5"
    )

    def proprio(i):
        return i.user.id == bot.proprietaire_id

    @g.command(
        name="connexion",
        description="Ouvre Edge. Connexion Vinted = achats DDR5 automatiques < 50 € pour la session.",
    )
    @app_commands.check(proprio)
    async def connexion(interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            texte = await bot.achat.connexion(bot)
        except Exception:
            texte = "Edge ou Vinted inaccessible. Aucune commande envoyée."
        await interaction.followup.send(texte, ephemeral=True)

    @g.command(
        name="pause",
        description="Suspend les achats sans clic et conserve les boutons manuels",
    )
    @app_commands.check(proprio)
    async def pause(interaction: discord.Interaction):
        bot.achat.auto = False
        bot.base.interne("autocop_pause","1")
        await interaction.response.send_message(
            "Achats DDR5 sans clic suspendus. Une commande déjà envoyée reste en cours.",
            ephemeral=True,
        )

    @g.command(
        name="reprendre",
        description="Réactive la règle DDR5 pour la session Edge connectée",
    )
    @app_commands.check(proprio)
    async def reprendre(interaction: discord.Interaction):
        if await session(bot.achat.chrome.page) != "connecte":
            await interaction.response.send_message("Connecte-toi à Vinted avec ton e-mail dans Edge avant de reprendre.",ephemeral=True)
            return
        bot.base.interne("autocop_pause","0")
        bot.achat.auto = bot.achat.ouvert
        await interaction.response.send_message(
            "Règle DDR5 active sous réserve de connexion."
            if bot.achat.auto
            else "Lance /autocop connexion.",
            ephemeral=True,
        )

    @g.command(name="etat", description="État des boutons et du paiement automatique")
    @app_commands.check(proprio)
    async def etat(interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        statut = await session(bot.achat.chrome.page)
        auto = (
            "active"
            if statut == "connecte" and bot.achat.auto
            else "en attente ou suspendue"
        )
        await interaction.followup.send(
            ETATS_SESSION[statut]
            + f" Règle DDR5 {auto}. Moins de 50 € tout compris, une fois par jour. AUTOBUY et AUTOCOP manuels déclenchent le paiement jusqu’à 100 € tout compris.",
            ephemeral=True,
        )

    bot.tree.add_command(g)
