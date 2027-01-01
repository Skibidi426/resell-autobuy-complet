"""Producteur Vinted.fr : pages catalogue normales, profil navigateur persistant.

Aucun contournement de CAPTCHA ni de protection anti-bot. En cas de refus
(403, 429, page de vérification, session bloquée), le producteur s'arrête
poliment et attend. Les fiches sont déposées dans <root>/entree/*.json,
contrat déjà lu par searcher.scan().
"""
from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
import html
import json
import logging
import os
import random
import re
import time
import uuid
from pathlib import Path
from urllib.parse import urlencode

from fichiers import lire_json
from searcher import canonical, cents, clean, database, plafond_recherche_centimes

log = logging.getLogger("vinted_searcher")

VINTED = "https://www.vinted.fr"
BACKOFF_BASE_S = 30
BACKOFF_MAX_S = 900
FICHIER_ALERTES = "alertes_vinted.jsonl"
_ALERTE = {"cb": None, "root": None}
_ROTATION = {"i": 0}
_ECHECS = {"n": 0}
FICHIER_ACCUSES = "alertes_discord.sqlite"
RE_ID_LIEN = re.compile(r"/items/([1-9][0-9]{0,17})")
RE_PRIX = re.compile(r"(\d+(?:[.,]\d{1,2})?)\s*€")
RE_IMG = re.compile(
    r'<img\b[^>]*data-testid="product-item-id-(\d+)--image--img"[^>]*>', re.I
)
RE_ATTR = re.compile(r'(?<![\w-])([\w-]+)="([^"]*)"')
RE_LIEN = re.compile(r'href="(/items/(\d+)[^"?#]*)')
RE_ALT = re.compile(
    r"^(?P<titre>.*?)(?:, marque: .*?)?(?:, état: (?P<etat>.*?))?, "
    r"(?P<prix>\d+(?:[.,]\d+)?)\s*€",
    re.S,
)
RE_LDJSON = re.compile(
    r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', re.S | re.I
)
# Scripts Cloudflare bénins (`/cdn-cgi/challenge-platform/scripts/...`) ne sont
# PAS un refus. Seuls l'interstitiel `/h/`, un vrai challenge, 403/429 le sont.
RE_REFUS = re.compile(
    r"captcha-delivery\.com|cf-chl-|/cdn-cgi/challenge-platform/h/|"
    r"Ta session a été bloquée|id=\"challenge-|"
    r"<title>\s*(?:Just a moment|Access denied|Attention Required)",
    re.I,
)
ANNONCE_RETIREE = (404, 410)
RE_TITRE_REFUS = re.compile(r"<title>\s*(?:Just a moment|Access denied|Attention Required)", re.I)
RE_LIEN_ANNONCE = re.compile(r'''<a\b[^>]*\shref=["'](?:https://www\.vinted\.fr)?/items/\d+''', re.I)
RE_JUNK_CATALOGUE = re.compile(
    r"(?<!\w)(?:ddr[ -]?[34]|ecc|hs|pour pieces|boite vide|radiateur seul|"
    r"waterblock|coque|verre trempe)(?!\w)",
    re.I,
)
Q_JSON = r'\\?"'
RE_AVIS = re.compile(Q_JSON + r"feedback_count" + Q_JSON + r":(\d+)")
RE_NOTE = re.compile(Q_JSON + r"feedback_reputation" + Q_JSON + r":([\d.]+)")
RE_NOM = re.compile(Q_JSON + r"login" + Q_JSON + r":" + Q_JSON + r"([^\"\\]{1,60})" + Q_JSON)
RE_LOGIN_HTML = re.compile(
    r'data-testid="[^"]*(?:username|owner-name|seller-name)[^"]*"[^>]*>([^<]{1,60})',
    re.I,
)
RE_VENDEUR_UI = re.compile(
    r"(?:s'inscrire|se connecter|inscription|connexion|sign up|log in|sign in|register|accedi|registrati|anmelden|einloggen|\|)",
    re.I,
)


def _vendeur_valide(nom):
    texte = html.unescape(str(nom or "")).strip()
    if len(texte) < 2 or len(texte) > 60:
        return ""
    if RE_VENDEUR_UI.search(texte):
        return ""
    return texte

EXTRAIRE_CATALOGUE = r"""() => {
  const vus = new Set();
  const out = [];
  const splitTitre = (s) => {
    s = String(s || '').replace(/^[\s,]+/, '').replace(/\s+/g, ' ').trim();
    const m = s.match(/,\s*(?:marque|brand|état|etat|condition|modèle|modele|model|taille|size|prix|price)\s*:/i);
    if (m) s = s.slice(0, m.index).trim();
    s = s.replace(/,?\s*(?:€\s*)?\d+(?:[.,]\d{1,2})?\s*€.*$/i, '').trim();
    return s;
  };
  const montants = (s) => {
    const t = String(s || '').replace(/[\u00a0\u202f]/g, ' ');
    const found = [];
    const re = /(?:€\s*(\d+(?:[.,]\d{1,2})?)|(\d+(?:[.,]\d{1,2})?)\s*€)/g;
    let m;
    while ((m = re.exec(t))) found.push((m[1] || m[2] || '').replace(',', '.'));
    return found;
  };
  const slugTitre = (href) => {
    try {
      const p = new URL(href, location.origin).pathname;
      const m = p.match(/\/items\/\d+-([^/?#]+)/);
      return m ? decodeURIComponent(m[1]).replace(/-/g, ' ').trim() : '';
    } catch { return ''; }
  };
  const carteDe = (el) => {
    if (!el) return null;
    return el.closest('[data-testid="grid-item"], [class*="feed-grid__item"], [class*="new-item-box"], article, [data-testid^="product-item-id-"]')
      || el.parentElement;
  };
  const texteDe = (el) => (el && (el.innerText || el.textContent) || '').trim();
  const attr = (el, nom) => (el && el.getAttribute && el.getAttribute(nom)) || '';

  const liens = [...document.querySelectorAll('a[href*="/items/"]')];
  for (const a of liens) {
    let id = null, href = '';
    try {
      const u = new URL(a.href, location.origin);
      if (u.origin !== location.origin) continue;
      const m = u.pathname.match(/^\/items\/([1-9][0-9]{0,17})/);
      if (!m) continue;
      id = m[1];
      href = u.pathname;
    } catch { continue; }
    if (vus.has(id)) continue;
    vus.add(id);
    const carte = carteDe(a) || a;
    const img = (carte && carte.querySelector('img')) || a.querySelector('img');
    let photo = attr(img, 'src') || attr(img, 'data-src') || '';
    if (photo.startsWith('//')) photo = 'https:' + photo;
    if (!/^https:\/\//i.test(photo) || /logo|avatar|sprite|icon|favicon|\.svg/i.test(photo)
        || /^(data|blob):/i.test(photo)) photo = '';
    else {
      try {
        const h = new URL(photo).hostname.toLowerCase();
        const ok = h === 'vinted.net' || h.endsWith('.vinted.net')
          || h === 'vinted.fr' || h.endsWith('.vinted.fr')
          || h === 'vinted.com' || h.endsWith('.vinted.com');
        if (!ok) photo = '';
      } catch { photo = ''; }
    }
    const labels = [
      attr(a, 'title'), attr(a, 'aria-label'),
      attr(carte, 'title'), attr(carte, 'aria-label'),
      attr(img, 'alt'), attr(img, 'title'),
    ];
    const titled = carte ? carte.querySelector('[title*="€"], [title*="marque:"], [title*="brand:"], [aria-label*="€"]') : null;
    if (titled) labels.push(attr(titled, 'title'), attr(titled, 'aria-label'));
    const hidden = a.querySelector('[id][hidden], span[hidden]');
    if (hidden) labels.push(texteDe(hidden));
    const desc = carte && carte.querySelector('[data-testid*="description-title"], [data-testid*="--title"], h2, h3');
    const descTxt = texteDe(desc);
    let titre = '';
    for (const lab of labels) {
      const t = splitTitre(lab);
      if (t && t.length > titre.length) titre = t;
    }
    if (!titre && descTxt && descTxt.length > 12) titre = splitTitre(descTxt);
    if (!titre) {
      const p = carte && carte.querySelector('p');
      const pt = splitTitre(texteDe(p));
      if (pt && pt.length > 12) titre = pt;
    }
    if (!titre) titre = slugTitre(a.href || href);

    const priceNode = carte && (
      carte.querySelector('[data-testid*="price-text"]')
      || carte.querySelector('[data-testid*="--price"]')
      || carte.querySelector('[data-testid*="price"]')
    );
    let prix = '';
    const prixSources = [texteDe(priceNode), ...labels, texteDe(carte), texteDe(a)];
    for (const src of prixSources) {
      const ms = montants(src);
      if (ms.length) { prix = ms[0]; break; }
    }
    const texte = (labels.filter(Boolean).join(' ') || texteDe(carte) || titre).slice(0, 500);
    out.push({
      id,
      url: 'https://www.vinted.fr/items/' + id,
      titre: titre.slice(0, 250),
      prix,
      texte,
      photo: photo || '',
      photos: photo ? [photo] : [],
    });
  }

  if (!out.length || out.every(x => !x.titre || !x.prix)) {
    const hydrate = [];
    const pushItem = (obj) => {
      if (!obj || typeof obj !== 'object') return;
      const prod = obj.productItem || obj.item || obj;
      const id = String(prod.id || obj.id || '');
      if (!/^[1-9][0-9]{0,17}$/.test(id) || vus.has('j'+id)) return;
      const titre = splitTitre(prod.title || prod.name || '');
      const price = prod.price || obj.price || {};
      const prix = String(price.amount || price.numeric || prod.price_numeric || '').replace(',', '.');
      if (!titre && !prix) return;
      vus.add('j'+id);
      const rawP = (prod.photo && (prod.photo.url || prod.photo.full_size_url)) || (Array.isArray(prod.photos) && prod.photos[0] && (prod.photos[0].url || prod.photos[0].full_size_url)) || '';
      const hPhoto = /^https:\/\//i.test(String(rawP)) ? String(rawP) : '';
      hydrate.push({
        id, url: 'https://www.vinted.fr/items/' + id,
        titre: titre.slice(0, 250), prix, texte: titre,
        photo: hPhoto,
        photos: hPhoto ? [hPhoto] : [],
      });
    };
    const walk = (n, depth) => {
      if (!n || depth > 8) return;
      if (Array.isArray(n)) { n.forEach(x => walk(x, depth+1)); return; }
      if (typeof n !== 'object') return;
      if (n.productItem || (n.id && (n.title || n.price))) pushItem(n);
      for (const v of Object.values(n)) walk(v, depth+1);
    };
    try {
      const nd = document.getElementById('__NEXT_DATA__');
      if (nd && nd.textContent) walk(JSON.parse(nd.textContent), 0);
    } catch {}
    if (hydrate.length) {
      const byId = Object.fromEntries(out.map(x => [String(x.id), x]));
      for (const h of hydrate) {
        const cur = byId[String(h.id)];
        if (!cur) out.push(h);
        else {
          if (!cur.titre) cur.titre = h.titre;
          if (!cur.prix) cur.prix = h.prix;
        }
      }
    }
  }
  return out;
}"""

