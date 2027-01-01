"""Un seul parcours, appelé exclusivement depuis le bouton du propriétaire."""

import asyncio
import json
import logging
import os
import re
import time
from urllib.parse import urlsplit

from controles import CHECKOUT_PRET, CONTROLE, FICHE, SESSION
from searcher import (
    cents,
    database,
    format_accepte,
    plafond_article_centimes,
    plafond_livre_centimes,
)

LOG = logging.getLogger("achat")

# Fraîcheur d'alerte (clic / départ autocop). Le checkout peut ensuite attendre
# jusqu'à 120 s + 20 s : la revalidation utilise une fenêtre élargie.
FRAICHEUR_ALERTE_S = 90
ATTENTE_CHECKOUT_S = 120
ATTENTE_TOTAL_S = 20
MARGE_PARCOURS_S = 50
TIMEOUT_PARCOURS_S = ATTENTE_CHECKOUT_S + ATTENTE_TOTAL_S + MARGE_PARCOURS_S
FRAICHEUR_CHECKOUT_S = FRAICHEUR_ALERTE_S + TIMEOUT_PARCOURS_S

ETATS_STANDARD = (
    "bon état",
    "très bon état",
    "neuf avec étiquette",
    "neuf sans étiquette",
)

MOTIF_AUTOCOP_DDR5_SEUL = (
    "Autocop refusé : paiement automatique autorisé uniquement "
    "pour la niche DDR5 (RAM à moins de 50 €). "
    "Les iPhone restent disponibles en AUTOBUY manuel. Aucun clic Payer."
)
MOTIF_AUTOCOP_DDR5_PRIX = (
    "Autocop refusé : RAM DDR5 uniquement à moins de 50 €. Aucun clic Payer."
)


def niche_annonce_autocop(x):
    """Niche effective d'une fiche. Un titre iPhone n'est jamais traité comme DDR5."""
    if not isinstance(x, dict):
        return ""
    niche = str(x.get("niche") or "").strip().lower()
    texte = f"{x.get('titre') or ''} {x.get('description') or ''}".lower()
    if "iphone" in texte:
        return "iphone"
    return niche or "ddr5"


def motif_verrou_autocop_ddr5(x, regle=None):
    """Verrou 5B : autocop = DDR5 < 50 € uniquement. iPhone = AUTOBUY manuel."""
    if niche_annonce_autocop(x) != "ddr5":
        return MOTIF_AUTOCOP_DDR5_SEUL
    if isinstance(regle, dict):
        niche_regle = str(regle.get("niche") or "").strip().lower()
        if niche_regle and niche_regle != "ddr5":
            return MOTIF_AUTOCOP_DDR5_SEUL
        if str(regle.get("mode") or "").strip().lower() == "autocop" and niche_regle and niche_regle != "ddr5":
            return MOTIF_AUTOCOP_DDR5_SEUL
    prix = (x or {}).get("prix") if isinstance(x, dict) else None
    if isinstance(prix, int) and prix > 5000:
        return MOTIF_AUTOCOP_DDR5_PRIX
    return ""


def seuil_autocop_centimes(cfg):
    """0 = désactivé, repli sur le plafond livré (comportement historique)."""
    try:
        return cents((cfg or {}).get("seuil_autocop_euros", "0.00"))
    except (TypeError, ValueError):
        return 0


def eligible_autocop_seuil(x, cfg):
    """True si l'annonce peut partir en autocop autonome selon le double seuil."""
    seuil = seuil_autocop_centimes(cfg)
    if seuil <= 0:
        return True
    prix = x.get("prix")
    if not isinstance(prix, int):
        return False
    return prix <= seuil

CHECKOUT = re.compile(r"^https://www\.vinted\.fr/checkout(?:[/?#]|$)")
VERIFY = (
    r"""arg => {
  const read = """
    + FICHE
    + r""";
  if(location.origin!=='https://www.vinted.fr' ||
     !new RegExp('^/items/'+arg.id+'(?:-[^/]+)?/?$').test(location.pathname)) return false;
  const buttons=document.querySelectorAll('button[data-testid="item-buy-button"]');
  const b=buttons[0];
  if(buttons.length!==1||!b.checkVisibility()||b.matches(':disabled,[aria-disabled=true]')||
     !/^acheter(?: maintenant)?$/i.test(b.innerText.trim())||
     JSON.stringify(read(arg.id))!==JSON.stringify(arg.snapshot)) return false;
  b.click();return true
}"""
)
READY = (
    """id=>{const read="""
    + FICHE
    + """;const f=read(id);
return f?.connecte && f.protege && document.querySelector('[data-testid="item-buy-button"]') ? f : false}"""
)
SUMMARY = """a=>{const check=""" + CONTROLE + """;return check(a)||false}"""


# GardeAffichage : champ de saisie de carte visible = paiement manuel uniquement.
CARTE_VISIBLE = r"""() => {
 const visible=e=>e&&e.getClientRects().length&&e.checkVisibility({opacityProperty:true,visibilityProperty:true});
 return [...document.querySelectorAll('input,iframe')].some(e=>{
  const a=((e.autocomplete||'')+' '+(e.name||'')+' '+(e.id||'')+' '+(e.title||'')+' '+(e.src||''));
  const champ=visible(e)&&/card|credit|cvv|cvc|expir/i.test(a);
  const iframeCarte=visible(e)&&e.tagName==='IFRAME'&&/payment|card|mangopay|kwixo|stripe|adalene/i.test(a);
  return champ||iframeCarte;
 });
}"""

# Bouton Acheter hydraté (React onClick présent sur Next.js) et état en cours.
BOUTON_ACHETER_HYDRATE = r"""() => {
 const b=document.querySelector('button[data-testid="item-buy-button"]');
 if(!b||!b.checkVisibility()||b.matches(':disabled,[aria-disabled=true]')) return false;
 if(!document.querySelector('script[src*="/_next/"]')) return true;
 return Object.keys(b).some(k=>k.startsWith('__reactProps')&&typeof b[k]?.onClick==='function');
}"""

BOUTON_ACHETER_EN_COURS = r"""() => {
 const b=document.querySelector('button[data-testid="item-buy-button"]');
 return !b || b.matches(':disabled,[aria-disabled=true]');
}"""

# Point relais : liste blanche. Correspondance réelle après normalisation
# (accents, casse, ponctuation) OU couple (enseigne + adresse/rue normalisée)
# lorsque l'entrée utilise un séparateur (—, –, -, |, ,).
RELAIS_OK = r"""liste=>{
 const n=s=>(s||'').normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase().replace(/[^a-z0-9]+/g,' ').replace(/\s+/g,' ').trim();
 const compact=s=>n(s).replace(/ /g,'');
 const motDans=(hay,needle)=>(' '+hay+' ').includes(' '+needle+' ');
 const generiques=new Set(['point','relais','locker','magasin','boutique','supermarche','hypermarche','le','la','les','de','du','des','d','l']);
 const brut=document.body ? document.body.innerText : '';
 const t=n(brut), tc=compact(brut);
 return liste.some(x=>{
  const s=String(x||'');
  const k=n(s);
  if(!k || k.length<8) return false;
  if(t.includes(k) || tc.includes(compact(k))) return true;
  const parts=s.split(/\s*(?:—|–|\||,)\s*|\s+-\s+|-(?=\s*\d)/).map(p=>n(p)).filter(Boolean);
  if(parts.length<2) return false;
  const idxRue=parts.findIndex(p=>p.length>=8 && /\b\d+[a-z]?\s+[a-z]{2,}(?:\s+[a-z0-9]+)+/.test(p));
  if(idxRue<0) return false;
  const rue=parts[idxRue];
  const avant=parts.filter((_,i)=>i!==idxRue)[0]||'';
  const enseigne=avant.split(' ').find(w=>w.length>=3 && !generiques.has(w))||'';
  if(!enseigne) return false;
  return motDans(t,rue) && motDans(t,enseigne);
 });
}"""

# Détection d'une authentification bancaire (3DS) : le bot s'arrête, la validation reste manuelle.
ALERTE_3DS = r"""() => {
 const t = (document.body?.innerText || '').normalize('NFD').replace(/[\u0300-\u036f]/g,'').replace(/\s+/g,' ');
 return /(?:validez|confirmez|autorisez|approuvez|authentifiez|valider|confirmer|approve|confirm|authorize).{0,110}(?:application bancaire|votre banque|appli bancaire|banking app|bank app)|(?:ouvrez|ouvrez votre|open).{0,50}(?:application bancaire|appli bancaire|application de votre banque|banking app)|(?:3[- ]?d[- ]?secure|authentification forte|authentification bancaire).{0,50}(?:requise?|necessaire|en cours|required|challenge)|(?:saisissez|entrez|enter).{0,35}(?:code de securite|code de verification|one.time password|code recu par sms)/i.test(t)
 || [...document.querySelectorAll('iframe')].some(f=> f.getClientRects().length && /3[- ]?d[- ]?s(?:ecure)?|acs[-_ ]?challenge/i.test(f.title+' '+f.name));
}"""

# CAPTCHA / session bloquée : pause propre, aucun contournement.
ALERTE_CAPTCHA = r"""() => {
 const visible=e=>e&&e.getClientRects().length&&e.checkVisibility({opacityProperty:true,visibilityProperty:true});
 const t=(document.body?.innerText||'');
 if(/ta session a été bloquée/i.test(t.slice(0,400))) return true;
 return [...document.querySelectorAll('iframe[src*="captcha-delivery"],iframe[src*="captcha/"],[data-testid="captcha"]')].some(visible);
}"""