ETAT_PAGE = r"""() => {
  const visible = e => e && e.getClientRects().length && e.checkVisibility({visibilityProperty:true,opacityProperty:true});
  const texte = (document.body && document.body.innerText) || '';
  if (/Ta session a été bloquée/i.test(texte.slice(0, 400))) return 'bloque';
  if ([...document.querySelectorAll('iframe[src*="captcha-delivery"],iframe[src*="captcha/"],[data-testid="captcha"]')].some(visible))
    return 'verification';
  return 'ok';
}"""

LIRE_FICHE = r"""() => {
  const titre = document.querySelector('h1')?.innerText.trim() || '';
  const blocs = [...document.querySelectorAll('script[type="application/ld+json"]')]
    .map(e => { try { return JSON.parse(e.textContent); } catch { return null; } })
    .filter(x => x && x['@type'] === 'Product');
  const produit = blocs.find(x => String(x.name || '').trim() === titre) || (blocs.length === 1 ? blocs[0] : null);
  if (!produit) return null;
  const offre = Array.isArray(produit.offers) ? produit.offers[0] : produit.offers;
  const prix = offre && offre.price != null ? String(offre.price) : '';
  const dispo = !!(offre && /InStock$/.test(String(offre.availability || '')));
  const html = document.documentElement ? document.documentElement.innerHTML : '';
  const avisM = html.match(/feedback_count\\?":(\d+)/) || html.match(/"feedback_count"\s*:\s*(\d+)/);
  const noteM = html.match(/feedback_reputation\\?":([\d.]+)/) || html.match(/"feedback_reputation"\s*:\s*([\d.]+)/);
  const vendeurOk = (v) => {
    const s = String(v || '').trim();
    if (s.length < 2 || s.length > 60) return '';
    if (/(?:s'inscrire|se connecter|inscription|connexion|sign up|log in|sign in|register|accedi|registrati|anmelden|einloggen|\|)/i.test(s)) return '';
    return s;
  };
  let vendeur = '';
  const membre = document.querySelector('[data-testid*="owner"] a[href*="/member/"], a[href*="/member/"]');
  if (membre) {
    vendeur = vendeurOk(membre.innerText);
    if (!vendeur) {
      const mHref = String(membre.getAttribute('href') || '').match(/\/member\/\d+-([^/?#]+)/);
      if (mHref) vendeur = vendeurOk(decodeURIComponent(mHref[1]).replace(/-/g, ' '));
    }
  }
  if (!vendeur) {
    const el = document.querySelector('[data-testid*="username"], [data-testid*="owner-name"], [data-testid*="seller-name"]');
    if (el) vendeur = vendeurOk(el.innerText);
  }
  if (!vendeur && avisM && avisM.index != null) {
    const zone = html.slice(Math.max(0, avisM.index - 400), avisM.index + 600);
    const nomM = zone.match(/\\?"(?:login|username)\\?"\s*:\s*\\?"([^"\\]{2,60})\\?"/);
    if (nomM) vendeur = vendeurOk(nomM[1]);
  }
  if (!vendeur) {
    const userM = html.match(/\\?"user\\?"\s*:\s*\{[^{}]{0,400}\\?"login\\?"\s*:\s*\\?"([^"\\]{2,60})\\?"/);
    if (userM) vendeur = vendeurOk(userM[1]);
  }
  let note = null;
  if (noteM) {
    const brut = parseFloat(noteM[1]);
    note = brut <= 1 ? Math.round(brut * 50) / 10 : brut;
  }
  const photos = [];
  const vues = new Set();
  const photoProduit = (brut) => {
    let u = String(brut || '').trim();
    if (!u || /^(data|blob|file|javascript):/i.test(u)) return '';
    if (u.startsWith('//')) u = 'https:' + u;
    if (!/^https:\/\//i.test(u)) return '';
    let hote = '';
    try { hote = new URL(u).hostname.toLowerCase(); } catch { return ''; }
    const okHote = hote === 'vinted.net' || hote.endsWith('.vinted.net')
      || hote === 'vinted.fr' || hote.endsWith('.vinted.fr')
      || hote === 'vinted.com' || hote.endsWith('.vinted.com');
    if (!okHote) return '';
    const bas = u.toLowerCase();
    if (/\.svg(?:\?|$)/.test(bas) || /logo|avatar|sprite|icon|favicon/.test(bas)) return '';
    if (hote.includes('assets.vinted.') || hote.startsWith('static-assets.')
        || hote.startsWith('marketplace-web-assets.')) return '';
    return u;
  };
  const pousser = (u) => {
    u = photoProduit(u);
    if (!u || vues.has(u) || photos.length >= 8) return;
    vues.add(u);
    photos.push(u);
  };
  const imgLd = produit.image;
  if (typeof imgLd === 'string') pousser(imgLd);
  else if (Array.isArray(imgLd)) imgLd.forEach(x => pousser(typeof x === 'string' ? x : (x && (x.url || x.contentUrl))));
  else if (imgLd && typeof imgLd === 'object') pousser(imgLd.url || imgLd.contentUrl);
  const galerie = document.querySelectorAll(
    '[data-testid*="item-photo"] img, [data-testid*="photo"] img, .item-photos img, [class*="item-photo"] img'
  );
  const sources = galerie.length ? galerie : document.querySelectorAll('img[src], img[data-src]');
  for (const img of sources) {
    pousser(img.getAttribute('src') || img.getAttribute('data-src'));
  }
  return {
    titre: String(produit.name || titre).trim(),
    description: String(produit.description || titre).trim(),
    prix,
    disponible: dispo,
    vendeur,
    avis_vendeur: avisM ? parseInt(avisM[1], 10) : null,
    note_vendeur: note,
    photos,
    photo_urls: photos,
  };
}"""