# --- Checkout direct -------------------------------------------------------
# Vinted construit le checkout côté client : le bouton « Acheter » appelle
# POST /purchases/checkout/build puis navigue vers
# /checkout?purchase_id=<id généré>&order_id=<...>&order_type=<...>.
# Le purchase_id n'est donc pas l'identifiant de l'annonce. On tente malgré tout
# une URL directe construite depuis l'ID (gain si Vinted l'accepte un jour) et,
# si elle n'aboutit pas au récapitulatif, on repasse aussitôt par la fiche.
HOTES_VINTED = frozenset(
    "www.vinted." + tld
    for tld in ("fr", "be", "es", "it", "de", "nl", "lu", "at", "pt", "pl", "cz", "lt", "sk", "hu", "ro", "se", "dk", "fi", "gr", "hr", "co.uk", "com")
)
MOTIF_ID_ANNONCE = re.compile(r"^/items/(\d{1,20})(?:-[^/]*)?/?$")
DELAI_CHECKOUT_DIRECT_S = 1.5
HOTES_VINTED_ACHAT = frozenset({"www.vinted.fr", "vinted.fr"})
TYPES_RESSOURCES_BLOQUEES = frozenset({"image", "media", "font"})
DOMAINES_TRACEURS = (
    "google-analytics.com",
    "googletagmanager.com",
    "doubleclick.net",
    "googlesyndication.com",
    "facebook.net",
    "facebook.com/tr",
    "analytics.tiktok.com",
    "hotjar.com",
    "criteo.com",
    "criteo.net",
    "bat.bing.com",
    "snapchat.com",
    "pinterest.com/ct",
    "branch.io",
    "adsrvr.org",
    "amazon-adsystem.com",
)


def id_annonce_vinted(url_annonce):
    """Identifiant numérique d'une annonce Vinted, ou None si l'URL n'en est pas une."""
    try:
        u = urlsplit(str(url_annonce or "").strip())
    except ValueError:
        return None
    if u.scheme != "https" or (u.hostname or "").lower() not in HOTES_VINTED:
        return None
    m = MOTIF_ID_ANNONCE.match(u.path)
    return m.group(1) if m else None


def url_vinted_achat_valide(url_annonce):
    """True uniquement pour une URL d'annonce canonique Vinted FR (/items/<id>...)."""
    try:
        u = urlsplit(str(url_annonce or "").strip())
    except ValueError:
        return False
    if u.scheme != "https" or (u.hostname or "").lower() not in HOTES_VINTED_ACHAT:
        return False
    return bool(MOTIF_ID_ANNONCE.match(u.path))


def url_checkout_directe(url_annonce):
    """URL de checkout directe construite depuis l'ID d'annonce, ou None."""
    ident = id_annonce_vinted(url_annonce)
    if not ident:
        return None
    hote = urlsplit(str(url_annonce).strip()).hostname.lower()
    return f"https://{hote}/checkout?purchase_items={ident}"


def ressource_a_bloquer(type_ressource, url):
    """Images, médias, polices et traceurs connus : inutiles au récapitulatif."""
    if str(type_ressource or "").lower() in TYPES_RESSOURCES_BLOQUEES:
        return True
    bas = str(url or "").lower()
    return any(d in bas for d in DOMAINES_TRACEURS)


async def _bloquer_ressource(route):
    try:
        req = route.request
        if ressource_a_bloquer(req.resource_type, req.url):
            await route.abort()
        else:
            # fallback et non continue : laisse passer les autres gestionnaires
            # de routes (contexte) avant le réseau.
            await route.fallback()
    except Exception:
        try:
            await route.fallback()
        except Exception:
            pass



# Bouton Payer visible et actif : lecture seule, aucun clic.
BOUTON_PAYER_PRET = r"""() => {
 const visible=e=>e&&e.getClientRects().length&&e.checkVisibility({opacityProperty:true,visibilityProperty:true});
 const bs=[...document.querySelectorAll('button[data-testid="checkout-submit-button"],button[data-testid="checkout-pay-button"],button[data-testid="payment-submit-button"],button[data-testid="pay-button"],button[data-testid="single-checkout-order-summary-purchase-button"]')].filter(visible);
 if(bs.length!==1)return false;
 const b=bs[0];
 if(b.matches(':disabled,[aria-disabled="true"]')||b.closest('[inert]'))return false;
 return /^(?:Payer(?: maintenant)?|Acheter(?: maintenant)?|Confirmer et payer|Valider et payer)/i.test((b.innerText||'').trim());
}"""