class BlocageVinted(Exception):
    """Vinted refuse ou demande une vérification : on ne force pas."""


def profil_navigateur():
    """Profil réservé à la recherche.

    Edge refuse d'ouvrir deux fois le même profil : celui d'edge_projet est tenu
    par le moteur d'achat pendant toute la session."""
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "Resell-Autobuy" / "Edge-Recherche"
    return Path.home() / ".local" / "share" / "Resell-Autobuy" / "Edge-Recherche"


def _resoudre(chemin):
    try:
        return Path(os.path.expandvars(str(chemin))).expanduser().resolve()
    except OSError:
        return Path(os.path.expandvars(str(chemin)))


def verifier_isolation_profils(profil_recherche=None, profil_personnel=None):
    """Refuse de chercher si le profil catalogue n'est pas distinct du profil d'achat."""
    import edge_projet
    from securite_vinted import verifier_profil_recherche_anonyme

    recherche = _resoudre(profil_recherche or profil_navigateur())
    achat = _resoudre(profil_personnel or edge_projet.PROFIL)
    if recherche == achat:
        raise RuntimeError(
            "Isolation Edge rompue : Edge-Recherche et le profil d'achat sont identiques."
        )
    if recherche.name.lower() == "edge" and "recherche" not in str(recherche).lower():
        raise RuntimeError("Le profil de recherche ne doit pas être le profil Edge personnel.")
    verifier_profil_recherche_anonyme(recherche, achat)
    return True


SESSION_CONNECTEE = r"""() => {
 const visible=e=>e.getClientRects().length>0&&e.checkVisibility({visibilityProperty:true,opacityProperty:true});
 if([...document.querySelectorAll('input[type="password"]')].some(visible))return false;
 const deconnexion=[...document.querySelectorAll('header a,header button')]
   .some(e=>visible(e)&&/^(s['’.]?inscrire(\s*\|\s*se connecter)?|se connecter|connexion|log ?in|sign ?up)$/i.test((e.innerText||'').trim()));
 if(deconnexion||[...document.querySelectorAll('[data-testid="header--login-button"]')].some(visible))return false;
 return [...document.querySelectorAll('header a[href],header [data-testid]')]
   .some(e=>visible(e)&&(
     /^\/(inbox|member\/\d+|settings|wallet|notifications)/.test(e.getAttribute('href')||'')||
     /user-menu|profile|avatar|inbox|notifications/i.test(e.dataset.testid||'')));
}"""


def session_recherche_connectee(page):
    """True si le profil de recherche porte une session Vinted (interdit)."""
    try:
        return bool(page.evaluate(SESSION_CONNECTEE))
    except Exception:
        return False


def canal_navigateur():
    if os.name == "nt":
        return "msedge"
    for nom, channel in (
        ("microsoft-edge", "msedge"),
        ("msedge", "msedge"),
        ("google-chrome", "chrome"),
        ("google-chrome-stable", "chrome"),
    ):
        from shutil import which

        if which(nom):
            return channel
    return None


def requetes_catalogue(cfg):
    """Liste de requêtes. `requetes_vinted` prime ; sinon `recherche_vinted`.

    Les pépites / fautes (`requetes_pepites`) et les jeux par niche s'ajoutent
    sans retirer les requêtes historiques.
    """
    brutes = cfg.get("requetes_vinted") if isinstance(cfg, dict) else None
    propres = []
    if isinstance(brutes, (list, tuple)):
        for q in brutes:
            texte = str(q).strip()
            if texte and texte not in propres:
                propres.append(texte)
    if not propres:
        unique = str((cfg or {}).get("recherche_vinted") or "ddr5 ram").strip()
        propres = [unique or "ddr5 ram"]
    extras = []
    pepites = (cfg or {}).get("requetes_pepites") or []
    if isinstance(pepites, (list, tuple)):
        extras.extend(pepites)
    iphone_qs = []
    try:
        from niches import niches_actives, requetes_niche

        actives = niches_actives(cfg)
        if "ddr4" in actives:
            autres = propres if "ddr5" in actives else []
            propres = requetes_niche("ddr4") + [q for q in autres if q not in requetes_niche("ddr4")]
        if actives != ["ddr5"]:
            for nom in actives:
                if nom == "iphone":
                    try:
                        from moteur_rentabilite import charger as _charger_rent, RECHERCHES_IPHONE_DEFAUT
                        _root = (cfg or {}).get("_root") or (cfg or {}).get("root")
                        _rcfg = _charger_rent(_root) if _root else {"recherches_iphone": RECHERCHES_IPHONE_DEFAUT}
                        _reqs = [str(r.get("requete") or "").strip() for r in (_rcfg.get("recherches_iphone") or []) if isinstance(r, dict) and str(r.get("requete") or "").strip()]
                        iphone_qs.extend(_reqs or requetes_niche(nom))
                    except Exception:
                        iphone_qs.extend(requetes_niche(nom))
                else:
                    extras.extend(requetes_niche(nom))
    except Exception:
        pass
    if iphone_qs:
        # Priorité / entrelacement des requêtes iPhone quand la niche est active.
        fusion = []
        i_idx = 0
        d_idx = 0
        ddr_base = list(propres)
        while len(fusion) < 16 and (i_idx < len(iphone_qs) or d_idx < len(ddr_base)):
            if i_idx < len(iphone_qs):
                q = str(iphone_qs[i_idx]).strip()
                i_idx += 1
                if q and q not in fusion:
                    fusion.append(q)
            if len(fusion) < 16 and d_idx < len(ddr_base):
                q = str(ddr_base[d_idx]).strip()
                d_idx += 1
                if q and q not in fusion:
                    fusion.append(q)
        propres = fusion
    for q in extras:
        texte = str(q).strip()
        if texte and texte not in propres:
            propres.append(texte)
    if iphone_qs:
        # La fusion à 16 places coupait iPhone 14 Plus / 14 Pro / 14 Pro Max
        # et « iphone écran cassé ». Toutes les recherches iPhone restent.
        for q in iphone_qs:
            texte = str(q).strip()
            if texte and texte not in propres:
                propres.append(texte)
        return propres
    return propres[:16]


def prochaine_requete(cfg):
    qs = requetes_catalogue(cfg)
    i = _ROTATION["i"] % len(qs)
    _ROTATION["i"] = i + 1
    return qs[i]


def _bornes_recherche_iphone(cfg, texte):
    """Renvoie (prix_min, prix_max) spécifiques à la requête iPhone depuis rentabilite.json."""
    try:
        from moteur_rentabilite import charger as _charger_rent, RECHERCHES_IPHONE_DEFAUT
        _root = (cfg or {}).get("_root") or (cfg or {}).get("root")
        _rcfg = _charger_rent(_root) if _root else {"recherches_iphone": RECHERCHES_IPHONE_DEFAUT}
        cible = texte.strip().lower()
        for r in (_rcfg.get("recherches_iphone") or []):
            if isinstance(r, dict) and str(r.get("requete") or "").strip().lower() == cible:
                return float(r.get("prix_min", 40) or 40), float(r.get("prix_max", 0) or 0)
    except Exception:
        pass
    return float((cfg or {}).get("prix_min_iphone_recherche", 40) or 40), 0.0


def url_recherche(cfg, query=None):
    prix_max = plafond_recherche_centimes(cfg) / 100
    texte = str(query or requetes_catalogue(cfg)[0]).strip()
    prix_min = 0.0
    if "iphone" in texte.lower():
        prix_min, max_modele = _bornes_recherche_iphone(cfg, texte)
        if max_modele > 0:
            # Le plafond de recherche DDR/preset (souvent 220 €) ne doit pas
            # abaisser le plafond propre au modèle (280 € famille 13, 340 € 14 Pro Max).
            prix_max = max_modele
    params = {
        "search_text": texte,
        "order": "newest_first",
        "price_to": f"{prix_max:.2f}",
    }
    if prix_min > 0 and prix_max >= prix_min:
        params["price_from"] = f"{prix_min:.2f}"
    return f"{VINTED}/catalog?" + urlencode(params)