def normaliser_relais(s):
    import unicodedata

    t = unicodedata.normalize("NFD", str(s or ""))
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    t = re.sub(r"[^a-z0-9]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


_MOTS_GENERIQUES_RELAIS = frozenset({
    "point", "relais", "locker", "magasin", "boutique",
    "supermarche", "hypermarche", "le", "la", "les", "de", "du", "des", "d", "l",
})
_SEPARATEUR_RELAIS = re.compile(r"\s*(?:—|–|\||,)\s*|\s+-\s+|-(?=\s*\d)")
_MOTIF_RUE_RELAIS = re.compile(r"\b\d+[a-z]?\s+[a-z]{2,}(?:\s+[a-z0-9]+)+")


def relais_autorise(texte_page, liste):
    """True si une entrée normalisée complète OU le couple (enseigne + rue) apparaît."""
    page = normaliser_relais(texte_page)
    compact_page = page.replace(" ", "")
    page_bornee = f" {page} "
    for brut in liste or []:
        s = str(brut or "")
        k = normaliser_relais(s)
        if not k or len(k) < 8:
            continue
        if k in page or k.replace(" ", "") in compact_page:
            return True
        parts = [normaliser_relais(part) for part in _SEPARATEUR_RELAIS.split(s)]
        parts = [part for part in parts if part]
        if len(parts) < 2:
            continue
        idx_rue = next(
            (i for i, part in enumerate(parts) if len(part) >= 8 and _MOTIF_RUE_RELAIS.search(part)),
            -1,
        )
        if idx_rue < 0:
            continue
        rue = parts[idx_rue]
        avant = next((part for i, part in enumerate(parts) if i != idx_rue), "")
        enseigne = next(
            (w for w in avant.split() if len(w) >= 3 and w not in _MOTS_GENERIQUES_RELAIS),
            "",
        )
        if not enseigne:
            continue
        if f" {rue} " in page_bornee and f" {enseigne} " in page_bornee:
            return True
    return False


REGLES_V1 = {"ddr5-16go-pepite": 4200, "ddr5-16go-autobuy": 5000, "ddr5-32go-pepite": 5000}


def _autorisation_v1(db, root, item, total, regle):
    """Dernier contrôle, dans la transaction de réservation, sur le journal historique."""
    from searcher import config
    from plateformes import est_url_vinted
    from regles_autocop import lire_pause_urgence_securite, trouver
    if (type(total) is not int or total <= 0 or regle not in REGLES_V1
            or not est_url_vinted(item.get("url")) or item.get("niche") != "ddr5"
            or (root / "STOP").exists() or (root / "PAUSE").exists()):
        return False
    cfg = config()
    if not permitted(cfg) or not cfg.get("autocop") or lire_pause_urgence_securite(root)[0]:
        return False
    courante = trouver(root, regle)
    if not courante or not courante.get("actif") or courante.get("mode") != "autocop":
        return False
    if total > min(REGLES_V1[regle], plafond_livre_centimes(cfg), cents(courante["prix_max_livre"])):
        return False
    debut = time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d"))
    n, connus, depense = db.execute(
        "SELECT count(*), count(total_centimes), coalesce(sum(total_centimes),0) FROM orders WHERE ts>=?",
        (debut,),
    ).fetchone()
    return (n == connus and n < min(2, cfg["max_autocops_par_jour"])
            and depense + total <= min(5000, cents(cfg["budget_jour"])))


def motif_refus_crm(root, item, total, depense=None, cfg=None):
    """Revalide un achat réel demandé depuis le CRM, frais compris."""
    try:
        import pilote as P
        from pathlib import Path

        root = Path(root)
        if (root / "STOP").exists() or (root / "PAUSE").exists():
            return "Achat CRM arrêté ou en pause. Aucun paiement."
        etat = P.charger(root)
        if not (etat.get("arme") is True and etat.get("confirme") is True):
            return "Pilote désarmé en cours de parcours. Aucun paiement."
        if type(total) is not int or total <= 0:
            return "Montant CRM illisible. Aucun paiement."
        if depense is None:
            return "Dépense du jour incertaine. Blocage prudent. Aucun paiement."
        budget = P.budget_centimes(etat)
        plafonds = [budget - depense]
        if P.plafond_illisible(etat):
            LOG.warning(P.MOTIF_PLAFOND_ILLISIBLE)
            return P.MOTIF_PLAFOND_ILLISIBLE
        plafond_pilote = P.centimes(etat["plafond_euros"]) if "plafond_euros" in etat else None
        if plafond_pilote is not None:
            plafonds.append(plafond_pilote)
        if cfg is not None:
            if not permitted(cfg):
                return "Achat CRM désactivé. Aucun paiement."
            plafonds.append(plafond_livre_centimes(cfg))
        if "plafond_livre_crm" in item:
            plafond_demande = item["plafond_livre_crm"]
            if type(plafond_demande) is not int or plafond_demande <= 0:
                LOG.warning("Plafond de la demande CRM illisible. Aucun paiement.")
                return "Plafond de la demande CRM illisible. Aucun paiement."
            plafonds.append(plafond_demande)
        if total > min(plafonds):
            return "Total livré au-dessus du budget ou du plafond CRM. Aucun paiement."
        return ""
    except Exception:
        LOG.warning("Contrôle CRM illisible : achat refusé.", exc_info=True)
        return "Contrôle CRM illisible. Blocage prudent. Aucun paiement."


def latest(root, item, reserve=False, total_centimes=None, auto=None, regle_v1=None, *, simulation=False, cfg_crm=None):
    """Marque/réserve une annonce.

    simulation=True : réservation locale indépendante des ordres réels.
    reserve=False : simple vérification de fraîcheur hors simulation.
    reserve=True  : enregistre l'ordre avec total RÉEL en centimes + mode auto
                    (migration additive idempotente, même transaction)."""
    with database(root) as db:
        db.execute("BEGIN IMMEDIATE" if reserve or simulation else "BEGIN")
        db.execute(
            "CREATE TABLE IF NOT EXISTS orders("
            "url TEXT PRIMARY KEY, version INTEGER, ts REAL, "
            "total_centimes INTEGER, auto INTEGER)"
        )
        cols = {r[1] for r in db.execute("PRAGMA table_info(orders)")}
        if "total_centimes" not in cols:
            db.execute("ALTER TABLE orders ADD COLUMN total_centimes INTEGER")
        if "auto" not in cols:
            db.execute("ALTER TABLE orders ADD COLUMN auto INTEGER")
        for col in ("detection_ms", "checkout_ms", "total_ms"):
            if col not in cols:
                db.execute(f"ALTER TABLE orders ADD COLUMN {col} REAL")
        row = db.execute(
            "SELECT id,data FROM events WHERE url=? ORDER BY id DESC LIMIT 1",
            (item["url"],),
        ).fetchone()
        if not row or row[0] != item["id"]:
            return False
        stored = json.loads(row[1])
        if auto and stored.get("motif") == "Prix hors budget" and stored.get("auto_eligible"):
            stored = stored["auto_eligible"]
        if stored["motif"]:
            return False
        if auto and (
            stored.get("doute_description")
            or stored.get("blocage_autocop")
            or (isinstance(item, dict) and (
                item.get("doute_description") or item.get("blocage_autocop")
            ))
        ):
            # Dernier verrou autocop : une annonce douteuse ou bloquée par le
            # scoring ne peut jamais être réservée/payée automatiquement, même
            # si autorise_achat_auto a été contourné ou modifié en amont.
            return False
        if auto and (
            motif_verrou_autocop_ddr5(stored)
            or motif_verrou_autocop_ddr5(item)
            or (isinstance(total_centimes, int) and total_centimes > 5000)
        ):
            # Verrou 5B en base : l'autocop ne réserve jamais hors DDR5 < 50 €.
            return False
        if db.execute("SELECT 1 FROM orders WHERE url=?", (item["url"],)).fetchone():
            return False
        if simulation:
            _table_simulations(db)
            return db.execute(
                "INSERT INTO achats_simules(annonce, donnees, total_centimes, etat) "
                "VALUES(?,?,?,'en_cours') ON CONFLICT(annonce) DO NOTHING",
                (id_annonce_vinted(item["url"]), json.dumps(item), total_centimes),
            ).rowcount == 1
        if reserve and os.environ.get("RESELL_REEL_V1") == "1":
            if not auto or not _autorisation_v1(db, root, item, total_centimes, regle_v1):
                return False
        if reserve and auto:
            import pilote as P
            state = P.charger(root)
            if not (state.get("arme") and state.get("confirme")) or not total_centimes:
                return False
            start = time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d"))
            spent, unknown = db.execute(
                "SELECT coalesce(sum(total_centimes),0), count(*)-count(total_centimes) "
                "FROM orders WHERE ts>=?", (start,)
            ).fetchone()
            if unknown or spent + total_centimes > P.budget_centimes(state):
                return False
            if "plafond_euros" in state:
                try:
                    plafond_reservation = cents(state["plafond_euros"])
                except (TypeError, ValueError, OverflowError):
                    LOG.warning(P.MOTIF_PLAFOND_ILLISIBLE)
                    return False
                if total_centimes > plafond_reservation:
                    return False
        if reserve and item.get("source") == "crm_autobuy":
            start = time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d"))
            spent, unknown = db.execute(
                "SELECT coalesce(sum(total_centimes),0), count(*)-count(total_centimes) "
                "FROM orders WHERE ts>=?", (start,)
            ).fetchone()
            if motif_refus_crm(root, item, total_centimes, None if unknown else spent, cfg_crm):
                return False
        if reserve:
            db.execute(
                "INSERT INTO orders(url,version,ts,total_centimes,auto) VALUES(?,?,?,?,?)",
                (
                    item["url"],
                    item["id"],
                    time.time(),
                    total_centimes,
                    1 if auto else 0,
                ),
            )
    return True


def simulation_active(cfg):
    return cfg.get("dry_run") is not False or os.environ.get("RESELL_SIMULATION_V1") == "1"


def permitted(cfg):
    return not simulation_active(cfg) and cfg.get("autorisation_plateforme") is True


def _table_simulations(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS achats_simules("
        "annonce TEXT PRIMARY KEY NOT NULL, donnees TEXT NOT NULL, "
        "total_centimes INTEGER NOT NULL, etat TEXT NOT NULL)"
    )


def reprendre_simulations(root, annonce=None):
    """Sérialiser les reprises, y compris entre processus Discord."""
    import crm

    with database(root) as db:
        db.execute("BEGIN IMMEDIATE")
        _table_simulations(db)
        lignes = db.execute(
            "SELECT annonce, donnees, total_centimes FROM achats_simules "
            "WHERE etat='en_cours' AND (? IS NULL OR annonce=?)", (annonce, annonce)
        ).fetchall()
        for ident, donnees, total in lignes:
            # Après un crash entre les deux commits, le CRM retrouve la même URL.
            crm.enregistrer_achat(root, json.loads(donnees), total)
            db.execute("UPDATE achats_simules SET etat='termine' WHERE annonce=?", (ident,))


def _simuler(root, x, auto):
    try:
        total = x["prix"] + cents(x.get("port", 0)) + cents(x.get("protection", x.get("frais", 0)))
    except ValueError:
        return "Simulation refusée, frais invalides."
    reserve = latest(root, x, auto=auto, simulation=True, total_centimes=total)
    reprendre_simulations(root, id_annonce_vinted(x["url"]))
    if not reserve:
        return "Annonce expirée, modifiée ou déjà traitée."
    return f"Simulation uniquement. Stock enregistré pour {total / 100:.2f} € livré. Aucun paiement."


class Achat:
    def __init__(self, root, cfg, page=None):
        self.root, self.cfg, self.page = root, cfg, page
        self.lock = asyncio.Lock()
        self.pending = False
        self.pw_context = None
        self.trace = None
        self.mode_auto = False
        self.panneaux = None
        self.notifier = None
        self.alerte_urgente = None
        self._paiement_engage = False
        self.annonce_en_cours = None
        self.derniere_latence = None
        self._t_exec = None
        self._t_detect = None
        self._t_checkout = None
        self.arret_avant_payer = False
        self.chrono_checkout = None
        self._blocage_checkout_pose = False

    def noter_sante_edge(self, statut="ok", detail="prêt"):
        """Note l'état du Edge d'achat (ok / ko) pour la santé système du CRM.

        Appelé dès l'ouverture du navigateur d'achat, sans attendre un checkout.
        La santé est accessoire : une erreur d'écriture n'interrompt jamais le bot.
        """
        try:
            import crm

            return crm.noter_sante(
                self.root, "edge_achat", statut="ko" if str(statut) != "ok" else "ok", detail=detail
            )
        except Exception:
            return False

    def edge_achat_vivant(self):
        """Vrai si le contexte Edge d'achat est ouvert avec au moins une page vivante."""
        ctx = getattr(self, "pw_context", None)
        if ctx is None:
            return False
        try:
            return any(not q.is_closed() for q in ctx.pages)
        except Exception:
            return False

    def relais_autorises(self):
        r = self.cfg.get("point_relais")
        return [x for x in (r or []) if isinstance(x, str) and x.strip()]

    def autocop_actif(self):
        return bool(self.cfg.get("autocop"))

    def alerte_3ds(self):
        return bool(self.cfg.get("alerte_bancaire", True))

    async def alerter_urgence(self, message):
        """Envoie une alerte urgente (3DS / captcha) sans contourner le défi.

        Ordre : callback async `notifier` / `alerte_urgente`, puis `trace`,
        puis le salon autocop déjà branché sur `panneaux`.
        """
        texte = str(message)
        try:
            from watchdog_resell import noter_alerte

            bas = texte.lower()
            if "3ds" in bas or "bancaire" in bas:
                noter_alerte(self.root, self.cfg, type_="3ds", detail=texte)
            elif "session" in bas:
                noter_alerte(self.root, self.cfg, type_="expiration_session", detail=texte)
            elif "captcha" in bas or "vérif" in bas or "verif" in bas:
                noter_alerte(self.root, self.cfg, type_="captcha", detail=texte)
        except Exception:
            pass
        x = getattr(self, "annonce_en_cours", None) or {}
        if x.get("titre") and x["titre"] not in texte:
            prix = x.get("prix")
            prix_txt = f"{int(prix) / 100:.2f} €" if isinstance(prix, int) else str(prix or "")
            texte = (
                f"{texte}\n{x.get('titre')} · {prix_txt}\n{x.get('url', '')}"
            ).strip()
        for nom in ("notifier", "alerte_urgente"):
            cb = getattr(self, nom, None)
            if callable(cb):
                res = cb(texte)
                if asyncio.iscoroutine(res):
                    res = await res
                return res is not False
        if callable(getattr(self, "trace", None)):
            try:
                await self.trace("URGENCE", 0, texte)
                return True
            except Exception:
                pass
        panneaux = getattr(self, "panneaux", None)
        canal = getattr(panneaux, "cop", None) or getattr(panneaux, "buy", None)
        if canal is not None and hasattr(canal, "send"):
            try:
                await canal.send(texte)
                return True
            except Exception:
                pass
        return False

    async def defi_visible(self, page):
        """Retourne '3ds', 'captcha' ou None. Lecture seule."""
        if page is None or page.is_closed():
            return None
        try:
            if await page.evaluate(ALERTE_CAPTCHA):
                return "captcha"
        except Exception:
            pass
        try:
            etat = await page.evaluate(SESSION)
            if etat == "verification":
                return "captcha"
            if etat == "bloque":
                return "captcha"
        except Exception:
            pass
        if self.alerte_3ds():
            try:
                if await page.evaluate(ALERTE_3DS):
                    return "3ds"
            except Exception:
                pass
        return None

    async def surveiller_defi(self, page, tours=8):
        for _ in range(tours):
            if page is None or page.is_closed():
                return None
            motif = await self.defi_visible(page)
            if motif:
                return motif
            await asyncio.sleep(0.5)
        return None

    @staticmethod
    def _migrer_orders(db):
        """Migration additive compatible : colonnes total_centimes et auto.
        Idempotent, ne touche jamais aux lignes existantes."""
        db.execute(
            "CREATE TABLE IF NOT EXISTS orders("
            "url TEXT PRIMARY KEY, version INTEGER, ts REAL, "
            "total_centimes INTEGER, auto INTEGER)"
        )
        cols = {r[1] for r in db.execute("PRAGMA table_info(orders)")}
        if "total_centimes" not in cols:
            db.execute("ALTER TABLE orders ADD COLUMN total_centimes INTEGER")
        if "auto" not in cols:
            db.execute("ALTER TABLE orders ADD COLUMN auto INTEGER")
        for col in ("detection_ms", "checkout_ms", "total_ms"):
            if col not in cols:
                db.execute(f"ALTER TABLE orders ADD COLUMN {col} REAL")

    def enregistrer_latence(self, url, detection_ms, checkout_ms, total_ms):
        metrics = dict(
            detection_ms=round(float(detection_ms or 0), 1),
            checkout_ms=round(float(checkout_ms or 0), 1),
            total_ms=round(float(total_ms or 0), 1),
        )
        self.derniere_latence = metrics
        try:
            with database(self.root) as db:
                db.execute(
                    "INSERT INTO latences(url,detection_ms,checkout_ms,total_ms,ts) "
                    "VALUES(?,?,?,?,?)",
                    (
                        url,
                        metrics["detection_ms"],
                        metrics["checkout_ms"],
                        metrics["total_ms"],
                        time.time(),
                    ),
                )
                cols = {r[1] for r in db.execute("PRAGMA table_info(orders)")}
                if {"detection_ms", "checkout_ms", "total_ms"} <= cols:
                    db.execute(
                        "UPDATE orders SET detection_ms=?, checkout_ms=?, total_ms=? WHERE url=?",
                        (
                            metrics["detection_ms"],
                            metrics["checkout_ms"],
                            metrics["total_ms"],
                            url,
                        ),
                    )
                lat_cols = {r[1] for r in db.execute("PRAGMA table_info(latences)")}
                if {"niche", "statut", "raison"} <= lat_cols:
                    db.execute(
                        "UPDATE latences SET niche=?, statut=?, raison=? WHERE id=("
                        "SELECT id FROM latences WHERE url=? ORDER BY id DESC LIMIT 1)",
                        (
                            (self.annonce_en_cours or {}).get("niche") or "ddr5",
                            "ok",
                            "",
                            url,
                        ),
                    )
        except Exception:
            pass
        try:
            import crm

            crm.noter_telemetrie(
                self.root,
                url,
                metrics["detection_ms"],
                metrics["checkout_ms"],
                metrics["total_ms"],
                niche=(self.annonce_en_cours or {}).get("niche") or "ddr5",
                statut="ok",
            )
            crm.noter_sante(self.root, "edge_achat", statut="ok", detail="checkout")
        except Exception:
            pass
        return metrics

    def _clore_latence(self, x, t_detect, t_checkout=None, detection_ms=None):
        now = time.perf_counter()
        if detection_ms is None:
            detection_ms = (now - t_detect) * 1000 if t_detect else 0.0
        checkout_ms = (now - t_checkout) * 1000 if t_checkout else 0.0
        debut = self._t_exec or t_detect or now
        total_ms = (now - debut) * 1000
        url = (x or {}).get("url") or ""
        return self.enregistrer_latence(url, detection_ms, checkout_ms, total_ms)

    def texte_latence(self, metrics=None):
        m = metrics or self.derniere_latence
        if not m:
            return ""
        return (
            f"détection {m['detection_ms']:.0f} ms · "
            f"checkout {m['checkout_ms']:.0f} ms · "
            f"total {m['total_ms']:.0f} ms"
        )

    async def assurer_page(self):
        """Réutilise le contexte/page déjà ouverts. Ne relance pas le navigateur."""
        page = self.page
        if page is not None:
            try:
                if not page.is_closed():
                    return page
            except Exception:
                pass
        ctx = getattr(self, "pw_context", None)
        if ctx is None:
            return None
        try:
            ouvertes = [q for q in ctx.pages if not q.is_closed()]
        except Exception:
            ouvertes = []
        if ouvertes:
            self.page = ouvertes[0]
            return self.page
        try:
            self.page = await ctx.new_page()
        except Exception:
            self.page = None
        return self.page

    async def rechauffer_page(self):
        """Après un abort, quitte /checkout pour garder une page Vinted prête.

        Une vérification affichée reste à l'écran : l'alerte vient de demander
        une validation manuelle dans cette fenêtre."""
        page = await self.assurer_page()
        if page is None or await self.defi_visible(page):
            return
        try:
            chemin = urlsplit(page.url).path
            if chemin.startswith(("/checkout", "/payment")) or page.url in ("", "about:blank"):
                await page.goto(
                    "https://www.vinted.fr/",
                    wait_until="domcontentloaded",
                    timeout=7000,
                )
        except Exception:
            pass

    def depense_journaliere(self):
        """Somme des totaux réels de tous les ordres du jour, en centimes.

        Comprend les achats automatiques et ceux lancés par clic (bouton AUTOBUY
        du CRM). Les simulations sont enregistrées séparément.
        Renvoie None (blocage prudent) si une ligne du jour a un montant
        inconnu (ligne antérieure à la migration) : on n'extrapole jamais."""
        import time as _t

        with database(self.root) as db:
            self._migrer_orders(db)
            jour = _t.strftime("%Y-%m-%d", _t.localtime())
            debut = _t.mktime(_t.strptime(jour, "%Y-%m-%d"))
            inconnus, total = db.execute(
                "SELECT COUNT(*) - COUNT(total_centimes), COALESCE(SUM(total_centimes),0) "
                "FROM orders WHERE ts>=?",
                (debut,),
            ).fetchone()
            if inconnus:
                return None
            return total

    def budget_autocop_disponible(self):
        """Limite QUOTIDIENNE restante : budget pilote − dépense réelle du jour.

        (Le plafond PAR COMMANDE reste config.plafond_euros, appliqué dans
        valid()/checkout(). Ce sont deux bornes distinctes et cumulatives.)
        Renvoie None si la dépense du jour est incertaine (blocage prudent)."""
        import pilote as P

        depense = self.depense_journaliere()
        if depense is None:
            return None
        etat = P.charger(self.root)
        if not (etat.get("arme") and etat.get("confirme")):
            return 0
        # Budget QUOTIDIEN indépendant (etat['budget_euros']).
        budget_quotidien = P.budget_centimes(etat)
        # Plafond PAR COMMANDE auto : etat['plafond_euros'] sinon config.
        if P.plafond_illisible(etat):
            LOG.warning(P.MOTIF_PLAFOND_ILLISIBLE)
            return 0
        plafond_cmd = P.centimes(etat["plafond_euros"]) if "plafond_euros" in etat else plafond_livre_centimes(self.cfg)
        if plafond_cmd is None:
            plafond_cmd = plafond_livre_centimes(self.cfg)
        # Deux bornes distinctes et cumulatives.
        return max(0, min(plafond_cmd, budget_quotidien - depense))

    async def executer_autocop(self, x, regle=None, etat=None, panneaux=None):
        """Achat 100 % automatique. Revalidations DERNIÈRE minute :
        - armement + confirmation du pilote (sinon refus) ;
        - panneaux privés présents (sinon refus : pas d'achat sans traçabilité) ;
        - règle re-vérifiée sur l'annonce ;
        - garde préliminaire sur le prix nu (le TOTAL réel est revalidé dans
          checkout juste avant l'enregistrement de l'ordre) ;
        - plafond dur de la config inchangé (plafond PAR COMMANDE).
        Renvoie le texte moteur, ou None si le déclenchement n'a pas lieu."""
        if self.lock.locked() or self.pending:
            return None
        if etat is None or not (etat.get("arme") and etat.get("confirme")):
            return None
        if panneaux is None:
            return None  # pas de traçabilité => pas d'achat automatique
        texte_iphone = f"{(x or {}).get('titre') or ''} {(x or {}).get('description') or ''}"
        if (x or {}).get("niche") == "iphone" or "iphone" in texte_iphone.lower():
            from grille_iphone import charger as charger_grille, decision as decision_grille
            ok_grille, _motif_grille = decision_grille(x, charger_grille(self.root))
            from moteur_rentabilite import evaluer as _evaluer_rent
            _prix = x.get("prix")
            _prix_e = (float(_prix) / 100.0) if isinstance(_prix, int) else float(_prix or 0)
            _rent = _evaluer_rent(x, root=self.root, prix_euros=_prix_e)
            self._grille_iphone_ok = bool(ok_grille) and _rent.get("statut") == "confirmee"
            _motifs_ia = " ".join(str(m) for m in (_rent.get("motifs") or []))
            _incertain = (not _rent.get("modele")) or _rent.get("stockage_go") in (None, "", 0) or bool(_rent.get("suspect")) or "annonce suspecte" in _motifs_ia
            if not self._grille_iphone_ok and _rent.get("statut") != "rejet" and not _incertain:
                try:
                    from verdict_ia import charger as _cfg_ia, lire_cache
                    _cia = _cfg_ia(self.root)
                    _url = str(x.get("url") or "")
                    _v = lire_cache(self.root, x)
                    if (
                        _cia.get("achat_auto_pepite_100")
                        and _v
                        and _v.get("grade") == "pépite 100%"
                        and not _v.get("erreur")
                        and "vinted." in _url
                    ):
                        self._grille_iphone_ok = True
                except Exception:
                    pass
        import pilote as P

        if regle is None:
            regle = next(
                (r for r in etat.get("regles", []) if P.correspond(x, r, P.budget_centimes(etat))),
                None,
            )
        # Pause d'urgence : coupe immédiatement les règles programmables ET
        # les règles du salon autocop (pilote), avant tout lancement d'achat.
        try:
            from regles_autocop import lire_pause_urgence_securite

            bloque, motif_pause = lire_pause_urgence_securite(self.root)
            if bloque:
                LOG.info("Autocop abort : %s", motif_pause or "pause d'urgence active")
                if motif_pause and "corrompu" in motif_pause:
                    return motif_pause
                return None
        except Exception:
            LOG.warning("Pause d'urgence illisible : autocop bloqué (fail-closed)")
            return (
                "regles_autocop.json corrompu ou illisible. "
                "Autocop bloqué (fail-closed). Aucun clic Payer."
            )
        programmable = bool(isinstance(regle, dict) and regle.get("programmable"))
        if programmable:
            if not P.regle_programmable_ok(x, regle, P.budget_centimes(etat)):
                motif = motif_verrou_autocop_ddr5(x, regle)
                return motif or None
        elif not regle or not P.correspond(x, regle, P.budget_centimes(etat)):
            motif = motif_verrou_autocop_ddr5(x, regle)
            return motif or None
        motif_niche = motif_verrou_autocop_ddr5(x, regle)
        if motif_niche and not getattr(self, '_grille_iphone_ok', False):
            LOG.info("Autocop abort : %s", motif_niche)
            return motif_niche
        dispo = self.budget_autocop_disponible()
        if dispo is None or dispo <= 0:
            actuel = P.charger(self.root)
            if actuel.get("arme") and actuel.get("confirme") and P.plafond_illisible(actuel):
                LOG.warning(P.MOTIF_PLAFOND_ILLISIBLE)
                return P.MOTIF_PLAFOND_ILLISIBLE
            return None
        # Garde préliminaire sur le prix ARTICLE. Le total livré réel est
        # revalidé dans checkout() contre le budget restant.
        if x["prix"] > dispo:
            return None
        try:
            from score_vendeur import autorise_achat_auto

            if not autorise_achat_auto(x):
                LOG.info("Autocop abort : vendeur non autorisé (%s)", x.get("id"))
                return None
        except Exception:
            LOG.warning("Scoring vendeur en erreur : autocop bloqué (fail-closed)")
            return None
        if not eligible_autocop_seuil(x, self.cfg):
            return None
        # Calibrage : prix d'achat max par modèle / panne (iPhone) et DDR5.
        # Plafond supplémentaire uniquement ; ne lève aucun verrou existant.
        try:
            from calibrage_autobuy import motif_refus_calibrage

            motif_calibrage = motif_refus_calibrage(x, self.root)
        except Exception:
            motif_calibrage = "Calibrage autobuy indisponible : achat automatique bloqué."
        if motif_calibrage:
            LOG.info("Autocop abort : %s", motif_calibrage)
            return None
        if not simulation_active(self.cfg):
            from securite_vinted import autoriser_autocop_journalier, noter_tentative_autocop

            garde = autoriser_autocop_journalier(self.root, self.cfg, x)
            if not garde.get("ok"):
                await self.alerter_urgence(
                    garde.get("alerte")
                    or "Quota quotidien atteint — protection anti-ban active"
                )
                return garde.get("motif")
            # Tentative anti-ban seulement : le quota d'achats n'est consommé
            # qu'après un clic Payer réel.
            noter_tentative_autocop(self.root, x, cfg=self.cfg)
        self.regle_auto = regle
        self.annonce_en_cours = x
        self.mode_auto = True
        try:
            if x["prix"] > self.plafond_article_actuel():
                return None
            return await self.execute(x)
        except TimeoutError:
            LOG.warning("Timeout autocop pour %s", x.get("id"))
            await self.alerter_urgence(
                "Autocop interrompu : délai dépassé. Vérifie Edge. Aucun nouvel essai automatique."
            )
            self.pending = False
            self.mode_auto = False
            return "Délai du parcours dépassé. Vérifie Edge. Aucun nouvel essai automatique."
        finally:
            self.mode_auto = False

    def plafond_actuel(self):
        """Plafond PAR COMMANDE historique : total livré en mode auto pilote."""
        return self.plafond_livre_actuel()

    def plafond_article_actuel(self):
        """Prix article max. Un article déjà au-dessus du plafond livré est hors jeu."""
        if self.mode_auto:
            # En auto, le plafond pilote PAR COMMANDE (livré) borne aussi l'article.
            return self.plafond_livre_actuel()
        if (getattr(self, "annonce_en_cours", None) or {}).get("niche") == "iphone":
            from searcher import plafond_iphone_centimes

            return plafond_iphone_centimes(self.cfg)
        return plafond_article_centimes(self.cfg)

    def plafond_livre_actuel(self):
        """Total livré max (article + port + protection)."""
        from searcher import PLAFOND_GLOBAL_CENTIMES, plafond_iphone_centimes

        if self.mode_auto:
            import pilote
            state = pilote.charger(self.root)
            if not (state.get("arme") and state.get("confirme")):
                return 0
            brut = state.get("plafond_euros", self.cfg.get("plafond_livre_euros", self.cfg["plafond_euros"]))
            try:
                cap = cents(brut)
            except (TypeError, ValueError, OverflowError):
                LOG.warning(pilote.MOTIF_PLAFOND_ILLISIBLE)
                return 0
            seuil = seuil_autocop_centimes(self.cfg)
            if seuil > 0:
                cap = min(cap, seuil)
            regle = getattr(self, "regle_auto", None)
            if isinstance(regle, dict) and regle.get("prix_max_livre"):
                try:
                    # Une règle ne peut que baisser le plafond propriétaire, jamais le relever.
                    cap = min(cap, cents(regle.get("prix_max_livre")))
                except (TypeError, ValueError):
                    pass
            return min(cap, PLAFOND_GLOBAL_CENTIMES)
        if (getattr(self, "annonce_en_cours", None) or {}).get("niche") == "iphone":
            return max(plafond_livre_centimes(self.cfg), plafond_iphone_centimes(self.cfg))
        return plafond_livre_centimes(self.cfg)

    def _plafond_annonce(self, x):
        if self.mode_auto:
            return self.plafond_article_actuel()
        if (x or {}).get("niche") == "iphone":
            from searcher import plafond_iphone_centimes

            return plafond_iphone_centimes(self.cfg)
        return self.plafond_article_actuel()

    def motif_pause_urgence_autocop(self):
        """Relit pause_urgence juste avant un paiement auto. Fail-closed si illisible."""
        if not self.mode_auto:
            return ""
        try:
            from regles_autocop import lire_pause_urgence_securite

            bloque, motif = lire_pause_urgence_securite(self.root)
            return motif if bloque else ""
        except Exception:
            return (
                "regles_autocop.json corrompu ou illisible. "
                "Autocop bloqué (fail-closed). Aucun clic Payer."
            )

    def valid(self, x, checkout=False):
        age_max = FRAICHEUR_CHECKOUT_S if (checkout or self.pending) else FRAICHEUR_ALERTE_S
        base = (
            not (self.root / "STOP").exists()
            and not (self.root / "PAUSE").exists()
            and 0 <= time.time() - x["ts"] <= age_max
            and not x["motif"]
            and x["disponible"] is True
            and 0 < x["prix"] <= self._plafond_annonce(x)
        )
        if not base:
            return False
        if self.mode_auto and (
            x.get("doute_description") or x.get("blocage_autocop")
        ):
            return False
        if self.mode_auto and motif_verrou_autocop_ddr5(
            x, getattr(self, "regle_auto", None)
        ):
            return False
        if self.mode_auto and self.motif_pause_urgence_autocop():
            return False
        if (x.get("niche") or "ddr5") == "iphone":
            return True
        return format_accepte(x.get("format") or "", self.cfg) and x["go"] in self.cfg["capacites"]

    def etat_fiche_accepte(self, etat, x):
        e = str(etat or "").strip().lower()
        if e in ETATS_STANDARD:
            return True
        if e != "satisfaisant":
            return False
        if (x.get("niche") or "") != "iphone":
            return False
        regle = getattr(self, "regle_auto", None)
        if isinstance(regle, dict):
            if regle.get("exiger_zero_defaut"):
                return False
            if regle.get("defauts_autorises") or "reparer" in str(regle.get("id") or ""):
                return True
        return bool(x.get("pannes") or x.get("profil_iphone") == "reparable")

    def _journaliser_checkout(self, x, statut, resultat=""):
        try:
            from journal_checkout import enregistrer_checkout

            metrics = self.derniere_latence or {}
            enregistrer_checkout(
                annonce_id=str((x or {}).get("id") or ""),
                titre=(x or {}).get("titre") or "",
                prix=(x or {}).get("prix") or 0,
                niche=(x or {}).get("niche") or "ddr5",
                detection_ms=metrics.get("detection_ms") or 0,
                checkout_ms=metrics.get("checkout_ms") or 0,
                statut=statut,
                root=self.root,
                resultat=str(resultat or "")[:180],
            )
        except Exception:
            LOG.warning("Journal checkout indisponible")

    def _photos_annonce_brutes(self, x):
        if not isinstance(x, dict):
            return []
        for cle in ("photos", "photo_urls", "images", "photo", "image"):
            val = x.get(cle)
            if val:
                if isinstance(val, (list, tuple)):
                    return list(val)
                return [val]
        return []

    def _photos_annonce(self, x):
        bruts = self._photos_annonce_brutes(x)
        if not bruts:
            return []
        try:
            from vision_antipiege import filtrer_sources_photos

            return filtrer_sources_photos(bruts)
        except Exception:
            return bruts

    async def verifier_vision_iphone(self, x):
        """Anti-piège photo. Désactivable, sans clé API. Piège détecté = arrêt."""
        if (x.get("niche") or "") != "iphone":
            return True, ""
        if not self.cfg.get("vision_antipiege", True):
            return True, ""
        bruts = self._photos_annonce_brutes(x)
        photos = self._photos_annonce(x)
        if not photos:
            # Aucune photo sur la fiche : repli historique. Photos présentes mais
            # toutes filtrées / hors produit : AUTOBUY manuel OK, auto fail-closed.
            if bruts and self.mode_auto:
                return False, "Vision anti-piège : photos absentes après filtrage. Aucun paiement auto."
            return True, ""
        try:
            from vision_antipiege import (
                _SIGNAUX_PHOTO_NON_ANALYSABLE,
                analyser_photos_iphone,
                fusionner_verdict_iphone,
            )

            # Téléchargements HTTP synchrones : hors boucle asyncio pour ne pas geler le bot.
            photo = await asyncio.to_thread(analyser_photos_iphone, photos, cfg=self.cfg)
            fusion = fusionner_verdict_iphone(x, photo)
        except Exception:
            # Timeout / réseau : jamais de crash checkout. Un clic AUTOBUY manuel
            # ne doit pas être bloqué par une photo illisible.
            if not self.mode_auto:
                return True, ""
            return False, "Vision anti-piège indisponible. Validation manuelle. Aucun paiement."
        photo_v = fusion.get("verdict_photo") if isinstance(fusion.get("verdict_photo"), dict) else {}
        signaux = list(fusion.get("signaux") or []) + list(photo_v.get("signaux") or [])
        piege_reel = bool(
            fusion.get("blocage_autocop")
            or fusion.get("risque") == "eleve"
            or photo_v.get("risque") == "eleve"
        )
        if piege_reel:
            return False, "Piège photo détecté. Validation manuelle. Aucun paiement."
        non_analysable = any(s in _SIGNAUX_PHOTO_NON_ANALYSABLE or s == "aucune_photo_produit" for s in signaux)
        if non_analysable and not piege_reel:
            # Photo illisible, téléchargement raté ou hors produit : pas un piège.
            # AUTOBUY manuel reste possible ; le mode auto reste fail-closed.
            if not self.mode_auto:
                return True, ""
            return False, "Vision anti-piège : photos illisibles ou rejetées. Aucun paiement auto."
        if not fusion.get("ok", True):
            if not self.mode_auto:
                return True, ""
            return False, "Piège photo détecté. Validation manuelle. Aucun paiement."
        if fusion.get("action") == "validation_manuelle" and self.mode_auto:
            return False, "Vision prudente : validation manuelle. Aucun paiement auto."
        return True, ""

    def controle_crm(self, x, total=None):
        try:
            depense = self.depense_journaliere()
            montant = x.get("prix") if total is None else total
            return motif_refus_crm(self.root, x, montant, depense, self.cfg)
        except Exception:
            LOG.warning("Contrôle CRM illisible : achat refusé.", exc_info=True)
            return "Contrôle CRM illisible. Blocage prudent. Aucun paiement."

    async def execute(self, x):
        url_annonce = x.get("url") if isinstance(x, dict) else None
        if not url_vinted_achat_valide(url_annonce):
            return "URL hors Vinted refusée. Aucun accès navigateur ni achat."
        if self.lock.locked() or self.pending:
            return "Une commande est déjà en cours. Aucun ordre en attente."
        async with self.lock:
            valide = self.valid(x)
            if valide and simulation_active(self.cfg):
                resultat = await asyncio.to_thread(_simuler, self.root, x, self.mode_auto)
                self._journaliser_checkout(x, "simulation", resultat)
                return resultat
            if not valide and self.mode_auto and not simulation_active(self.cfg):
                import pilote as P
                if P.plafond_illisible(P.charger(self.root)):
                    LOG.warning(P.MOTIF_PLAFOND_ILLISIBLE)
                    self._journaliser_checkout(x, "abort", P.MOTIF_PLAFOND_ILLISIBLE)
                    return P.MOTIF_PLAFOND_ILLISIBLE
            if not valide or not await asyncio.to_thread(latest, self.root, x, auto=self.mode_auto):
                self._journaliser_checkout(x, "abort", "Annonce expirée, modifiée ou déjà traitée.")
                return "Annonce expirée, modifiée ou déjà traitée."
            if x.get("source") == "crm_autobuy":
                refus_crm = self.controle_crm(x)
                if refus_crm:
                    self._journaliser_checkout(x, "abort", refus_crm)
                    return refus_crm
            from securite_vinted import autoriser_checkout_reel, pause_humaine

            garde = autoriser_checkout_reel(self.root, x, self.cfg)
            if not garde.get("ok"):
                await self.alerter_urgence(garde.get("motif") or "Checkout bloqué (anti-ban).")
                return garde.get("motif") or "Checkout bloqué (anti-ban)."
            await pause_humaine("ui")
            page = await self.assurer_page()
            if not permitted(self.cfg) or page is None:
                return "Achat désactivé."
            self.page = page
            self._paiement_engage = False
            self._t_exec = time.perf_counter()
            try:
                async with asyncio.timeout(TIMEOUT_PARCOURS_S):
                    resultat = await self.checkout(x)
                latence = self.texte_latence()
                if latence and latence not in str(resultat):
                    resultat = f"{resultat} · {latence}"
                statut = "paiement" if self._paiement_engage else "abort"
                self._journaliser_checkout(x, statut, resultat)
                return resultat
            except TimeoutError:
                LOG.warning("Timeout checkout pour %s", (x or {}).get("id"))
                await self.alerter_urgence(
                    "Checkout interrompu : délai dépassé. Vérifie Edge. Aucun nouvel essai automatique."
                )
                msg = "Délai du parcours dépassé. Vérifie Edge. Aucun nouvel essai automatique."
                self._journaliser_checkout(x, "timeout", msg)
                return msg
            finally:
                # Un échec / abort ne doit jamais laisser pending=True.
                # Après un clic Payer, pending reste True : la session est engagée.
                if not self._paiement_engage:
                    self.pending = False
                    await self.rechauffer_page()


    async def alleger_onglet_checkout(self, p):
        """Bloque images, médias, polices et traceurs sur l'onglet d'achat (une fois)."""
        if self._blocage_checkout_pose or p is None or not hasattr(p, "route"):
            return
        try:
            await p.route("**/*", _bloquer_ressource)
            self._blocage_checkout_pose = True
        except Exception:
            pass

    def _chrono(self, debut, mode, t_nav=None, t_pret=None):
        now = time.perf_counter()
        self.chrono_checkout = dict(
            mode=mode,
            t_nav_ms=round((t_nav - debut) * 1000, 1) if t_nav else None,
            t_checkout_pret_ms=round((t_pret - debut) * 1000, 1) if t_pret else None,
            t_total_ms=round((now - debut) * 1000, 1),
        )
        return self.chrono_checkout

    async def tenter_checkout_direct(self, p, x, ident, cap_livre):
        """Ouvre directement l'URL de checkout. Renvoie la page si le récapitulatif
        de CETTE annonce est vérifiable, sinon None (repli sur la fiche).

        Un CAPTCHA ou un 403/429 n'est jamais contourné : on renvoie "defi".
        """
        url = url_checkout_directe(x.get("url"))
        if not url or p is None:
            return None
        await self.alleger_onglet_checkout(p)
        try:
            response = await p.goto(url, wait_until="domcontentloaded", timeout=7000)
        except Exception:
            return None
        statut = getattr(response, "status", None) if response else None
        if statut in (403, 429):
            return "defi"
        if not response or statut != 200:
            return None
        if not CHECKOUT.match(p.url or ""):
            return None
        defi = await self.defi_visible(p)
        if defi:
            return "defi:" + defi
        args = dict(
            id=ident, prix=x["prix"], max=cap_livre, payer=False, attendu=None, titre=x.get("titre"),
            # Lecture seule du benchmark : autorise un checkout sans lien /items/, jamais un paiement.
            simulation=bool(self.arret_avant_payer or self.cfg.get("dry_run", True)),
        )
        fin = time.monotonic() + DELAI_CHECKOUT_DIRECT_S
        while time.monotonic() < fin:
            if not CHECKOUT.match(getattr(p, "url", "") or ""):
                return None
            try:
                if await p.evaluate(CONTROLE, args):
                    return p
            except Exception:
                pass
            await asyncio.sleep(0.05)
        return None

    async def simuler_jusqu_au_paiement(self, x):
        """Benchmark dry-run strict : parcours réel jusqu'au bouton Payer prêt.

        Ne clique JAMAIS sur Payer, n'enregistre aucun ordre, quel que soit dry_run.
        """
        url_annonce = x.get("url") if isinstance(x, dict) else None
        if not url_vinted_achat_valide(url_annonce):
            return "URL hors Vinted refusée. Aucun accès navigateur ni achat."
        page = await self.assurer_page()
        if page is None:
            return "Fenêtre Edge d'achat indisponible."
        self.page = page
        self._paiement_engage = False
        self._t_exec = time.perf_counter()
        precedent = self.arret_avant_payer
        self.arret_avant_payer = True
        try:
            async with asyncio.timeout(TIMEOUT_PARCOURS_S):
                return await self.checkout(x)
        finally:
            self.arret_avant_payer = precedent
            self.pending = False

    async def checkout(self, x):
        if os.environ.get("RESELL_SIMULATION_V1") == "1":
            return "Simulation verrouillée. Aucun paiement."
        p = self.page
        self._paiement_engage = False
        try:
            return await self._checkout(x, p)
        finally:
            if not self._paiement_engage:
                self.pending = False

    async def _checkout(self, x, p):
        t_detect = time.perf_counter()
        self._t_checkout = None
        self._detection_ms = None
        try:
            return await self._checkout_parcours(x, p, t_detect)
        finally:
            self._clore_latence(
                x, t_detect, self._t_checkout, self._detection_ms
            )

    async def _checkout_parcours(self, x, p, t_detect):
        if p is None or p.is_closed() or urlsplit(p.url).path.startswith(("/checkout", "/payment")):
            return "Vérifie la fenêtre Edge avant tout achat."
        self.annonce_en_cours = x
        ident = id_annonce_vinted(x["url"]) or x["url"].rsplit("/", 1)[1].split("-", 1)[0]
        import pilote as P
        if (self.mode_auto or (x.get("source") == "crm_autobuy" and not self.arret_avant_payer and not simulation_active(self.cfg))) and P.plafond_illisible(P.charger(self.root)):
            LOG.warning(P.MOTIF_PLAFOND_ILLISIBLE)
            return P.MOTIF_PLAFOND_ILLISIBLE
        cap_article = self.plafond_article_actuel()
        cap_livre = self.plafond_livre_actuel()
        if x.get("source") == "crm_autobuy" and not self.arret_avant_payer and not simulation_active(self.cfg):
            refus_crm = self.controle_crm(x)
            if refus_crm:
                return refus_crm
            cap_livre = min(cap_livre, plafond_livre_centimes(self.cfg),
                            x.get("plafond_livre_crm", cap_livre))
        from securite_vinted import detecter_signal_antibot, pause_humaine, signaler_pause_antibot

        if hasattr(p, "route"):
            await self.alleger_onglet_checkout(p)

        mode = "repli"
        direct = None
        if (
            self.cfg.get("checkout_direct", False)
            and hasattr(p, "route")
            and url_checkout_directe(x.get("url"))
            and isinstance(x.get("prix"), int)
            and x["prix"] <= cap_article
        ):
            direct = await self.tenter_checkout_direct(p, x, ident, cap_livre)
        t_nav = time.perf_counter()
        if isinstance(direct, str) and direct.startswith("defi"):
            from securite_vinted import signaler_pause_antibot as _pause

            motif = direct.split(":", 1)[1] if ":" in direct else "vérification"
            _pause(self.root, f"Pause anti-ban : {motif} au checkout direct", self.cfg)
            await self.alerter_urgence(
                f"URGENT · {motif.upper()} détecté au checkout direct. Validation manuelle requise. Aucun contournement."
            )
            self._chrono(t_detect, "direct", t_nav)
            return "Vérification anti-bot ou bancaire. Pause. Aucun paiement."
        if direct is not None:
            mode = "direct"
            p = direct
            ok_vision, motif_vision = await self.verifier_vision_iphone(x)
            if not ok_vision:
                self._chrono(t_detect, mode, t_nav)
                return motif_vision
            if not await asyncio.to_thread(latest, self.root, x, auto=self.mode_auto) or not self.valid(x, checkout=True):
                self._chrono(t_detect, mode, t_nav)
                return "Alerte révoquée."
            self._detection_ms = (time.perf_counter() - t_detect) * 1000
            self.pending = True
            self._t_checkout = time.perf_counter()
            return await self._checkout_recapitulatif(x, p, ident, None, cap_livre, t_detect, t_nav, mode)

        # Repli : fiche classique puis clic « Acheter » (sans détour inutile par /).
        await pause_humaine("ui")
        response = await p.goto(x["url"], wait_until="domcontentloaded", timeout=15000)
        statut = getattr(response, "status", None) if response else None
        signal = detecter_signal_antibot(statut=statut)
        if signal:
            signaler_pause_antibot(self.root, f"Pause anti-ban : {signal}", self.cfg)
            await self.alerter_urgence(
                f"URGENT · {signal} détecté. Pause immédiate. Aucun contournement."
            )
            return "Vérification anti-bot ou bancaire. Pause. Aucun paiement."
        if not response or response.status != 200:
            return "Annonce inaccessible. Aucun nouvel essai."
        defi = await self.defi_visible(p)
        if defi:
            signaler_pause_antibot(self.root, f"Pause anti-ban : {defi}", self.cfg)
            await self.alerter_urgence(
                f"URGENT · {defi.upper()} détecté avant achat. Validation manuelle requise. Aucun contournement."
            )
            return "Vérification anti-bot ou bancaire. Pause. Aucun paiement."
        f = await (
            await p.wait_for_function(READY, arg=ident, polling=20, timeout=8000)
        ).json_value()
        try:
            await p.wait_for_function(BOUTON_ACHETER_HYDRATE, polling=50, timeout=12000)
        except Exception:
            pass
        protege = cents(f["protege"]) if f.get("protege") else None
        if (
            f["titre"] != x["titre"]
            or f["description"] != x["description"]
            or not self.etat_fiche_accepte(f.get("etat"), x)
            or cents(f["prix"]) != x["prix"]
            or cents(f["affiche"]) != x["prix"]
            or x["prix"] > cap_article
            or protege is None
            or not x["prix"] <= protege <= cap_livre
        ):
            return "La fiche ou le prix diffère de l’alerte. Arrêt."
        ok_vision, motif_vision = await self.verifier_vision_iphone(x)
        if not ok_vision:
            return motif_vision
        if not await asyncio.to_thread(latest, self.root, x, auto=self.mode_auto) or not self.valid(x, checkout=True):
            return "Alerte révoquée."
        detection_ms = (time.perf_counter() - t_detect) * 1000
        self._detection_ms = detection_ms
        self.pending = True
        t_checkout = time.perf_counter()
        self._t_checkout = t_checkout
        # Titre / prix / état validés : clic Acheter immédiat pour réserver.
        if not await p.evaluate(VERIFY, dict(id=ident, snapshot=f)):
            return "Fiche non vérifiable."
        # Checkout : même onglet ou nouvel onglet. Réaction rapide + relance
        # propre du clic « Acheter » (jamais Payer) si le bouton n'était pas encore hydraté.
        checkout_page = None
        dernier_clic = time.monotonic()
        relances_clic = 0
        try:
            await p.wait_for_url(CHECKOUT, wait_until="commit", timeout=4000)
            checkout_page = p
        except Exception:
            ctx = getattr(self, "pw_context", None)
            fin = time.monotonic() + ATTENTE_CHECKOUT_S  # ouverture déjà vue à ~40-70 s
            for i in range(2400):
                if time.monotonic() > fin:
                    break
                await asyncio.sleep(0.05)
                pret = False
                try:
                    pret = bool(CHECKOUT.match(p.url)) or bool(await p.evaluate(CHECKOUT_PRET))
                except Exception:
                    pret = bool(CHECKOUT.match(getattr(p, "url", "")))
                if pret:
                    checkout_page = p
                    break
                if ctx is not None:
                    for q in ctx.pages:
                        if CHECKOUT.match(q.url):
                            checkout_page = q
                            break
                    if checkout_page:
                        break
                if (
                    relances_clic < 2
                    and time.monotonic() - dernier_clic >= 2.5
                    and "/items/" in (getattr(p, "url", "") or "")
                ):
                    try:
                        en_cours = bool(await p.evaluate(BOUTON_ACHETER_EN_COURS))
                    except Exception:
                        en_cours = True
                    if not en_cours:
                        try:
                            if await p.evaluate(VERIFY, dict(id=ident, snapshot=f)):
                                relances_clic += 1
                                dernier_clic = time.monotonic()
                        except Exception:
                            pass
                if i % 60 == 59:
                    if p.is_closed():
                        break
                    defi_attente = await self.defi_visible(p)
                    if defi_attente:
                        signaler_pause_antibot(self.root, f"Pause anti-ban : {defi_attente}", self.cfg)
                        await self.alerter_urgence(
                            f"URGENT · {defi_attente.upper()} détecté avant récapitulatif. Validation manuelle requise. Aucun contournement."
                        )
                        return "Vérification anti-bot ou bancaire. Pause. Aucun paiement."
        if not checkout_page:
            return "Le récapitulatif ne s'est pas ouvert. Aucun paiement."
        p = checkout_page
        defi = await self.defi_visible(p)
        if defi:
            from securite_vinted import signaler_pause_antibot

            signaler_pause_antibot(self.root, f"Pause anti-ban : {defi}", self.cfg)
            await self.alerter_urgence(
                f"URGENT · {defi.upper()} détecté au récapitulatif. Validation manuelle requise. Aucun contournement."
            )
            return "Vérification anti-bot ou bancaire. Pause. Aucun paiement."
        return await self._checkout_recapitulatif(x, p, ident, f, cap_livre, t_detect, t_nav, mode)

    async def _checkout_recapitulatif(self, x, p, ident, f, cap_livre, t_detect, t_nav, mode):
        if self.mode_auto:
            import pilote as P
            if P.plafond_illisible(P.charger(self.root)):
                LOG.warning(P.MOTIF_PLAFOND_ILLISIBLE)
                return P.MOTIF_PLAFOND_ILLISIBLE
        # Empreinte d'identité : posée APRÈS vérification de la fiche, sur la page de
        # checkout (sessionStorage survit à la navigation dans le même onglet).
        # Best-effort : certains documents refusent sessionStorage ; l'identité reste
        # alors assurée par le lien /items/ visible du checkout.
        # Jamais en mode direct : l'empreinte ne vaut que si la fiche a été vérifiée.
        if mode != "direct":
            try:
                await p.evaluate("id=>sessionStorage.setItem('__autobuyIdentity', String(id))", ident)
            except Exception:
                pass
        args = dict(
            id=ident, prix=x["prix"], max=cap_livre, payer=False, attendu=None, titre=(f["titre"] if f else x.get("titre")),
            # Lecture seule du benchmark : autorise un checkout sans lien /items/, jamais un paiement.
            simulation=bool(self.arret_avant_payer or self.cfg.get("dry_run", True)),
        )
        # Total stable : lectures rapprochées (0,08 s) bornées à 20 s de rendu.
        # Limite en temps réel : sur un PC chargé, une lecture prend plus de 0,1 s.
        total = None
        prev = None
        fin = time.monotonic() + ATTENTE_TOTAL_S
        for i in range(250):
            if time.monotonic() > fin:
                break
            v = await p.evaluate(CONTROLE, args)
            if v and v == prev:
                total = v
                break
            prev = v
            await asyncio.sleep(0.08)
        if not total:
            return "Récapitulatif non vérifiable. Aucun paiement."
        if total > cap_livre:
            return "Total livré au-dessus du plafond. Aucun paiement."
        if self.mode_auto and (x.get("niche") or "ddr5") == "ddr5" and total > 5000:
            return "Total livré au-dessus du plafond propriétaire 50 €. Aucun paiement."
        if await p.evaluate(CONTROLE, args) != total or not self.valid(x, checkout=True):
            return "Total instable ou arrêt demandé. Aucun paiement."
        # Point relais : vérifier la liste blanche avant tout paiement.
        relais = self.relais_autorises()
        if relais and not await p.evaluate(RELAIS_OK, relais):
            return "Point relais absent de la liste blanche. Aucun paiement."
        # Aucun paiement si un champ de carte bancaire apparaît : validation manuelle uniquement.
        if await p.evaluate(CARTE_VISIBLE):
            return "Champ de carte bancaire demandé : paiement manuel. Aucun clic du bot."
        # ORDRE AUTOMATIQUE (autocop) : revalidation du VRAI total frais compris
        # contre la limite quotidienne indépendante, panneaux valides obligatoires,
        # dans la même transaction d'enregistrement que l'ordre lui-même.
        if self.mode_auto:
            import pilote as P

            motif_niche = motif_verrou_autocop_ddr5(x, getattr(self, "regle_auto", None))
            if motif_niche:
                return motif_niche
            etat = P.charger(self.root)
            if not (etat.get("arme") and etat.get("confirme")):
                return "Pilote désarmé en cours de parcours. Aucun paiement."
            programmable = bool(isinstance(self.regle_auto, dict) and self.regle_auto.get("programmable"))
            if programmable:
                from regles_autocop import trouver as trouver_regle

                actuelle = trouver_regle(self.root, self.regle_auto.get("id"))
                if not actuelle or not actuelle.get("actif") or actuelle.get("mode") != "autocop":
                    return "Règle modifiée. Aucun paiement."
                if not P.regle_programmable_ok(x, actuelle, P.budget_centimes(etat)):
                    return "Règle modifiée. Aucun paiement."
            elif self.regle_auto not in etat.get("regles", []) or not P.correspond(x, self.regle_auto, P.budget_centimes(etat)):
                return "Règle modifiée. Aucun paiement."
            depense = self.depense_journaliere()
            if depense is None:
                return "Dépense du jour incertaine. Blocage prudent. Aucun paiement."
            budget_quotidien = P.budget_centimes(etat)
            if P.plafond_illisible(etat):
                LOG.warning(P.MOTIF_PLAFOND_ILLISIBLE)
                return P.MOTIF_PLAFOND_ILLISIBLE
            # Plafond PAR COMMANDE auto : total LIVRÉ, etat['plafond_euros'] sinon config.
            plafond_cmd = (
                P.centimes(etat["plafond_euros"])
                if "plafond_euros" in etat
                else plafond_livre_centimes(self.cfg)
            )
            if plafond_cmd is None:
                plafond_cmd = plafond_livre_centimes(self.cfg)
            reste = min(plafond_cmd, budget_quotidien - depense)
            if total > reste:
                return "Total au-dessus du budget quotidien restant. Aucun paiement."
            if hasattr(self, "panneaux") and self.panneaux is not None:
                try:
                    # valide() est SYNCHRONE sans paramètre : False = refus.
                    if not self.panneaux.valide():
                        return "Validation des panneaux refusée. Aucun paiement."
                except Exception:
                    return "Panneaux injoignables. Blocage prudent. Aucun paiement."
            else:
                return "Aucun canal de traçabilité. Aucun paiement automatique."
        defi = await self.defi_visible(p)
        if defi:
            from securite_vinted import signaler_pause_antibot

            signaler_pause_antibot(self.root, f"Pause anti-ban : {defi}", self.cfg)
            await self.alerter_urgence(
                f"URGENT · {defi.upper()} détecté avant paiement. Validation manuelle requise. Aucun contournement."
            )
            return "Vérification anti-bot ou bancaire. Pause. Aucun paiement."
        from securite_vinted import pause_humaine

        await pause_humaine("payer")
        if self.mode_auto:
            import pilote as P
            if P.plafond_illisible(P.charger(self.root)):
                LOG.warning(P.MOTIF_PLAFOND_ILLISIBLE)
                return P.MOTIF_PLAFOND_ILLISIBLE
        # Contrôle final strict juste avant Payer : DDR5 auto ≤ 50 € livré.
        if self.mode_auto and (x.get("niche") or "ddr5") == "ddr5":
            if total > 5000 or total > self.plafond_livre_actuel():
                return "Total livré au-dessus du plafond propriétaire 50 €. Aucun paiement."
        motif_pause = self.motif_pause_urgence_autocop()
        if motif_pause:
            return motif_pause
        # Benchmark / simulation stricte : bouton Payer prêt, on s'arrête AVANT tout clic.
        if self.arret_avant_payer or simulation_active(self.cfg):
            pret = False
            try:
                pret = bool(await p.evaluate(BOUTON_PAYER_PRET))
            except Exception:
                pret = False
            self._chrono(t_detect, mode, t_nav, time.perf_counter())
            if not pret:
                return "Simulation : récapitulatif lu mais bouton Payer non prêt. Aucun clic Payer."
            return (
                f"Simulation : bouton Payer prêt ({total / 100:.2f} € livré). "
                "Arrêt avant paiement, aucun clic Payer."
            )
        options = {}
        if os.environ.get("RESELL_REEL_V1") == "1":
            regle = getattr(self, "regle_auto", None) or {}
            if not self.mode_auto or not regle.get("programmable"):
                return "Resell V1 : seules les trois règles DDR5 confirmées sont autorisées."
            options["regle_v1"] = regle.get("id")
        if x.get("source") == "crm_autobuy":
            refus_crm = self.controle_crm(x, total)
            if refus_crm:
                return refus_crm
            options["cfg_crm"] = self.cfg
            args = {**args, "max": min(cap_livre, plafond_livre_centimes(self.cfg),
                                       x.get("plafond_livre_crm", cap_livre))}
        if not await asyncio.to_thread(
            latest, self.root, x, True, total, self.mode_auto, **options
        ) or not self.valid(x, checkout=True):
            return "Ordre bloqué ou déjà enregistré."
        if self.arret_avant_payer or simulation_active(self.cfg):
            return "Simulation verrouillée. Aucun paiement."
        try:
            import crm

            crm.enregistrer_achat(self.root, x, total)
            crm.noter_flux(self.root, x, decision="achete", raison="ordre réservé")
        except Exception:
            pass
        self._chrono(t_detect, mode, t_nav, time.perf_counter())
        # Engagé AVANT le clic : si la page navigue aussitôt, la réponse se perd
        # alors que le paiement est parti. Seul un refus explicite libère le moteur.
        if self.arret_avant_payer or simulation_active(self.cfg):
            return "Simulation verrouillée. Aucun paiement."
        self._paiement_engage = True
        if (
            await p.evaluate(CONTROLE, {**args, "attendu": total, "payer": True})
            != total
        ):
            self._paiement_engage = False
            return "Contrôle final refusé. Vérifie Edge."
        # Un refus avant Payer (prix, frais, relais) ne compte pas : un nouvel
        # essai légitime sur la même annonce reste possible. Le cooldown,
        # l'anti-doublon et les plafonds ne s'arment qu'après un clic Payer réel.
        from securite_vinted import noter_autocop, noter_checkout

        noter_checkout(self.root, x, cfg=self.cfg, statut="paiement")
        if self.mode_auto:
            noter_autocop(self.root, x, statut="paye", cfg=self.cfg)
        motif = await self.defi_visible(p)
        if not motif:
            motif = await self.surveiller_defi(p, tours=4)
        if motif:
            await self.alerter_urgence(
                f"URGENT · {motif.upper()} après demande de paiement. "
                "Valide manuellement dans Edge / ta banque. Aucun contournement."
            )
            return (
                f"Paiement demandé pour {total / 100:.2f} € livré. "
                f"{motif.upper()} détecté : pause, validation manuelle. Achat non confirmé."
            )
        return f"Paiement demandé pour {total / 100:.2f} € livré. Vérifie Edge et ta banque. Achat non confirmé."