def definir_alerte(callback, root=None):
    """Branche le callback d'alerte urgente (DM + #autocop côté Discord)."""
    _ALERTE["cb"] = callback
    if root is not None:
        _ALERTE["root"] = Path(root)


def _racine_alerte(root=None):
    if root is not None:
        return Path(root)
    if _ALERTE.get("root"):
        return Path(_ALERTE["root"])
    return None


def deposer_alerte_ipc(root, message):
    """File JSONL lue par Discord quand le Searcher tourne dans un autre processus."""
    root = Path(root)
    root.mkdir(exist_ok=True, parents=True)
    initialiser_file_ipc(root)
    ligne = {
        "id": uuid.uuid4().hex,
        "ts": time.time(),
        "texte": str(message)[:500],
    }
    with (root / FICHIER_ALERTES).open("a", encoding="utf-8") as f:
        f.write(json.dumps(ligne, ensure_ascii=False) + "\n")
    try:
        import crm

        crm.noter_alerte(root, message, type_="vinted", composant="searcher")
    except Exception:
        pass
    return ligne["id"]


def initialiser_file_ipc(root):
    """Figer l'historique une fois, avant le premier ajout ou le premier envoi."""
    chemin = Path(root) / FICHIER_ACCUSES
    with closing(sqlite3.connect(chemin)) as db, db:
        if db.execute("PRAGMA table_info(recus)").fetchone():
            return
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("PRAGMA table_info(recus)").fetchone():
            db.execute("CREATE TABLE recus(id TEXT PRIMARY KEY)")
            anciennes = _alertes_fichier(root, set())
            db.executemany("INSERT INTO recus(id) VALUES (?)", ((a["id"],) for a in anciennes))


def accuser_alerte_ipc(root, ident):
    """Persister uniquement l'identifiant confirmé par Discord."""
    chemin = Path(root) / FICHIER_ACCUSES
    with closing(sqlite3.connect(chemin)) as db, db:
        db.execute("INSERT OR IGNORE INTO recus(id) VALUES (?)", (ident,))


def lire_alertes_ipc(root, vus=None):
    """Lecture seule. Avant la migration, tout le fichier est historique."""
    recus = Path(root) / FICHIER_ACCUSES
    if not recus.is_file():
        return []
    connus = set(vus or ())
    with closing(sqlite3.connect(recus.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if not db.execute("PRAGMA table_info(recus)").fetchone():
            return []
        connus.update(row[0] for row in db.execute("SELECT id FROM recus"))
    return _alertes_fichier(root, connus)


def _alertes_fichier(root, connus):
    chemin = Path(root) / FICHIER_ALERTES
    if not chemin.is_file():
        return []
    out = []
    with chemin.open("rb") as flux:
        for brut in flux:
            try:
                item = json.loads(brut)
            except (UnicodeError, ValueError):
                continue
            if not isinstance(item, dict):
                continue
            ident = str(item.get("id") or "").strip()
            if not ident or ident in connus:
                continue
            connus.add(ident)
            item["id"] = ident
            out.append(item)
    return out


async def transmettre_alertes_ipc(root, envoyer):
    """Après une interruption, seules les alertes sans confirmation sont rejouées."""
    await asyncio.to_thread(initialiser_file_ipc, root)
    for alerte in await asyncio.to_thread(lire_alertes_ipc, root):
        try:
            ok = await envoyer(alerte.get("texte") or "URGENT · Vinted")
        except Exception as exc:
            log.warning("Alerte Discord non confirmée (%s)", type(exc).__name__)
            continue
        if ok is True and alerte.get("id"):
            await asyncio.to_thread(accuser_alerte_ipc, root, alerte["id"])


def alerter_blocage(message, root=None):
    texte = str(message)
    cb = _ALERTE.get("cb")
    if callable(cb):
        try:
            cb(texte)
        except Exception:
            log.exception("Alerte Vinted impossible")
        return True
    dest = _racine_alerte(root)
    if dest is not None:
        try:
            deposer_alerte_ipc(dest, texte)
            return True
        except OSError:
            log.exception("File d'alertes Vinted inaccessible")
    return False


def backoff_base(cfg=None):
    try:
        return float((cfg or {}).get("backoff_base_s", BACKOFF_BASE_S))
    except (TypeError, ValueError):
        return float(BACKOFF_BASE_S)


def delai_backoff(echecs, base=BACKOFF_BASE_S, plafond=BACKOFF_MAX_S, jitter=True):
    n = max(1, int(echecs or 1))
    expo = min(float(plafond), float(base) * (2 ** (n - 1)))
    if jitter:
        expo += random.uniform(0, max(0.5, expo * 0.25))
    return expo


def page_bloquee(contenu, statut=None):
    if statut in (403, 429):
        return True
    texte = contenu or ""
    return bool(RE_REFUS.search(texte))


def _prix_texte(valeur):
    if valeur is None:
        return ""
    s = str(valeur).strip().replace("\xa0", " ").replace("\u202f", " ")
    s = s.replace(",", ".").replace("€", "").strip()
    m = re.search(r"(\d+(?:\.\d{1,2})?)", s)
    return m.group(1) if m else ""


RE_SPLIT_TITRE = re.compile(
    r",\s*(?:marque|brand|état|etat|condition|modèle|modele|model|taille|size|prix|price)\s*:",
    re.I,
)
RE_MONTANT = re.compile(
    r"(?:€\s*(\d+(?:[.,]\d{1,2})?)|(\d+(?:[.,]\d{1,2})?)\s*€)"
)
RE_PRIX_TEXT = re.compile(
    r'data-testid="[^"]*price-text[^"]*"[^>]*>([^<]+)',
    re.I,
)
RE_ATTR_TITLE = re.compile(
    r"""(?:title|aria-label|alt)=["']([^"']+)["']""",
    re.I,
)
RE_JSON_ITEM = re.compile(
    r'\\?"id\\?":\s*(\d+)\s*,\s*\\?"productItem\\?":\s*\{.*?\\?"title\\?":\s*\\?"(.*?)\\?".*?'
    r'\\?"price\\?":\s*\{\s*\\?"amount\\?":\s*\\?"([\d.]+)',
    re.S,
)
RE_NEXT_DATA = re.compile(
    r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>',
    re.S | re.I,
)


def titre_catalogue(texte):
    """Titre propre : coupe avant marque/brand/état/condition et avant le prix."""
    t = html.unescape(str(texte or "")).replace("\xa0", " ")
    t = re.sub(r"^[\s,]+", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    m = RE_SPLIT_TITRE.search(t)
    if m:
        t = t[: m.start()].strip()
    t = re.sub(r",?\s*(?:€\s*)?\d+(?:[.,]\d{1,2})?\s*€.*$", "", t).strip(" ,")
    return t[:250]


def montants_catalogue(texte):
    brut = html.unescape(str(texte or "")).replace("\xa0", " ").replace("\u202f", " ")
    out = []
    for m in RE_MONTANT.finditer(brut):
        val = (m.group(1) or m.group(2) or "").replace(",", ".")
        if val:
            out.append(val)
    return out


def prix_catalogue(texte):
    """Premier montant € = prix article ; le second est souvent la protection."""
    ms = montants_catalogue(texte)
    return ms[0] if ms else _prix_texte(texte)


def titre_depuis_slug(url_ou_chemin):
    m = re.search(r"/items/\d+-([^/?#]+)", str(url_ou_chemin or ""))
    if not m:
        return ""
    from urllib.parse import unquote

    return unquote(m.group(1)).replace("-", " ").strip()[:250]


def _fenetre_carte(page, pos, rayon=3500):
    debut = max(0, pos - 400)
    # Remonte au grid-item / new-item-box s'il est proche.
    avant = page[debut:pos]
    for marque in (
        'data-testid="grid-item"',
        "feed-grid__item",
        "new-item-box",
        "<article",
    ):
        i = avant.rfind(marque)
        if i >= 0:
            debut = debut + i
            break
    return page[debut : pos + rayon]


def extraire_catalogue_json(page_html):
    """Fallback JSON hydraté (__NEXT_DATA__ ou flux Next.js)."""
    page = page_html or ""
    annonces = []
    vus = set()

    def ajouter(ident, titre, prix, chemin=""):
        try:
            ident = int(ident)
        except (TypeError, ValueError):
            return
        if ident in vus:
            return
        titre = titre_catalogue(titre)
        prix = _prix_texte(prix)
        if not titre and not prix:
            return
        vus.add(ident)
        url = canonical(VINTED + (chemin.split("?")[0] if chemin else f"/items/{ident}"))
        annonces.append(
            dict(id=ident, url=url, titre=titre, prix=prix, description="")
        )

    bloc = RE_NEXT_DATA.search(page)
    if bloc:
        try:
            data = json.loads(bloc.group(1))
        except json.JSONDecodeError:
            data = None
        pile = [data]
        while pile:
            n = pile.pop()
            if isinstance(n, dict):
                prod = n.get("productItem") if isinstance(n.get("productItem"), dict) else n
                if isinstance(prod, dict) and prod.get("id") and (
                    prod.get("title") or prod.get("price")
                ):
                    prix = prod.get("price")
                    if isinstance(prix, dict):
                        prix = prix.get("amount") or prix.get("numeric")
                    ajouter(prod.get("id"), prod.get("title") or prod.get("name"), prix, str(prod.get("url") or ""))
                pile.extend(n.values())
            elif isinstance(n, list):
                pile.extend(n)
    for m in RE_JSON_ITEM.finditer(page):
        ajouter(m.group(1), html.unescape(m.group(2).encode("utf-8").decode("unicode_escape", "ignore")), m.group(3))
    return annonces


MAX_PHOTOS_FICHE = 8
RE_PHOTO_SRC = re.compile(
    r"""<(?:img|source)\b[^>]*(?:src|data-src|srcset)=["']([^"']+)["']""",
    re.I,
)
RE_PHOTO_VINTED = re.compile(
    r"https?://(?:images\d*\.)?vinted\.[a-z.]+/[^\"'\s>]+",
    re.I,
)


def _url_photo(brut):
    texte = html.unescape(str(brut or "").strip())
    if not texte:
        return ""
    if "," in texte and " " in texte:
        texte = texte.split(",")[0].strip().split(" ")[0]
    if texte.startswith("//"):
        texte = "https:" + texte
    texte = texte.split()[0][:500]
    try:
        from vision_antipiege import est_photo_produit_vinted
    except Exception:
        if not re.match(r"^https://", texte, re.I):
            return ""
        bas = texte.lower()
        if any(x in bas for x in (".svg", "logo", "avatar", "sprite", "icon", "data:")):
            return ""
        return texte
    if not est_photo_produit_vinted(texte):
        return ""
    return texte


def _cle_photo(url):
    """Même photo, quelle que soit sa taille ou sa signature."""
    m = re.search(r"/t/([^/?]+)/", str(url))
    return m.group(1) if m else str(url)


def completer_photos(page_html, photos):
    """Ajoute les photos que la galerie ne montre pas, lues dans les données de la page.

    Une liste n'est retenue que si elle contient déjà une photo de la galerie :
    celles des annonces similaires sont donc ignorées. Aucun clic, aucune requête."""
    connues = {_cle_photo(u): u for u in photos}
    if not connues:
        return photos
    page = page_html or ""
    ajouts = {}
    for m in re.finditer(r'photos(\\*)"\s*:\s*(?=\[)', page):
        brut = page[m.end() : m.end() + 60000]
        if m.group(1):
            brut = brut.replace('\\"', '"').replace("\\\\", "\\")
        try:
            liste, _ = json.JSONDecoder().raw_decode(brut)
        except ValueError:
            continue
        trouvees = {}
        for p in liste:
            url = _url_photo(p.get("url") or p.get("full_size_url")) if isinstance(p, dict) else ""
            if url:
                trouvees.setdefault(_cle_photo(url), url)
        if connues.keys() & trouvees.keys():
            ajouts.update((cle, u) for cle, u in trouvees.items() if cle not in connues and cle not in ajouts)
    return (list(photos) + list(ajouts.values()))[:MAX_PHOTOS_FICHE] if ajouts else photos


ETATS_VINTED = (
    r"Neuf avec étiquette|Neuf sans étiquette|Très bon état|Bon état|Satisfaisant"
    r"|(?:Pas|Non) (?:entièrement|totalement|complètement) fonctionnel"
)
RE_BALISE_ETAT = re.compile(
    r'<(?!(?:meta|input|img|link)\b)([a-z][\w-]*)\b[^>]*(?:itemprop="status"|data-testid="item-attributes-(?:status|condition)[^"]*")[^>]*>',
    re.I)
RE_ETAT_SEUL = re.compile(r"(?:^|>)\s*(" + ETATS_VINTED + r")\s*(?=<|$)")
# Seule la fiche principale écrit le mot « État » devant la valeur, pas les annonces recommandées.
RE_ETAT_LIBELLE = re.compile(r">\s*État\s*:?\s*(?:<[^>]*>\s*){1,8}(" + ETATS_VINTED + r")\s*<")


def _contenu_balise(page, ouvrante):
    """Texte entre la balise ouvrante et sa vraie fermeture, ou "" si elle n'est jamais fermée."""
    profondeur = 1
    for m in re.compile(rf"<(/?){re.escape(ouvrante[1])}\b[^>]*>", re.I).finditer(page, ouvrante.end()):
        profondeur += -1 if m[1] else 1
        if not profondeur:
            return page[ouvrante.end():m.start()]
    return ""


def extraire_etat_html(page_html):
    """État choisi par le vendeur dans Vinted, ou "" en cas de doute."""
    page = page_html or ""
    marquees = list(RE_BALISE_ETAT.finditer(page))
    if marquees:  # seul le contenu de la balise marquée compte, même s'il est vide
        etats = {e for m in marquees for e in RE_ETAT_SEUL.findall(_contenu_balise(page, m))}
    else:
        etats = set(RE_ETAT_LIBELLE.findall(page))
    return etats.pop() if len(etats) == 1 else ""


def extraire_photos_html(page_html):
    """URLs photo http(s) d'une page catalogue ou fiche Vinted."""
    page = page_html or ""
    urls = []
    vus = set()

    def ajouter(brut):
        url = _url_photo(brut)
        if not url or url in vus:
            return
        vus.add(url)
        urls.append(url)

    for bloc in RE_LDJSON.findall(page):
        try:
            data = json.loads(bloc)
        except json.JSONDecodeError:
            continue
        if not isinstance(data, dict):
            continue
        image = data.get("image")
        if isinstance(image, str):
            ajouter(image)
        elif isinstance(image, list):
            for item in image:
                if isinstance(item, str):
                    ajouter(item)
                elif isinstance(item, dict):
                    ajouter(item.get("url") or item.get("contentUrl"))
        elif isinstance(image, dict):
            ajouter(image.get("url") or image.get("contentUrl"))
    for m in RE_PHOTO_SRC.finditer(page):
        ajouter(m.group(1))
    if not urls:
        for m in RE_PHOTO_VINTED.finditer(page):
            ajouter(m.group(0))
    return urls[:MAX_PHOTOS_FICHE]


def extraire_catalogue(page_html, verifier=True):
    """Lit une page catalogue HTML (fixture, Playwright, DOM Vinted actuel)."""
    if verifier and page_bloquee(page_html):
        raise BlocageVinted("page de vérification anti-bot")
    page = page_html or ""
    liens = {int(i): chemin for chemin, i in RE_LIEN.findall(page)}
    par_id = {}

    def poser(ident, titre="", prix="", chemin=""):
        ident = int(ident)
        actuel = par_id.get(ident) or dict(
            id=ident,
            url=canonical(VINTED + (chemin or liens.get(ident) or f"/items/{ident}").split("?")[0]),
            titre="",
            prix="",
            description="",
            photos=[],
        )
        if titre and not actuel["titre"]:
            actuel["titre"] = titre_catalogue(titre)[:250]
        if prix and not actuel["prix"]:
            actuel["prix"] = prix_catalogue(prix) or _prix_texte(prix)
        if chemin and actuel["url"].endswith(str(ident)):
            try:
                actuel["url"] = canonical(VINTED + chemin.split("?")[0])
            except ValueError:
                pass
        par_id[ident] = actuel

    # 1) Images catalogue historiques et actuelles (alt encore présent en 2026).
    for m in RE_IMG.finditer(page):
        attrs = dict(RE_ATTR.findall(m.group(0)))
        alt = html.unescape(attrs.get("alt", "") or attrs.get("title", ""))
        parsed = RE_ALT.match(alt)
        id_ = int(m.group(1))
        titre = parsed["titre"] if parsed else titre_catalogue(alt)
        prix = _prix_texte(parsed["prix"]) if parsed else prix_catalogue(alt)
        poser(id_, titre, prix)
        src = attrs.get("src") or attrs.get("data-src") or ""
        photo = _url_photo(src)
        if photo:
            actuel = par_id.get(id_)
            if actuel is not None and photo not in (actuel.get("photos") or []):
                actuel.setdefault("photos", []).append(photo)

    # 2) Cartes modernes : overlay hors image, title/aria-label, price-text.
    for m in re.finditer(r'href="(/items/([1-9][0-9]{0,17})[^"]*)"', page):
        chemin, id_s = m.group(1), m.group(2)
        fenetre = _fenetre_carte(page, m.start())
        titre = ""
        prix = ""
        for lab in RE_ATTR_TITLE.findall(fenetre):
            if not titre:
                titre = titre_catalogue(lab)
            if not prix:
                prix = prix_catalogue(lab)
        pm = RE_PRIX_TEXT.search(fenetre)
        if pm:
            prix = prix_catalogue(pm.group(1)) or prix
        if not titre:
            titre = titre_depuis_slug(chemin)
        poser(int(id_s), titre, prix, chemin)
        for photo in extraire_photos_html(fenetre):
            actuel = par_id.get(int(id_s))
            if actuel is not None and photo not in (actuel.get("photos") or []):
                actuel.setdefault("photos", []).append(photo)

    # 3) JSON hydraté si le DOM n'a toujours pas de titres / prix.
    if not par_id or any(not x["titre"] or not x["prix"] for x in par_id.values()):
        for item in extraire_catalogue_json(page):
            poser(item["id"], item.get("titre"), item.get("prix"))

    if not par_id:
        for chemin, id_s in RE_LIEN.findall(page):
            poser(int(id_s), titre_depuis_slug(chemin), "", chemin)
    return list(par_id.values())


def lire_fiche_html(page_html, verifier=True):
    if verifier and page_bloquee(page_html):
        raise BlocageVinted("page de vérification anti-bot")
    produit = None
    for bloc in RE_LDJSON.findall(page_html or ""):
        try:
            data = json.loads(bloc)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and data.get("@type") == "Product":
            produit = data
            break
    if not produit:
        return None
    offre = produit.get("offers") or {}
    if isinstance(offre, list):
        offre = offre[0] if offre else {}
    if not isinstance(offre, dict):
        offre = {}
    titre = str(produit.get("name") or "").strip()
    description = str(produit.get("description") or titre).strip()
    prix = _prix_texte(offre.get("price"))
    dispo = "InStock" in str(offre.get("availability") or "")
    if not titre or not description or not prix:
        return None
    fiche = dict(titre=titre, description=description, prix=prix, disponible=dispo)
    fiche.update(extraire_vendeur_html(page_html))
    photos = extraire_photos_html(page_html)
    if photos:
        fiche["photos"] = photos
        fiche["photo_urls"] = photos
    return fiche


def extraire_vendeur_html(page_html):
    """Lit login, avis et note vendeur dans le HTML / JSON embarqué Vinted."""
    page = page_html or ""
    out = {}
    m = RE_AVIS.search(page)
    bloc = page
    if m:
        out["avis_vendeur"] = int(m.group(1))
        bloc = page[max(0, m.start() - 300) : m.end() + 600]
        n = RE_NOTE.search(bloc)
        if n:
            brut = float(n.group(1))
            out["note_vendeur"] = round(brut * 5, 1) if brut <= 1 else brut
        for nom in RE_NOM.finditer(page, max(0, m.start() - 400), m.end() + 600):
            v = _vendeur_valide(nom.group(1))
            if v:
                out["vendeur"] = v
                break
    if not out.get("vendeur"):
        membre = re.search(r'href="/member/\d+-([^"?#]+)"', page)
        if membre:
            v = _vendeur_valide(membre.group(1).replace("-", " "))
            if v:
                out["vendeur"] = v
    if not out.get("vendeur"):
        login = RE_LOGIN_HTML.search(page)
        if login:
            v = _vendeur_valide(login.group(1))
            if v:
                out["vendeur"] = v
    return out


def fiche_vers_json(url, fiche):
    """Contrat JSON exact attendu par searcher.analyse / scan."""
    description = (fiche.get("description") or fiche.get("titre") or "Annonce Vinted").strip()
    titre = (fiche.get("titre") or "").strip()
    prix = _prix_texte(fiche.get("prix"))
    if not titre or not description or not prix:
        raise ValueError("Fiche incomplète")
    cents(prix)
    payload = {
        "url": canonical(url),
        "titre": titre[:250],
        "description": description[:5000],
        "disponible": bool(fiche.get("disponible", True)),
        "prix": f"{cents(prix) // 100}.{cents(prix) % 100:02d}",
    }
    vendeur = _vendeur_valide(
        fiche.get("vendeur")
        or fiche.get("vendeur_login")
        or fiche.get("seller")
        or ""
    )
    if str(vendeur).strip():
        payload["vendeur"] = str(vendeur).strip()[:80]
    if fiche.get("avis_vendeur") not in (None, ""):
        payload["avis_vendeur"] = fiche.get("avis_vendeur")
    if fiche.get("note_vendeur") not in (None, ""):
        payload["note_vendeur"] = fiche.get("note_vendeur")
    if fiche.get("etat_vinted"):
        payload["etat_vinted"] = str(fiche["etat_vinted"])[:40]
    photos = []
    for cle in ("photo", "photos", "photo_urls"):
        val = fiche.get(cle)
        if isinstance(val, str) and val.strip():
            photos.append(val.strip())
        elif isinstance(val, (list, tuple)):
            photos.extend(str(x).strip() for x in val if str(x).strip())
    propres = []
    vus = set()
    for url in photos:
        if url in vus:
            continue
        propre = _url_photo(url)
        if not propre or propre in vus:
            continue
        vus.add(propre)
        propres.append(propre)
        if len(propres) >= MAX_PHOTOS_FICHE:
            break
    if propres:
        payload["photo"] = propres[0]
        payload["photos"] = propres
        payload["photo_urls"] = propres
    return payload


def ecrire_annonce(root, data):
    """Dépose un JSON UTF-8 via .tmp puis .json, comme assistant_ram.enqueue."""
    inbox = Path(root) / "entree"
    inbox.mkdir(exist_ok=True, parents=True)
    tmp = inbox / f"{time.time_ns()}-{uuid.uuid4().hex}.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    dest = tmp.with_suffix(".json")
    tmp.replace(dest)
    return dest


def _migrer_vus_json(root):
    """Importe une seule fois l'ancien vinted_vus.json, puis l'écarte."""
    chemin = Path(root) / "vinted_vus.json"
    if not chemin.is_file():
        return
    try:
        data = lire_json(chemin)
    except OSError:
        return  # verrouillé : au prochain passage
    except ValueError:
        data = []
    if isinstance(data, list):
        maintenant = time.time()
        with database(root) as db:
            db.executemany(
                "INSERT OR IGNORE INTO vinted_vus(id,prix_centimes,ts) VALUES(?,?,?)",
                [(str(ident), None, maintenant) for ident in data],
            )
    try:
        chemin.replace(chemin.with_suffix(".importe"))
    except OSError:
        pass


def prix_vu(root, ident):
    _migrer_vus_json(root)
    with database(root) as db:
        row = db.execute(
            "SELECT prix_centimes FROM vinted_vus WHERE id=?", (str(ident),)
        ).fetchone()
    if not row:
        return False, None
    return True, row[0]


def marquer_vu(root, ident, prix_centimes=None):
    with database(root) as db:
        db.execute(
            "INSERT INTO vinted_vus(id,prix_centimes,ts) VALUES(?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET prix_centimes=excluded.prix_centimes, ts=excluded.ts",
            (str(ident), prix_centimes, time.time()),
        )


def baisse_pct(ancien_cts, actuel_cts):
    try:
        ancien = int(ancien_cts)
        actuel = int(actuel_cts)
    except (TypeError, ValueError):
        return 0.0
    if ancien <= 0 or actuel >= ancien:
        return 0.0
    return round((ancien - actuel) * 100.0 / ancien, 2)


def doit_revoir(root, ident, prix_catalogue=None):
    """True si l'annonce est nouvelle, ou si le prix catalogue a baissé."""
    vu, ancien = prix_vu(root, ident)
    if not vu:
        return True
    if prix_catalogue in (None, ""):
        return False
    try:
        actuel = cents(prix_catalogue)
    except (TypeError, ValueError):
        return False
    if ancien is None:
        return False
    return actuel < int(ancien)


def catalogue_junk(titre, texte=""):
    """Préfiltre catalogue : junk évident, sans ouvrir la fiche."""
    blob = clean(f"{titre or ''} {texte or ''}")
    if not blob:
        return False
    if "iphone" in blob or "funda" in blob or "capa" in blob or "supporto" in blob or "handyhulle" in blob:
        from analyse_claude import pas_un_telephone

        return pas_un_telephone(str(titre or ""), str(texte or ""))
    return bool(RE_JUNK_CATALOGUE.search(blob))


def intervalle_effectif(cfg, maintenant=None, jitter=True):
    """Cadence polie. Adaptative : plus rapide en heures de pointe, plus lente la nuit."""
    cfg = cfg or {}
    if cfg.get("scan_adaptatif", True):
        from horaires_scan import intervalle_scan

        return intervalle_scan(maintenant, jitter=jitter)
    base = float(cfg.get("intervalle_recherche_s", 25))
    if not cfg.get("cadence_adaptative"):
        return base
    maintenant = maintenant or time.localtime()
    if hasattr(maintenant, "tm_hour"):
        heure = maintenant.tm_hour + maintenant.tm_min / 60
    else:
        heure = float(maintenant)
    if 12 <= heure < 14 or 18 <= heure < 22.5:
        cible = max(5.0, min(base, max(8.0, base * 0.55)))
    elif 1 <= heure < 7:
        cible = min(600.0, max(base * 1.8, base + 15))
        if jitter:
            cible += random.uniform(0, max(1.0, cible * 0.15))
    else:
        cible = base
        if jitter:
            cible += random.uniform(0, max(0.4, base * 0.08))
    return max(5.0, min(600.0, cible))


def _deja_vus(root):
    _migrer_vus_json(root)
    with database(root) as db:
        rows = db.execute("SELECT id FROM vinted_vus").fetchall()
    return {str(r[0]) for r in rows}


def _pause(root, secondes, arret=None):
    """Attend. Renvoie False dès que STOP, PAUSE ou un changement de source arrive."""
    fin = time.time() + max(0.0, float(secondes))
    while time.time() < fin:
        if _doit_arreter(root, arret):
            return False
        time.sleep(max(0.0, min(0.5, fin - time.time())))
    return not _doit_arreter(root, arret)


def _ouvrir_contexte():
    from playwright.sync_api import sync_playwright

    verifier_isolation_profils()
    profil = profil_navigateur()
    profil.mkdir(parents=True, exist_ok=True)
    pw = sync_playwright().start()
    kwargs = dict(
        user_data_dir=str(profil),
        headless=True,
        locale="fr-FR",
        timezone_id="Europe/Paris",
        viewport={"width": 1280, "height": 900},
        args=["--no-first-run", "--no-default-browser-check"],
    )
    canal = canal_navigateur()
    if canal:
        kwargs["channel"] = canal
    try:
        ctx = pw.chromium.launch_persistent_context(**kwargs)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
    except BaseException:  # profil verrouillé : sans stop(), aucun nouvel essai possible
        pw.stop()
        raise
    return pw, ctx, page


def _produit_present(contenu):
    return any(re.search(r'"@type"\s*:\s*"Product"', bloc) for bloc in RE_LDJSON.findall(contenu))


def _verifier_page(page, response=None, attendu=None):
    statut = response.status if response is not None else None
    try:
        etat = page.evaluate(ETAT_PAGE)
    except Exception:
        etat = None
    contenu = ""
    try:
        contenu = page.content()
    except Exception:
        pass
    if etat in ("bloque", "verification"):
        raise BlocageVinted(etat)
    # Page saine avec son contenu : un script intégré ou le texte d'un vendeur n'est pas un refus.
    sain = (etat == "ok" and statut is not None and attendu is not None
            and (200 <= statut < 300 or statut in ANNONCE_RETIREE)
            and not RE_TITRE_REFUS.search(contenu) and attendu(contenu))
    if not sain and page_bloquee(contenu, statut):
        raise BlocageVinted(f"HTTP {statut}")


def _est_timeout_playwright(exc):
    return isinstance(exc, TimeoutError) or "timeout" in type(exc).__name__.lower()


def lire_catalogue_page(page, cfg, query=None, url=None):
    response = None
    try:
        response = page.goto(
            url or url_recherche(cfg, query=query), wait_until="domcontentloaded", timeout=30000
        )
    except Exception as exc:
        if not _est_timeout_playwright(exc):
            raise
        # Certains scripts tiers retardent domcontentloaded alors que le HTML
        # du catalogue est déjà présent : on tente d'extraire avant d'abandonner.
        log.warning("Timeout catalogue Vinted (30 s), tentative de lecture du DOM chargé")
        try:
            if not extraire_catalogue(page.content()):
                raise exc
        except BlocageVinted:
            raise
        except Exception:
            raise exc
    _verifier_page(page, response, attendu=RE_LIEN_ANNONCE.search)
    try:
        bruts = page.evaluate(EXTRAIRE_CATALOGUE)
    except Exception:
        bruts = []
    html_items = []
    try:
        html_items = extraire_catalogue(page.content(), verifier=False)
    except BlocageVinted:
        raise
    except Exception:
        html_items = []
    par_id = {}
    for item in list(bruts or []) + list(html_items or []):
        ident = str(item.get("id") or "")
        if not ident:
            continue
        actuel = par_id.get(ident) or dict(item)
        if not (actuel.get("titre") or "").strip() and item.get("titre"):
            actuel["titre"] = item.get("titre")
        if not (actuel.get("prix") or "").strip() and item.get("prix"):
            actuel["prix"] = item.get("prix")
        if not actuel.get("url") and item.get("url"):
            actuel["url"] = item.get("url")
        photos = list(actuel.get("photos") or [])
        for src in list(item.get("photos") or item.get("photo_urls") or []):
            if src and src not in photos:
                photos.append(src)
        if photos:
            actuel["photos"] = photos[:MAX_PHOTOS_FICHE]
        par_id[ident] = actuel
    bruts = list(par_id.values())
    propres = []
    for item in bruts or []:
        try:
            url = canonical(item.get("url") or f"{VINTED}/items/{item.get('id')}")
        except (ValueError, TypeError):
            continue
        photos = []
        for src in list(item.get("photos") or item.get("photo_urls") or []):
            url_photo = _url_photo(src)
            if url_photo and url_photo not in photos:
                photos.append(url_photo)
        propres.append(
            dict(
                id=str(item.get("id") or url.rsplit("/", 1)[-1]),
                url=url,
                titre=(item.get("titre") or "").strip(),
                prix=_prix_texte(item.get("prix")),
                description=(item.get("description") or "").strip(),
                photos=photos[:MAX_PHOTOS_FICHE],
            )
        )
    return propres


def lire_fiche_page(page, url):
    response = page.goto(url, wait_until="domcontentloaded", timeout=30000)
    retiree = response is not None and response.status in ANNONCE_RETIREE
    _verifier_page(page, response, attendu=(lambda contenu: True) if retiree else _produit_present)
    if retiree:
        return {"disparue": True}  # annonce retirée : inutile de la relire
    fiche = None
    html_page = ""
    try:
        html_page = page.content()
    except Exception:
        html_page = ""
    try:
        fiche = page.evaluate(LIRE_FICHE)
    except Exception:
        fiche = None
    if not fiche:
        fiche = lire_fiche_html(html_page, verifier=False)
    elif isinstance(fiche, dict):
        photos = []
        for src in list(fiche.get("photos") or fiche.get("photo_urls") or []):
            url_photo = _url_photo(src)
            if url_photo and url_photo not in photos:
                photos.append(url_photo)
        if not photos:
            photos = extraire_photos_html(html_page)
        if photos:
            fiche["photos"] = photos
            fiche["photo_urls"] = photos
    if isinstance(fiche, dict):
        photos = completer_photos(html_page, list(fiche.get("photos") or []))
        if photos:
            fiche["photos"] = fiche["photo_urls"] = photos
        etat = extraire_etat_html(html_page)
        if etat:
            fiche["etat_vinted"] = etat
    return fiche


def produire_une_fois(root, cfg, page, vus=None, query=None, arret=None, *, bilan=None):
    """Une passe catalogue → fiches → JSON. Renvoie le nombre de dépôts."""
    vus = _deja_vus(root) if vus is None else vus
    if bilan is not None:
        bilan.clear()
    depos = 0
    connus = 0
    catalogue = lire_catalogue_page(page, cfg, query=query or prochaine_requete(cfg))
    pause = float(cfg.get("intervalle_recherche_s", 25))
    for item in catalogue:
        if _doit_arreter(root, arret):
            break
        ident = str(item["id"])
        prix_cat = item.get("prix") or ""
        if ident in vus and not doit_revoir(root, ident, prix_cat):
            connus += 1
            continue
        if not doit_revoir(root, ident, prix_cat) and ident not in vus:
            # SQLite a déjà l'ID (redémarrage) sans baisse de prix.
            connus += 1
            vus.add(ident)
            continue
        if catalogue_junk(item.get("titre"), item.get("texte") or item.get("description")):
            vus.add(ident)
            try:
                marquer_vu(root, ident, cents(prix_cat) if prix_cat else None)
            except (TypeError, ValueError):
                marquer_vu(root, ident, None)
            continue
        vu_avant, ancien_prix = prix_vu(root, ident)
        fiche = None
        if item.get("titre") and item.get("prix") and item.get("description"):
            fiche = item
        else:
            if not _pause(root, min(pause, 8), arret):
                break
            try:
                fiche = lire_fiche_page(page, item["url"])
            except Exception as exc:
                if _est_timeout_playwright(exc):
                    log.warning("Timeout lecture fiche %s (30 s), annonce ignorée pour cette passe", ident)
                    continue
                raise
        prix_connu = None
        try:
            # Le prix du catalogue d'abord : c'est lui que doit_revoir compare.
            if prix_cat:
                prix_connu = cents(prix_cat)
            elif fiche and fiche.get("prix"):
                prix_connu = cents(_prix_texte(fiche.get("prix")))
        except (TypeError, ValueError):
            prix_connu = None
        if not fiche or fiche.get("disparue"):
            vus.add(ident)
            marquer_vu(root, ident, prix_connu)
            continue
        if isinstance(fiche, dict) and not (fiche.get("photos") or fiche.get("photo_urls")):
            photos_cat = item.get("photos") or item.get("photo_urls") or []
            if photos_cat:
                fiche = dict(fiche, photos=list(photos_cat), photo_urls=list(photos_cat))
        try:
            payload = fiche_vers_json(item["url"], fiche)
        except (ValueError, TypeError):
            vus.add(ident)
            marquer_vu(root, ident, prix_connu)
            continue
        if vu_avant and ancien_prix and prix_connu and prix_connu < int(ancien_prix):
            pct = baisse_pct(ancien_prix, prix_connu)
            payload["baisse_pct"] = pct
            log.info(
                "Baisse de prix %s : %s → %s (−%.2f%%)",
                ident,
                ancien_prix,
                prix_connu,
                pct,
            )
        ecrire_annonce(root, payload)
        if depos % 5 == 0:
            # Une passe peut dépasser les trois minutes du seuil de santé.
            try:
                import crm
                crm.noter_sante(root, "edge_recherche", statut="ok", detail="Catalogue en cours")
            except Exception:
                log.warning("Signal de recherche indisponible")
        vus.add(ident)
        marquer_vu(root, ident, prix_connu)
        depos += 1
    else:
        # Un arrêt au milieu du catalogue ne constitue pas une passe complète.
        if bilan is not None:
            bilan.update(catalogue=len(catalogue), connus=connus, depots=depos)
    try:
        import crm

        crm.noter_sante(
            root, "searcher", statut="ok", detail=f"passe {depos} dépôt(s)",
        )
    except Exception:
        pass
    try:
        from watchdog_resell import noter_scan

        noter_scan(root, cfg, source="edge_recherche")
    except Exception:
        pass
    return depos


def _doit_arreter(root, arret=None):
    if (Path(root) / "STOP").exists() or (Path(root) / "PAUSE").exists():
        return True
    return bool(arret is not None and arret.is_set())


_BLOCAGE = {"fin": 0.0}


def boucle_sync(root, cfg, arret=None):
    """Boucle producteur. S'arrête sur STOP, PAUSE ou changement de source."""
    root = Path(root)
    _ALERTE["root"] = root
    verifier_isolation_profils()
    pw = ctx = page = None
    # Pause puis reprise n'abrège pas l'attente due après un refus de Vinted.
    if not _pause(root, _BLOCAGE["fin"] - time.time(), arret):
        return
    timeouts_consecutifs = 0
    try:
        while not _doit_arreter(root, arret):
            try:
                from searcher import config, source_vinted_active

                try:
                    cfg = config()
                except (OSError, ValueError):
                    pass
                if not source_vinted_active(cfg):
                    break
                intervalle = intervalle_effectif(cfg)
                if page is None:
                    pw, ctx, page = _ouvrir_contexte()
                    try:
                        if session_recherche_connectee(page):
                            raise RuntimeError(
                                "Session Vinted détectée sur Edge-Recherche. "
                                "Ce profil doit rester anonyme."
                            )
                    except RuntimeError:
                        raise
                    except Exception:
                        pass
                bilan = {}
                produire_une_fois(root, cfg, page, arret=arret, bilan=bilan)
                _ECHECS["n"] = 0
                timeouts_consecutifs = 0
                try:
                    import crm

                    crm.noter_sante(
                        root,
                        "edge_recherche",
                        statut="ok",
                        detail=str(profil_navigateur()),
                        extra=bilan,
                    )
                except Exception:
                    pass
            except BlocageVinted as exc:
                _ECHECS["n"] += 1
                delai = delai_backoff(_ECHECS["n"], base=backoff_base(cfg))
                _BLOCAGE["fin"] = time.time() + delai
                log.warning(
                    "Vinted a demandé une pause (%s). Backoff %.1fs. Aucun contournement.",
                    exc,
                    delai,
                )
                alerter_blocage(
                    f"URGENT · Vinted bloqué ({exc}). Pause recherche {delai:.0f}s. "
                    "Aucun contournement de captcha ni de challenge.",
                    root=root,
                )
                try:
                    from watchdog_resell import noter_alerte, noter_erreur

                    texte = str(exc).lower()
                    if "captcha" in texte or "vérif" in texte or "verif" in texte:
                        noter_alerte(root, cfg, type_="captcha", detail=str(exc))
                    elif "session" in texte:
                        noter_alerte(root, cfg, type_="expiration_session", detail=str(exc))
                    else:
                        noter_erreur(root, cfg, detail=str(exc))
                except Exception:
                    pass
                try:
                    import crm

                    crm.noter_sante(
                        root,
                        "searcher",
                        statut="bloque",
                        detail=str(exc),
                        erreurs=_ECHECS["n"],
                    )
                except Exception:
                    pass
                if not _pause(root, delai, arret):
                    break
                continue
            except Exception as exc:
                if _est_timeout_playwright(exc):
                    timeouts_consecutifs += 1
                    log.warning(
                        "Timeout Vinted (30 s, %d consécutif(s)) : %s",
                        timeouts_consecutifs,
                        exc,
                    )
                    if timeouts_consecutifs < 2:
                        intervalle = intervalle_effectif(cfg)
                        if not _pause(root, intervalle, arret):
                            break
                        continue
                else:
                    log.exception("Lecture Vinted interrompue")
                timeouts_consecutifs = 0
                if ctx is not None:
                    try:
                        ctx.close()
                    except Exception:
                        pass
                if pw is not None:
                    try:
                        pw.stop()
                    except Exception:
                        pass
                pw = ctx = page = None
            intervalle = intervalle_effectif(cfg)
            if not _pause(root, intervalle, arret):
                break
    finally:
        if ctx is not None:
            try:
                ctx.close()
            except Exception:
                pass
        if pw is not None:
            try:
                pw.stop()
            except Exception:
                pass
